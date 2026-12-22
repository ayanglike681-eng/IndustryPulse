# -*- coding: utf-8 -*-
"""状态验证与信号质量: 多方法证据评级 (GENESIS V9.0 迁移).

新北极星: PE/VC 周期雷达 (描述现在处于什么周期).
主 KPI: 状态转移提前量 / 置换检验+持续期 / 单边误判率 (核心验收);
辅 KPI: 夏普 / 回撤 / ±2月事件匹配率 (交易对照, 仅作附注).

验证方法:
    事件验证   已知行业事件 ↔ 状态切换     (辅 KPI)
    置换检验   打乱收益率重算 CSAD          状态是否随机噪点 (主 KPI)
    策略回测   扩张持有/收缩空仓             交易代价对照 (辅 KPI)
    转移提前量 目标状态首次进入 vs 事件拐点  拐点是否及时提示 (主 KPI)
    单边误判   CON 漏报 / OVH 迟滞           看错周期的程度 (主 KPI)
    分段 OOS   Train/Validation/Test         严格样本外, 锁箱只跑一次

口径: rolling 分位数 (expanding min_periods=12), 无 look-ahead bias.
"""
import numpy as np
import pandas as pd

from .indicators import calculate_csad

# 新能源行业 2020-2026 关键事件
EVENTS = [
    {"date": "2021-09", "event": "宁德时代见顶, 新能源泡沫破裂", "expected": "OVH->CON"},
    {"date": "2022-04", "event": "上海疫情, 供应链中断", "expected": "CON"},
    {"date": "2022-11", "event": "疫情放开, 市场反弹", "expected": "CON->OVH"},
    {"date": "2023-04", "event": "光伏产能过剩暴露", "expected": "OVH->CON"},
    {"date": "2024-01", "event": "碳酸锂价格暴跌", "expected": "CON"},
    {"date": "2025-11", "event": "模型 EXPANSION (待样本外验证)", "expected": "EXP?"},
]

STATE_ABBR = {
    "EXPANSION": "EXP", "OVERHEAT": "OVH",
    "CONTRACTION": "CON", "BOTTOMING": "BOT",
}


def load_events(cfg: dict, tier: str = None) -> list:
    """从 config.yaml validation.events 读事件锚点; 兼容无配置时回退 core EVENTS.
    tier: 'core' / 'extended' / None(全部).
    """
    events = cfg.get("validation", {}).get("events")
    if not events:
        return list(EVENTS)
    if tier:
        return [e for e in events if e.get("tier", "core") == tier]
    return list(events)


def core_events(cfg: dict) -> list:
    """冻结基线事件集 (core): 红线判定专用, 与 rev_mom_v1 冻结时一致."""
    return load_events(cfg, tier="core")


def _state_durations(states) -> list:
    """状态序列 → 各 episode 持续长度 (月)."""
    if not states:
        return []
    durs, cur, c = [], states[0], 1
    for s in states[1:]:
        if s == cur:
            c += 1
        else:
            durs.append(c)
            cur, c = s, 1
    durs.append(c)
    return durs


# ============ 事件验证 ============
def event_validation(monthly: pd.DataFrame, events=None) -> dict:
    """关键事件 ↔ 状态切换. 检查事件 ±2 月状态是否匹配预期."""
    df = monthly.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["ym"] = df["trade_date"].dt.to_period("M")
    df = df.sort_values("ym")

    rows = []
    for ev in (events if events is not None else EVENTS):
        ev_ym = pd.Period(ev["date"], freq="M")
        nearby = df[(df["ym"] >= ev_ym - 2) & (df["ym"] <= ev_ym + 2)]
        abbr = [STATE_ABBR[s] for s in nearby["state"].tolist()]
        nearby_str = " ".join(f"{r.ym}-{STATE_ABBR[r.state]}" for r in nearby.itertuples())

        exp = ev["expected"]
        if exp.endswith("?"):
            verdict = "PENDING"
        elif "->" in exp:
            frm, to = exp.split("->")
            if frm in abbr and to in abbr and abbr.index(frm) <= abbr.index(to):
                verdict = "MATCH"
            elif to in abbr:
                verdict = "PARTIAL"
            else:
                verdict = "MISS"
        else:
            verdict = "MATCH" if exp in abbr else "PARTIAL"

        rows.append({
            "date": ev["date"], "event": ev["event"],
            "expected": exp, "nearby": nearby_str, "verdict": verdict,
        })

    results = pd.DataFrame(rows)
    match_rate = (results["verdict"] == "MATCH").sum() / len(results)
    return {"table": results, "match_rate": match_rate,
            "n_match": (results["verdict"] == "MATCH").sum(),
            "n_partial": (results["verdict"] == "PARTIAL").sum(),
            "n_miss": (results["verdict"] == "MISS").sum()}


