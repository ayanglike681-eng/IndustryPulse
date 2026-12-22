# -*- coding: utf-8 -*-
"""P1 候选版验收矩阵 (放行前必过, 与 rev_mom_v1 基线同框).

用法 (在 Validation 段跑完候选后):
    from p1_evaluate import evaluate_candidate
    evaluate_candidate(cand_monthly, name="快层预警 v2-alpha")

cand_monthly 需含列: trade_date, state (可选 csad/phi/health_score);
年份月份索引与基线一致。本脚本只读基线、不动主引擎、不写库。

输出三侧并列对比表 (对应 docs/VALIDATION.md「P1 前置方法论注脚」):
  拐点侧: 转移提前量均值 / CON 漏报率 / OVH 迟滞月数      (core 外部事件)
  空窗侧: 全样本与 Test 段空窗风险率 / 切换率 / 最短 regime  (空窗不误报)
  独立性侧: core 外部事件表现不变形, extended 仅内生自洽体检
"""
import yaml
import pandas as pd

from src.db import Database
from src.validator import (
    core_events, load_events, event_validation, transition_lead,
    misjudgment_rate, stability_metrics, blank_window_false_alarm,
)

cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
CORE = core_events(cfg)
EXT = [e for e in load_events(cfg) if e["tier"] == "extended"]


def _load_baseline() -> pd.DataFrame:
    db = Database(cfg["data"]["db_path"])
    m = db.load_state().rename(columns={"date": "trade_date"})
    db.close()
    m["trade_date"] = pd.to_datetime(m["trade_date"])
    return m


def _metrics(monthly: pd.DataFrame, cfg: dict) -> dict:
    """对一份月度状态序列算全部门槛指标 (core 为准, extended 仅自洽体检)."""
    tl = transition_lead(monthly, CORE)
    mj = misjudgment_rate(monthly, CORE)
    st = stability_metrics(monthly, cfg)
    bw = blank_window_false_alarm(monthly, CORE + EXT, cfg)
    ev_core = event_validation(monthly, CORE)
    ev_ext = event_validation(monthly, EXT)
    return {
        # 拐点侧
        "lead_mean": tl["mean_lead"],
        "con_miss_rate": mj["con_miss_rate"],
        "ovh_lag": mj["mean_ovh_lag"],
        # 空窗侧
        "blank_risk_all": bw["overall"]["risk_rate"],
        "blank_risk_test": bw["by_segment"]["test"]["risk_rate"],
        "flip_rate": st["flip_rate"],
        "min_regime": st["min_regime"],
        # 独立性侧
        "core_match": ev_core["match_rate"],
        "ext_match": ev_ext["match_rate"],
    }


def _fmt(v, pct=False, sign=False):
    if v is None:
        return "—"
    if pct:
        return f"{v:.0%}"
    if sign:
        return f"{v:+.1f}"
    return f"{v:.1f}" if isinstance(v, float) else str(v)


