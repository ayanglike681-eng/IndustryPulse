# -*- coding: utf-8 -*-
"""Day 3 · 预设扰动 + 同构翻转抗抖记录 + Day 4 机械判定 (不扫参, 不救 I0).

严格执行 DAY3_PREREGISTRATION.md 写死的扰动清单:
    扰动 A: 分位档位 ±5% (基线单月硬切 q05/q10/q15; 候选区间确认 q15/q20/q25 ×2月)
    扰动 B: 窗口 ±1 月 (候选 q20 连续 1/2/3 月)
    同构翻转: 固定 q20 档, 单月硬切 (N=1) vs 区间确认 (N=2) 抗抖对照
    锚点 s_q10 / 锚点列表 / 驻留 hold=2 / 分段 48-18-14 全部沿用 Day 2, 不重算
    只放开预注册指定的自由度; 不做网格扫参, 不按 Test 反推参数。
"""
import os
import sys
import yaml
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import day2_evaluate as D                         # 复用 Day 2 全部原语
from p2_exog_pulse import smooth

REPORT = os.path.join(HERE, "report")
CFG = yaml.safe_load(open(os.path.join(ROOT, "config.yaml"), encoding="utf-8"))
BLANK_TH = CFG["dual_track"]["fast_track"]["gates"]["max_blank_false_alarm_rate"]   # 0.08
FLIP_TH = CFG["dual_track"]["fast_track"]["gates"]["max_flip_rate"]                 # 0.25
HOLD = D.HOLD                                     # 2

# 预注册扰动档位 (写死, 不扫参)
Q_BASELINE = [0.05, 0.10, 0.15]                   # 基线·单月硬切, 基准 q10
Q_CANDIDATE = [0.15, 0.20, 0.25]                  # 候选·区间确认, 基准 q20
N_WINDOWS = [1, 2, 3]                             # 候选·q20 连续 N 月, 基准 N=2


def qval(ret3, level):
    """仅 Train+Val 生成指定分位水平的分位值; Test 不参与."""
    tv = ret3[(ret3.index.to_period("M") >= pd.Period("2020-01", "M"))
              & (ret3.index.to_period("M") <= D.VAL_END)].dropna()
    return float(tv.quantile(level)), len(tv)


def alerts_param(ret3, q, n_months):
    """单变量触发形态: 连续 n_months 月 ret3 <= q, 再经快轨同构驻留平滑."""
    idx = ret3.index
    weak = (ret3 <= q)
    raw = pd.Series("NONE", index=idx)
    cond = weak.copy()
    for k in range(1, n_months):
        cond = cond & weak.shift(k).fillna(False)
    raw[cond] = "ALERT_DOWN"
    return smooth(raw, HOLD)


def margin(ret3, q):
    """Train+Val 边界余量: 距 q 最近欠冲 (<=0, 越接近 0 越脆弱)."""
    tv = ret3[(ret3.index.to_period("M") >= pd.Period("2020-01", "M"))
              & (ret3.index.to_period("M") <= D.VAL_END)].dropna()
    near = tv[tv <= q]
    return float((near - q).max()) if len(near) else None


