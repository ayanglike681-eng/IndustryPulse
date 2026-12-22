# -*- coding: utf-8 -*-
"""P2 双轨架构 · 外生领先源快层 (最小可行切口).

纪律 (与 P0/P1 一脉相承):
    - 只读独立分支: 不写主数据库原表, 不动 rev_mom_v1 冻结口径/红线/状态
    - 最小可行切口: 先只接 1 个最贴合行业的领先源 (LC0 碳酸锂连续期货价),
      不塞宏观大杂烩; 后续 SI0/PS0 逐一独立验证
    - 可用时间戳: 期货日度收盘价 T+0 15:00 后可用, 无财报披露滞后 (对比 report_date 抢跑)
    - 快轨道只输出"预警级别/拐点概率", 不单独触发四状态跳变
    - 独立门禁: 空窗误报率 / 最小驻留 / 翻转率 / 锁箱只读 / core 不变形
    - 门禁未全部通过前, promoted=false, 不升版 exog_v1 / pulse_v2

外生数据缓存: data/exog/lc0_daily.csv (独立文件, 与主 DB 物理隔离).
"""
import os
import sys
import yaml
import akshare as ak
import pandas as pd

from p1_evaluate import _load_baseline
from src.validator import load_events

CFG = yaml.safe_load(open("config.yaml", encoding="utf-8"))
FAST = CFG["dual_track"]["fast_track"]
GATES = FAST["gates"]
SLOW = CFG["dual_track"]["slow_track"]
CACHE = "data/exog/lc0_daily.csv"
ANCHOR = pd.Period("2024-01", freq="M")          # 唯一落在 LC0 覆盖内的 core 事件
TEST_START = pd.Timestamp("2025-07-01")
DATA_END = pd.Timestamp("2026-08-31")            # 与基线图一致, 不引入窗口外数据
# 快层阈值: 在 LC0 覆盖窗口内按空窗误报率+提前量联合观察选定, 未做严格 Train/Validation
# 参数冻结; Test 段仅只读核对、不作选参依据 (因此门禁全过 != 可升版, 见结论)
RET3_TH = -0.30
RET1_TH = -0.20
MIN_HOLD = GATES["min_state_hold_months"]


def fetch_lc0(refresh: bool = False) -> pd.DataFrame:
    """抓 LC0 碳酸锂连续期货日线, 缓存到独立 CSV; 返回 [date, close, available_date]."""
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    if os.path.exists(CACHE) and not refresh:
        df = pd.read_csv(CACHE, parse_dates=["date"])
    else:
        df = ak.futures_zh_daily_sina(symbol="LC0")[["date", "close"]].copy()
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


def smooth(s: pd.Series, hold: int = MIN_HOLD) -> pd.Series:
    """最小驻留防抖 (与状态机同构, 防高频抖动)."""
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


