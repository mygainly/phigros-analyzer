import tempfile
import unittest
from pathlib import Path

from phigros_analyzer.analysis import analyze
from phigros_analyzer.recommend import recommend
from phigros_analyzer.records import LoadedSave, RawScore, entries_from_raw
from phigros_analyzer.report import (
    build_report,
    short_package_name,
    write_report,
)
from phigros_analyzer.sample import demo_entries
from phigros_analyzer.songs import SongDB


class TestReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()

    def test_report_is_self_contained_and_has_all_sections(self):
        loaded, _ = demo_entries(self.db, "balanced")
        result = analyze(loaded, self.db)
        recs = recommend(result)
        html = build_report(result, recs, top_n=10)
        self.assertTrue(html.startswith("<!doctype html>"))
        self.assertIn('<html lang="zh-CN">', html)
        self.assertIn("</html>", html)
        for section in ("能力六维", "优势与短板", "B19 最佳成绩", "各定数段表现", "曲包表现排行", "练习推荐"):
            self.assertIn(section, html)
        self.assertIn(result.persona, html)
        self.assertIn(f"{result.b19.rks:.3f}", html)
        # 自包含：不引用任何外部资源（http 链接只出现在攻略链接的 href 中）
        self.assertNotIn("<script src", html)
        self.assertNotIn("<link rel=\"stylesheet\"", html)
        self.assertNotIn("@import", html)
        self.assertNotIn("cdn.", html)
        # 图表与交互
        self.assertEqual(html.count("<svg"), 3)
        self.assertIn('id="tooltip"', html)
        self.assertIn("data-tip=", html)
        self.assertIn("theme-toggle", html)
        # 今日 Top N 条数
        self.assertIn("练习推荐 · 今日 Top 10", html)

    def test_html_escaping_of_user_controlled_text(self):
        raw = [
            RawScore("<script>alert(1)</script>", "IN", score=None, acc=95.0),
            RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=92.0),
        ]
        entries, _ = entries_from_raw(raw, self.db)
        loaded = LoadedSave(entries=entries, player_name='<img src=x onerror=alert(1)>')
        result = analyze(loaded, self.db)
        recs = recommend(result)
        html = build_report(result, recs)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)

    def test_short_package_name(self):
        self.assertEqual(short_package_name("Chapter Ex-CHUNITHM 精选集"), "CHUNITHM 精选集")
        self.assertEqual(short_package_name("Chapter 8 凌日潮汐"), "8 凌日潮汐")
        self.assertEqual(short_package_name("Side Story 1 忘忧宫"), "1 忘忧宫")
        self.assertEqual(short_package_name("单曲精选集"), "单曲精选集")
        self.assertLessEqual(len(short_package_name("A" * 40)), 13)

    def test_report_for_tiny_account(self):
        raw = [RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=80.0)]
        entries, _ = entries_from_raw(raw, self.db)
        result = analyze(LoadedSave(entries=entries, player_name="新人"), self.db)
        recs = recommend(result)
        html = build_report(result, recs)
        self.assertIn("能力六维", html)
        self.assertIn("曲包数据不足", html)  # 没有任何曲包达到 3 首

    def test_write_report(self):
        loaded, _ = demo_entries(self.db, "casual")
        result = analyze(loaded, self.db)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_report(result, recommend(result), tmp, filename="index.html", top_n=5)
            self.assertTrue(path.exists())
            text = path.read_text(encoding="utf-8")
            self.assertIn("练习推荐 · 今日 Top 5", text)


if __name__ == "__main__":
    unittest.main()
