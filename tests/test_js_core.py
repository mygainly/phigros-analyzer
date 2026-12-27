"""浏览器端核心逻辑（docs/phigros-core.js）与 Python 实现的一致性测试。

需要本机有 Node.js（CI 的 ubuntu 环境自带）；没有 Node 时自动跳过。
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from phigros_analyzer.analysis import analyze
from phigros_analyzer.records import load_input
from phigros_analyzer.recommend import recommend
from phigros_analyzer.sample import make_demo_scores, scores_to_save_records
from phigros_analyzer.savefile import build_save_zip
from phigros_analyzer.songs import SongDB

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "需要 Node.js 才能测试浏览器端核心逻辑")
class TestJsCoreParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls.tmp.name)
        cls.zip_path = build_save_zip(
            cls.tmp_path / "demo.zip",
            scores_to_save_records(make_demo_scores(cls.db, "balanced")),
        )
        cls.script = cls.tmp_path / "run_core.js"
        cls.script.write_text(
            """
const fs = require("fs");
const path = require("path");
const core = require(path.join(process.argv[2], "docs", "phigros-core.js"));
(async () => {
  const songs = JSON.parse(fs.readFileSync(path.join(process.argv[2], "docs", "songs.json"), "utf8"));
  const db = core.buildDb(songs);
  const zip = fs.readFileSync(process.argv[3]);
  const res = await core.analyzeSaveZip(zip, db, "JS玩家");
  const out = {
    summary: res.summary,
    rec_count: res.recommendations.length,
    categories: res.recommendations.reduce((m, r) => { m[r.category] = (m[r.category] || 0) + 1; return m; }, {}),
    csv_head: core.recsToCsv(res.recommendations).slice(0, 200),
    md5_abc: core.md5("abc"),
  };
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
""",
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_parity_with_python(self):
        proc = subprocess.run(
            [NODE, str(self.script), str(ROOT), str(self.zip_path)],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        js = json.loads(proc.stdout)
        summary = js["summary"]
        self.assertEqual(js["md5_abc"], "900150983cd24fb0d6963f7d28e17f72")

        loaded = load_input(self.zip_path, self.db)
        py_result = analyze(loaded, self.db, player_name="JS玩家")
        py_recs = recommend(py_result)

        self.assertEqual(summary["player_name"], "JS玩家")
        self.assertAlmostEqual(summary["rks"], round(py_result.b19.rks, 3), places=3)
        self.assertEqual(summary["played"], py_result.counts["played"])
        self.assertEqual(summary["fc"], py_result.counts["fc"])
        self.assertEqual(summary["phi"], py_result.counts["phi"])
        self.assertEqual(summary["songs"], py_result.counts["songs"])
        self.assertEqual(summary["persona"], py_result.persona)
        self.assertEqual([s["name"] for s in summary["strengths"]], [d.name for d in py_result.strengths])
        self.assertEqual([s["name"] for s in summary["weaknesses"]], [d.name for d in py_result.weaknesses])
        for js_dim, py_dim in zip(summary["dimensions"], py_result.dimensions):
            self.assertEqual(js_dim["name"], py_dim.name)
            self.assertAlmostEqual(js_dim["score"], round(py_dim.score), delta=1)

        self.assertEqual(js["rec_count"], len(py_recs), "推荐总数应与 Python 实现一致")
        self.assertEqual(set(js["categories"]), {r.category for r in py_recs})
        for js_rec, py_rec in zip(summary["top_recs"], py_recs[:5]):
            self.assertEqual(js_rec["title"], py_rec.title)
            self.assertEqual(js_rec["diff"], py_rec.diff)
            self.assertAlmostEqual(js_rec["gain"], round(py_rec.gain, 3), places=3)
            self.assertEqual(js_rec["target"], py_rec.target_label)
            self.assertEqual(js_rec["category"], py_rec.category_name)
        self.assertTrue(js["csv_head"].startswith("\ufeff排名,类别,曲名") or "排名,类别,曲名" in js["csv_head"])


if __name__ == "__main__":
    unittest.main()
