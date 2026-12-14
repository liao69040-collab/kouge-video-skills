"""用虚构问答及虚构后台快照检查筛选逻辑。"""
import csv
from pathlib import Path
import tempfile
import unittest

from tools import topics


CASES = Path(__file__).resolve().parents[1] / "cases"


class TopicTests(unittest.TestCase):
    def write_rows(self, header, rows):
        with tempfile.NamedTemporaryFile(mode="w", newline="", encoding="utf-8-sig",
                                         suffix=".csv", delete=False) as f:
            writer = csv.DictWriter(f, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def test_rank_and_selection(self):
        path = CASES / "topics.csv"
        self.assertEqual(topics.validate_selection(path, "DEMO-01"), [])
        self.assertEqual(topics.validate_selection(path, "DEMO-02"), [])
        self.assertEqual(topics.validate_selection(path, "DEMO-03"), [])
        self.assertTrue(topics.validate_selection(path, "DEMO-04"))
        self.assertTrue(topics.validate_selection(path, "unknown"))
        result = topics.rank(path)
        self.assertLess(result.index("DEMO-01"), result.index("DEMO-02"))
        self.assertIn("95/100", result)
        self.assertIn("[待修] DEMO-04", result)

    def test_reject_bad_hooks_scores_and_unverified_claims(self):
        row = topics.read_rows(CASES / "topics.csv", topics.TOPICS)[1]
        for column, value in (("payoff_s", "5.1"), ("hook_start_s", "nan"),
                              ("hook_end_s", "420"), ("speaker", "caller"),
                              ("privacy", "pending"), ("claim", "pending"),
                              ("proof", "5"), ("remove_original", "na")):
            with self.subTest(column=column):
                path = self.write_rows(topics.TOPICS, [{**row, column: value}])
                self.assertTrue(topics.validate_selection(path, row["id"]))

    def test_unique_ids_and_malformed_input(self):
        row = topics.read_rows(CASES / "topics.csv", topics.TOPICS)[0]
        path = self.write_rows(topics.TOPICS, [row, row])
        self.assertTrue(topics.validate_selection(path, row["id"]))
        self.assertTrue(topics.validate_selection(CASES / "review.csv", row["id"]))

    def test_review_separates_platform_window_and_small_samples(self):
        result = topics.review(CASES / "review.csv")
        self.assertIn("基线 1000，相对 2.30 倍", result)
        self.assertIn("基线 64.0%", result)
        self.assertEqual(result.count("值得复用"), 1)
        self.assertEqual(result.count("只改首句"), 1)
        self.assertEqual(result.count("样本不足"), 1)

    def test_missing_metrics_are_not_zero(self):
        rows = topics.read_rows(CASES / "review.csv", topics.REVIEWS)
        rows[0]["held5"] = ""
        rows[0]["cover_clicks"] = rows[0]["cover_impressions"] = ""
        result = topics.review(self.write_rows(topics.REVIEWS, rows))
        self.assertIn("5秒留存 缺可比数据", result)
        self.assertIn("封面点击率 缺可比数据", result)
        self.assertNotIn("值得复用", result)

    def test_bad_denominators_and_impossible_counts(self):
        row = topics.read_rows(CASES / "review.csv", topics.REVIEWS)[0]
        for field, bad in (("completed", "701"), ("window_h", "0"),
                           ("plays", "inf"), ("cover_clicks", "1001")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                topics.review_data({**row, field: bad})


if __name__ == "__main__":
    unittest.main()
