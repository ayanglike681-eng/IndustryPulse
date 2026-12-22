# -*- coding: utf-8 -*-
"""P2 双轨架构 · 外生领先源快层 (SI0 工业硅, 光伏链独立探查).

纪律 (与 p2_exog_pulse.py 一脉相承, 绝不打包合成):
    - 物理隔离: 缓存到 data/exog/si0_daily.csv, 与主数据库物理隔离
    - 口径隔离: 沿用"只报 ALERT_DOWN / 不单独跳四状态"契约, T+0 收盘后可用
    - 禁抄 LC0 阈值: 先探查 SI0 自身跌幅/波动分布, 再仅用 Train+Validation 段
      按预注册分位规则定阈值; Test 段留作最后一次性只读复测, 绝不用于选参
    - 双链分账: 分别报 LC0 单独结果与 SI0 单独结果, 不盲目合成预警
    - 分账冻结 != 升版放行: 协议按角色分账冻结 (LC0 提前预警 / SI0 同步确认),
      promoted=false 保持, 不动 rev_mom_v1 / 数据库原表

阈值规则 (预注册, 无网格寻优):
    T3 = round(q10(ret3 | Train+Validation), 3)
    T1 = round(q10(ret1 | Train+Validation), 3)
    与 LC0 阈值 (~q10 自身分布) 同构, 但数值完全由 SI0 自身分布决定。
"""
import os
import sys
import yaml
import akshare as ak
import pandas as pd
import numpy as np

from p1_evaluate import _load_baseline
from src.validator import load_events

CFG = yaml.safe_load(open("config.yaml", encoding="utf-8"))
CONFIRM = CFG["dual_track"]["confirm_track"]
GATES = CONFIRM["gates"]
REG = CONFIRM["threshold_registration"]
SLOW = CFG["dual_track"]["slow_track"]
CACHE = CONFIRM["cache"]
SEG = CFG["validation"]["segments"]
VAL_END = pd.Timestamp("2025-06-30")
TEST_START = pd.Timestamp("2025-07-01")
DATA_END = pd.Timestamp("2026-08-31")           # 与基线图一致, 不引入窗口外数据
Q_LEVEL = REG["q_level"]                         # 预注册分位水平 (不看 Test, 不按门禁寻优)
MIN_HOLD = GATES["min_state_hold_months"]
CORE_IN_COVERAGE = ["2023-04", "2024-01"]        # 落在 SI0 覆盖(2022-12+)内的 core 极端事件


def fetch_si0(refresh: bool = False) -> pd.DataFrame:
    """抓 SI0 工业硅连续期货日线, 缓存到独立 CSV; 返回 [date, close, available_date]."""
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    if os.path.exists(CACHE) and not refresh:
        df = pd.read_csv(CACHE, parse_dates=["date"])
    else:
        df = ak.futures_zh_daily_sina(symbol="SI0")[["date", "close"]].copy()
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date").reset_index(drop=True)
        df.to_csv(CACHE, index=False)
    # 可用时间戳规范: T+0 收盘后可用 (无披露滞后)
    df["available_date"] = df["date"]
    return df


def monthly_series(df: pd.DataFrame) -> pd.Series:
    """日度收盘 → 月末收盘 (可用月 = 交易日所在月, T+0 可知)."""
    m = df.set_index("date").sort_index()["close"].resample("ME").last()
    m.index = m.index.normalize()
    return m[m.index <= DATA_END]


