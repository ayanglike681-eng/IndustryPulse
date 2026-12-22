# -*- coding: utf-8 -*-
"""Day 1 · 一次性落盘缓存 (黑色系 RB0 螺纹钢 / I0 铁矿 + 100ppi 现货/基差).

隔离纪律:
    - 缓存全部写入 experiments/migration_rb/data/, 与主库 data/industry_pulse.db
      及锂电快层 data/exog/ 物理隔离; 后续实验只读本地快照, 不联网。
    - 默认只读本地 CSV; 仅 --refresh 才联网抓取 (一次性落盘, 严禁实时反复拉取)。
    - 窗口裁到 2020-01-01 ~ 2026-08-31, 与固定 48/18/14 三段 OOS 一致,
      不引入窗口外数据。
    - 继承 promoted=false 护栏; 与锂电唤醒条件解耦 (仅方法论可迁移性研究)。
"""
import os
import sys
import time
import warnings
import argparse
import akshare as ak
import pandas as pd

warnings.filterwarnings("ignore")

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
START = pd.Timestamp("2020-01-01")
END = pd.Timestamp("2026-08-31")
FUTURES = {"RB0": "rb0_daily.csv", "I0": "i0_daily.csv"}
SPOT = {"RB": "rb_spot_basis.csv", "I": "i_spot_basis.csv"}
SPOT_COLS = ["date", "symbol", "spot_price", "near_contract", "near_contract_price",
             "dominant_contract", "dominant_contract_price", "near_month", "dominant_month",
             "near_basis", "dom_basis", "near_basis_rate", "dom_basis_rate"]


def _clip(df, date_col="date"):
    d = pd.to_datetime(df[date_col])
    return df[(d >= START) & (d <= END)].sort_values(date_col).reset_index(drop=True)


def fetch_futures(refresh=False):
    """连续期货日线, T+0 收盘后可用 (无财报披露滞后)."""
    for sym, fname in FUTURES.items():
        path = os.path.join(DATA, fname)
        if os.path.exists(path) and not refresh:
            continue
        df = ak.futures_zh_daily_sina(symbol=sym)[["date", "open", "high", "low",
                                                   "close", "volume", "hold", "settle"]].copy()
        df["date"] = pd.to_datetime(df["date"])
        df = _clip(df)
        df["available_date"] = df["date"]      # T+0 收盘后可用
        df.to_csv(path, index=False)
        print(f"[futures] {sym:4s} -> {fname}: {len(df)} 行, "
              f"{df['date'].min():%Y-%m-%d} ~ {df['date'].max():%Y-%m-%d}", flush=True)


def fetch_spot(refresh=False):
    """100ppi 现货/基差, 按 RB0 交易日逐日一次性抓全品种后筛 RB/I.

    逐交易日循环成本高 (一季度 58 日约 10-13 秒), 故一次性落盘、逐月断点可续,
    后续实验只读本地 CSV。
    """
    rb_path = os.path.join(DATA, FUTURES["RB0"])
    if not os.path.exists(rb_path):
        raise FileNotFoundError("先落盘 RB0 日线以驱动现货交易日")
    trade_days = pd.to_datetime(pd.read_csv(rb_path, usecols=["date"])["date"])
    # 一次性落盘契约: 四个现货/期货快照齐备即只读本地, 不联网
    # (仅当缺文件或 --refresh 才联网; 容忍个别现货缺失交易日, 如 100ppi 2025-01-27)
    if not refresh and all(os.path.exists(os.path.join(DATA, SPOT[s])) for s in SPOT):
        return
    months = pd.period_range(START, END, freq="M")
    t0 = time.time()
    for p in months:
        tag = [s for s in SPOT if os.path.exists(os.path.join(DATA, SPOT[s]))]
        if len(tag) == len(SPOT) and not refresh:
            # 断点续抓: 当月交易日覆盖率 >= 90% 即视为已落盘 (容忍极个别现货缺失日)
            td = set(trade_days[trade_days.dt.to_period("M") == p].dt.strftime("%Y%m%d"))
            done = all(
                len(td & set(pd.to_datetime(
                    pd.read_csv(os.path.join(DATA, SPOT[s]), usecols=["date"])["date"]
                ).dt.strftime("%Y%m%d"))) >= 0.90 * len(td)
                for s in SPOT
            )
            if done:
                continue
        dd = trade_days[trade_days.dt.to_period("M") == p]
        parts = []
        for d in dd:
            ds = d.strftime("%Y-%m-%d")       # 接口内部用 datetime.date 比较, 须传字符串
            try:
                one = ak.futures_spot_price_daily(start_date=ds, end_date=ds)
                if len(one):
                    parts.append(one[one["symbol"].isin(SPOT.keys())])
            except Exception as e:
                print(f"  [warn] {ds} 抓取失败: {str(e)[:80]}", flush=True)
        if not parts:
            print(f"[spot] {p} 无数据", flush=True)
            continue
        chunk = pd.concat(parts, ignore_index=True)
        for sym, fname in SPOT.items():
            path = os.path.join(DATA, fname)
            sub = chunk[chunk["symbol"] == sym].copy()
            if sub.empty:
                continue
            sub["date"] = pd.to_datetime(sub["date"].astype(str), format="%Y%m%d")
            sub = sub[SPOT_COLS]
            sub["available_date"] = sub["date"]      # T+0 现货价收盘后可得
            if refresh or not os.path.exists(path):
                sub.to_csv(path, index=False)
            else:
                old = pd.read_csv(path, parse_dates=["date"])
                merged = pd.concat([old, sub], ignore_index=True).drop_duplicates("date", keep="last")
                merged = merged.sort_values("date").reset_index(drop=True)
                merged.to_csv(path, index=False)
        print(f"[spot] {p}: {len(dd)} 交易日, 累计 {time.time()-t0:.0f}s", flush=True)


def summary():
    print("\n=== Day 1 本地快照清单 ===")
    for fname in list(FUTURES.values()) + list(SPOT.values()):
        path = os.path.join(DATA, fname)
        if not os.path.exists(path):
            print(f"  {fname:22s} MISSING")
            continue
        df = pd.read_csv(path, parse_dates=["date"])
        print(f"  {fname:22s} {len(df):5d} 行  {df['date'].min():%Y-%m-%d} ~ "
              f"{df['date'].max():%Y-%m-%d}  列={df.columns.tolist()}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="联网重抓并覆盖本地快照")
    args = ap.parse_args()
    os.makedirs(DATA, exist_ok=True)
    fetch_futures(args.refresh)
    fetch_spot(args.refresh)
    summary()