def run_chain(code):
    fut_file, spot_file, name = D.CHAINS[code]
    m, ret3, sret3 = D.load_chain(fut_file, spot_file)
    th = D.thresholds_tv(ret3, sret3)
    anchors = D.anchors_from_spot(sret3, th["s_q10"])     # 沿用 Day 2 锚点, 不重算

    # 扰动 A
    pert_a = []
    for lv in Q_BASELINE:
        q, n = qval(ret3, lv)
        al = alerts_param(ret3, q, 1)
        pert_a.append({"group": "基线·单月硬切", "level": lv, "q": q, "n_months": 1,
                       "margin": margin(ret3, q), "res": D.evaluate_variant(al, ret3, anchors)})
    for lv in Q_CANDIDATE:
        q, n = qval(ret3, lv)
        al = alerts_param(ret3, q, 2)
        pert_a.append({"group": "候选·区间确认", "level": lv, "q": q, "n_months": 2,
                       "margin": margin(ret3, q), "res": D.evaluate_variant(al, ret3, anchors)})

    # 扰动 B
    q20, _ = qval(ret3, 0.20)
    pert_b = []
    for nm in N_WINDOWS:
        al = alerts_param(ret3, q20, nm)
        pert_b.append({"n_months": nm, "q": q20,
                       "res": D.evaluate_variant(al, ret3, anchors)})

    # 同构翻转: 固定 q20, 单月硬切 (N=1) vs 区间确认 (N=2), 复用 B 的两档
    flip = {"single": pert_b[0]["res"], "interval": pert_b[1]["res"]}

    return {"code": code, "name": name, "th": th, "anchors": anchors,
            "pert_a": pert_a, "pert_b": pert_b, "flip": flip}


def blank_break(item):
    r = item["res"]
    return r["all_blank"]["rate"] > BLANK_TH or r["test_blank"]["rate"] > BLANK_TH


def verdict(out):
    """按 DAY3_PREREGISTRATION.md 第 5 节机械判定 (不主观解释)."""
    rb = out["RB0"]
    base_miss = 0.25                              # Day 2 基准 (1/4)
    reasons = ["I0 已在 Day 2 失守 (漏报 100%、空窗 11% > 8% 红线) → 整体方法论可迁移性不成立"]

    # 条件 2: RB0 扰动 A 任一档空窗破 8%
    a_break = [x for x in rb["pert_a"] if blank_break(x)]
    if a_break:
        reasons.append("RB0 扰动 A 空窗破 8%: " + "; ".join(
            f"{x['group']} q{int(x['level']*100):02d} "
            f"全样本 {x['res']['all_blank']['false']}/{x['res']['all_blank']['blank']}="
            f"{x['res']['all_blank']['rate']:.0%}, Test {x['res']['test_blank']['false']}/{x['res']['test_blank']['blank']}"
            for x in a_break))

    # 条件 3: RB0 扰动 A/B 结论翻转
    flips = []
    for tag, item in ([(f"A·{x['group']} q{int(x['level']*100):02d}", x) for x in rb["pert_a"]]
                      + [(f"B·N={x['n_months']}月", x) for x in rb["pert_b"]]):
        r = item["res"]
        if r["miss_rate"] >= base_miss + 0.25:    # 恶化 >= 1 个锚点 (>=50%)
            flips.append(f"{tag} 漏报 {r['miss_rate']:.0%} ({r['misses']}/{r['n_anchors']})")
        has_nonneg = any(v >= 0 for v in r["leads"])
        if not has_nonneg:                        # 全部负滞后或全部漏报
            flips.append(f"{tag} 提前量集合 {r['leads'] or '漏报'} → 无非负提前")
    if flips:
        reasons.append("RB0 结论翻转: " + "; ".join(flips))

    # RB0 单链噪声侧备注 (不改变整体判定)
    rb_noise_ok = (not a_break) and (not flips) and all(
        x["res"]["flip_rate"] < FLIP_TH and x["res"]["min_hold"] >= HOLD for x in rb["pert_a"])
    return {"passed": False, "reasons": reasons, "rb_noise_ok": rb_noise_ok,
            "a_break": a_break, "flips": flips}


def fmt_lead(r):
    return ", ".join(f"{x:+d}" for x in r["leads"]) or "无"