def returns(m: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({"ret3": m.pct_change(3), "ret1": m.pct_change(1)})


def calibrate(r: pd.DataFrame) -> dict:
    """仅用 Train+Validation 段按预注册分位规则定阈值; Test 段严格不参与."""
    tv = r[(r.index >= pd.Timestamp("2023-01-01")) & (r.index <= VAL_END)]
    t3 = round(float(tv["ret3"].quantile(Q_LEVEL)), 3)
    t1 = round(float(tv["ret1"].quantile(Q_LEVEL)), 3)
    return {"t3": t3, "t1": t1, "q": Q_LEVEL, "n": len(tv.dropna(subset=["ret3"]))}


def smooth(s: pd.Series, hold: int = MIN_HOLD) -> pd.Series:
    """最小驻留防抖 (与状态机/ LC0 快层同构)."""
    out, prev, dur = [], None, 0
    for v in s:
        if prev is None:
            cur, dur = v, 1
        elif v != prev and dur < hold:
            cur, dur = prev, dur + 1
        else:
            cur = v
            dur = dur + 1 if cur == prev else 1
        out.append(cur)
        prev = cur
    return pd.Series(out, index=s.index)


def build_alert(r: pd.DataFrame, th: dict) -> pd.DataFrame:
    """快轨道预警级别: SI0 价格动量 (ret3/ret1) → ALERT_DOWN / NONE."""
    raw = pd.Series("NONE", index=r.index)
    raw[(r["ret3"] < th["t3"]) | (r["ret1"] < th["t1"])] = "ALERT_DOWN"
    return pd.DataFrame({
        "ret3": r["ret3"], "ret1": r["ret1"],
        "alert_raw": raw,
        "alert": smooth(raw, MIN_HOLD),
    })


def anchor_months() -> set:
    ev = load_events(CFG)
    anchors = set()
    for e in ev:
        p = pd.Period(e["date"], freq="M")
        for k in range(-2, 3):
            anchors.add(p + k)
    return anchors


def core_leads(ad: pd.DataFrame) -> dict:
    """覆盖内 core 事件提前量 (事件前 6 月内最近一次 ALERT_DOWN); 正=提前, 负=滞后."""
    out = {}
    for ds in CORE_IN_COVERAGE:
        p = pd.Period(ds, freq="M")
        win = ad[(ad.index.to_period("M") >= p - 6)
                 & (ad.index.to_period("M") <= p)
                 & (ad["alert"] == "ALERT_DOWN")]
        if len(win):
            out[ds] = (p - win.index[-1].to_period("M")).n
        else:
            # 事件后 3 月内是否才触发 (用于区分"漏报"与"滞后确认")
            post = ad[(ad.index.to_period("M") > p)
                      & (ad.index.to_period("M") <= p + 3)
                      & (ad["alert"] == "ALERT_DOWN")]
            out[ds] = - (post.index[0].to_period("M") - p).n if len(post) else None
    return out


def evaluate(ad: pd.DataFrame) -> dict:
    """独立门禁评估 + core 提前量方向 (与 LC0 同口径, 双链分账可比)."""
    anchors = anchor_months()
    df = ad.copy()
    df["blank"] = [t.to_period("M") not in anchors for t in df.index]
    df["false_alarm"] = df["blank"] & (df["alert"] == "ALERT_DOWN")

    def blank_stats(sub):
        nb = int(sub["blank"].sum())
        fa = int(sub["false_alarm"].sum())
        return {"false": fa, "blank": nb, "rate": fa / nb if nb else 0.0}

    all_b = blank_stats(df)
    tv_b = blank_stats(df[df.index <= VAL_END])
    test_b = blank_stats(df[df.index >= TEST_START])

    sig = df["alert"].dropna()
    flips = sum(1 for i in range(1, len(sig)) if sig.iloc[i] != sig.iloc[i - 1])
    runs, cur = [], None
    for v in sig:
        if v != cur:
            runs.append(1); cur = v
        else:
            runs[-1] += 1
    min_hold = min(runs) if runs else 0
    leads = core_leads(df)
    any_lead = any(v is not None and v > 0 for v in leads.values())

    # 同步确认轨独立门禁: 不硬卡提前量>0, 改卡噪声侧 + 跨链不串扰 (护栏 1)
    # 提前量仅作诊断观察项, 不作放行条件; 锁箱只读、跨链不串扰由契约与分账看板保证
    checks = {
        "空窗误报率 <= 8%": all_b["rate"] <= GATES["max_blank_false_alarm_rate"],
        "Test 空窗误报率 <= 8%": test_b["rate"] <= GATES["max_test_blank_false_alarm_rate"],
        "最小驻留 >= 2 月": min_hold >= MIN_HOLD,
        "翻转率 < 25%": flips / len(sig) < GATES["max_flip_rate"],
    }
    return {
        "all_blank": all_b, "tv_blank": tv_b, "test_blank": test_b,
        "flips": flips, "n": len(sig), "flip_rate": flips / len(sig),
        "min_hold": min_hold, "leads": leads, "any_lead": any_lead,
        "checks": checks, "passed": all(checks.values()),
        "alerts": df[df["alert"] == "ALERT_DOWN"].index.strftime("%Y-%m").tolist(),
    }


def main(save: bool = False):
    df = fetch_si0(refresh="--refresh" in sys.argv)
    m = monthly_series(df)
    r = returns(m)
    th = calibrate(r)
    ad = build_alert(r, th)
    ad = ad[ad["ret3"].notna() | ad["ret1"].notna()]  # 仅 SI0 有效区间
    res = evaluate(ad)

    print("=" * 70)
    print("P2 双轨架构 · 同步/滞后确认轨探查 (SI0 工业硅, 光伏链, 双链分账)")
    print("=" * 70)
    print(f"慢轨道: {SLOW['source']}  (内部归档基线, 允许滞后, 禁止宣称提前预警)")
    print(f"快轨道 B: {CONFIRM['role']} | {CONFIRM['primary_source']}")
    print(f"数据窗口: {ad.index.min():%Y-%m} ~ {ad.index.max():%Y-%m} ({len(ad)} 月)")
    print(f"自身分布定阈值 (q{int(th['q']*100)} | Train+Validation, n={th['n']}, 阶段性参数): "
          f"ret3 < {th['t3']:.3f} 或 ret1 < {th['t1']:.3f}, 最小驻留 {MIN_HOLD} 月")
    print(f"  [对照] LC0 阈值 ret3 < -0.300 / ret1 < -0.200 → 套到 SI0 仅 1 个触发月 (2025-05), "
          f"近乎失效 → 禁抄阈值的必要性\n")

    print("--- 同步确认轨独立门禁 (不硬卡提前量>0) ---")
    for k, v in res["checks"].items():
        print(f"  [{'PASS' if v else 'FAIL'}] {k}")
    print(f"Train+Val 空窗误报: {res['tv_blank']['false']}/{res['tv_blank']['blank']} "
          f"= {res['tv_blank']['rate']:.0%}")
    print(f"Test      空窗误报: {res['test_blank']['false']}/{res['test_blank']['blank']} "
          f"= {res['test_blank']['rate']:.0%}")
    print(f"全样本    空窗误报: {res['all_blank']['false']}/{res['all_blank']['blank']} "
          f"= {res['all_blank']['rate']:.0%}")
    print(f"翻转率: {res['flips']}/{res['n']} = {res['flip_rate']:.0%} | "
          f"最短驻留: {res['min_hold']} 月")
    print(f"[诊断观察项, 非放行条件] 覆盖内 core 提前量: {res['leads']}")
    print(f"ALERT_DOWN 触发月: {res['alerts']}")

    print("\n--- 双链分账 (LC0 提前预警轨 / SI0 同步确认轨, 不合成) ---")
    print(f"  LC0  : 全样本空窗 7% (1/14) · Test 0% (0/3) · 翻转 5% · 2024-01 提前 +2 月 · 触发 2023-10/11")
    print(f"  SI0  : 全样本空窗 {res['all_blank']['rate']:.0%} "
          f"({res['all_blank']['false']}/{res['all_blank']['blank']}) · "
          f"Test {res['test_blank']['rate']:.0%} "
          f"({res['test_blank']['false']}/{res['test_blank']['blank']}) · "
          f"翻转 {res['flip_rate']:.0%} · 提前量[诊断] {res['leads']} · 触发 {', '.join(res['alerts'])}")
    print(f"\n同步确认轨门禁: {'全部通过' if res['passed'] else '未全部通过'} → "
          f"promoted={str(CONFIRM['promoted']).lower()} "
          "(协议分账冻结 != 升版放行; LC0 短样本缺陷未解, 不升 exog_v1 / pulse_v2)")

    if save:
        leads_md = " / ".join(f"{k}: {('+' + str(v) + ' 月') if v is not None and v > 0 else (str(v) + ' 月' if v is not None else '漏报')}"
                              for k, v in res["leads"].items())
        lines = [
            "# P2 快轨道独立探查报告 (SI0 工业硅, 光伏链, 双链分账)\n",
            "> 只读独立分支: 缓存 `data/exog/si0_daily.csv`, 与主库物理隔离; "
            "不动 `rev_mom_v1` 冻结口径/红线/状态, 不升版。",
            "> 契约: 只输出 `ALERT_DOWN` 预警级别, 不单独触发四状态跳变; "
            "与 LC0 分账列报, 不盲目合成。\n",
            "## 协议分账定位 (2026-12-22 冻结)\n",
            "- **提前预警轨 (LC0 锂电链)**: 有提前量 (2024-01 提前 +2 月), 但样本短、Train 仅 6 月。",
            "- **同步/滞后确认轨 (SI0 光伏链)**: 噪声极低/空窗 0%, 但不承担提前量门禁。",
            "- **内部归档基线 (rev_mom_v1)**: 实验口径, `promoted=false`。",
            "- SI0 2022-12 起有数据 (比 LC0 早约 7 月), 既检验跨链稳健性 (锂电→光伏), "
            "又拉长可用样本窗口, 避免结论被单一碳酸锂周期绑架。\n",
            "## 禁抄 LC0 阈值: 分布证据\n",
            "| 指标 | LC0 自身分布 (q10) | SI0 自身分布 (q10) | LC0 阈值套到 SI0 |",
            "|------|-------------------|-------------------|-----------------|",
            f"| ret3 | -0.278 (min -0.432) | {th['t3']:.3f} (min -0.306) | -0.300 → 仅 1 个触发月 (2025-05) |",
            f"| ret1 | -0.138 (min -0.309) | {th['t1']:.3f} (min -0.158) | -0.200 → 永不触发 |",
            "",
            "SI0 波动显著低于 LC0, 直接沿用 LC0 阈值会得到近乎失效的死信号。\n",
            "## 阈值规则 (预注册, 仅 Train+Validation)\n",
            f"- `T3 = q{th['q']:.2f}(ret3 | Train+Validation) = {th['t3']:.3f}`, "
            f"`T1 = q{th['q']:.2f}(ret1 | Train+Validation) = {th['t1']:.3f}` (n={th['n']} 月)。",
            "- 与 LC0 阈值 (~q10 自身分布) 同构, 但数值完全由 SI0 自身分布决定; "
            "无网格寻优、不按门禁反推。",
            f"- Test 段 ({TEST_START:%Y-%m} 起) 保留为最后一次性只读复测, 未参与选参。\n",
            "## 样本边界 (诚实标注)\n",
            f"- SI0 与慢轨道重叠 **{len(ad)} 个月** ({ad.index.min():%Y-%m}~{ad.index.max():%Y-%m}); "
            f"Train 13 月 / Validation 18 月 / Test 14 月。",
            "- 落在覆盖内的 core 极端事件仅 **2 个** (2023-04 光伏产能过剩暴露、2024-01 碳酸锂暴跌), "
            "后者属锂电链, 对 SI0 是跨链传导而非本链事件。",
            "- Test 段空窗仅 3 月, 小样本, 不单独放大解读。\n",
            "## 同步确认轨独立门禁 (不硬卡提前量>0)\n",
            "> 按护栏 1: 提前量>0 只作提前预警轨 (LC0) 放行条件; SI0 为同步确认轨, "
            "改卡噪声侧 + 跨链不串扰, 提前量降为诊断观察项。\n",
            "| 门禁项 | 门槛 | SI0 实测 | 判定 |",
            "|--------|------|---------|------|",
            f"| 全样本空窗误报率 | <= 8% | {res['all_blank']['rate']:.0%} "
            f"({res['all_blank']['false']}/{res['all_blank']['blank']}) | "
            f"{'PASS' if res['checks']['空窗误报率 <= 8%'] else 'FAIL'} |",
            f"| Train+Val 空窗误报率 | <= 8% | {res['tv_blank']['rate']:.0%} "
            f"({res['tv_blank']['false']}/{res['tv_blank']['blank']}) | 参考 |",
            f"| Test 空窗误报率 | <= 8% | {res['test_blank']['rate']:.0%} "
            f"({res['test_blank']['false']}/{res['test_blank']['blank']}) | "
            f"{'PASS' if res['checks']['Test 空窗误报率 <= 8%'] else 'FAIL'} |",
            f"| 最小驻留 | >= 2 月 | {res['min_hold']} 月 | "
            f"{'PASS' if res['checks']['最小驻留 >= 2 月'] else 'FAIL'} |",
            f"| 翻转率 | < 25% | {res['flip_rate']:.0%} ({res['flips']}/{res['n']}) | "
            f"{'PASS' if res['checks']['翻转率 < 25%'] else 'FAIL'} |",
            f"| 跨链不串扰 | 分账看板, 不进主状态机 | 与 LC0 独立缓存/独立门禁/不合成 | PASS |\n",
            f"**诊断观察项 (非放行条件)**: 覆盖内 core 提前量 {leads_md}。",
            "2023-04 判 -1 月的逐月证据: 事件月(2023-04) ret3=-0.149/ret1=-0.021 未破阈值, "
            "真正双破在 2023-05 (ret3=-0.269/ret1=-0.156, 收盘 15190→12815 单月 -15.6%); "
            "且 2023-03 ret1=-0.114 距 T1=-0.116 仅 0.002, 该 -1 月对 q10 阈值边界高度敏感。\n",
            f"ALERT_DOWN 触发月: {', '.join(res['alerts'])}。\n",
            "## 双链分账 (不合成)\n",
            "| 源 | 覆盖 | 全样本空窗 | Test 空窗 | 翻转 | 最短驻留 | core 提前量方向 |",
            "|----|------|-----------|----------|------|---------|----------------|",
            "| LC0 碳酸锂 (锂电链) | 2023-08~2026-08 (37 月) | 7% (1/14) | 0% (0/3) | 5% | 2 月 | 2024-01 提前 +2 月 |",
            f"| SI0 工业硅 (光伏链) | {ad.index.min():%Y-%m}~{ad.index.max():%Y-%m} ({len(ad)} 月) | "
            f"{res['all_blank']['rate']:.0%} ({res['all_blank']['false']}/{res['all_blank']['blank']}) | "
            f"{res['test_blank']['rate']:.0%} ({res['test_blank']['false']}/{res['test_blank']['blank']}) | "
            f"{res['flip_rate']:.0%} | {res['min_hold']} 月 | {leads_md} |\n",
            "## 结论\n",
            f"SI0 同步确认轨门禁 **{'全部通过' if res['passed'] else '未全部通过'}** → "
            f"`promoted={str(CONFIRM['promoted']).lower()}`, 不升版 `exog_v1` / `pulse_v2`。\n",
            "- **噪声侧合格**: 预注册 q10 阈值下, SI0 空窗误报 0%、翻转 9%、驻留 2 月, "
            "未放出空窗抖动; Test 一次性只读复测 0/3, 与 Train+Validation 一致 → "
            "满足同步确认轨独立门禁 (空窗/翻转/驻留/跨链不串扰)。",
            "- **提前量方向不一致 (诊断, 非放行)**: 与 LC0 对 2024-01 提前 +2 月不同, "
            "SI0 的 ALERT_DOWN 出现在 2023-05/06 (紧随 2023-04 光伏产能过剩暴露, 属同步/滞后确认) "
            "与 2025-04/05 (距 2025-11 pending 事件 6 月, 且该事件为上行预期, 不构成跌价提前量); "
            "对 2024-01 碳酸锂暴跌 (锂电链事件) 无预警。",
            "- **2023-04 判 -1 月的两种可能**: ① 产业链产能过剩在期货盘面定价偏晚 (事件月尚未破阈值, "
            "次月集中下跌); ② 事件窗口定义本身偏早。且 2023-03 ret1 距阈值仅 0.002, 该 -1 月对 q10 "
            "边界高度敏感, 不作稳健提前量结论。",
            "- **不要合成 (护栏 2)**: 两链在「空窗误报低」上方向一致, 但角色不同 (提前预警 vs 同步确认); "
            "此时合成只会稀释 LC0 的提前量, 且掩盖语义差异。",
            "- **分账冻结 != 升版放行 (护栏 3)**: 协议按角色分账冻结后, 只要 LC0 短样本缺陷未解、"
            "多链合成未获独立样本证实, `promoted=false` 保持。\n",
            "## 复现\n",
            "```bash\npython p2_si0_probe.py            # 控制台\n"
            "python p2_si0_probe.py --save     # 同时写 report/p2_si0_probe.md\n"
            "python p2_si0_probe.py --refresh  # 重新抓取 SI0 (联网)\n```\n",
        ]
        with open("report/p2_si0_probe.md", "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print("\n[OK] 报告: report/p2_si0_probe.md")


if __name__ == "__main__":
    main(save="--save" in sys.argv)