def evaluate_candidate(cand_monthly: pd.DataFrame, name: str = "候选",
                       out_path: str = None, test_blank_cap: float = None) -> str:
    """输出候选 vs rev_mom_v1 基线的三侧并列对比表; 返回 Markdown 文本.

    test_blank_cap: Test 段空窗风险硬上限; None=取基线 Test 段空窗风险 (默认 0%),
                    也可显式设明确上限 (如 0.08 对应 0%~8% 区间)。
    """
    cap = test_blank_cap
    base = _load_baseline()
    cand = cand_monthly.copy()
    cand["trade_date"] = pd.to_datetime(cand["trade_date"])
    b = _metrics(base, cfg)
    c = _metrics(cand, cfg)

    L = [f"# P1 候选版验收矩阵 — {name} vs rev_mom_v1 (基线)", ""]
    L.append("> 纪律: 拐点侧/空窗侧须放同一张表并列看; 候选只在 Validation 段调参, "
             "Test 段锁箱只读; `rev_mom_v1` 冻结口径与红线判定不动。")
    L.append("> `extended` 锚点与状态机输入同源, 仅作**内生自洽体检**, 非独立外部验证; "
             "独立性侧以 `core` 外部事件为准。\n")

    L.append("| 侧 | 指标 | rev_mom_v1 基线 | " + name + " | 通过方向 |")
    L.append("|----|------|----------------|---------|---------|")
    rows = [
        ("拐点侧", "转移提前量均值 (月)", _fmt(b["lead_mean"], sign=True),
         _fmt(c["lead_mean"], sign=True), "越接近 0 / 转正 (≥0 佳)"),
        ("拐点侧", "CON 漏报率 (core)", _fmt(b["con_miss_rate"], pct=True),
         _fmt(c["con_miss_rate"], pct=True), "< 50% 且无连续漏报"),
        ("拐点侧", "OVH 迟滞均值 (月)", _fmt(b["ovh_lag"]),
         _fmt(c["ovh_lag"]), "越小越好"),
        ("空窗侧", "全样本空窗风险率", _fmt(b["blank_risk_all"], pct=True),
         _fmt(c["blank_risk_all"], pct=True), "不高于基线 (防放宽阈值放抖动)"),
        ("空窗侧", "Test 段空窗风险率", _fmt(b["blank_risk_test"], pct=True),
         _fmt(c["blank_risk_test"], pct=True), "硬约束 ≤ 基线/明确上限"),
        ("空窗侧", "状态切换率 / 翻转率", _fmt(b["flip_rate"], pct=True),
         _fmt(c["flip_rate"], pct=True), "≤ 25% 红线"),
        ("空窗侧", "最短 regime 持续 (月)", _fmt(b["min_regime"]),
         _fmt(c["min_regime"]), "≥ 3 月红线"),
        ("独立性侧", "core 外部事件匹配率", _fmt(b["core_match"], pct=True),
         _fmt(c["core_match"], pct=True), "不变形 (independent)"),
        ("独立性侧", "extended 内生自洽体检", _fmt(b["ext_match"], pct=True),
         _fmt(c["ext_match"], pct=True), "仅参考, 不作验收/放行依据"),
    ]
    for side, metric, bv, cv, rule in rows:
        L.append(f"| {side} | {metric} | {bv} | {cv} | {rule} |")

    # 放行结论: 仅提示是否同时满足拐点改善与空窗不劣化, 不替用户定稿升版
    identical = all(b[k] == c[k] for k in b)
    if identical:
        L.append("")
        L.append("> 基线自检: 候选与 rev_mom_v1 全列一致, 无变化 (仅验证矩阵计算无偏差)。")
        text = "\n".join(L)
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(text + "\n")
        print(text)
        return text
    # 硬约束淘汰门槛 (放行前必过, 任一不满足即淘汰)
    _cap = b["blank_risk_test"] if cap is None else cap
    H1 = c["flip_rate"] < cfg["validation"]["redlines"]["max_flip_rate"]  # 严格 <25%
    H2 = c["min_regime"] >= cfg["validation"]["redlines"]["min_regime_months"]  # ≥3
    H3 = (c["blank_risk_test"] is not None and c["blank_risk_test"] <= _cap)
    L.append("")
    L.append("### 硬约束淘汰判定 (任一 FAIL 即淘汰, 不进入升版评估)")
    L.append(f"- H1 全样本翻转率 < 25%: {_fmt(c['flip_rate'], pct=True)} → "
             f"{'PASS' if H1 else 'FAIL'}")
    L.append(f"- H2 最短 regime ≥ 3 月: {c['min_regime']} → "
             f"{'PASS' if H2 else 'FAIL'}")
    L.append(f"- H3 Test 段空窗风险 ≤ {_fmt(_cap, pct=True)}"
             f" ({'基线' if cap is None else '明确上限'}): "
             f"{_fmt(c['blank_risk_test'], pct=True)} → {'PASS' if H3 else 'FAIL'}")
    if H1 and H2 and H3:
        L.append("\n> **硬约束全过 — 进入候选池** (拐点收益见上表; 仍须在 rev_mom_v2 "
                 "上重跑锁箱, 不得回改 rev_mom_v1)。")
    else:
        L.append("\n> **淘汰** — 硬约束未全过, 不得放行升版, 继续在 Validation 段调试。")
    # 拐点收益观察 (不参与淘汰, 用于候选排序)
    gain = {
        "CON漏报": f"{_fmt(b['con_miss_rate'], pct=True)}→{_fmt(c['con_miss_rate'], pct=True)}",
        "提前量": f"{_fmt(b['lead_mean'], sign=True)}→{_fmt(c['lead_mean'], sign=True)}",
        "OVH迟滞": f"{_fmt(b['ovh_lag'])}→{_fmt(c['ovh_lag'])}",
        "全样本空窗风险": f"{_fmt(b['blank_risk_all'], pct=True)}→{_fmt(c['blank_risk_all'], pct=True)}",
    }
    L.append("> 拐点/空窗收益观察 (仅排序): " + " · ".join(f"{k} {v}" for k, v in gain.items()))

    text = "\n".join(L)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)
    return text


if __name__ == "__main__":
    # 自检: 基线对基线应全列一致, 验证矩阵无计算偏差
    evaluate_candidate(_load_baseline(), name="基线自检")