# ============ 置换检验 ============
def permutation_test(prices: pd.DataFrame, monthly: pd.DataFrame,
                     n_perm: int = 100) -> dict:
    """打乱个股收益率重算 CSAD, 检验真实 CSAD regime 是否显著持久.

    通过标准: 真实 regime 平均持续时长 显著 > 随机 (p < 0.05).
    """
    rng = np.random.default_rng(42)
    # 真实状态持续
    real_durs = _state_durations(monthly.sort_values("trade_date")["state"].tolist())
    real_mean = float(np.mean(real_durs)) if real_durs else 0.0

    pivot = prices.pivot(index="trade_date", columns="symbol", values="close_price")
    pivot.index = pd.to_datetime(pivot.index)
    rets = pivot.pct_change(fill_method=None).dropna()

    # 真实 csad 二态 regime (高中位数=HIGH) 的平均持续, 作为同口径基线
    real_csad = calculate_csad(prices).set_index("trade_date")["csad"]
    real_regime = (real_csad > real_csad.median()).astype(int).tolist()
    real_regime_dur = float(np.mean(_state_durations(real_regime))) if real_regime else 0

    perm_durs = []
    for _ in range(n_perm):
        shuf = rets.copy()
        for col in shuf.columns:
            shuf[col] = rng.permutation(shuf[col].values)
        ind = shuf.mean(axis=1)
        csad_p = shuf.sub(ind, axis=0).abs().mean(axis=1)
        regime = (csad_p > csad_p.median()).astype(int).tolist()
        perm_durs.append(float(np.mean(_state_durations(regime))) if regime else 0)

    perm_arr = np.array(perm_durs)
    # 单尾: 真实是否显著大于随机
    p_value = float(np.mean(perm_arr >= real_regime_dur))
    return {
        "real_state_duration": real_mean,
        "real_csad_regime_dur": real_regime_dur,
        "perm_mean_duration": float(perm_arr.mean()),
        "perm_std_duration": float(perm_arr.std()),
        "p_value": p_value,
        "n_perm": n_perm,
        "significant": p_value < 0.05,
    }


# ============ 策略回测 ============
def strategy_backtest(prices: pd.DataFrame, monthly: pd.DataFrame) -> dict:
    """扩张/过热期持有行业等权, 收缩/筑底期空仓. 对比买入持有."""
    pivot = prices.pivot(index="trade_date", columns="symbol", values="close_price")
    pivot.index = pd.to_datetime(pivot.index)
    industry_idx = pivot.mean(axis=1)

    month_end = industry_idx.resample("ME").last()
    ret = month_end.pct_change().dropna()
    ret.index = ret.index.to_period("M")

    m = monthly.copy()
    m["trade_date"] = pd.to_datetime(m["trade_date"])
    m["ym"] = m["trade_date"].dt.to_period("M")
    m = m.sort_values("ym").drop_duplicates("ym").set_index("ym")

    aligned = m[["state"]].join(pd.DataFrame({"ret": ret}))
    aligned["ret"] = aligned["ret"].fillna(0.0)
    # 持有: EXPANSION / OVERHEAT; 空仓: CONTRACTION / BOTTOMING
    hold = aligned["state"].isin(["EXPANSION", "OVERHEAT"])
    aligned["strat"] = aligned["ret"].where(hold, 0.0)

    aligned["cum_strat"] = (1 + aligned["strat"]).cumprod()
    aligned["cum_bh"] = (1 + aligned["ret"]).cumprod()

    def _sharpe(s):
        s = s.dropna()
        if s.std() == 0:
            return 0.0
        return float(s.mean() / s.std() * np.sqrt(12))

    def _mdd(cum):
        return float((cum / cum.cummax() - 1).min())

    return {
        "strategy_sharpe": _sharpe(aligned["strat"]),
        "buy_hold_sharpe": _sharpe(aligned["ret"]),
        "strategy_return": float(aligned["cum_strat"].iloc[-1] - 1),
        "buy_hold_return": float(aligned["cum_bh"].iloc[-1] - 1),
        "strategy_mdd": _mdd(aligned["cum_strat"]),
        "buy_hold_mdd": _mdd(aligned["cum_bh"]),
        "n_months": len(aligned),
        "outperforms": _sharpe(aligned["strat"]) > _sharpe(aligned["ret"]),
        "aligned": aligned,
    }


