# -*- coding: utf-8 -*-
"""Day 2 · 预注册对照评估 (不扫参, Test 只读复测, RB0/I0 分账独立).

严格执行 DAY2_PREREGISTRATION.md 写死的单条候选 vs 单月硬切基线:
    - 分位阈值仅由 Train+Val (66 月) 的 ret3 分布生成
    - Test (14 月) 在规则与阈值锁定后一次性只读复测
    - 驻留平滑与 p2_exog_pulse.smooth 同构 (hold=2)
    - 拐点锚点为 100ppi 现货价派生的结构性价格拐点代理 (非独立外生事件)
    - 不做任何阈值网格扫参; ±5% 分位 / ±1 月窗口扰动留给 Day 3
"""
import os
import sys
import yaml
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
from p2_exog_pulse import smooth                      # 与快轨完全同构的驻留平滑

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
REPORT = os.path.join(HERE, "report")
CFG = yaml.safe_load(open(os.path.join(ROOT, "config.yaml"), encoding="utf-8"))
WIN = CFG["validation"]["blank_window"]["window_months"]     # 2
GATES = CFG["dual_track"]["fast_track"]["gates"]

TRAIN_END = pd.Period("2023-12", "M")
VAL_END = pd.Period("2025-06", "M")
TEST_START = pd.Timestamp("2025-07-01")
HOLD = CFG["dual_track"]["fast_track"]["gates"]["min_state_hold_months"]   # 2
BLANK_TH = GATES["max_blank_false_alarm_rate"]       # 0.08
FLIP_TH = GATES["max_flip_rate"]                     # 0.25

CHAINS = {
    "RB0": ("rb0_daily.csv", "rb_spot_basis.csv", "螺纹钢"),
    "I0": ("i0_daily.csv", "i_spot_basis.csv", "铁矿"),
}


def monthly(df, col="close"):
    s = df.set_index("date").sort_index()[col].resample("ME").last()
    s.index = s.index.normalize()
    return s


def load_chain(fut_file, spot_file):
    fut = pd.read_csv(os.path.join(DATA, fut_file), parse_dates=["date"])
    spot = pd.read_csv(os.path.join(DATA, spot_file), parse_dates=["date"])
    m = monthly(fut, "close")
    sm = monthly(spot, "spot_price")
    ret3 = m.pct_change(3)
    sret3 = sm.pct_change(3)
    return m, ret3, sret3


def thresholds_tv(ret3, sret3):
    """仅 Train+Val 生成分位阈值; Test 不参与."""
    tv = ret3[(ret3.index.to_period("M") >= pd.Period("2020-01", "M"))
              & (ret3.index.to_period("M") <= VAL_END)].dropna()
    tv_s = sret3[(sret3.index.to_period("M") >= pd.Period("2020-01", "M"))
                 & (sret3.index.to_period("M") <= VAL_END)].dropna()
    return {"q10": float(tv.quantile(0.10)), "q20": float(tv.quantile(0.20)),
            "s_q10": float(tv_s.quantile(0.10)), "tv_n": len(tv), "tv_s_n": len(tv_s)}


def alerts(ret3, q10, q20):
    """基线单月硬切 vs 候选区间/持续性确认, 同一驻留平滑."""
    idx = ret3.index
    base_raw = pd.Series("NONE", index=idx)
    base_raw[ret3 <= q10] = "ALERT_DOWN"
    weak = (ret3 <= q20)
    cand_raw = pd.Series("NONE", index=idx)
    cand_raw[weak & weak.shift(1).fillna(False)] = "ALERT_DOWN"   # 连续 2 月弱势带
    return {"baseline": smooth(base_raw, HOLD), "candidate": smooth(cand_raw, HOLD)}


def anchors_from_spot(sret3, s_q10):
    """现货价显著杀跌段首月 = 去库压力拐点代理, 间隔>=6月去重."""
    hit = (sret3 <= s_q10)
    out = []
    last = None
    prev = False
    for t, v in hit.items():
        if v and not prev:                       # 段首月
            p = t.to_period("M")
            if last is None or (p - last).n >= 6:
                out.append(p)
                last = p
        prev = v
    return out


