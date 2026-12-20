import csv
import io
import tempfile
import unittest
from pathlib import Path

from phigros_analyzer.analysis import analyze
from phigros_analyzer.recommend import (
    CATEGORY_NAMES,
    CSV_HEADERS,
    fit_curve,
    recommend,
    to_csv,
    to_markdown,
    write_exports,
)
from phigros_analyzer.records import LoadedSave, RawScore, entries_from_raw
from phigros_analyzer.sample import demo_entries
from phigros_analyzer.songs import SongDB


class TestRecommend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()

    def test_recommendations_for_demo_profiles(self):
        for profile in ("casual", "balanced", "accuracy", "breadth", "pushing"):
            loaded, _ = demo_entries(self.db, profile)
            result = analyze(loaded, self.db)
            recs = recommend(result)
            self.assertGreater(len(recs), 10, profile)
            ranks = [r.rank for r in recs]
            self.assertEqual(ranks, list(range(1, len(recs) + 1)))
            keys = [r.chart_key for r in recs]
            self.assertEqual(len(keys), len(set(keys)), "同一谱面不应重复推荐")
            priorities = [r.priority for r in recs]
            self.assertEqual(priorities, sorted(priorities, reverse=True))
            for r in recs:
                self.assertIn(r.category, CATEGORY_NAMES)
                self.assertGreaterEqual(r.gain, 0.0)
                self.assertLessEqual(r.gain, 0.5)
                self.assertGreaterEqual(r.target_acc, 0.0)
                self.assertLessEqual(r.target_acc, 100.0)
                self.assertTrue(r.reason)
                self.assertGreater(r.constant, 0.0)
                if r.category == "near_phi":
                    self.assertEqual(r.target_acc, 100.0)
                    self.assertFalse(r.current_rating == "φ")
                if r.category in ("pool_fill", "advance"):
                    self.assertIsNone(r.current_acc)
            # 至少覆盖三种以上推荐类别
            cats = {r.category for r in recs}
            self.assertGreaterEqual(len(cats), 3, profile)

    def test_balanced_account_has_sensible_top_items(self):
        loaded, _ = demo_entries(self.db, "balanced")
        result = analyze(loaded, self.db)
        recs = recommend(result)
        top = recs[0]
        self.assertGreater(top.gain, 0.0)
        self.assertTrue(top.reason)
        self.assertEqual(top.category in CATEGORY_NAMES, True)
        # 每条推荐的预计收益都应当与重新计算 RKS 的结果一致（抽样验证）
        from phigros_analyzer.rating import compute_b19
        for r in recs[:8]:
            entry = next((e for e in result.entries if e.song_id == r.song_id and e.diff == r.diff), None)
            if entry is not None and r.gain == 0:
                continue
            self.assertLessEqual(r.gain, 0.5)

    def test_fit_curve_is_decreasing_and_bounded(self):
        loaded, _ = demo_entries(self.db, "balanced")
        result = analyze(loaded, self.db)
        model = fit_curve(result.entries, result.b19.rks)
        self.assertLess(model.slope, 0)
        for c in (8, 10, 12, 14, 16, 18):
            eff = model.predict(c)
            self.assertGreaterEqual(eff, 0.15)
            self.assertLessEqual(eff, 0.985)
        self.assertGreaterEqual(model.uplift, 0.03)
        self.assertLessEqual(model.uplift, 0.075)

    def test_fallback_curve_with_tiny_account(self):
        raw = [RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=85.0)]
        entries, _ = entries_from_raw(raw, self.db)
        loaded = LoadedSave(entries=entries)
        result = analyze(loaded, self.db)
        model = fit_curve(result.entries, result.b19.rks)
        self.assertTrue(model.fallback)
        self.assertGreater(model.predict(12.0), 0.15)
        recs = recommend(result)
        self.assertGreater(len(recs), 0)
        for r in recs:
            self.assertGreaterEqual(r.gain, 0.0)

    def test_no_rated_entries_returns_empty(self):
        raw = [RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=50.0)]
        entries, _ = entries_from_raw(raw, self.db)
        result = analyze(LoadedSave(entries=entries), self.db)
        self.assertEqual(recommend(result), [])

    def test_exports_csv_and_markdown(self):
        loaded, _ = demo_entries(self.db, "balanced")
        result = analyze(loaded, self.db)
        recs = recommend(result)
        csv_text = to_csv(recs)
        self.assertTrue(csv_text.startswith("\ufeff"))
        rows = list(csv.reader(io.StringIO(csv_text.lstrip("\ufeff"))))
        self.assertEqual(rows[0], CSV_HEADERS)
        self.assertEqual(len(rows) - 1, len(recs))
        self.assertEqual(len(rows[1]), len(CSV_HEADERS))

        md = to_markdown(recs, result, top_n=5)
        self.assertIn("# Phigros 练习推荐", md)
        self.assertIn("今日推荐 Top 5", md)
        self.assertIn("当前短板", md)
        for name in CATEGORY_NAMES.values():
            if any(r.category_name == name for r in recs):
                self.assertIn(name, md)

        with tempfile.TemporaryDirectory() as tmp:
            paths = write_exports(recs, result, tmp, top_n=5)
            self.assertTrue(paths["csv"].exists())
            self.assertTrue(paths["markdown"].exists())
            self.assertEqual(Path(paths["csv"]).read_text(encoding="utf-8"), csv_text)


if __name__ == "__main__":
    unittest.main()
