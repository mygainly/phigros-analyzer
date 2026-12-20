import unittest

from phigros_analyzer.analysis import BAND_DEFS, analyze, compute_bands, compute_dimensions
from phigros_analyzer.rating import compute_b19
from phigros_analyzer.records import LoadedSave, RawScore, entries_from_raw
from phigros_analyzer.sample import demo_entries
from phigros_analyzer.songs import SongDB


class TestAnalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()

    def test_demo_all_profiles_have_valid_dimensions(self):
        required = {"precision", "fc_phi", "breadth", "consistency", "peak", "push"}
        for profile in ("casual", "balanced", "accuracy", "breadth", "pushing"):
            loaded, _ = demo_entries(self.db, profile)
            result = analyze(loaded, self.db)
            self.assertEqual({d.key for d in result.dimensions}, required)
            for d in result.dimensions:
                self.assertGreaterEqual(d.score, 0.0, d.key)
                self.assertLessEqual(d.score, 100.0, d.key)
                self.assertTrue(d.raw)
                self.assertTrue(d.strength)
                self.assertTrue(d.weakness)
                self.assertTrue(d.tip)
            self.assertEqual(len(result.strengths), 2)
            self.assertEqual(len(result.weaknesses), 2)
            self.assertGreaterEqual(result.strengths[0].score, result.strengths[1].score)
            self.assertLessEqual(result.weaknesses[0].score, result.weaknesses[1].score)
            self.assertFalse(set(id(d) for d in result.strengths) & set(id(d) for d in result.weaknesses))
            self.assertGreater(result.b19.rks, 5.0)
            self.assertEqual(len(result.b19.best19), 19)
            self.assertTrue(result.persona)

    def test_counts_are_consistent(self):
        loaded, _ = demo_entries(self.db, "balanced")
        result = analyze(loaded, self.db)
        entries = result.entries
        c = result.counts
        self.assertEqual(c["records"], len(entries))
        self.assertEqual(c["phi"], sum(1 for e in entries if e.is_phi and e.constant is not None))
        self.assertEqual(c["fc"], sum(1 for e in entries if (e.fc or e.is_phi) and e.acc >= 70 and e.constant is not None))
        self.assertEqual(c["played"], sum(1 for e in entries if e.acc >= 70 and e.constant is not None))
        self.assertEqual(sum(b.played for b in result.bands), c["played"])
        self.assertEqual(sum(b.phi for b in result.bands), c["phi"])
        self.assertEqual(sum(b.total for b in result.bands), c["charts_total"])
        self.assertEqual(len(result.bands), len(BAND_DEFS))

    def test_band_boundaries(self):
        raw = [
            RawScore("Glaciaxion.SunsetRay", "HD", score=None, acc=99.0),  # 6.5 -> ≤10
        ]
        entries, _ = entries_from_raw(raw, self.db)
        bands = compute_bands(entries, self.db)
        self.assertEqual(bands[0].played, 1)
        self.assertAlmostEqual(bands[0].avg_eff, entries[0].eff)

    def test_packages_sorted_and_stats(self):
        loaded, _ = demo_entries(self.db, "balanced")
        result = analyze(loaded, self.db)
        self.assertGreater(len(result.packages), 3)
        vals = [p.avg_rks for p in result.packages]
        self.assertEqual(vals, sorted(vals, reverse=True))
        for p in result.packages:
            self.assertGreaterEqual(p.played, 1)
            self.assertAlmostEqual(p.delta, p.avg_rks - result.b19.rks, places=9)
        if result.best_package and result.worst_package:
            self.assertGreaterEqual(result.best_package.avg_rks, result.worst_package.avg_rks)
            self.assertNotEqual(result.best_package.name, result.worst_package.name)

    def test_minimal_account_does_not_crash(self):
        raw = [RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=82.0)]
        entries, _ = entries_from_raw(raw, self.db)
        loaded = LoadedSave(entries=entries, player_name="新人")
        result = analyze(loaded, self.db)
        self.assertEqual(len(result.dimensions), 6)
        self.assertAlmostEqual(result.b19.rks, entries[0].rks / 20.0)
        self.assertEqual(len(result.b19.best19), 1)
        self.assertEqual(result.b19.cutoff, 0.0)

    def test_no_valid_entries(self):
        raw = [RawScore("Glaciaxion.SunsetRay", "IN", score=None, acc=50.0)]
        entries, _ = entries_from_raw(raw, self.db)
        loaded = LoadedSave(entries=entries)
        result = analyze(loaded, self.db)
        self.assertEqual(result.dimensions, [])
        self.assertEqual(result.b19.rks, 0.0)
        self.assertEqual(result.persona, "均衡发展型")

    def test_unplayed_pool_only_contains_unplayed(self):
        loaded, _ = demo_entries(self.db, "balanced")
        result = analyze(loaded, self.db)
        played = {(e.song_id, e.diff) for e in result.entries}
        for song, diff, c in result.unplayed_pool:
            self.assertNotIn((song.id, diff), played)
            self.assertGreaterEqual(c, result.b19.rks - 1.0)
            self.assertLessEqual(c, result.b19.rks + 0.5)

    def test_player_name_override(self):
        loaded, _ = demo_entries(self.db, "casual")
        result = analyze(loaded, self.db, player_name="自定义名字")
        self.assertEqual(result.player_name, "自定义名字")


if __name__ == "__main__":
    unittest.main()
