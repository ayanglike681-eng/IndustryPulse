# -*- coding: utf-8 -*-
"""P1 滞后归因只读诊断 (不改口径 / 不写库 / 不动状态机).

回答一个问题: rev_mom_v1 的 -4.5 月提前量 / 2.2 月 OVH 迟滞 / 80% CON 漏报,
到底卡在哪一层?

四部分审计:
  A. 财务时间戳与公告日审计 — 季度营收按报告期还是披露日对齐, 有无 look-ahead
  B. 混频 ffill 惯性审计     — 季度→月度 ffill 是否把扩张惯性拖入下行段
  C. Phi / credit_score 审计 — 信用维度为何几乎不入负档 (抵消收缩信号)
  D. CON 漏报月三维度归因   — momentum / dispersion / credit 各自贡献

只读: 仅读 SQLite, 复现引擎逐月打分, 不调用 IndustryStateMachine.run(), 不写任何表。
"""
import yaml
import pandas as pd
from src.db import Database
from src.indicators import calculate_csad, IndustryStateMachine

cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
db = Database(cfg["data"]["db_path"])
prices = db.load_prices().rename(
    columns={"date": "trade_date", "code": "symbol", "close": "close_price"})
prices["trade_date"] = pd.to_datetime(prices["trade_date"])
fin = db.load_financials()
macro = db.load_macro()
db.close()

sm = IndustryStateMachine(cfg)

# 复现引擎逐月打分 (纯计算, 不写库)
csad_df = calculate_csad(prices).set_index("trade_date")
phi = macro.copy()
phi["date"] = pd.to_datetime(phi["date"])
phi = phi.set_index("date")["credit_spread"].astype(float)
daily = csad_df.join(phi.rename("phi"), how="left")
daily["phi"] = daily["phi"].ffill().fillna(0)
monthly = sm.align_to_monthly(daily)
rev_mom = sm.calculate_revenue_momentum(fin)
monthly["momentum"] = rev_mom.reindex(monthly.index, method="ffill").fillna(0)
monthly["health_score"] = (
    monthly["momentum"] + monthly["dispersion_score"] + monthly["credit_score"])
monthly["state"] = sm._classify_with_smoothing(monthly["health_score"])
monthly["raw_state"] = monthly["health_score"].map(sm._raw_state)
monthly["ym"] = monthly.index.to_period("M")

rg = (fin.dropna(subset=["revenue_growth"])
      .groupby("report_date")["revenue_growth"].mean().sort_index())
rg.index = pd.to_datetime(rg.index)
monthly["rev_growth"] = rg.resample("ME").last().ffill().reindex(
    monthly.index, method="ffill")

print("=" * 72)
print("P1 滞后归因只读诊断 (rev_mom_v1, 不改口径)")
print("=" * 72)
print(f"月份数 {len(monthly)} | 状态分布 {monthly['state'].value_counts().to_dict()}")
print(f"raw_state 与平滑后不一致 {int((monthly['raw_state'] != monthly['state']).sum())} 月 "
      f"(min_state_hold={sm.min_hold})")

# ---------- A. 时间戳与公告日审计 ----------
print("\n[A] 财务时间戳与公告日审计")
rd = pd.to_datetime(fin["report_date"])
print("  report_date 唯一月分布:", rd.dt.to_period("M").value_counts().sort_index().to_dict())
print("  report_date 具体日期(末12):", sorted(fin["report_date"].unique())[-12:])
ann_cols = [c for c in fin.columns
            if any(k in c.lower() for k in ("announce", "disclos", "pub")) or "公告" in c]
print("  是否含公告披露日字段:", ann_cols if ann_cols else "无 (仅 report_date 报告期)")
mrg = rg.resample("ME").last().ffill()
jump_months = mrg[mrg.diff().notna() & (mrg.diff() != 0)].index.strftime("%Y-%m").tolist()
print("  月度营收增速跳变月份(末16):", jump_months[-16:])
print("  → 判定: 报告期对齐 (3/6/9/12 月跳变), 无披露日滞后缓冲")

# ---------- B. ffill 惯性审计 ----------
print("\n[B] 季度→月度 ffill 惯性审计")
print("  季度营收增速原始点(末16):")
print(rg.tail(16).round(2).to_string())
hold = monthly[monthly["momentum"] == 1]
print(f"  momentum=+1 共 {len(hold)} 月, 其中营收增速已放缓(d_rg<-5)仍为+1: "
      f"{int(((monthly['momentum']==1) & (monthly['rev_growth'].diff() < -5)).sum())} 月")
print(f"  momentum 取值分布: {monthly['momentum'].value_counts().to_dict()}")

# ---------- C. Phi / credit_score 审计 ----------
print("\n[C] Phi / credit_score 审计")
print(f"  phi 范围 {monthly['phi'].min():.4f} ~ {monthly['phi'].max():.4f}, "
      f"均值 {monthly['phi'].mean():.4f}; 前半段 {monthly['phi'].iloc[:40].mean():.4f}, "
      f"后半段 {monthly['phi'].iloc[40:].mean():.4f}")
print("  credit_score 分布:", monthly["credit_score"].value_counts().to_dict())
sc = cfg["health_score"]["credit_score"]
hi = monthly["phi"].expanding(min_periods=12).quantile(sc["tight_quantile"])
lo = monthly["phi"].expanding(min_periods=12).quantile(sc["loose_quantile"])
print(f"  credit=+1 (phi<lo) {(monthly['phi']<lo).sum()} 月, "
      f"=0 {((monthly['phi']>=lo)&(monthly['phi']<=hi)).sum()} 月, "
      f"=-1 (phi>hi) {(monthly['phi']>hi).sum()} 月")

# ---------- D. CON 漏报三维度归因 ----------
print("\n[D] CON 漏报月三维度归因 (事件后 12 月)")
core = [e for e in cfg["validation"]["events"]
        if e["tier"] == "core" and "CON" in e["expected"]
        and not e["expected"].endswith("?")]
from collections import Counter
cnt = Counter()
for e in core:
    ev = pd.Period(e["date"], freq="M")
    win = monthly[(monthly["ym"] >= ev) & (monthly["ym"] <= ev + 12)]
    hit = (win["state"] == "CONTRACTION").any()
    mom_neg = int((win["momentum"] < 0).sum())
    disp_neg = int((win["dispersion_score"] < 0).sum())
    cred_pos = int((win["credit_score"] > 0).sum())
    print(f"  [{e['date']}] {e['event']} | 命中CON={hit} | "
          f"事后12月 {len(win)}月: momentum<0 {mom_neg}, dispersion<0 {disp_neg}, "
          f"credit=+1 {cred_pos} | 最低health={win['health_score'].min():.0f} "
          f"| 首次momentum<0={win[win['momentum']<0]['ym'].min() if mom_neg else '无'}")
    if hit:
        cnt["命中CON"] += 1
        continue
    if mom_neg == 0:
        cnt["营收momentum全程未翻负"] += 1
    if cred_pos == len(win):
        cnt["credit全程+1托底"] += 1
    if disp_neg == 0:
        cnt["CSAD全程未过上阈值"] += 1
print("  漏报主导归因计数:", dict(cnt))