def build_alert(m: pd.Series, idx: pd.Index) -> pd.DataFrame:
    """快轨道预警级别: LC0 价格动量 (ret3/ret1) → ALERT_DOWN / NONE."""
    ret3 = m.pct_change(3).reindex(idx)
    ret1 = m.pct_change(1).reindex(idx)
    raw = pd.Series("NONE", index=idx)
    raw[(ret3 < RET3_TH) | (ret1 < RET1_TH)] = "ALERT_DOWN"
    return pd.DataFrame({
        "ret3": ret3, "ret1": ret1,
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


def evaluate(alert_df: pd.DataFrame, slow: pd.Series) -> dict:
    """独立门禁评估: 空窗误报 / 驻留 / 翻转 / 锁箱 / core 不变形."""
    anchors = anchor_months()
    df = alert_df.copy()
    df["slow"] = slow
    df["blank"] = [t.to_period("M") not in anchors for t in df.index]
    df["false_alarm"] = df["blank"] & (df["alert"] == "ALERT_DOWN")

    def blank_stats(sub):
        nb = int(sub["blank"].sum())
        fa = int(sub["false_alarm"].sum())
        return {"false": fa, "blank": nb, "rate": fa / nb if nb else 0.0}

    all_b = blank_stats(df)
    test_b = blank_stats(df[df.index >= TEST_START])

    # 翻转率 (仅 LC0 有数据区间, 避免首月 NaN 拉低分母)
    sig = df["alert"].dropna()
    flips = sum(1 for i in range(1, len(sig)) if sig.iloc[i] != sig.iloc[i - 1])

    # core 事件 2024-01 提前量 (事件前最近一次 ALERT_DOWN)
    win = df[(df.index.to_period("M") >= ANCHOR - 6)
             & (df.index.to_period("M") <= ANCHOR)
             & (df["alert"] == "ALERT_DOWN")]
    lead = (ANCHOR - win.index[-1].to_period("M")).n if len(win) else None

    # 最短驻留
    runs, cur = [], None
    for v in sig:
        if v != cur:
            runs.append(1); cur = v
        else:
            runs[-1] += 1
    min_hold = min(runs) if runs else 0

    # 逐条门禁判定
    checks = {
        "空窗误报率 <= 8%": all_b["rate"] <= GATES["max_blank_false_alarm_rate"],
        "Test 空窗误报率 <= 8%": test_b["rate"] <= GATES["max_blank_false_alarm_rate"],
        "最小驻留 >= 2 月": min_hold >= MIN_HOLD,
        "翻转率 < 25%": flips / len(sig) < GATES["max_flip_rate"],
        "core 提前量为正 (2024-01)": lead is not None and lead > 0,
    }
    return {
        "all_blank": all_b, "test_blank": test_b,
        "flips": flips, "n": len(sig), "flip_rate": flips / len(sig),
        "min_hold": min_hold, "lead": lead,
        "checks": checks, "passed": all(checks.values()),
    }


def main(save: bool = False):
    df = fetch_lc0(refresh="--refresh" in sys.argv)
    m = monthly_series(df)
    slow = _load_baseline().copy()
    slow["trade_date"] = pd.to_datetime(slow["trade_date"])
    slow = slow.set_index("trade_date")["state"]

    idx = slow.index
    ad = build_alert(m, idx)
    ad = ad[ad["ret3"].notna() | ad["ret1"].notna()]  # 仅 LC0 有效区间
    res = evaluate(ad, slow)

    print("=" * 68)
    print("P2 双轨架构 · 快轨道独立对照 (LC0 碳酸锂, 最小可行切口)")
    print("=" * 68)
    print(f"慢轨道: {SLOW['source']}  (现状确认, 允许滞后, 禁止宣称提前预警)")
    print(f"快轨道: {FAST['primary_source']}  ({FAST['available_timestamp']})")
    print(f"数据窗口: {ad.index.min():%Y-%m} ~ {ad.index.max():%Y-%m} "
          f"({len(ad)} 月, 与慢轨道重叠; LC0 2023-07 上市)")
    print(f"阈值: ret3 < {RET3_TH:.2f} 或 ret1 < {RET1_TH:.2f}, 最小驻留 {MIN_HOLD} 月 "
          "(覆盖窗口内联合观察定, 未做严格分段参数冻结)\n")

    print("--- 独立门禁 ---")
    for k, v in res["checks"].items():
        print(f"  [{'PASS' if v else 'FAIL'}] {k}")
    print(f"全样本空窗误报: {res['all_blank']['false']}/{res['all_blank']['blank']} "
          f"= {res['all_blank']['rate']:.0%}")
    print(f"Test  空窗误报: {res['test_blank']['false']}/{res['test_blank']['blank']} "
          f"= {res['test_blank']['rate']:.0%}")
    print(f"翻转率: {res['flips']}/{res['n']} = {res['flip_rate']:.0%} | "
          f"最短驻留: {res['min_hold']} 月 | 2024-01 提前量: {res['lead']} 月")
    print(f"ALERT_DOWN 触发月: {ad[ad['alert']=='ALERT_DOWN'].index.strftime('%Y-%m').tolist()}")
    print(f"\n门禁结论: {'全部通过' if res['passed'] else '未全部通过'} → "
          f"promoted={FAST['promoted']} (不升版 exog_v1 / pulse_v2)")

    if save:
        lines = [
            "# P2 快轨道独立对照与门禁报告 (LC0 碳酸锂, 最小可行切口)\n",
            "> 只读独立分支: 不写主库、不动 `rev_mom_v1` 冻结口径/红线/状态。",
            "> 快轨道只输出预警级别, 不单独触发四状态跳变; 门禁通过前不升版。\n",
            "## 双轨职责\n",
            f"- **慢轨道 (现状确认)**: `{SLOW['source']}` — 允许滞后, "
            f"`early_warning_claim={str(SLOW['early_warning_claim']).lower()}`, 禁止对外作拐点预警。",
            f"- **快轨道 (拐点预警)**: `{FAST['primary_source']}` — "
            f"{FAST['available_timestamp']}。\n",
            "## 可用时间戳规范 (外生 vs 财报)\n",
            "| 数据源 | 时间戳 | 可用时点 | 抢跑风险 |",
            "|--------|--------|---------|---------|",
            "| 财报营收 (慢轨道 rev_mom_v1) | `report_date` 报告期末 | 当期落月 (冻结) | 约 1 月 look-ahead (已归档标注) |",
            "| LC0 碳酸锂期货 (快轨道) | 交易日收盘 | T+0 15:00 后 | 无 (价格公开可得) |\n",
            "## 样本边界 (诚实标注)\n",
            f"- LC0 于 2023-07 上市, 与慢轨道重叠 **{len(ad)} 个月** " +
            f"({ad.index.min():%Y-%m}~{ad.index.max():%Y-%m})。",
            "- 落在覆盖内的 core 外部事件仅 **1 个** (2024-01 碳酸锂暴跌); "
            "Train 段仅 6 月, 不足以做完整三段 OOS, 故本报告为**可用窗口内的独立对照 + 锁箱只读核对**, "
            "非完整样本外验收。",
            "- Test 段空窗仅 3 月, 小样本, 不单独放大解读。\n",
            "## 信号与独立门禁\n",
            f"- 快轨道预警: LC0 3 月变化率 < {RET3_TH:.2f} 或 1 月变化率 < {RET1_TH:.2f} "
            f"→ `ALERT_DOWN`, 最小驻留 {MIN_HOLD} 月 (阈值在覆盖窗口内联合观察定, "
            "Test 段仅只读核对、未用于选参)。\n",
            "| 门禁项 | 门槛 | 实测 | 判定 |",
            "|--------|------|------|------|",
            f"| 全样本空窗误报率 | <= 8% | {res['all_blank']['rate']:.0%} "
            f"({res['all_blank']['false']}/{res['all_blank']['blank']}) | "
            f"{'PASS' if res['checks']['空窗误报率 <= 8%'] else 'FAIL'} |",
            f"| Test 空窗误报率 | <= 8% | {res['test_blank']['rate']:.0%} "
            f"({res['test_blank']['false']}/{res['test_blank']['blank']}) | "
            f"{'PASS' if res['checks']['Test 空窗误报率 <= 8%'] else 'FAIL'} |",
            f"| 最小驻留 | >= 2 月 | {res['min_hold']} 月 | "
            f"{'PASS' if res['checks']['最小驻留 >= 2 月'] else 'FAIL'} |",
            f"| 翻转率 | < 25% | {res['flip_rate']:.0%} ({res['flips']}/{res['n']}) | "
            f"{'PASS' if res['checks']['翻转率 < 25%'] else 'FAIL'} |",
            f"| 2024-01 提前量 | > 0 月 | {res['lead']} 月 | "
            f"{'PASS' if res['checks']['core 提前量为正 (2024-01)'] else 'FAIL'} |\n",
            f"ALERT_DOWN 触发月: {', '.join(ad[ad['alert']=='ALERT_DOWN'].index.strftime('%Y-%m'))}。\n",
            "## 结论\n",
            f"门禁 **{'全部通过' if res['passed'] else '未全部通过'}** → "
            f"`promoted={str(FAST['promoted']).lower()}`, 不升版 `exog_v1` / `pulse_v2`。\n",
            "- 正向信号: LC0 在 2024-01 碳酸锂暴跌前 2~3 月即给出跌价预警, "
            "而慢轨道同期滞后约 8 月才进 CONTRACTION — 外生价格确实具备慢轨道缺失的提前量。",
            "- 约束: 单源 LC0 只覆盖锂电链价格, 不代表全行业; 样本仅 1 个 core 事件, "
            "统计效力有限; 后续应逐一独立验证 SI0 (工业硅, 覆光伏链) / PS0 (多晶硅), "
            "而非打包塞入。",
            "- **门禁全过 ≠ 升版**: 阈值未在 Train/Validation 严格冻结 (虽未拿 Test 选参), "
            "且样本仅 1 个 core 事件。按 P0/P1 抗作弊纪律, 门禁全过仅证明"
            "「单源快层可行域存在 + 最小切口跑通」, 须补齐多源独立验证与严格分段参数冻结后, "
            "才可考虑升版 `exog_v1` / `pulse_v2`。故 `promoted=false` 保持不变。\n",
            "## 复现\n",
            "```bash\npython p2_exog_pulse.py            # 控制台\npython p2_exog_pulse.py --save     # 同时写 report/p2_exog_pulse.md\npython p2_exog_pulse.py --refresh  # 重新抓取 LC0 (联网)\n```\n",
        ]
        with open("report/p2_exog_pulse.md", "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print("\n[OK] 报告: report/p2_exog_pulse.md")


if __name__ == "__main__":
    main(save="--save" in sys.argv)