def evaluate_variant(alert, ret3, anchor_list):
    valid = alert[ret3.notna()]
    anchor_set = set()
    for p in anchor_list:
        for k in range(-WIN, WIN + 1):
            anchor_set.add(p + k)

    # 拐点侧: 提前量 / 漏报率
    leads, misses = [], 0
    for p in anchor_list:
        win = valid[(valid.index.to_period("M") >= p - 6)
                    & (valid.index.to_period("M") <= p)
                    & (valid == "ALERT_DOWN")]
        if len(win):
            leads.append((p - win.index[-1].to_period("M")).n)
        else:
            misses += 1
    miss_rate = misses / len(anchor_list) if anchor_list else 0.0

    # 空窗侧
    blank = [t.to_period("M") not in anchor_set for t in valid.index]
    fa = [b and v == "ALERT_DOWN" for b, v in zip(blank, valid)]
    def bs(mask):
        idx = valid.index.get_indexer(valid.index[mask])
        nb = sum(blank[i] for i in idx)
        nf = sum(fa[i] for i in idx)
        return {"false": nf, "blank": nb, "rate": nf / nb if nb else 0.0}
    all_b = bs(pd.Series(True, index=valid.index))
    test_b = bs(valid.index >= TEST_START)

    flips = sum(1 for i in range(1, len(valid)) if valid.iloc[i] != valid.iloc[i - 1])
    runs, cur = [], None
    for v in valid:
        if v != cur:
            runs.append(1); cur = v
        else:
            runs[-1] += 1
    return {
        "leads": leads, "misses": misses, "n_anchors": len(anchor_list), "miss_rate": miss_rate,
        "all_blank": all_b, "test_blank": test_b,
        "flips": flips, "n": len(valid), "flip_rate": flips / len(valid),
        "min_hold": min(runs) if runs else 0,
        "alerts": valid[valid == "ALERT_DOWN"].index.strftime("%Y-%m").tolist(),
    }


def warmup_margins(ret3, th):
    """稳健性预热: 只记录 Train+Val 边界余量, 不据此选参."""
    tv = ret3[(ret3.index.to_period("M") >= pd.Period("2020-01", "M"))
              & (ret3.index.to_period("M") <= VAL_END)].dropna()
    q10, q20 = th["q10"], th["q20"]
    near = tv[tv <= q10]
    closest = float((near - q10).max()) if len(near) else None     # 距 q10 最近(最不负)的欠冲
    buf = tv[(tv > q10) & (tv <= q20)]                             # 缓冲带月数
    return {"q10": q10, "q20": q20, "tv_n": len(tv),
            "closest_to_q10": closest, "buffer_months": len(buf),
            "buffer_ratio": len(buf) / len(tv) if len(tv) else 0.0}


def run_chain(code):
    fut_file, spot_file, name = CHAINS[code]
    m, ret3, sret3 = load_chain(fut_file, spot_file)
    th = thresholds_tv(ret3, sret3)
    al = alerts(ret3, th["q10"], th["q20"])
    anchors = anchors_from_spot(sret3, th["s_q10"])
    res = {k: evaluate_variant(v, ret3, anchors) for k, v in al.items()}
    warm = warmup_margins(ret3, th)
    return {"code": code, "name": name, "th": th, "anchors": anchors,
            "res": res, "warm": warm, "months": len(ret3)}