# ============ 新北极星: PE/VC 周期雷达 分层 KPI ============
# 主 KPI 回答"周期描述/稳定性/误报控制", 辅 KPI (交易对照) 仅作附注.

def _ym_index(monthly: pd.DataFrame) -> pd.DataFrame:
    """规整月度状态表: 加 ym (Period[M]) 列并按时间排序."""
    df = monthly.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["ym"] = df["trade_date"].dt.to_period("M")
    return df.sort_values("ym").reset_index(drop=True)


def _target_state(expected: str):
    """从事件 expected 串解析目标状态全称; PENDING 返回 None."""
    if expected.endswith("?"):
        return None
    to = expected.split("->")[-1].strip() if "->" in expected else expected.strip()
    rev = {v: k for k, v in STATE_ABBR.items()}
    return rev.get(to)


def transition_lead(monthly: pd.DataFrame, events=None) -> dict:
    """状态转移提前量: 目标状态首次进入月份 相对 事件拐点的月差.
    正 = 状态提前于事件 (好), 负 = 滞后 (坏), None = 窗口内未进入 (漏报).
    窗口: 事件前 6 月 ~ 事件后 12 月.
    """
    df = _ym_index(monthly)
    events = events if events is not None else EVENTS
    rows = []
    for ev in events:
        target = _target_state(ev["expected"])
        if target is None:
            continue
        ev_ym = pd.Period(ev["date"], freq="M")
        win = df[(df["ym"] >= ev_ym - 6) & (df["ym"] <= ev_ym + 12)]
        hits = win[win["state"] == target]
        if hits.empty:
            lead, hit_ym = None, None
        else:
            hit_ym = hits["ym"].iloc[0]
            lead = int((ev_ym - hit_ym).n)  # 正=提前
        rows.append({"date": ev["date"], "event": ev["event"], "target": target,
                     "hit_ym": str(hit_ym) if hit_ym is not None else "未进入",
                     "lead_months": lead})
    leads = [r["lead_months"] for r in rows if r["lead_months"] is not None]
    return {
        "table": rows,
        "mean_lead": float(np.mean(leads)) if leads else None,
        "n_early": sum(1 for x in leads if x > 0),
        "n_late": sum(1 for x in leads if x < 0),
        "n_miss": sum(1 for r in rows if r["lead_months"] is None),
        "n_events": len(rows),
    }


def misjudgment_rate(monthly: pd.DataFrame, events=None) -> dict:
    """rev_mom_v1 冻结算法。保留所有含 CON 的非待定事件（含 CON->OVH）。
    目标为收缩的诊断值见 target_con_misjudgment_rate，不能替换本函数参与红线。
    - CON 漏报: 事件后 12 月内未出现 CONTRACTION
    - OVH 迟滞: 事件月起连续停留 OVERHEAT 的月数
    """
    df = _ym_index(monthly)
    events = events if events is not None else EVENTS
    con_events = [e for e in events
                  if "CON" in e["expected"].upper() and not e["expected"].endswith("?")]
    rows = []
    for ev in con_events:
        ev_ym = pd.Period(ev["date"], freq="M")
        post = df[(df["ym"] >= ev_ym) & (df["ym"] <= ev_ym + 12)]
        has_con = (post["state"] == "CONTRACTION").any()
        ovh_lag = 0
        for _, r in post.iterrows():
            if r["state"] == "OVERHEAT":
                ovh_lag += 1
            else:
                break
        rows.append({"date": ev["date"], "event": ev["event"],
                     "con_missed": not has_con, "ovh_lag_months": ovh_lag})
    n = len(rows)
    n_miss = sum(1 for r in rows if r["con_missed"])
    lags = [r["ovh_lag_months"] for r in rows]
    return {
        "table": rows, "n_events": n, "n_con_missed": n_miss,
        "con_miss_rate": n_miss / n if n else None,
        "mean_ovh_lag": float(np.mean(lags)) if lags else None,
        "max_ovh_lag": max(lags) if lags else None,
    }