def report_md(out, vd):
    L = ["# Day 3 · 预设扰动 + 同构翻转抗抖记录 (RB0 / I0 分账独立)\n",
         "> 扰动清单与 Day 4 判定口径写死在开工前, 见 `DAY3_PREREGISTRATION.md`; **零扫参、不救 I0、Test 锁箱只读**。",
         "> 锚点 s_q10 / 锚点列表 / 驻留 hold=2 / 分段 48-18-14 全部沿用 Day 2, 扰动只动预注册指定自由度。",
         "> 拐点锚点为 100ppi 现货价派生的结构性价格拐点代理, **非独立外生事件**。",
         "> `promoted=false`, 与锂电唤醒条件解耦, 不合成、不塞基差。\n"]

    for code in ["RB0", "I0"]:
        o = out[code]; th = o["th"]
        L += [f"## {code} {o['name']} ({'主干' if code == 'RB0' else '辅线'})\n",
              f"- 沿用 Day 2 阈值: q10={th['q10']:.4f}, q20={th['q20']:.4f}; 锚点线 s_q10={th['s_q10']:.4f} (n={th['tv_s_n']})",
              f"- 结构性拐点锚点 ({len(o['anchors'])} 个, 固定): "
              f"{', '.join(str(p) for p in o['anchors']) or '无'}\n",
              "### 扰动 A · 分位档位 ±5%\n",
              "| 规则族 | 分位 | 阈值 | 边界余量 | 提前量(月) | 漏报 | 全样本空窗 | Test 空窗 | 翻转 | 驻留 |",
              "|--------|------|------|---------|-----------|------|-----------|----------|------|------|"]
        for x in o["pert_a"]:
            r = x["res"]
            L.append(f"| {x['group']} | q{int(x['level']*100):02d}"
                     f"{' (基准)' if x['level'] in (0.10, 0.20) else ''} | {x['q']:.4f} | "
                     f"{x['margin']:+.4f} | {fmt_lead(r)} | {r['miss_rate']:.0%} ({r['misses']}/{r['n_anchors']}) | "
                     f"{r['all_blank']['rate']:.0%} ({r['all_blank']['false']}/{r['all_blank']['blank']}) | "
                     f"{r['test_blank']['rate']:.0%} ({r['test_blank']['false']}/{r['test_blank']['blank']}) | "
                     f"{r['flip_rate']:.0%} ({r['flips']}/{r['n']}) | {r['min_hold']} 月 |")
        L += ["", "### 扰动 B · 窗口 ±1 月 (固定 q20)\n",
              "| 连续 N 月 | 提前量(月) | 漏报 | 全样本空窗 | Test 空窗 | 翻转 | 驻留 |",
              "|----------|-----------|------|-----------|----------|------|------|"]
        for x in o["pert_b"]:
            r = x["res"]
            L.append(f"| {x['n_months']} 月{' (基准)' if x['n_months'] == 2 else ''} | {fmt_lead(r)} | "
                     f"{r['miss_rate']:.0%} ({r['misses']}/{r['n_anchors']}) | "
                     f"{r['all_blank']['rate']:.0%} ({r['all_blank']['false']}/{r['all_blank']['blank']}) | "
                     f"{r['test_blank']['rate']:.0%} ({r['test_blank']['false']}/{r['test_blank']['blank']}) | "
                     f"{r['flip_rate']:.0%} ({r['flips']}/{r['n']}) | {r['min_hold']} 月 |")
        f = o["flip"]["single"]; g = o["flip"]["interval"]
        L += ["", "### 同构翻转 · 抗抖对照 (固定 q20: 单月硬切 vs 区间确认)\n",
              "| 对照 | 触发形态 | 空窗误报 | 翻转率 | 最短驻留 | ALERT 段数 |",
              "|------|---------|---------|--------|---------|-----------|"]
        for lbl, r in [("收紧侧 (单月硬切)", f), ("基准侧 (区间确认)", g)]:
            # ALERT 段数按触发月连续段计
            segs = 0; prev = None
            for ym in r["alerts"]:
                p = pd.Period(ym, "M")
                if prev is None or (p - prev).n > 1:
                    segs += 1
                prev = p
            L.append(f"| {lbl} | {'ret3 <= q20 单月' if lbl.startswith('收紧') else 'ret3 <= q20 连续 2 月'} | "
                     f"{r['all_blank']['rate']:.0%} ({r['all_blank']['false']}/{r['all_blank']['blank']}) | "
                     f"{r['flip_rate']:.0%} ({r['flips']}/{r['n']}) | {r['min_hold']} 月 | {segs} |")
        L.append("")

    L += ["## Day 4 机械判定 (按 `DAY3_PREREGISTRATION.md` 第 5 节, 不事后改口径)\n",
          f"- **整体判定: {'通过 (升格「方法论可迁移」)' if vd['passed'] else '未过 → 归档, 停止扩行业'}**",
          f"- RB0 单链噪声侧全部预设扰动守住红线且无结论翻转: **{'是' if vd['rb_noise_ok'] else '否'}** (仅审计备注, 不改变整体判定)",
          "- 触发「未过」的依据 (满足任一即未过):"]
    for r in vd["reasons"]:
        L.append(f"  - {r}")
    L += ["",
          "- **不变护栏**: `promoted=false`、不升 `exog_v1`/`pulse_v2`、不解锁锂电唤醒条件、不改 `rev_mom_v1` 冻结规则与 SQLite 四表、不扩行业、不把基差/双品种合成塞进主状态机。",
          "- **结论语义**: 本次仅验证「区间确认能否绕开单月硬切边界脆弱性」; 因 I0 结构性错位失守 + 锚点为同源价格代理, 整体方法论可迁移性不成立, 按归档处理, 停止扩行业。"]
    return "\n".join(L) + "\n"


