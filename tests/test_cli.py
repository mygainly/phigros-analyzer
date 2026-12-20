import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from phigros_analyzer import taptap
from phigros_analyzer.cli import main
from phigros_analyzer.sample import demo_entries, make_demo_scores, scores_to_save_records
from phigros_analyzer.savefile import build_save_zip
from phigros_analyzer.songs import SongDB


class TestCli(unittest.TestCase):
    def run_cli(self, argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_demo_generates_all_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_cli(["--demo", "-o", tmp, "--top", "5", "--name", "测试员"])
            self.assertEqual(code, 0, err)
            report = Path(tmp) / "report.html"
            csv_path = Path(tmp) / "recommendations.csv"
            md_path = Path(tmp) / "recommendations.md"
            self.assertTrue(report.exists())
            self.assertTrue(csv_path.exists())
            self.assertTrue(md_path.exists())
            self.assertIn("RKS", out)
            self.assertIn("今日练习推荐 Top 5", out)
            self.assertIn("测试员", report.read_text(encoding="utf-8"))
            self.assertTrue(csv_path.read_text(encoding="utf-8").startswith("\ufeff"))

    def test_demo_profile_and_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_cli(["--demo", "--profile", "pushing", "-o", tmp, "--quiet"])
            self.assertEqual(code, 0, err)
            self.assertEqual(out, "")
            self.assertTrue((Path(tmp) / "report.html").exists())

    def test_json_input(self):
        payload = {
            "player": "JSON 玩家",
            "records": [
                {"song": "Glaciaxion.SunsetRay", "difficulty": "IN", "accuracy": 98.9, "fc": True},
                {"song": "Credits.Frums", "difficulty": "AT", "accuracy": 94.2},
                {"song": "DistortedFate.Sakuzyo", "difficulty": "IN", "accuracy": 91.5},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "scores.json"
            src.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            out_dir = Path(tmp) / "out"
            code, out, err = self.run_cli([str(src), "-o", str(out_dir)])
            self.assertEqual(code, 0, err)
            self.assertIn("JSON 玩家", out)
            self.assertTrue((out_dir / "report.html").exists())
            md = (out_dir / "recommendations.md").read_text(encoding="utf-8")
            self.assertIn("JSON 玩家", md)

    def test_zip_input(self):
        db = SongDB.load()
        records = scores_to_save_records(make_demo_scores(db, "casual"))
        with tempfile.TemporaryDirectory() as tmp:
            src = build_save_zip(Path(tmp) / "save.zip", records)
            out_dir = Path(tmp) / "out"
            code, out, err = self.run_cli([str(src), "-o", str(out_dir), "--name", "存档玩家"])
            self.assertEqual(code, 0, err)
            self.assertIn("存档玩家", out)
            self.assertTrue((out_dir / "report.html").exists())

    def test_errors_return_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_cli(["-o", tmp])
            self.assertEqual(code, 2)
            self.assertIn("请提供输入文件", err)

            code, out, err = self.run_cli([str(Path(tmp) / "missing.zip"), "-o", tmp])
            self.assertEqual(code, 2)
            self.assertIn("找不到", err)

            bad = Path(tmp) / "bad.json"
            bad.write_text('{"records": []}', encoding="utf-8")
            code, out, err = self.run_cli([str(bad), "-o", tmp])
            self.assertEqual(code, 2)
            self.assertIn("没有读取到任何成绩", err)

    # -- TapTap 账号导入 ---------------------------------------------------

    def test_taptap_import_success(self):
        db = SongDB.load()
        loaded, _ = demo_entries(db, "casual")
        loaded.source_kind = "taptap"
        fake = taptap.TapTapImport(loaded=loaded, nickname="云玩家", region="china",
                                   zip_bytes=b"PK\x03\x04fakezip", record={})
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("phigros_analyzer.taptap.import_via_taptap", return_value=fake) as patched:
                code, out, err = self.run_cli(["--taptap", "-o", tmp])
            self.assertEqual(code, 0, err)
            self.assertTrue(patched.called)
            kwargs = patched.call_args.kwargs
            self.assertEqual(kwargs["region"], "china")
            self.assertFalse(kwargs["force_login"])
            self.assertTrue(kwargs["open_browser"])
            self.assertTrue((Path(tmp) / "report.html").exists())
            self.assertEqual((Path(tmp) / "cloud_save_backup.zip").read_bytes(), b"PK\x03\x04fakezip")
            self.assertIn("云玩家", out)
            report = (Path(tmp) / "report.html").read_text(encoding="utf-8")
            self.assertIn("TapTap 账号", report)

    def test_taptap_import_options_and_name_override(self):
        db = SongDB.load()
        loaded, _ = demo_entries(db, "casual")
        fake = taptap.TapTapImport(loaded=loaded, nickname="云玩家", region="global",
                                   zip_bytes=b"zipdata", record={})
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("phigros_analyzer.taptap.import_via_taptap", return_value=fake) as patched:
                code, out, err = self.run_cli(["--taptap", "--region", "global", "--relogin",
                                               "--no-browser", "--name", "自定义", "-o", tmp])
            self.assertEqual(code, 0, err)
            kwargs = patched.call_args.kwargs
            self.assertEqual(kwargs["region"], "global")
            self.assertTrue(kwargs["force_login"])
            self.assertFalse(kwargs["open_browser"])
            self.assertIn("自定义", out)

    def test_taptap_import_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("phigros_analyzer.taptap.import_via_taptap",
                            side_effect=taptap.TapTapAuthError("二维码已过期")):
                code, out, err = self.run_cli(["--taptap", "-o", tmp])
            self.assertEqual(code, 2)
            self.assertIn("二维码已过期", err)

    def test_web_mode_passes_lan_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("phigros_analyzer.webserver.serve_web", return_value=0) as patched:
                code, out, err = self.run_cli(["--web", "--lan", "--no-browser", "-o", tmp])
            self.assertEqual(code, 0, err)
            kwargs = patched.call_args.kwargs
            self.assertTrue(kwargs["lan"])
            self.assertFalse(kwargs["open_browser"])
            self.assertEqual(kwargs["region"], "china")
            with mock.patch("phigros_analyzer.webserver.serve_web", return_value=0) as patched:
                code, out, err = self.run_cli(["--web", "-o", tmp])
            self.assertEqual(code, 0, err)
            self.assertFalse(patched.call_args.kwargs["lan"])

    def test_taptap_conflicts_with_input_and_demo(self):
        code, out, err = self.run_cli(["--taptap", "--demo"])
        self.assertEqual(code, 2)
        self.assertIn("三选一", err)
        code, out, err = self.run_cli(["--taptap", "some.zip"])
        self.assertEqual(code, 2)

    def test_logout_clears_saved_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("PHIGROS_ANALYZER_HOME")
            os.environ["PHIGROS_ANALYZER_HOME"] = tmp
            try:
                taptap.save_session("china", "TOKEN", nickname="n")
                self.assertIsNotNone(taptap.load_session("china"))
                code, out, err = self.run_cli(["--logout"])
                self.assertEqual(code, 0, err)
                self.assertIsNone(taptap.load_session("china"))
                self.assertIn("已清除", out)
                code, out, err = self.run_cli(["--logout"])
                self.assertIn("没有保存", out)
            finally:
                if old is None:
                    os.environ.pop("PHIGROS_ANALYZER_HOME", None)
                else:
                    os.environ["PHIGROS_ANALYZER_HOME"] = old


if __name__ == "__main__":
    unittest.main()
