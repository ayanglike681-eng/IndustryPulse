"""独立临时数据库，不依赖归档行情或网络。"""
import contextlib
import io
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import yaml

import industry_pulse
from src.db import Database
from src.validator import Validator, target_con_misjudgment_rate


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "行业 #1.db"
        self.output = self.root / "out"
        self.cfg = industry_pulse.load_config(Path(__file__).parents[1] / "config.yaml")
        self.cfg["data"]["db_path"] = str(self.path)
        dates = pd.date_range("2020-01-01", periods=80, freq="ME")
        with Database(self.path) as db:
            db.init_schema()
            # 首月需要至少两笔交易日数据才能计算收益率。
            db.conn.executemany("INSERT INTO daily_prices(date,code,close) VALUES ('2020-01-02',?,?)",
                                [("a", 10), ("b", 50)])
            for i, date in enumerate(dates):
                day = date.strftime("%Y-%m-%d")
                state = "CONTRACTION" if day.startswith("2024-09") else "EXPANSION"
                db.conn.execute("INSERT INTO industry_state VALUES (?, .01, .5, 1, ?)", (day, state))
                for code, price in [("a", 10 + i), ("b", 50 + i % 10)]:
                    db.conn.execute("INSERT INTO daily_prices(date,code,close) VALUES (?,?,?)",
                                    (day, code, price))
            db.conn.execute("INSERT INTO financials(report_date,code,revenue_growth) "
                            "VALUES ('2026-06-30', 'a', 12.5)")
            db.conn.commit()

    def run_cli(self, *options):
        config = self.root / "config.yaml"
        config.write_text(yaml.safe_dump(self.cfg, sort_keys=False), encoding="utf-8")
        argv = ["industry_pulse.py", "--config", str(config), "--output", str(self.output), *options]
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            industry_pulse.main()

    def test_frozen_redline_and_diagnostic_are_separate(self):
        with Database(self.path, read_only=True) as db:
            monthly = db.load_monthly()
            result = Validator(self.cfg).run(db.load_market_prices(), monthly)
        self.assertEqual(result["misjudgment"]["con_miss_rate"], 4 / 5)
        self.assertEqual(result["target_con_diagnostic"]["con_miss_rate"], 3 / 4)
        self.assertEqual(result["redline"]["max_consecutive_miss"], 4)
        self.assertEqual(result["redline"]["verdict"], "实验口径")
        self.assertEqual(result["target_con_diagnostic"]["n_events"], 4)
        self.assertIsNone(target_con_misjudgment_rate(monthly, [])["con_miss_rate"])

    def test_snapshot_refuses_writes_and_does_not_create_files(self):
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        with Database(self.path, read_only=True) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.conn.execute("DELETE FROM industry_state")
        with self.assertRaises(sqlite3.OperationalError):
            Database(self.root / "missing.db", read_only=True)
        self.assertEqual({p: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_uncheckpointed_data_is_never_ignored(self):
        with Database(self.path) as db:
            db.conn.execute("UPDATE industry_state SET health_score=0")
            db.conn.commit()
            with self.assertRaises(RuntimeError):
                Database(self.path, read_only=True)

    def test_archive_cli(self):
        before = self.path.read_bytes()
        self.run_cli()
        self.assertEqual({p.name for p in self.output.iterdir()}, {
            "state_history.csv", "state_timeline.html", "validation_report.md",
            "investment_brief.md", "backtest_curve.html",
            "industrypulse_新能源_20260818.zh.html", "industrypulse_新能源_20260818.en.html",
        })
        history = pd.read_csv(self.output / "state_history.csv")
        self.assertEqual(len(history), 80)
        self.assertEqual(history.columns.tolist(), ["trade_date", "csad", "phi", "health_score", "state"])
        report = (self.output / "validation_report.md").read_text(encoding="utf-8")
        self.assertIn("**80%** (4/5)", report)
        self.assertIn("75% (3/4)", report)
        brief = (self.output / "investment_brief.md").read_text(encoding="utf-8")
        self.assertIn(self.cfg["validation"]["external_use"], brief)
        self.assertNotRegex(brief, "策略建议|积极配置|投资建议|TODO|17%")
        html = (self.output / "industrypulse_新能源_20260818.zh.html").read_text(encoding="utf-8")
        self.assertIn("+12.5%", html)
        self.assertIn("1/30", html)
        for name in ("validation_report.md", "backtest_curve.html"):
            (self.output / name).write_text("unchanged", encoding="utf-8")
        self.run_cli("--skip-fetch", "--skip-validate")
        for name in ("validation_report.md", "backtest_curve.html"):
            self.assertEqual((self.output / name).read_text(encoding="utf-8"), "unchanged")
        self.assertEqual(before, self.path.read_bytes())

    def test_cached_calculation_path(self):
        # 仅临时配置模拟未冻结的本地计算路径，覆盖同名索引和日期列。
        self.cfg["validation"]["baseline_only"] = False
        self.run_cli("--skip-fetch")
        history = pd.read_csv(self.output / "state_history.csv")
        self.assertEqual(history["trade_date"].nunique(), 80)
        self.assertIn("momentum_source", history)