def report_md(out):
    lines = ["# Day 2 · 预注册对照评估 (RB0 / I0 分账独立)\n",
             "> 规则与阈值写死在开工前, 见 `DAY2_PREREGISTRATION.md`; 本评估不做任何网格扫参。",
             "> 拐点锚点为 100ppi 现货价派生的结构性价格拐点代理, **非独立外生事件**, 提前量仅作同框对照。",
             "> `promoted=false`, 与锂电唤醒条件解耦, 不合成、不塞基差。\n"]
    for code in ["RB0", "I0"]:
        o = out[code]
        th = o["th"]
        lines += [f"## {code} {o['name']} (主干)" if code == "RB0" else f"## {code} {o['name']} (辅线)\n",
                  f"- 分位阈值 (仅 Train+Val, n={th['tv_n']}): q10={th['q10']:.4f}, "
                  f"q20={th['q20']:.4f}; 现货杀跌锚点线 s_q10={th['s_q10']:.4f} (n={th['tv_s_n']})",
                  f"- 结构性拐点锚点 ({len(o['anchors'])} 个): "
                  f"{', '.join(str(p) for p in o['anchors']) or '无'}\n",
                  "| 口径 | 提前量(月) | 漏报率 | 全样本空窗误报 | Test 空窗误报 | 翻转率 | 最短驻留 |",
                  "|------|-----------|--------|---------------|--------------|--------|---------|"]
        for k, lbl in [("baseline", "单月硬切 q10"), ("candidate", "区间/持续性确认 q20×2月")]:
            r = o["res"][k]
            lead = ", ".join(f"{x:+d}" for x in r["leads"]) or "无"
            lines.append(f"| {lbl} | {lead} | {r['miss_rate']:.0%} ({r['misses']}/{r['n_anchors']}) | "
                         f"{r['all_blank']['rate']:.0%} ({r['all_blank']['false']}/{r['all_blank']['blank']}) | "
                         f"{r['test_blank']['rate']:.0%} ({r['test_blank']['false']}/{r['test_blank']['blank']}) | "
                         f"{r['flip_rate']:.0%} ({r['flips']}/{r['n']}) | {r['min_hold']} 月 |")
        w = o["warm"]
        lines += ["",
                  f"**稳健性预热 (Train+Val 边界余量, 不据此选参)**: q10 与 q20 之间缓冲带 "
                  f"{w['buffer_months']}/{w['tv_n']} 月 ({w['buffer_ratio']:.0%}); "
                  f"基线距 q10 最近欠冲 {w['closest_to_q10']:.4f}"
                  f" (对照 LC0 0.000194 级脆弱性)。±5% 分位与 ±1 月窗口扰动留 Day 3。\n",
                  f"ALERT_DOWN 触发月 — 基线: {', '.join(o['res']['baseline']['alerts']) or '无'}; "
                  f"候选: {', '.join(o['res']['candidate']['alerts']) or '无'}。\n"]
    lines += ["## 分账与结案纪律",
              "- RB0 与 I0 独立成账, 不合成、不引入基差; 两链结论分别判读。",
              "- 空窗 <=8% / 翻转 <25% / 驻留 >=2 月为噪声侧门槛; 提前量仅结构性参考 (同源价格锚点)。",
              "- Day 3 才做 ±5% 分位与 ±1 月窗口扰动及同构规则翻转测试; Day 4 二元结案。",
              "- 本实验通过与否均不解锁锂电 `promoted`, 不升版 `exog_v1`/`pulse_v2`。"]
    return "\n".join(lines) + "\n"


def main(save=False):
    out = {code: run_chain(code) for code in CHAINS}
    for code in ["RB0", "I0"]:
        o = out[code]; th = o["th"]
        print(f"=== {code} {o['name']} | q10={th['q10']:.4f} q20={th['q20']:.4f} "
              f"s_q10={th['s_q10']:.4f} | 锚点 {len(o['anchors'])} 个 ===")
        for k, lbl in [("baseline", "单月硬切"), ("candidate", "区间确认")]:
            r = o["res"][k]
            print(f"  {lbl:6s}: 提前量 {[f'{x:+d}' for x in r['leads']]} 漏报 {r['miss_rate']:.0%} "
                  f"空窗 {r['all_blank']['false']}/{r['all_blank']['blank']}={r['all_blank']['rate']:.0%} "
                  f"Test {r['test_blank']['false']}/{r['test_blank']['blank']} "
                  f"翻转 {r['flip_rate']:.0%} 驻留 {r['min_hold']}月")
        w = o["warm"]
        print(f"  预热: 缓冲带 {w['buffer_months']}/{w['tv_n']} ({w['buffer_ratio']:.0%}) "
              f"最近欠冲 {w['closest_to_q10']:.4f}")
    if save:
        os.makedirs(REPORT, exist_ok=True)
        with open(os.path.join(REPORT, "day2_migration.md"), "w", encoding="utf-8") as f:
            f.write(report_md(out))
        print("\n已写出 experiments/migration_rb/report/day2_migration.md")
    return out


if __name__ == "__main__":
    main(save="--save" in sys.argv)
