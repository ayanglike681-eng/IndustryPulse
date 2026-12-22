#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读导出月度状态时间轴与内部研究简报。"""
from pathlib import Path

import yaml

from src.db import Database
from src.report_generator import write_brief
from src.visualizer import plot_state_timeline


def write_dashboard(monthly, cfg, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    plot_state_timeline(monthly, str(output / "state_timeline.html"))
    print(f"[OK] 研究简报: {write_brief(monthly, cfg, output)}")


def main():
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    with Database(cfg["data"]["db_path"], read_only=True) as db:
        monthly = db.load_monthly()
    write_dashboard(monthly, cfg, "report")


if __name__ == "__main__":
    main()