def target_con_misjudgment_rate(monthly: pd.DataFrame, events=None) -> dict:
    """仅统计目标为收缩的事件。结果只供核对，不参与冻结验收。"""
    events = EVENTS if events is None else events
    targets = [e for e in events if _target_state(e["expected"]) == "CONTRACTION"]
    return misjudgment_rate(monthly, targets)


def stability_metrics(monthly: pd.DataFrame, cfg: dict) -> dict:
    """稳定性: 状态切换频率 + regime 持续期 (半马尔可夫)."""
    df = _ym_index(monthly)
    states = df["state"].tolist()
    n = len(states)
    if n < 2:
        return {"n_months": n, "flips": 0, "flip_rate": 0.0,
                "mean_regime": 0.0, "min_regime": 0, "max_regime": 0, "short_regimes": 0}
    flips = sum(1 for i in range(1, n) if states[i] != states[i - 1])
    durs = _state_durations(states)
    floor = cfg.get("validation", {}).get("redlines", {}).get("min_regime_months", 3)
    return {
        "n_months": n, "flips": flips, "flip_rate": flips / n,
        "mean_regime": float(np.mean(durs)), "min_regime": int(min(durs)),
        "max_regime": int(max(durs)), "short_regimes": sum(1 for d in durs if d < floor),
    }


def segmented_oos(monthly: pd.DataFrame, cfg: dict, events=None) -> dict:
    """严格分段 OOS: 各段样本量 / 状态切换次数 / 最长滞后月数 / 结论状态."""
    df = _ym_index(monthly)
    segs = cfg["validation"]["segments"]
    status_map = {"train": "已冻结·校准", "validation": "已冻结·调参",
                  "test": "锁箱首跑(只读)"}
    events = events if events is not None else EVENTS
    rows = []
    for name, scfg in segs.items():
        lo, hi = pd.Period(scfg["start"], freq="M"), pd.Period(scfg["end"], freq="M")
        sub = df[(df["ym"] >= lo) & (df["ym"] <= hi)]
        states = sub["state"].tolist()
        n = len(states)
        flips = sum(1 for i in range(1, n) if states[i] != states[i - 1]) if n > 1 else 0
        seg_events = [e for e in events
                      if lo <= pd.Period(e["date"], freq="M") <= hi
                      and not e["expected"].endswith("?")]
        lags = []
        for ev in seg_events:
            target = _target_state(ev["expected"])
            if target is None:
                continue
            eym = pd.Period(ev["date"], freq="M")
            post = sub[(sub["ym"] >= eym) & (sub["ym"] <= eym + 12)]
            hit = post[post["state"] == target]
            if not hit.empty:
                lags.append(int((hit["ym"].iloc[0] - eym).n))
        rows.append({"segment": name, "role": scfg["role"],
                     "window": f"{scfg['start']}~{scfg['end']}",
                     "n_months": n, "flips": flips,
                     "flip_rate": flips / n if n else 0.0,
                     "max_lag_months": max(lags) if lags else None,
                     "n_events": len(seg_events),
                     "status": status_map.get(name, "待跑")})
    return {"table": rows}


