#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""IndustryPulse 命令行。对已有冻结库只读复现，首次建库才采集和计算。"""
import argparse
from pathlib import Path
import sqlite3

import yaml


def load_config(path: str = "config.yaml") -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description="IndustryPulse — 行业景气度与风险状态研究")
    parser.add_argument("--industry", help="行业名称，须与配置一致")
    parser.add_argument("--start", help="起始日期，须与配置一致")
    parser.add_argument("--end", help="结束日期，须与配置一致")
    parser.add_argument("--config", default="config.yaml", help="配置文件路径")
    parser.add_argument("--output", default="report", type=Path, help="输出目录")
    parser.add_argument("--skip-fetch", action="store_true", help="仅使用本地数据")
    parser.add_argument("--skip-validate", action="store_true", help="保留现有验证报告和回测图")
    args = parser.parse_args()

    cfg = load_config(args.config)
    data = cfg["data"]
    for key, value in (("industry", cfg["industry"]["name"]),
                       ("start", data["start_date"]), ("end", data["end_date"])):
        supplied = getattr(args, key)
        if supplied is not None and supplied != value:
            parser.error(f"--{key} 与配置不一致，当前配置为 {value}")
        setattr(args, key, value)

    from build_report import write_dashboards
    from src.db import Database
    from src.report_generator import ReportGenerator
    from src.visualizer import Visualizer
    from src.validator import Validator

    print(f"[IndustryPulse] 行业={args.industry} 区间={args.start}~{args.end}")
    db_path = Path(data["db_path"])
    if args.skip_fetch and not db_path.is_file():
        parser.error(f"找不到本地数据库 {db_path}")
    if cfg["validation"].get("baseline_only") and db_path.exists():
        print("[归档] 只读复现已有状态，跳过采集与写库")
        try:
            with Database(db_path, read_only=True) as db:
                monthly = db.load_monthly()
                if not args.skip_validate:
                    prices = db.load_market_prices()
        except (sqlite3.Error, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
    else:
        from src.indicators import IndustryStateMachine

        if not args.skip_fetch:
            from src.data_fetcher import DataFetcher

            DataFetcher(cfg).run()
        with Database(db_path) as db:
            prices = db.load_market_prices()
        # 状态机同时返回同名索引与 trade_date 列，验证和导出只保留列。
        monthly = IndustryStateMachine(cfg).run(price_df=prices).reset_index(drop=True)

    result = {} if args.skip_validate else Validator(cfg).run(prices, monthly)
    outputs = ReportGenerator(cfg).run(monthly, result, args)
    Visualizer(cfg).build_dashboard(monthly, result, args)
    write_dashboards(monthly, cfg, args.output)
    print(f"[OK] 月度状态: {outputs['state_history']}")
    print(f"[OK] 研究简报: {outputs['investment_brief']}")


if __name__ == "__main__":
    main()
