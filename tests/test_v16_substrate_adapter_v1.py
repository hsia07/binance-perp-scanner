import csv
import tempfile
import unittest
from pathlib import Path

from scripts.validate_v16_substrate_adapter_v1 import REQUIRED_COLUMNS, validate_csv


class SubstrateAdapterTests(unittest.TestCase):
    def test_incomplete_v15_shape_fails_closed(self):
        row = {field: "1.0" for field in REQUIRED_COLUMNS}
        row["anchor_t"] = "1757721600000"
        row["symbol"] = "TESTUSDT"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frozen_causal_candidates.csv"
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=sorted(REQUIRED_COLUMNS))
                writer.writeheader()
                writer.writerow(row)
            result = validate_csv(path)
        self.assertEqual(result["status"], "PASS_FAIL_CLOSED")
        self.assertEqual(result["allow_count"], 0)
        self.assertEqual(result["rows"], 1)
        self.assertGreaterEqual(result["unknown_counts"]["MarketRegimeAI"], 1)
        self.assertGreaterEqual(result["unknown_counts"]["LiquidityFlowAI"], 1)
        self.assertGreaterEqual(result["unknown_counts"]["StrategyReviewAI"], 1)

    def test_missing_substrate_column_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.csv"
            path.write_text("anchor_t,symbol\n1757721600000,TESTUSDT\n")
            with self.assertRaisesRegex(ValueError, "missing columns"):
                validate_csv(path)


if __name__ == "__main__":
    unittest.main()
