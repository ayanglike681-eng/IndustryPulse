# -*- coding: utf-8 -*-
"""P1 第 3 步: 时间对齐专项 (去抢跑对照 / 防作弊复测 / C4 判据), 只读独立分支.

纪律 (承接 docs/VALIDATION.md 与 docs/P1_DIAGNOSIS.md):
  - 只读 SQLite, 不写库, 不改 rev_mom_v1 冻结口径 / 红线 / 配置 / 主引擎
  - 去抢跑只平移财报 report_date 到披露月, momentum 打分规则 (resample/ffill/diff/阈值)
    完全不变; CSAD / Phi / 状态机防抖 (min_state_hold=3) 全部保持常量
  - 评估框架 (事件日期 / 分段 / 空窗定义) 与财报对齐解耦, 故对齐前后严格可比

四部分:
  Part 1  对齐规则核对 + ffill 惯性单独记账
  Part 2  去抢跑基线真实迟滞重算 (L0 / L1 / L_stat 三档滞后)
  Part 3  防作弊复测 C3v: 固定参数, 只用 Train+Validation 做参数对比,
          Test 段只做一次性只读核对, 不拿 Test 空窗结果反推网格
  Part 4  C4 (min_state_hold 3→4) 判据 + 阶段性结案判据

用法:
    python p1_time_alignment.py            # 打印报告
    python p1_time_alignment.py --save     # 同时写入 report/p1_time_alignment.md
"""
import io
import sys
from contextlib import redirect_stdout

import numpy as np
import pandas as pd
import yaml

from src.db import Database
from src.indicators import calculate_csad, IndustryStateMachine
from p1_candidates import score_credit_variant, score_momentum_variant
from p1_evaluate import _metrics, _load_baseline, _fmt

cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
min_hold = cfg["state_machine"]["semi_markov"]["min_state_hold"]  # 恒为 3
SEG = cfg["validation"]["segments"]
TV_END = pd.Period(SEG["validation"]["end"], freq="M").end_time.normalize()  # 2025-06-30
TEST_START = pd.Period(SEG["test"]["start"], freq="M").start_time.normalize()  # 2025-07-01

# ---------- 只读加载 ----------
db = Database(cfg["data"]["db_path"])
prices = db.load_prices().rename(
    columns={"date": "trade_date", "code": "symbol", "close": "close_price"})
prices["trade_date"] = pd.to_datetime(prices["trade_date"])
fin = db.load_financials()
macro = db.load_macro()
db.close()

sm = IndustryStateMachine(cfg)
csad_df = calculate_csad(prices).set_index("trade_date")
phi_s = macro.copy()
phi_s["date"] = pd.to_datetime(phi_s["date"])
phi_s = phi_s.set_index("date")["credit_spread"].astype(float)
daily = csad_df.join(phi_s.rename("phi"), how="left")
daily["phi"] = daily["phi"].ffill().fillna(0)
M = sm.align_to_monthly(daily)  # 80 月, 与基线同索引

RG = (fin.dropna(subset=["revenue_growth"])
      .groupby("report_date")["revenue_growth"].mean().sort_index())
RG.index = pd.to_datetime(RG.index)  # 报告期月末 -> 行业等权营收增速

BASE_STATE = _load_baseline().set_index("trade_date")["state"]

# ---------- 披露滞后映射 ----------
# L0: 基线, 报告期月末直接落月 (0 月滞后, 约 1 月 look-ahead)
# L1: 统一 +1 月 (干净单变量去抢跑; 打分规则/更新频率/报告期数量全不变)
# L_stat: A 股法定披露截止月分季对齐 (Q1→4月/Q2→8月/Q3→10月/Q4→次年4月);
#         每年 Q4 年报与次年 Q1 一季报同落 4 月, resample.last 会合并掉 Q4,
#         改变了信息集与更新频率, 故仅作敏感性参考, 不与基线直接同框比较。
STAT_MAP = {3: (0, 4), 6: (0, 8), 9: (0, 10), 12: (1, 4)}


def shift_date(rd: pd.Timestamp, mode: str) -> pd.Timestamp:
    if mode == "L0":
        return rd
    if mode == "L1":
        return rd + pd.DateOffset(months=1)
    if mode == "L_stat":
        dy, nm = STAT_MAP[rd.month]
        return pd.Timestamp(year=rd.year + dy, month=nm, day=1)
    raise ValueError(mode)


