# -*- coding: utf-8 -*-
"""Day 1 · 慢轨道法定披露滞后对齐口径 (只读自检, 不写主库).

黑色/有色侧慢轨道 (行业龙头季报增速 / 行业景气) 一律按
config.yaml disclosure_alignment 的保守可用月映射平移, 不复刻
rev_mom_v1 的 report_date 当期落月 (含约 1 月 look-ahead 抢跑)。

本脚本只读主库 financials 表验证对齐映射的行为, 不回写任何原表,
不构成升版或对外结论。
"""
import os
import sqlite3
import yaml
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CFG = yaml.safe_load(open(os.path.join(ROOT, "config.yaml"), encoding="utf-8"))
ALIGN = CFG["disclosure_alignment"]
STATUTORY = ALIGN["statutory_available_month"]          # {3:'当年-04', 6:'当年-08', 9:'当年-10', 12:'次年-04'}
LAG = ALIGN["conservative_lag_months"]                  # 1
# 报告期月份 -> 法定可用月相对报告期的偏移 (A股法定披露截止)
STAT_OFFSET = {3: 1, 6: 2, 9: 1, 12: 4}


def statutory_available_month(report_date):
    """报告期末月末 -> 法定披露截止可用月; 非标准报告期月份返回 NaT."""
    p = pd.Period(pd.Timestamp(report_date), freq="M")
    return p + STAT_OFFSET[p.month] if p.month in STAT_OFFSET else pd.NaT


def conservative_available_month(report_date):
    """保守单变量近似: 报告期 +1 月 (L1 干净去抢跑口径)."""
    p = pd.Period(pd.Timestamp(report_date), freq="M")
    return p + LAG if p.month in STAT_OFFSET else pd.NaT


def align_financials(df: pd.DataFrame, mode: str = "statutory") -> pd.DataFrame:
    """把 financials 的 report_date 平移为可用月 (同月取最新报告期, 不合并).

    mode: 'statutory' (法定披露截止) | 'conservative' (报告期+1月)
    """
    fn = statutory_available_month if mode == "statutory" else conservative_available_month
    out = df.copy()
    out["report_date"] = pd.to_datetime(out["report_date"])
    out["available_month"] = out["report_date"].map(fn)
    out = out.sort_values(["available_month", "report_date"]).drop_duplicates(
        subset=["available_month", "code"], keep="last")
    return out


def readonly_selfcheck():
    db = os.path.join(ROOT, CFG["data"]["db_path"])
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    df = pd.read_sql("SELECT report_date, code, revenue_growth FROM financials", con)
    con.close()
    df["report_date"] = pd.to_datetime(df["report_date"])
    df = df[(df["report_date"].notna()) &
            (df["report_date"] >= pd.Timestamp("2020-01-01")) &
            (df["report_date"].dt.month.isin(STAT_OFFSET.keys()))].copy()
    df["stat"] = df["report_date"].map(statutory_available_month)
    df["cons"] = df["report_date"].map(conservative_available_month)
    df["stat_lag"] = (df["stat"] - df["report_date"].dt.to_period("M")).apply(lambda x: x.n)
    df["cons_lag"] = (df["cons"] - df["report_date"].dt.to_period("M")).apply(lambda x: x.n)

    print("=== 慢轨道披露滞后对齐自检 (只读 financials) ===")
    print(f"样本行数: {len(df)}  报告期范围: {df['report_date'].min():%Y-%m} ~ {df['report_date'].max():%Y-%m}")
    print("rev_mom_v1 冻结口径: report_date 当期落月 (lag=0, 含约 1 月 look-ahead, 仅内部归档)")
    print(f"法定披露截止月映射: {STATUTORY}")
    print("按报告期月份统计的法定滞后月数:")
    print(df.groupby(df["report_date"].dt.month)["stat_lag"].agg(["min", "max", "count"]).to_string())
    print(f"保守近似 (+{LAG} 月) 对齐后月数: {df['cons'].nunique()}  "
          f"法定对齐后月数: {df['stat'].nunique()}")
    print("说明: 本实验慢轨道一律使用法定披露截止月平移, 不复刻 report_date 当期抢跑。")
    print("      只读自检, 未回写主库; 不构成升版或对外结论。")


if __name__ == "__main__":
    readonly_selfcheck()
