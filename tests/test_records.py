import json
import tempfile
import unittest
from pathlib import Path

from phigros_analyzer.records import (
    RawScore,
    accuracy_from_score,
    entries_from_raw,
    load_input,
    score_from_accuracy,
)
from phigros_analyzer.sample import demo_entries, make_demo_scores, scores_to_save_records
from phigros_analyzer.savefile import build_save_zip
from phigros_analyzer.songs import SongDB


class TestConversions(unittest.TestCase):
    def test_score_accuracy_roundtrip(self):
        for acc in (100.0, 99.5, 98.2, 95.0, 90.0, 70.0, 50.0):
            score = score_from_accuracy(acc)
            back = accuracy_from_score(score)
            self.assertAlmostEqual(back, acc, places=2)
        self.assertEqual(score_from_accuracy(100.0), 1_000_000)
        self.assertEqual(score_from_accuracy(0.0), 0)

    def test_accuracy_from_known_scores(self):
        # 98% -> 900000*0.98 + 100000*0.98^2 = 978040
        self.assertEqual(score_from_accuracy(98.0), 978040)
        self.assertAlmostEqual(accuracy_from_score(978040), 98.0, places=2)


class TestEntries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()

    def test_dedupe_keeps_best(self):
        raw = [
            RawScore("Glaciaxion.SunsetRay", "IN", score=900000, acc=95.0),
            RawScore("Glaciaxion.SunsetRay.0", "IN", score=996000, acc=99.2, fc=True),
            RawScore("不存在的歌", "IN", score=900000, acc=95.0),
        ]
        entries, warnings = entries_from_raw(raw, self.db)
        self.assertEqual(len(entries), 2)
        target = [e for e in entries if e.song_id == "Glaciaxion.SunsetRay"][0]
        self.assertAlmostEqual(target.acc, 99.2)
        self.assertTrue(target.fc)
        self.assertEqual(target.diff, "IN")
        self.assertAlmostEqual(target.constant, 12.6)
        unknown = [e for e in entries if not e.known]
        self.assertEqual(len(unknown), 1)
        self.assertIsNone(unknown[0].constant)
        self.assertEqual(unknown[0].rks, 0.0)
        self.assertTrue(any("不在曲库" in w for w in warnings))

    def test_resolve_by_title_and_alias(self):
        song = self.db.resolve("Distorted Fate")
        self.assertIsNotNone(song)
        self.assertTrue(song.id.startswith("DistortedFate"))
        # 别名（来自 songlist.json）
        self.assertEqual(self.db.resolve("DF"), song)
        self.assertEqual(self.db.resolve(song.id + ".0"), song)
        self.assertEqual(self.db.resolve(song.id.lower()), song)
        self.assertIsNone(self.db.resolve("绝对不是一首歌"))

    def test_phi_detection_and_fc(self):
        raw = [
            RawScore("Glaciaxion.SunsetRay", "HD", score=1_000_000, acc=100.0),
            RawScore("Glaciaxion.SunsetRay", "IN", score=980000, acc=98.5, fc=None),
        ]
        entries, _ = entries_from_raw(raw, self.db)
        hd = [e for e in entries if e.diff == "HD"][0]
        inn = [e for e in entries if e.diff == "IN"][0]
        self.assertTrue(hd.is_phi)
        self.assertTrue(hd.fc)
        self.assertEqual(hd.rating, "φ")
        self.assertFalse(inn.is_phi)
        self.assertFalse(inn.fc)
        self.assertNotEqual(inn.rating, "φ")

    def test_missing_difficulty_is_skipped(self):
        entries, _ = entries_from_raw([RawScore("Glaciaxion.SunsetRay", "AT", score=900000, acc=95.0)], self.db)
        self.assertEqual(len(entries), 1)
        self.assertIsNone(entries[0].constant)
        self.assertEqual(entries[0].rks, 0.0)

    def test_legacy_alias_maps_to_at(self):
        entries, _ = entries_from_raw([RawScore("Credits.Frums", "LEGACY", score=900000, acc=95.0)], self.db)
        self.assertEqual(entries[0].diff, "AT")
        self.assertAlmostEqual(entries[0].constant, 15.8)


class TestLoadInput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()

    def test_load_simple_json(self):
        payload = {
            "player": "小明",
            "records": [
                {"song": "Glaciaxion", "difficulty": "IN", "accuracy": 98.5, "fc": True},
                {"title": "Credits", "diff": 3, "score": 950000},
                {"song_id": "Dlyrotz.Likey.0", "level": "in", "acc": 99.0},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scores.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            loaded = load_input(path, self.db)
        self.assertEqual(loaded.source_kind, "json")
        self.assertEqual(loaded.player_name, "小明")
        self.assertEqual(len(loaded.entries), 3)
        credits = [e for e in loaded.entries if e.title == "Credits"][0]
        self.assertEqual(credits.diff, "AT")
        self.assertAlmostEqual(credits.acc, accuracy_from_score(950000), places=2)

    def test_load_phi_plugin_style_json(self):
        payload = {
            "gameuser": {"name": "phiuser"},
            "gameRecord": {
                "Glaciaxion.SunsetRay.0": [
                    {"id": "Glaciaxion.SunsetRay.0", "rank": "EZ", "score": 1000000, "acc": 100, "fc": True},
                    {"id": "Glaciaxion.SunsetRay.0", "rank": "IN", "score": 990000, "acc": 99.0, "fc": True},
                    {"id": "Glaciaxion.SunsetRay.0", "rank": "LEGACY", "score": 920000, "acc": 96.0, "fc": False},
                ]
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "save.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            loaded = load_input(path, self.db)
        self.assertEqual(loaded.source_kind, "phi_plugin_json")
        self.assertEqual(loaded.player_name, "phiuser")
        by_diff = {e.diff: e for e in loaded.entries}
        self.assertEqual(set(by_diff), {"EZ", "IN", "AT"})
        self.assertTrue(by_diff["EZ"].is_phi)

    def test_load_save_zip(self):
        scores = make_demo_scores(self.db, "casual")
        records = scores_to_save_records(scores)
        with tempfile.TemporaryDirectory() as tmp:
            path = build_save_zip(Path(tmp) / "save.zip", records)
            loaded = load_input(path, self.db)
        self.assertEqual(loaded.source_kind, "save_zip")
        self.assertEqual(len(loaded.entries), len(scores))
        self.assertTrue(all(e.known for e in loaded.entries))

    def test_load_raw_binary(self):
        from phigros_analyzer.savefile import write_game_record
        raw = write_game_record(scores_to_save_records(make_demo_scores(self.db, "casual")))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gameRecord"
            path.write_bytes(raw)
            loaded = load_input(path, self.db)
        self.assertEqual(loaded.source_kind, "raw_record")
        self.assertGreater(len(loaded.entries), 50)

    def test_bad_inputs_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "empty.json"
            p1.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_input(p1, self.db)
            p2 = Path(tmp) / "bad.json"
            p2.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_input(p2, self.db)
            p3 = Path(tmp) / "norec.json"
            p3.write_text('{"player": "x"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_input(p3, self.db)
            with self.assertRaises(FileNotFoundError):
                load_input(Path(tmp) / "missing.zip", self.db)

    def test_demo_profiles_all_work(self):
        for profile in ("casual", "balanced", "accuracy", "breadth", "pushing"):
            loaded, scores = demo_entries(self.db, profile)
            self.assertEqual(len(scores), len(loaded.entries))
            self.assertGreater(len(loaded.entries), 50)


if __name__ == "__main__":
    unittest.main()
