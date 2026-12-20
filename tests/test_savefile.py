import tempfile
import unittest
import zipfile
from pathlib import Path

from phigros_analyzer.crypto import encrypt_entry
from phigros_analyzer.savefile import (
    BinaryWriter,
    SaveFormatError,
    build_save_zip,
    load_raw_game_record,
    load_save_zip,
    parse_game_record,
    parse_progress,
    parse_user,
    strip_record_suffix,
    write_game_record,
)


def make_records():
    return [
        {"key": "Glaciaxion.SunsetRay.0",
         "levels": {"EZ": (1000000, 100.0), "HD": (990000, 98.7)}, "fc_mask": 0b11},
        {"key": "Credits.Frums.0",
         "levels": {"IN": (864937, 93.37), "AT": (700000, 71.5)}, "fc_mask": 0b0000},
        {"key": "Empty.Song.0", "levels": {}, "fc_mask": 0},
    ]


class TestGameRecordBinary(unittest.TestCase):
    def test_write_then_parse(self):
        raw = write_game_record(make_records())
        parsed = parse_game_record(raw)
        self.assertEqual([r.key for r in parsed], ["Glaciaxion.SunsetRay.0", "Credits.Frums.0", "Empty.Song.0"])
        first = parsed[0]
        self.assertEqual([r is not None for r in first.levels], [True, True, False, False])
        self.assertEqual(first.levels[0].score, 1000000)
        self.assertAlmostEqual(first.levels[0].accuracy, 100.0, places=4)
        self.assertAlmostEqual(first.levels[1].accuracy, 98.7, places=1)
        self.assertEqual(first.fc_mask, 0b11)
        self.assertEqual(first.song_id, "Glaciaxion.SunsetRay")
        third = parsed[2]
        self.assertEqual(third.levels, [None, None, None, None])
        self.assertFalse(any(third.levels))

    def test_unknown_trailing_bytes_are_skipped(self):
        # 手动构造一条「未来版本追加了未知字段」的记录：长度字段覆盖尾部额外字节
        body = BinaryWriter()
        body.byte(0b0100)                 # 只有 IN（下标 2）有成绩
        body.byte(0b0000)
        body.uint32(960000)
        body.float32(97.75)
        body.buf += b"\xde\xad\xbe\xef"   # 未知尾部
        w = BinaryWriter()
        w.varshort(2)
        w.string("Test.Song.0")
        w.byte(len(body.getvalue()))
        w.buf += body.getvalue()
        # 第二条是正常记录，确认游标跳过未知尾部后还能继续解析
        w.string("Next.Song.0")
        w.byte(10)
        w.byte(0b0001)
        w.byte(0b0001)
        w.uint32(1000000)
        w.float32(100.0)
        parsed = parse_game_record(w.getvalue())
        self.assertEqual([r.key for r in parsed], ["Test.Song.0", "Next.Song.0"])
        self.assertEqual(parsed[0].levels[2].score, 960000)
        self.assertAlmostEqual(parsed[0].levels[2].accuracy, 97.75, places=2)
        self.assertEqual(parsed[1].levels[0].score, 1000000)

    def test_corrupt_or_empty_raises(self):
        with self.assertRaises(SaveFormatError):
            parse_game_record(b"")
        with self.assertRaises(SaveFormatError):
            parse_game_record(b"\xff\xff\xff")

    def test_strip_suffix(self):
        self.assertEqual(strip_record_suffix("Glaciaxion.SunsetRay.0"), "Glaciaxion.SunsetRay")
        self.assertEqual(strip_record_suffix("Foo.Bar.12"), "Foo.Bar")
        self.assertEqual(strip_record_suffix("Foo.Bar"), "Foo.Bar")


class TestUserAndProgress(unittest.TestCase):
    def test_user_roundtrip(self):
        from phigros_analyzer.savefile import write_user
        raw = write_user(show_player_id=True, self_intro="签名", avatar="Introduction", background="Bg")
        user = parse_user(raw)
        self.assertTrue(user["show_player_id"])
        self.assertEqual(user["self_intro"], "签名")
        self.assertEqual(user["avatar"], "Introduction")
        self.assertEqual(user["background"], "Bg")

    def test_progress_parses_rank(self):
        from phigros_analyzer.savefile import write_progress
        raw = write_progress(challenge_mode_rank=348)
        progress = parse_progress(raw)
        self.assertEqual(progress["challenge_mode_rank"], 348)
        self.assertTrue(progress["is_first_run"])


class TestZipSave(unittest.TestCase):
    def test_build_and_load_zip(self):
        records = make_records()
        with tempfile.TemporaryDirectory() as tmp:
            path = build_save_zip(Path(tmp) / "save.zip", records,
                                  user={"self_intro": "测试玩家", "avatar": "Introduction"},
                                  challenge_mode_rank=320)
            save = load_save_zip(path)
        self.assertEqual(len(save.records), 3)
        self.assertEqual(save.user["self_intro"], "测试玩家")
        self.assertEqual(save.progress["challenge_mode_rank"], 320)
        self.assertEqual(save.versions["gameRecord"], 1)
        self.assertEqual(save.warnings, [])

    def test_plaintext_entry_fallback(self):
        # 有些工具解包后的 zip 条目是明文；应当仍能读取
        raw = write_game_record(make_records())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plain.zip"
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("gameRecord", raw)
            save = load_save_zip(path)
        self.assertEqual(len(save.records), 3)

    def test_zip_without_game_record_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "other.zip"
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("readme.txt", "hello")
            with self.assertRaises(SaveFormatError):
                load_save_zip(path)

    def test_not_a_zip_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nope.zip"
            path.write_text("not a zip", encoding="utf-8")
            with self.assertRaises(SaveFormatError):
                load_save_zip(path)

    def test_raw_game_record_file(self):
        raw = write_game_record(make_records())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gameRecord"
            path.write_bytes(raw)
            save = load_raw_game_record(path)
            self.assertEqual(len(save.records), 3)

            # 加密条目形态（版本字节 + 密文）也能读
            enc_path = Path(tmp) / "gameRecord.enc"
            enc_path.write_bytes(encrypt_entry(1, raw))
            save2 = load_raw_game_record(enc_path)
            self.assertEqual(len(save2.records), 3)


if __name__ == "__main__":
    unittest.main()
