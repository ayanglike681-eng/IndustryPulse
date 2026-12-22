"""用确定性输入检查冻结引擎。"""
from pathlib import Path
import unittest

import pandas as pd
import yaml

from src.indicators import IndustryStateMachine, calculate_csad


class IndicatorTests(unittest.TestCase):
    def setUp(self):
        cfg = yaml.safe_load((Path(__file__).parents[1] / "config.yaml").read_text(encoding="utf-8"))
        cfg["data"]["db_path"] = ":memory:"
        self.machine = IndustryStateMachine(cfg)
        self.addCleanup(self.machine.db.close)

    def test_csad(self):
        prices = pd.DataFrame({
            "trade_date": pd.date_range("2024-01-01", periods=3).repeat(2),
            "symbol": ["a", "b"] * 3,
            "close_price": [100, 200, 110, 220, 121, 198],
        })
        result = calculate_csad(prices)
        self.assertEqual(result["num_stocks"].tolist(), [2, 2])
        self.assertAlmostEqual(result["csad"].iloc[0], 0)
        self.assertAlmostEqual(result["csad"].iloc[1], 0.1)

    def test_boundaries(self):
        self.assertEqual([self.machine._raw_state(x) for x in range(-3, 4)], [
            "BOTTOMING", "CONTRACTION", "CONTRACTION", "OVERHEAT",
            "OVERHEAT", "EXPANSION", "EXPANSION",
        ])

    def test_three_month_hold(self):
        scores = pd.Series([2, -1, -1, -1, 3, 3, 3])
        self.assertEqual(self.machine._classify_with_smoothing(scores).tolist(),
                         ["EXPANSION"] * 3 + ["CONTRACTION"] * 3 + ["EXPANSION"])

    def test_expanding_scores(self):
        daily = pd.DataFrame({"csad": [2] * 11 + [1, 3], "phi": [2] * 11 + [3, 1]},
                             index=pd.date_range("2020-01-01", periods=13, freq="MS"))
        result = self.machine.align_to_monthly(daily)
        self.assertEqual(result["dispersion_score"].tolist(), [0] * 11 + [1, -1])
        self.assertEqual(result["credit_score"].tolist(), [0] * 11 + [-1, 1])