def blank_window_false_alarm(monthly: pd.DataFrame, events: list, cfg: dict) -> dict:
    """空窗误报记账: 无事件锚点覆盖月份里的状态机独走行为.

    避免"无事件期"成为评估盲区 (尤其 Test 段)。
    - 空窗月 = 不在任何有效事件 ±window_months 范围内的月份
    - 空窗风险月 = 空窗内处于 risk_state (默认 CONTRACTION) 的月份
    - 空窗切换 = 空窗内发生的状态切换次数
    按全样本与各 OOS 分段分别记账。
    """
    df = _ym_index(monthly)
    bw = cfg["validation"].get("blank_window", {})
    w = bw.get("window_months", 2)
    risk = bw.get("risk_state", "CONTRACTION")
    covered = set()
    for ev in events:
        if ev["expected"].endswith("?"):
            continue
        eym = pd.Period(ev["date"], freq="M")
        for k in range(-w, w + 1):
            covered.add(eym + k)

    df["covered"] = df["ym"].isin(covered)
    blank = df[~df["covered"]]

    def _tally(sub):
        n = len(sub)
        if n == 0:
            return {"n_blank": 0, "n_risk": 0, "flips": 0,
                    "risk_rate": None, "flip_rate": None}
        states = sub["state"].tolist()
        flips = sum(1 for i in range(1, n) if states[i] != states[i - 1])
        n_risk = sum(1 for s in states if s == risk)
        return {"n_blank": n, "n_risk": n_risk, "flips": flips,
                "risk_rate": n_risk / n, "flip_rate": flips / n}

    overall = _tally(blank)
    by_seg = {}
    for name, scfg in cfg["validation"]["segments"].items():
        lo, hi = pd.Period(scfg["start"], freq="M"), pd.Period(scfg["end"], freq="M")
        by_seg[name] = _tally(blank[(blank["ym"] >= lo) & (blank["ym"] <= hi)])
    return {"overall": overall, "by_segment": by_seg,
            "risk_state": risk, "window_months": w,
            "n_anchors": sum(1 for e in events if not e["expected"].endswith("?"))}


def redline_verdict(seg: dict, misjudge: dict, stability: dict, cfg: dict) -> dict:
    """红线验收: 锁箱段触发任一红线 → 标记为"实验口径"而非"决策口径"."""
    rl = cfg["validation"]["redlines"]
    test = next((r for r in seg["table"] if r["segment"] == "test"), None)
    reasons = []
    if test and test["flip_rate"] > rl["max_flip_rate"]:
        reasons.append(f"锁箱段高频翻转 {test['flip_rate']:.0%} > 阈值 {rl['max_flip_rate']:.0%}")
    if stability["min_regime"] < rl["min_regime_months"]:
        reasons.append(f"最短 regime {stability['min_regime']} 月 < 阈值 {rl['min_regime_months']} 月")
    consec = max_consec = 0
    for r in misjudge["table"]:
        consec = consec + 1 if r["con_missed"] else 0
        max_consec = max(max_consec, consec)
    if max_consec >= rl["max_consecutive_miss"]:
        reasons.append(f"连续 CON 漏报 {max_consec} 次 ≥ 阈值 {rl['max_consecutive_miss']}")
    return {"verdict": "实验口径" if reasons else "决策口径",
            "reasons": reasons, "max_consecutive_miss": max_consec}


class Validator:
    """多方法验证框架 (CLI 兼容)."""

    def __init__(self, cfg: dict):
        self.cfg = cfg

    def run(self, prices: pd.DataFrame, monthly: pd.DataFrame) -> dict:
        # 红线判定与冻结基线只用 core 事件; 扩充锚点仅作补充评估
        core = core_events(self.cfg)
        all_ev = load_events(self.cfg)
        ext = [e for e in all_ev if e.get("tier") == "extended"]
        so = segmented_oos(monthly, self.cfg, core)
        mj = misjudgment_rate(monthly, core)
        st = stability_metrics(monthly, self.cfg)
        return {
            "event": event_validation(monthly, core),
            "permutation": permutation_test(prices, monthly, n_perm=100),
            "backtest": strategy_backtest(prices, monthly),
            "transition_lead": transition_lead(monthly, core),
            "misjudgment": mj,
            "target_con_diagnostic": target_con_misjudgment_rate(monthly, core),
            "stability": st,
            "segmented_oos": so,
            "redline": redline_verdict(so, mj, st, self.cfg),
            "extended_events": ext,
            "extended_event_result": event_validation(monthly, ext) if ext else None,
            "extended_transition_lead": transition_lead(monthly, ext) if ext else None,
            "blank_window": blank_window_false_alarm(monthly, all_ev, self.cfg),
        }