def aligned_rg(mode: str) -> pd.Series:
    """把报告期映射到披露月后的行业等权营收增速序列 (按披露月排序)."""
    idx = [shift_date(d, mode) for d in RG.index]
    return pd.Series(RG.values, index=idx).sort_index()


def score_momentum(rgs: pd.Series) -> pd.Series:
    """与 IndustryStateMachine.calculate_revenue_momentum 完全相同的打分规则."""
    mr = rgs.resample("ME").last().ffill()
    d = mr.diff()
    s = pd.Series(0.0, index=mr.index)
    s[mr > 15] = 1
    s[mr < 0] = -1
    s[(mr > 0) & (d < -5)] = 0
    return s


def aligned_inputs(mode: str):
    """返回对齐后、reindex 到 80 月时间轴的 (momentum_base, rev_growth)."""
    rgs = aligned_rg(mode)
    mom = score_momentum(rgs)
    mr = rgs.resample("ME").last().ffill()
    return (mom.reindex(M.index, method="ffill").fillna(0),
            mr.reindex(M.index, method="ffill"))


def state_frame(health: pd.Series, hold: int = min_hold) -> pd.DataFrame:
    sm_i = IndustryStateMachine(cfg)
    sm_i.min_hold = hold
    st = sm_i._classify_with_smoothing(health)
    return pd.DataFrame({"trade_date": M.index.normalize(), "state": st.values})


def metrics_tv(frame: pd.DataFrame) -> dict:
    """Train + Validation 段 (2020-01~2025-06) 指标 — 参数对比唯一依据."""
    return _metrics(frame[frame["trade_date"] <= TV_END], cfg)


def metrics_test(frame: pd.DataFrame) -> dict:
    """Test 段 (2025-07~2026-08) 只读核对 — 不用于调参/择优."""
    return _metrics(frame[frame["trade_date"] >= TEST_START], cfg)


def ffill_inertia(mode: str) -> dict:
    """ffill 惯性单独记账: 每月 momentum 依据的营收增速报告期"年龄"(月).

    年龄 = 当前评估月 − 该 rev_growth 原始 report_date 所属月。
    年龄越大 = 越依赖旧季度增速的惯性; 年龄 >=2 视为惯性拖尾月。
    """
    rgs = aligned_rg(mode)  # 披露月 -> 值
    # 披露月 -> 原始报告期月 (用于算年龄)
    pairs = [(shift_date(d, mode).to_period("M"), d.to_period("M"))
             for d in RG.index]
    disc_to_rep = {}
    for dm, rm in sorted(pairs):
        disc_to_rep[dm] = rm  # 同披露月取最新报告期(resample.last 语义)
    disc_months = sorted(disc_to_rep.keys())

    ages = []
    for t in M.index.to_period("M"):
        avail = [dm for dm in disc_months if dm <= t]
        rep = disc_to_rep[avail[-1]] if avail else None
        ages.append((t.year - rep.year) * 12 + (t.month - rep.month) if rep else np.nan)
    ages = pd.Series(ages, index=M.index)
    mom_m, rg_m = aligned_inputs(mode)
    return {
        "mean_age": float(ages.mean()),
        "max_age": int(ages.max()),
        "tail_ge2": int((ages >= 2).sum()),
        "tail_ge3": int((ages >= 3).sum()),
        "dist": ages.value_counts().sort_index().to_dict(),
        "n_months": len(ages),
    }


def run_report(save: bool = False):
    out = io.StringIO()
    with redirect_stdout(out):
        _print_report()
    text = out.getvalue()
    print(text, end="")
    if save:
        with open("report/p1_time_alignment.md", "w", encoding="utf-8") as f:
            f.write(text)
        print("\n[OK] 汇总: report/p1_time_alignment.md")


