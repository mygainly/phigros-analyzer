import unittest

from phigros_analyzer.rating import (
    accuracy_for_eff,
    compute_b19,
    expected_accuracy,
)
from phigros_analyzer.records import RawScore, chart_rks, entries_from_raw, rating_label
from phigros_analyzer.songs import SongDB


class TestChartRks(unittest.TestCase):
    def test_formula(self):
        self.assertAlmostEqual(chart_rks(16.0, 100.0), 16.0)
        self.assertAlmostEqual(chart_rks(15.0, 92.0), 15.0 * ((92 - 55) / 45) ** 2)
        self.assertEqual(chart_rks(15.0, 69.99), 0.0)
        self.assertEqual(chart_rks(15.0, 70.0), 15.0 * (15 / 45) ** 2)
        # acc 超过 100 按 100 处理
        self.assertAlmostEqual(chart_rks(12.0, 105.0), 12.0)
        self.assertEqual(chart_rks(None, 100.0), 0.0)

    def test_eff_accuracy_helpers(self):
        self.assertAlmostEqual(accuracy_for_eff(0.0), 55.0)
        self.assertAlmostEqual(accuracy_for_eff(1.0), 100.0)
        self.assertAlmostEqual(accuracy_for_eff(0.81), 55 + 45 * 0.9)
        self.assertAlmostEqual(expected_accuracy(15.0, 15.0), 100.0)
        self.assertAlmostEqual(expected_accuracy(20.0, 5.0), accuracy_for_eff(0.25))

    def test_rating_label(self):
        self.assertEqual(rating_label(1_000_000, True), "φ")
        self.assertEqual(rating_label(960_000), "V")
        self.assertEqual(rating_label(959_999), "S")
        self.assertEqual(rating_label(920_000), "S")
        self.assertEqual(rating_label(880_000), "A")
        self.assertEqual(rating_label(820_000), "B")
        self.assertEqual(rating_label(700_000), "C")
        self.assertEqual(rating_label(699_999), "F")
        self.assertEqual(rating_label(None), "-")


class TestComputeB19(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()

    def test_b19_plus_phi_formula(self):
        # 直接构造 25 条不同定数的成绩
        charts = list(self.db.iter_charts())
        in_charts = [(s, c) for s, d, c in charts if d == "IN" and c is not None]
        in_charts.sort(key=lambda x: -x[1])
        raw = []
        for i in range(25):
            song, c = in_charts[i]
            raw.append(RawScore(song.id, "IN", score=None, acc=95.0))
        # 再加一个 AT 难度的 φ
        at_chart = next((s, c) for s, d, c in charts if d == "AT" and c is not None)
        raw.append(RawScore(at_chart[0].id, "AT", score=1_000_000, acc=100.0))
        entries, _ = entries_from_raw(raw, self.db)
        result = compute_b19(entries)
        self.assertEqual(len(result.best19), 19)
        expected_top = sorted((e.rks for e in entries if e.acc >= 70 and e.constant is not None), reverse=True)[:19]
        self.assertAlmostEqual(result.best19_sum, sum(expected_top), places=9)
        best_phi = [e for e in entries if e.is_phi]
        phi_rks = max(e.rks for e in best_phi)
        self.assertAlmostEqual(result.phi_rks, phi_rks, places=9)
        self.assertAlmostEqual(result.rks, (sum(expected_top) + phi_rks) / 20.0, places=9)
        self.assertAlmostEqual(result.cutoff, result.best19[-1].rks, places=9)

    def test_fewer_than_19_records(self):
        raw = [
            RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=99.0),
            RawScore("Glaciaxion.SunsetRay", "HD", score=None, acc=98.0),
            RawScore("Dlyrotz.Likey", "IN", score=None, acc=97.0),
        ]
        entries, _ = entries_from_raw(raw, self.db)
        result = compute_b19(entries)
        self.assertEqual(len(result.best19), 3)
        expected = sum(e.rks for e in entries) / 20.0
        self.assertAlmostEqual(result.rks, expected, places=9)
        self.assertEqual(result.cutoff, 0.0)
        self.assertIsNone(result.best_phi)

    def test_records_below_70_and_unknown_excluded(self):
        raw = [
            RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=69.9),   # 不计入
            RawScore("Unknown.Song", "IN", score=None, acc=100.0),          # 未知定数，不计入
        ]
        entries, _ = entries_from_raw(raw, self.db)
        result = compute_b19(entries)
        self.assertEqual(result.best19, [])
        self.assertEqual(result.rks, 0.0)
        self.assertEqual(result.cutoff, 0.0)

    def test_phi_that_is_also_in_b19_counts_twice(self):
        raw = [RawScore("Glaciaxion.SunsetRay", "IN", score=1_000_000, acc=100.0)]  # 定数 12.6
        entries, _ = entries_from_raw(raw, self.db)
        result = compute_b19(entries)
        self.assertEqual(len(result.best19), 1)
        self.assertAlmostEqual(result.rks, (12.6 + 12.6) / 20.0, places=6)


if __name__ == "__main__":
    unittest.main()
