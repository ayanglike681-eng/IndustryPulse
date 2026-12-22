#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""验证协议执行 (rev_mom_v1).

北极星: PE/VC 周期雷达 (描述现在处于什么周期), 择时收益仅作辅 KPI 附注.
输出 validation_report.md: 主 KPI(周期描述/稳定性/误报控制) + 辅 KPI(交易对照)
                            + 口径元信息 + 分段 OOS + 验收红线 + 禁区声明.
"""
import os
import sys
from pathlib import Path

import yaml
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.db import Database
from src.validator import (
    event_validation, permutation_test, strategy_backtest,
    transition_lead, misjudgment_rate, stability_metrics,
    segmented_oos, redline_verdict,
    load_events, core_events, blank_window_false_alarm,
)

import plotly.graph_objects as go


def _fmt(x, pct=False, sign=False):
    """安全格式化: None → N/A."""
    if x is None:
        return "N/A"
    if pct:
        return f"{x:.0%}"
    if sign:
        return f"{x:+.1f}"
    return f"{x:.2f}"


def main():
    cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
    val = cfg["validation"]
    os.makedirs("report", exist_ok=True)
    db = Database(cfg["data"]["db_path"])

    prices = db.load_prices()
    prices = prices.rename(columns={"date": "trade_date", "code": "symbol", "close": "close_price"})
    prices["trade_date"] = pd.to_datetime(prices["trade_date"])

    state_df = db.load_state()
    db.close()
    monthly = state_df.rename(columns={"date": "trade_date"})
    monthly["trade_date"] = pd.to_datetime(monthly["trade_date"])

    # ---- 计算全部指标 ----
    # 冻结基线 (core 事件): 红线判定与主 KPI 与 rev_mom_v1 冻结时一致, 不回改
    core = core_events(cfg)
    all_ev = load_events(cfg)
    ext = [e for e in all_ev if e.get("tier") == "extended"]
    ev = event_validation(monthly, core)
    perm = permutation_test(prices, monthly, n_perm=100)
    bt = strategy_backtest(prices, monthly)
    tl = transition_lead(monthly, core)
    mj = misjudgment_rate(monthly, core)
    st = stability_metrics(monthly, cfg)
    so = segmented_oos(monthly, cfg, core)
    rl = redline_verdict(so, mj, st, cfg)
    # 补充评估 (不参与红线): 内生指标拐点对照(同源循环) + 空窗误报记账
    ev_ext = event_validation(monthly, ext) if ext else None
    tl_ext = transition_lead(monthly, ext) if ext else None
    bw = blank_window_false_alarm(monthly, all_ev, cfg)
    hist = val["historical_baseline"]

    # ---- 控制台摘要 ----
    print("=" * 60)
    print(f"验证协议 {val['spec_version']} | 北极星: PE/VC 周期雷达")
    print("=" * 60)
    print(f"主KPI·稳定性 : 置换 p={perm['p_value']:.4f} ({'显著' if perm['significant'] else '不显著'}), "
          f"平均持续 {perm['real_state_duration']:.2f} 月, 翻转率 {st['flip_rate']:.0%}")
    print(f"主KPI·提前量 : 均值 {_fmt(tl['mean_lead'], sign=True)} 月 "
          f"(提前 {tl['n_early']} / 滞后 {tl['n_late']} / 漏报 {tl['n_miss']})")
    print(f"主KPI·误报   : CON 漏报率 {_fmt(mj['con_miss_rate'], pct=True)}, "
          f"OVH 迟滞均值 {_fmt(mj['mean_ovh_lag'])} 月")
    print(f"辅KPI·交易   : 夏普 {bt['strategy_sharpe']:.3f} vs 买入持有 {bt['buy_hold_sharpe']:.3f}, "
          f"回撤 {bt['strategy_mdd']:.1%} vs {bt['buy_hold_mdd']:.1%} (附注)")
    print(f"验收红线     : {rl['verdict']}" + (f" — {'; '.join(rl['reasons'])}" if rl["reasons"] else ""))
    print(f"口径状态     : {val['status']} (baseline_only={val.get('baseline_only')}, {val.get('external_use')})")
    if ev_ext:
        print(f"内生拐点对照 : {len(ext)} 个内生指标拐点 (同源循环, 仅自洽体检), 匹配率 {ev_ext['match_rate']:.0%}, "
              f"提前量均值 {_fmt(tl_ext['mean_lead'], sign=True)} 月 (补充评估, 不改红线)")
    print(f"空窗误报记账 : 全样本 {bw['overall']['n_blank']} 空窗月, "
          f"风险月 {bw['overall']['n_risk']} ({_fmt(bw['overall']['risk_rate'], pct=True)}), "
          f"Test 段 {bw['by_segment']['test']['n_blank']} 空窗月/{bw['by_segment']['test']['n_risk']} 风险月")

    # ---- 回测累积曲线图 (辅 KPI 附注图) ----
    aligned = bt["aligned"]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=[str(i) for i in aligned.index], y=aligned["cum_strat"],
                            name="状态切换策略", line=dict(color="#2ecc71", width=2)))
    fig.add_trace(go.Scatter(x=[str(i) for i in aligned.index], y=aligned["cum_bh"],
                            name="买入持有", line=dict(color="#888", dash="dash")))
    fig.update_layout(title="辅 KPI · 交易对照 (累计净值, 非验收指标)",
                      xaxis_title="月份", yaxis_title="净值", height=420)
    fig.write_html("report/backtest_curve.html", include_plotlyjs="cdn")
    print("\n[OK] 回测图: report/backtest_curve.html")

    # ================= 报告 =================
    L = []
    L.append("# IndustryPulse 状态机验证报告")
    L.append(f"> 口径版本 `{val['spec_version']}` · 冻结于 {val['frozen_at']} · "
             f"状态 **{val['status']}** · 北极星 = PE/VC 周期雷达 (描述周期), 择时收益仅作辅 KPI 附注。\n")

    # 0. 禁区声明
    L.append("## 0. 禁区声明 (先读)")
    L.append(f"- **归档状态**: `{val['spec_version']}` 已冻结为 **{val['status']}** 基准线, "
             f"仅用于内部诊断, **{val['external_use']}**; 触发红线不回改本版本, 改动须升版。")
    L.append("- 当前营收 momentum 口径 **不承担短期择时**, 也不承担事件精确卡点 (±2 月)。")
    L.append("- 状态机是**周期描述工具**: 回答\"现在处于什么周期\", 不回答\"何时买卖/事件何时发生\"。")
    L.append("- 交易对照指标 (夏普/回撤/事件匹配率) 为**辅 KPI**, 仅作仓位映射的代价附注, 不参与验收。\n")

    # 1. 口径元信息
    L.append("## 1. 冻结口径元信息")
    L.append("| 项 | 值 |")
    L.append("|---|---|")
    for k, v in val["frozen_rules"].items():
        L.append(f"| {k} | {v} |")
    L.append("")

    # 2. 指标字典 (分层 KPI)
    L.append("## 2. 指标字典 (分层 KPI)")
    L.append("| 层级 | 指标 | 回答的问题 | 当前实测 | 历史对照 | 作用 |")
    L.append("|------|------|-----------|---------|---------|------|")
    L.append(f"| 主·周期描述 | 状态转移提前量 | 拐点来时有没有及时提示 | 均值 {_fmt(tl['mean_lead'], sign=True)} 月 "
             f"(提前 {tl['n_early']}/滞后 {tl['n_late']}/漏报 {tl['n_miss']}) | 未记录 | 核心验收 |")
    L.append(f"| 主·稳定性 | 置换检验显著性 + 平均持续期 | 状态是不是随机噪点 | "
             f"p={perm['p_value']:.4f} ({'显著' if perm['significant'] else '不显著'}), "
             f"持续 {perm['real_state_duration']:.2f} 月 | p<0.0001, 3.66 月 | 核心验收 |")
    L.append(f"| 主·误报控制 | 单边误判率 (CON漏报/OVH迟滞) | 煎熬期/过热期有没有看错 | "
             f"CON漏报 {_fmt(mj['con_miss_rate'], pct=True)}, OVH迟滞均值 {_fmt(mj['mean_ovh_lag'])} 月 | 未记录 | 核心验收 |")
    L.append(f"| 辅·交易对照 | 夏普 | 仓位映射时代价多大 | {bt['strategy_sharpe']:.3f} vs {bt['buy_hold_sharpe']:.3f} | "
             f"{hist['sharpe']['strategy']:.3f} vs {hist['sharpe']['buy_hold']:.3f} | 仅附注 |")
    L.append(f"| 辅·交易对照 | 最大回撤 | 仓位映射时代价多大 | {bt['strategy_mdd']:.1%} vs {bt['buy_hold_mdd']:.1%} | "
             f"{hist['max_drawdown']['strategy']:.1%} vs {hist['max_drawdown']['buy_hold']:.1%} | 仅附注 |")
    L.append(f"| 辅·交易对照 | ±2月事件匹配率 | 仓位映射时代价多大 | {_fmt(ev['match_rate'], pct=True)} | "
             f"{hist['event_match_rate']:.0%} | 仅附注 |")
    L.append(f"\n> 历史对照 = `{hist['version']}`, 仅作对照行, 非验收值。\n")

    # 3. 主 KPI 明细
    L.append("## 3. 主 KPI 明细")
    L.append("### 3.1 状态转移提前量 (相对事件拐点)")
    L.append("| 事件 | 目标状态 | 首次进入 | 提前量(月) | 判定 |")
    L.append("|------|---------|---------|-----------|------|")
    for r in tl["table"]:
        lead = r["lead_months"]
        if lead is None:
            judge, shown = "漏报", "N/A"
        else:
            shown = f"{lead:+d}"
            judge = "提前" if lead > 0 else ("同步" if lead == 0 else "滞后")
        L.append(f"| {r['date']} {r['event']} | {r['target']} | {r['hit_ym']} | {shown} | {judge} |")
    L.append(f"\n均值 **{_fmt(tl['mean_lead'], sign=True)} 月** (负 = 滞后)。"
             f"提前 {tl['n_early']} / 同步 {tl['n_events'] - tl['n_early'] - tl['n_late'] - tl['n_miss']} / "
             f"滞后 {tl['n_late']} / 漏报 {tl['n_miss']}。\n")

    L.append("### 3.2 稳定性 (置换检验 + 半马尔可夫持续期)")
    L.append(f"- 置换检验: p = {perm['p_value']:.4f} → "
             f"{'显著 (真实 CSAD 非随机)' if perm['significant'] else '不显著'}；"
             f"真实 CSAD regime {perm['real_csad_regime_dur']:.2f} 月 vs 随机 "
             f"{perm['perm_mean_duration']:.2f}±{perm['perm_std_duration']:.2f} 月 ({perm['n_perm']} 次)")
    L.append(f"- 状态持续期 (半马尔可夫): 平均 {st['mean_regime']:.2f} 月, "
             f"最长 {st['max_regime']} 月, 最短 {st['min_regime']} 月, "
             f"状态切换 {st['flips']} 次 / {st['n_months']} 月 (翻转率 {st['flip_rate']:.0%})\n")

    L.append("### 3.3 单边误判率 (CONTRACTION 漏报 / OVERHEAT 迟滞)")
    L.append("| 事件 | 判定 | OVH 迟滞(月) |")
    L.append("|------|------|-------------|")
    for r in mj["table"]:
        L.append(f"| {r['date']} {r['event']} | {'CON 漏报' if r['con_missed'] else 'CON 命中'} | {r['ovh_lag_months']} |")
    L.append(f"\nCON 漏报率 **{_fmt(mj['con_miss_rate'], pct=True)}** ({mj['n_con_missed']}/{mj['n_events']}), "
             f"OVH 迟滞均值 {_fmt(mj['mean_ovh_lag'])} 月, 最长 {_fmt(mj['max_ovh_lag'])} 月。\n")

    # 4. 分段 OOS
    L.append("## 4. 严格分段 OOS (锁箱只跑一次)")
    L.append("| 段 | 区间 | 角色 | 样本量(月) | 状态切换 | 最长滞后(月) | 结论状态 |")
    L.append("|----|------|------|-----------|---------|-------------|---------|")
    for r in so["table"]:
        L.append(f"| {r['segment']} | {r['window']} | {r['role']} | {r['n_months']} | {r['flips']} | "
                 f"{_fmt(r['max_lag_months'])} | {r['status']} |")
    L.append("\n> 规则: 严禁全样本调参。阈值/窗口只在 validation 段对比并记录改动原因; "
             "test 段为锁箱, 本报告为首次只读运行, 之后不得回头改口径。\n")

    # 5. 验收红线
    L.append("## 5. 验收红线")
    L.append(f"**判定结果: {rl['verdict']}**")
    L.append(f"- 连续 CON 漏报: {rl['max_consecutive_miss']} 次 (阈值 ≥ {val['redlines']['max_consecutive_miss']} 触发)")
    L.append(f"- 锁箱段翻转率: {_fmt(next((r['flip_rate'] for r in so['table'] if r['segment'] == 'test'), None), pct=True)} "
             f"(阈值 > {val['redlines']['max_flip_rate']:.0%} 触发)")
    L.append(f"- 最短 regime: {st['min_regime']} 月 (阈值 < {val['redlines']['min_regime_months']} 月触发)")
    if rl["reasons"]:
        L.append("\n触发原因:")
        for reason in rl["reasons"]:
            L.append(f"- ⚠ {reason}")
        L.append(f"\n→ 冻结为 **{val['status']}** 基准线, 不回改 `{val['spec_version']}`; "
                 f"{val['external_use']}。")
    else:
        L.append("\n→ 未触发红线, 可标记为**决策口径**。")
    L.append("\n**退出实验口径的准入条件** (须在新版本上同时满足):")
    for i, c in enumerate(val.get("exit_criteria", []), 1):
        L.append(f"{i}. {c}")
    L.append("")

    # 6. 辅 KPI (交易对照, 附注)
    L.append("## 6. 辅 KPI · 交易对照 (仅附注, 不参与验收)")
    L.append("| 指标 | 状态切换策略 | 买入持有 |")
    L.append("|------|------------|---------|")
    L.append(f"| 夏普 | {bt['strategy_sharpe']:.3f} | {bt['buy_hold_sharpe']:.3f} |")
    L.append(f"| 累计收益 | {bt['strategy_return']:.1%} | {bt['buy_hold_return']:.1%} |")
    L.append(f"| 最大回撤 | {bt['strategy_mdd']:.1%} | {bt['buy_hold_mdd']:.1%} |")
    L.append(f"\n策略规则: EXPANSION/OVERHEAT 持有行业等权, CONTRACTION/BOTTOMING 空仓; "
             f"{bt['n_months']} 个月。当前策略{'跑赢' if bt['outperforms'] else '未跑赢'}买入持有, "
             f"但此项**不参与北极星验收**。\n")

    # 7. 内生指标拐点对照 (同源循环, 补充, 不改红线)
    if ev_ext is not None:
        L.append("## 7. 内生指标拐点对照 (同源循环, 不参与红线)")
        L.append("> **定位声明**: 以下 `extended` 4 个锚点 (营收增速转负/转正/加速、CSAD+信用双紧) "
                 "均从**项目自身财务/信用数据**中挑出, 而营收增速、CSAD、信用利差 φ 本身即状态机输入维度。"
                 "用同源指标验证同源驱动的状态机存在**同源循环 (circular)** 风险: "
                 "它检验的是模型与自身输入的自洽性, **不等同于独立外部事件验证**。"
                 "故统一称\"内生指标拐点对照\", 匹配率与提前量仅作**内部自洽体检**, 不参与红线、不作对外结论。\n")
        L.append("> 扩充评估集 ≠ 改状态机口径。`core` 极端事件仍用于红线判定 (与冻结基线一致); "
                 "以下仅作补充观察, 尤其补齐 Test 段。\n")
        L.append("| 时点 | 内生指标拐点 | 预期 | 窗口内状态 | 判定 |")
        L.append("|------|-------------|------|-----------|------|")
        for r in ev_ext["table"].itertuples():
            L.append(f"| {r.date} | {r.event} | {r.expected} | {r.nearby} | {r.verdict} |")
        L.append(f"\n内生拐点对照匹配率 **{_fmt(ev_ext['match_rate'], pct=True)}** "
                 f"({ev_ext['n_match']}/{len(ext)}), 转移提前量均值 "
                 f"**{_fmt(tl_ext['mean_lead'], sign=True)} 月** "
                 f"(提前 {tl_ext['n_early']}/滞后 {tl_ext['n_late']}/漏报 {tl_ext['n_miss']})。")
        L.append("\n> 观察 (自洽性层面): 对渐变型内生拐点的刻画优于单一极端事件卡点, "
                 "但此为同源自洽体检, 不改变第 5 节实验口径判定, 也不作为独立外部验证证据; "
                 "独立外部评估仍以 `core` 为准。方法论注脚详见 `docs/VALIDATION.md`「P1 前置方法论注脚」。\n")

    # 8. 空窗误报记账
    L.append("## 8. 空窗误报记账 (无事件期单独记账)")
    L.append(f"> 定义: 不在任何有效锚点 ±{bw['window_months']} 月覆盖内的月份为空窗; "
             f"空窗内出现 `{bw['risk_state']}` 计为空窗风险月。避免无事件期成为评估盲区 (尤其 Test 段)。\n")
    L.append("| 范围 | 空窗月数 | 风险月数 | 风险率 | 空窗切换次数 | 切换率 |")
    L.append("|------|---------|---------|-------|-------------|-------|")
    o = bw["overall"]
    L.append(f"| 全样本 | {o['n_blank']} | {o['n_risk']} | {_fmt(o['risk_rate'], pct=True)} | "
             f"{o['flips']} | {_fmt(o['flip_rate'], pct=True)} |")
    for name, s in bw["by_segment"].items():
        L.append(f"| {name} | {s['n_blank']} | {s['n_risk']} | {_fmt(s['risk_rate'], pct=True)} | "
                 f"{s['flips']} | {_fmt(s['flip_rate'], pct=True)} |")
    L.append(f"\n> 有效锚点 {bw['n_anchors']} 个 (core + extended, 排除 PENDING)。\n")
    _t = bw["by_segment"]["test"]
    L.append(f"> **P1 口径对齐注脚**: Test 段 {_t['n_blank']} 个空窗月 / {_t['n_risk']} 次风险误报是正向信号, "
             "但样本量仍小, 不宜单独放大解读。P1 调状态机阻尼 (降滞后) 时, 须把\"空窗期不误报\"与\"拐点期不迟滞\""
             "放在**同一张对照表**里并列评估 — 每个候选版本同时报告转移提前量 (主 KPI·周期描述) "
             "与空窗风险率/空窗切换率 (本节), 防止为降滞后放宽阈值而把空窗抖动放出来。"
             "此为 P1 验收纪律, 不回改 `rev_mom_v1` 冻结参数或红线阈值 (改进须升版)。\n")

    with open("report/validation_report.md", "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print("\n[OK] 验证报告: report/validation_report.md")


if __name__ == "__main__":
    main()
