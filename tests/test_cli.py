import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from phigros_analyzer.cli import main
from phigros_analyzer.sample import make_demo_scores, scores_to_save_records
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


if __name__ == "__main__":
    unittest.main()