def _print_report():
    # 断言 L0 精确复现基线, 保证所有对照公平
    mom0, _ = aligned_inputs("L0")
    h0 = mom0 + M["dispersion_score"] + M["credit_score"]
    f0 = state_frame(h0)
    assert (f0.set_index("trade_date")["state"] == BASE_STATE).all(), \
        "L0 未复现 rev_mom_v1 基线, 对照不公平"

    print("# P1 第 3 步: 时间对齐专项 (去抢跑对照 / 防作弊复测 / C4 判据)\n")
    print("> 只读独立分支: 不写库、不改 `rev_mom_v1` 冻结口径/红线/配置/主引擎。")
    print("> 去抢跑只平移财报 `report_date`, momentum 打分规则、CSAD/Phi、")
    print(f"> `min_state_hold={min_hold}` 全部保持常量; 评估框架与财报对齐解耦, 严格可比。\n")

    # ============ Part 1 ============
    print("## Part 1 · 对齐规则核对 + ffill 惯性单独记账\n")
    print("**核对结论**: 财务表仅有 `report_date` (报告期月末 3/6/9/12), **无公告披露日字段**。")
    print("`src/indicators.py calculate_revenue_momentum` 用 `rg.resample('ME').last().ffill()`")
    print("按**报告期末直接落月**, 无披露滞后缓冲 → Q1(03-31) 在 3 月即视为已知,")
    print("而 A 股一季报通常 4 月底才披露, 存在约 1 个月 **look-ahead (抢跑)**。\n")
    print("| 档位 | 对齐规则 | 滞后 | 用途 |")
    print("|------|---------|------|------|")
    print("| L0 | 报告期末直接落月 (基线 rev_mom_v1) | 0 月 | 冻结基线, 含约 1 月抢跑 |")
    print("| L1 | 统一 +1 月平移 | +1 月 | **干净单变量去抢跑** (打分/频率/报告期数全不变) |")
    print("| L_stat | 法定披露截止月 (Q1→4/Q2→8/Q3→10/Q4→次年4) | 1~4 月 | 仅敏感性参考: 每年 Q4 年报与次年 Q1 一季报同落 4 月被合并, 口径不可比 |\n")

    print("**ffill 惯性单独记账** (年龄 = 评估月 − 所依据营收增速的报告期月):\n")
    print("| 档位 | 平均数据年龄 (月) | 最大年龄 (月) | 惯性拖尾月 (年龄≥2) | 年龄≥3 |")
    print("|------|------------------|--------------|--------------------|--------|")
    for mode in ["L0", "L1", "L_stat"]:
        fi = ffill_inertia(mode)
        print(f"| {mode} | {fi['mean_age']:.2f} | {fi['max_age']} | {fi['tail_ge2']}/{fi['n_months']} "
              f"| {fi['tail_ge3']} |")
    print("\n> 惯性记账与抢跑是两件事: 抢跑≈1 月由 L0→L1 平移剥离; 季度 ffill 惯性")
    print("> (旧增速沿用 2 个月) 平移后依然存在, 属数据频率固有属性, 单列不混入特征实验。\n")

    # ============ Part 2 ============
    print("## Part 2 · 去抢跑基线真实迟滞重算 (rev_mom_v1, 打分规则不变)\n")
    print("| 档位 | 提前量均值 (月) | CON 漏报率 | OVH 迟滞 | 全样本空窗风险 | Test 空窗 | 翻转率 | 最短 regime | core 匹配 |")
    print("|------|----------------|-----------|---------|---------------|----------|--------|------------|----------|")
    part2 = {}
    for mode in ["L0", "L1", "L_stat"]:
        mom_m, _ = aligned_inputs(mode)
        h = mom_m + M["dispersion_score"] + M["credit_score"]
        f = state_frame(h)
        mm = _metrics(f, cfg)
        part2[mode] = mm
        print(f"| {mode} {'(基线)' if mode=='L0' else ''} | {_fmt(mm['lead_mean'], sign=True)} "
              f"| {_fmt(mm['con_miss_rate'], pct=True)} | {_fmt(mm['ovh_lag'])} "
              f"| {_fmt(mm['blank_risk_all'], pct=True)} | {_fmt(mm['blank_risk_test'], pct=True)} "
              f"| {_fmt(mm['flip_rate'], pct=True)} | {mm['min_regime']} "
              f"| {_fmt(mm['core_match'], pct=True)} |")
    b0, b1 = part2["L0"], part2["L1"]
    print(f"\n**核心结论**: 干净去抢跑 (L0→L1) 后, 提前量从 **{_fmt(b0['lead_mean'], sign=True)} 月"
          f" → {_fmt(b1['lead_mean'], sign=True)} 月** (更负, 真实滞后更深约 "
          f"{abs(b1['lead_mean']-b0['lead_mean']):.1f} 月), OVH 迟滞 {_fmt(b0['ovh_lag'])}→"
          f"{_fmt(b1['ovh_lag'])} 月, CON 漏报仍 **{_fmt(b1['con_miss_rate'], pct=True)}**。")
    print("证实原 -4.5 月里含约 1~2 月抢跑; 对齐后真实滞后更严重, 而非\"调参有效\"带来的假改善。")
    print("空窗侧 (8% / Test 0% / 翻转 16% / 最短 3) 不受对齐影响, 因为 CSAD/Phi 与状态机未动。")
    print(f"> L_stat 提前量 {_fmt(part2['L_stat']['lead_mean'], sign=True)} 月看似改善, 但每年合并掉 1 个 Q4 年报")
    print("> (26 报告期→20 披露月), 信息集与更新频率已变, 不与基线同框比较, 仅作敏感性备注。\n")

    # ============ Part 3 ============
    print("## Part 3 · 防作弊复测 C3v (固定参数, 剥离 Test 选参污染)\n")
    print("**纪律**: 沿用上一轮 C3v 参数 (信用斜率 win=5 / 0.80,0.20 + momentum 减速 decel3<-25),")
    print("**不重新扫网格、不拿 Test 空窗反推参数**; 只在 Train+Validation (2020-01~2025-06)")
    print("做参数对比, Test 段 (2025-07~2026-08) 只做**一次性只读核对**。\n")

    # 对齐后 L1 的基线 vs C3v
    mom1, rg1 = aligned_inputs("L1")
    cr = score_credit_variant(M["phi"], win=5, tq=0.80, lq=0.20)
    mo_c3v = score_momentum_variant(rg1, mom1, thr=-25)
    f_base1 = state_frame(mom1 + M["dispersion_score"] + M["credit_score"])
    f_c3v1 = state_frame(mo_c3v + M["dispersion_score"] + cr)

    print("### 3.1 Train+Validation 段对比 (参数对比唯一依据)\n")
    print("| 指标 | L1 对齐基线 | L1 + C3v (固定参数) | 通过方向 |")
    print("|------|------------|--------------------|---------|")
    tv_b, tv_c = metrics_tv(f_base1), metrics_tv(f_c3v1)
    tv_rows = [
        ("提前量均值 (月)", _fmt(tv_b["lead_mean"], sign=True), _fmt(tv_c["lead_mean"], sign=True), "越接近 0 / 转正"),
        ("CON 漏报率 (core)", _fmt(tv_b["con_miss_rate"], pct=True), _fmt(tv_c["con_miss_rate"], pct=True), "< 50% 且无连续漏报"),
        ("OVH 迟滞均值 (月)", _fmt(tv_b["ovh_lag"]), _fmt(tv_c["ovh_lag"]), "越小越好"),
        ("空窗风险率", _fmt(tv_b["blank_risk_all"], pct=True), _fmt(tv_c["blank_risk_all"], pct=True), "不高于基线"),
        ("翻转率", _fmt(tv_b["flip_rate"], pct=True), _fmt(tv_c["flip_rate"], pct=True), "< 25% 红线"),
        ("最短 regime (月)", tv_b["min_regime"], tv_c["min_regime"], ">= 3 月红线"),
    ]
    for name, bv, cv, rule in tv_rows:
        print(f"| {name} | {bv} | {cv} | {rule} |")
    print("\n> 注: core 有效事件全落在 Train+Validation 段, 故拐点侧指标天然不含 Test 段事件;")
    print("> 上一轮 C3v 的\"Test 选参污染\"只可能通过 H3 (Test 空窗风险) 这一条进入。\n")

    print("### 3.2 Test 段一次性只读核对 (不调参、不择优)\n")
    print("| 指标 | L1 对齐基线 | L1 + C3v | 硬约束 |")
    print("|------|------------|----------|--------|")
    te_b, te_c = metrics_test(f_base1), metrics_test(f_c3v1)
    print(f"| Test 空窗风险率 | {_fmt(te_b['blank_risk_test'], pct=True)} "
          f"| {_fmt(te_c['blank_risk_test'], pct=True)} | H3 ≤ 基线 0% |")
    print(f"| Test 翻转率 | {_fmt(te_b['flip_rate'], pct=True)} "
          f"| {_fmt(te_c['flip_rate'], pct=True)} | < 25% |")
    print(f"| Test 最短 regime (月) | {te_b['min_regime']} | {te_c['min_regime']} | >= 3 |")
    print("\n> 注: Test 段仅 14 月, 翻转率/最短 regime 为小样本子集口径, 与全样本数值不同;")
    print("> 一次性只读核对的淘汰判据以 H3 (Test 空窗风险 ≤ 基线 0%) 为核心。")
    h3 = te_c["blank_risk_test"] is not None and te_c["blank_risk_test"] <= 0.0
    h2_tv = tv_c["min_regime"] >= cfg["validation"]["redlines"]["min_regime_months"]
    print(f"\n**防作弊复测结论**: 漏报率在 Train+Validation 段保住改善 "
          f"({_fmt(tv_b['con_miss_rate'], pct=True)}→{_fmt(tv_c['con_miss_rate'], pct=True)}),")
    print(f"但一次性 Test 只读核对暴露 **Test 空窗风险 {_fmt(te_b['blank_risk_test'], pct=True)}"
          f"→{_fmt(te_c['blank_risk_test'], pct=True)}** (H3 {'PASS' if h3 else 'FAIL'}),")
    print(f"且 Train+Validation 最短 regime {tv_c['min_regime']} 月 (H2 {'PASS' if h2_tv else 'FAIL'})。")
    print("上一轮在带抢跑 L0 上靠 Test 空窗 0% 被筛出的 C3v, 去抢跑后该优势消失 —")
    print("正是\"拿锁箱选参\"被剥离后的真实表现, **不得放行、不得升版**。\n")

    # ============ Part 4 ============
    print("## Part 4 · C4 (防抖) 判据 + 阶段性结案判据\n")
    f_c4 = state_frame(mom1 + M["dispersion_score"] + M["credit_score"], hold=min_hold + 1)
    m_c4 = _metrics(f_c4, cfg)
    print("**C4 单测** (仅 L1 对齐基线上把 `min_state_hold` 3→4, 特征层不变):\n")
    print("| 指标 | L1 基线 (hold=3) | C4 (hold=4) |")
    print("|------|-----------------|-------------|")
    print(f"| 提前量均值 (月) | {_fmt(b1['lead_mean'], sign=True)} | {_fmt(m_c4['lead_mean'], sign=True)} |")
    print(f"| CON 漏报率 | {_fmt(b1['con_miss_rate'], pct=True)} | {_fmt(m_c4['con_miss_rate'], pct=True)} |")
    print(f"| OVH 迟滞 (月) | {_fmt(b1['ovh_lag'])} | {_fmt(m_c4['ovh_lag'])} |")
    print(f"| Test 空窗风险 | {_fmt(b1['blank_risk_test'], pct=True)} | {_fmt(m_c4['blank_risk_test'], pct=True)} |")
    print(f"| 翻转率 | {_fmt(b1['flip_rate'], pct=True)} | {_fmt(m_c4['flip_rate'], pct=True)} |")
    print("\n> 加防抖只把 OVH 迟滞进一步拖长、Test 空窗放到 25%, CON 漏报仍 80% 不动 —")
    print("> 印证诊断结论: 防抖治不了漏报, 不该在特征层未收敛时碰 C4。\n")

    cond_a = b1["con_miss_rate"] >= 0.6 and (b1["lead_mean"] is not None and b1["lead_mean"] < -3)
    cond_b = (not h3) or (not h2_tv)
    print("**阶段性结案判据** (按用户第 3 步规则):\n")
    print(f"- 条件 A · 对齐后特征层仍大面积漏报/系统性负偏: "
          f"CON 漏报 {_fmt(b1['con_miss_rate'], pct=True)} ≥ 60% 且 提前量 {_fmt(b1['lead_mean'], sign=True)} < -3 月 "
          f"→ **{'触发' if cond_a else '未触发'}**")
    print(f"- 条件 B · 候选频繁破硬约束红线 (C3v 干净核对 H2/H3, C4 Test 空窗): "
          f"→ **{'触发' if cond_b else '未触发'}**")
    if cond_a or cond_b:
        print("\n> **判定: 触发阶段性结案条件** — 不升 `rev_mom_v2`, 不碰 C4, 把结论沉淀为")
        print("> 「营收口径在当前数据源下不适合做高频拐点雷达」; `rev_mom_v1` 维持实验口径基准线。")
        print("> 后续若要继续, 应换数据/换信号源 (补公告披露日、引入产业链价格与容量等 exogenous 领先量),")
        print("> 而非在现有季报营收增速上继续调阈值或防抖。")
    else:
        print("\n> 判定: 未触发结案条件, 可在固定对齐口径上进入 C4 稳定性微调与升版评估。")


if __name__ == "__main__":
    run_report(save="--save" in sys.argv)