def main(save=False):
    out = {code: run_chain(code) for code in D.CHAINS}
    vd = verdict(out)
    for code in ["RB0", "I0"]:
        o = out[code]
        print(f"=== {code} {o['name']} | 锚点 {len(o['anchors'])} 个 (固定) ===")
        print("  [扰动 A · 分位 ±5%]")
        for x in o["pert_a"]:
            r = x["res"]
            print(f"    {x['group']} q{int(x['level']*100):02d} q={x['q']:+.4f} 余量{x['margin']:+.4f} "
                  f"提前量{[f'{v:+d}' for v in r['leads']]} 漏报{r['miss_rate']:.0%} "
                  f"空窗{r['all_blank']['false']}/{r['all_blank']['blank']}={r['all_blank']['rate']:.0%} "
                  f"Test{r['test_blank']['false']}/{r['test_blank']['blank']} 翻转{r['flip_rate']:.0%} 驻留{r['min_hold']}月")
        print("  [扰动 B · 窗口 ±1 月 (q20)]")
        for x in o["pert_b"]:
            r = x["res"]
            print(f"    N={x['n_months']} 提前量{[f'{v:+d}' for v in r['leads']]} 漏报{r['miss_rate']:.0%} "
                  f"空窗{r['all_blank']['rate']:.0%} Test{r['test_blank']['false']}/{r['test_blank']['blank']} "
                  f"翻转{r['flip_rate']:.0%}")
        f, g = o["flip"]["single"], o["flip"]["interval"]
        print(f"  [同构翻转] q20单月: 空窗{f['all_blank']['rate']:.0%}/翻转{f['flip_rate']:.0%} | "
              f"q20连续2月: 空窗{g['all_blank']['rate']:.0%}/翻转{g['flip_rate']:.0%}")
    print("\n=== Day 4 机械判定 ===")
    print(f"  整体: {'通过' if vd['passed'] else '未过 → 归档, 停止扩行业'} | RB0 噪声侧稳健: {vd['rb_noise_ok']}")
    for r in vd["reasons"]:
        print("  -", r)
    if save:
        os.makedirs(REPORT, exist_ok=True)
        with open(os.path.join(REPORT, "day3_sensitivity.md"), "w", encoding="utf-8") as fp:
            fp.write(report_md(out, vd))
        print("\n已写出 experiments/migration_rb/report/day3_sensitivity.md")
    return out, vd


if __name__ == "__main__":
    main(save="--save" in sys.argv)
