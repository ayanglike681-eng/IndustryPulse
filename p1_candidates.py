# -*- coding: utf-8 -*-
"""P1 单变量对照实验 (C1 / C2 / C3), 全部在 Validation 段调参, 用 p1_evaluate.py 出同框表.

设计纪律 (承接 docs/P1_DIAGNOSIS.md 与 docs/VALIDATION.md 注脚):
  - 单变量对照: C1 只改 credit_score, C2 只改 momentum, C3 = C1+C2, 不打包乱改
  - min_state_hold = 3 恒为常量 (先不动防抖; 若 C3 漏报改善但 OVH 迟滞仍在, 再单列 C4)
  - 时间对齐单独立项: 仍用 report_date, 不混入 C1/C2 (避免提前量变好分不清是信号还是抢跑)
  - 不写库、不改 rev_mom_v1 冻结口径与红线、不动配置、不动主引擎
  - 候选 state 序列与基线等长 (80 月) 同索引, 由 p1_evaluate.evaluate_candidate 出三侧对照表

用法:
    python p1_candidates.py              # 跑 C1/C2/C3, 输出三张同框表
    python p1_candidates.py --save       # 同时汇总写入 report/p1_candidate_matrix.md
"""
import sys
import yaml
import pandas as pd

from src.db import Database
from src.indicators import calculate_csad, IndustryStateMachine
from p1_evaluate import evaluate_candidate, _load_baseline

cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
sc = cfg["health_score"]
min_hold = cfg["state_machine"]["semi_markov"]["min_state_hold"]  # 恒为 3, 不改


def load_base() -> pd.DataFrame:
    """只读复现 rev_mom_v1 的逐月输入与三维度打分, 并断言与基线 state 完全一致."""
    db = Database(cfg["data"]["db_path"])
    prices = db.load_prices().rename(
        columns={"date": "trade_date", "code": "symbol", "close": "close_price"})
    prices["trade_date"] = pd.to_datetime(prices["trade_date"])
    fin = db.load_financials()
    macro = db.load_macro()
    db.close()

    sm = IndustryStateMachine(cfg)
    csad_df = calculate_csad(prices).set_index("trade_date")
    phi = macro.copy()
    phi["date"] = pd.to_datetime(phi["date"])
    phi = phi.set_index("date")["credit_spread"].astype(float)
    daily = csad_df.join(phi.rename("phi"), how="left")
    daily["phi"] = daily["phi"].ffill().fillna(0)
    m = sm.align_to_monthly(daily)

    rev_mom = sm.calculate_revenue_momentum(fin)
    m["momentum_base"] = rev_mom.reindex(m.index, method="ffill").fillna(0)

    rg = (fin.dropna(subset=["revenue_growth"])
          .groupby("report_date")["revenue_growth"].mean().sort_index())
    rg.index = pd.to_datetime(rg.index)
    m["rev_growth"] = rg.resample("ME").last().ffill().reindex(m.index, method="ffill")

    m["trade_date"] = m.index.normalize()
    m["health_base"] = m["momentum_base"] + m["dispersion_score"] + m["credit_score"]
    m["state_base"] = sm._classify_with_smoothing(m["health_base"])

    # 断言: 复现结果与库中基线 state 完全一致, 保证对照公平
    base = _load_baseline().set_index("trade_date")
    assert (m["state_base"].reindex(base.index).values == base["state"].values).all(), \
        "复现状态与基线不一致, 无法做单变量对照"
    return m


def score_credit_variant(phi: pd.Series, win: int = 3,
                         tq: float = 0.80, lq: float = 0.20) -> pd.Series:
    """信用维度: 水平值 expanding 分位 → win 个月变化斜率 expanding 分位.
    走阔 (斜率高) = 收紧 -1; 收窄 (斜率低) = 宽松 +1. 只换输入变量, 分位框架不变.
    """
    d = phi.diff(win)
    min_p = 12
    hi = d.expanding(min_periods=min_p).quantile(tq)
    lo = d.expanding(min_periods=min_p).quantile(lq)
    s = pd.Series(0, index=phi.index)
    s[d > hi] = -1
    s[d < lo] = 1
    return s


def score_momentum_variant(rev_growth: pd.Series, momentum_base: pd.Series,
                           thr: float = -15) -> pd.Series:
    """momentum: 保留原增速水平打分, 新增高位减速档 (增速为正但 3 个月大幅下滑 → -1).
    对应诊断出的 2022-12~2023-12 断崖下滑场景; thr 为 decel3 阈值 (百分点).
    """
    s = momentum_base.copy()
    decel3 = rev_growth.diff(3)
    s[(rev_growth > 0) & (decel3 < thr)] = -1
    return s


def build_state(health: pd.Series, min_hold: int) -> pd.Series:
    """与引擎相同的四状态 + 最小保持期防抖 (此处 min_hold 恒为 3)."""
    sm = IndustryStateMachine(cfg)
    return sm._classify_with_smoothing(health)


def make_candidate(base: pd.DataFrame, credit=None, momentum=None) -> pd.DataFrame:
    """按传入的 credit / momentum 打分替换对应维度 (None=用基线), 返回月度表."""
    cr = base["credit_score"] if credit is None else credit
    mo = base["momentum_base"] if momentum is None else momentum
    health = mo + base["dispersion_score"] + cr
    state = build_state(health, min_hold)
    return pd.DataFrame({
        "trade_date": base["trade_date"].values,
        "state": state.values,
        "momentum": mo.values,
        "credit_score": cr.values,
        "health_score": health.values,
    })


# 候选定义: (标题, 描述, credit参数或None, momentum阈值或None)
# 说明: credit=(win, tq, lq); momentum=decel3 阈值 (None=不改)
CANDIDATES = {
    "C1":  ("修信用托底", "credit 水平值→3月斜率分位 (0.80/0.20)",
            (3, 0.80, 0.20), None),
    "C2":  ("修高位减速", "momentum 新增高位减速档 (decel3<-15)",
            None, -15),
    "C3":  ("组合版", "C1 + C2 叠加, min_state_hold=3 不变",
            (3, 0.80, 0.20), -15),
    # 第二轮: 保守特征变体 (决策排序第2步)
    "C1c6": ("保守信用·6月窗口", "credit 斜率窗口 3→6月 (0.80/0.20)",
             (6, 0.80, 0.20), None),
    "C1cs": ("保守信用·严分位", "credit 3月斜率收紧分位至 0.90/0.10",
             (3, 0.90, 0.10), None),
    "C2c":  ("保守减速", "momentum 减速阈值收紧至 decel3<-25",
             None, -25),
    "C3c":  ("保守组合·6月+减速", "C1c6 + C2c (用户指定保守方向)",
             (6, 0.80, 0.20), -25),
    "C3v":  ("保守组合·5月+严减速", "win=5 (0.80/0.20) + decel3<-25 (可行域候选)",
             (5, 0.80, 0.20), -25),
}


def build_from_spec(base: pd.DataFrame, cpar, mthr) -> pd.DataFrame:
    credit = None if cpar is None else score_credit_variant(
        base["phi"], win=cpar[0], tq=cpar[1], lq=cpar[2])
    momentum = None if mthr is None else score_momentum_variant(
        base["rev_growth"], base["momentum_base"], thr=mthr)
    return make_candidate(base, credit=credit, momentum=momentum)


if __name__ == "__main__":
    save = "--save" in sys.argv
    base = load_base()
    print(f"基线复现校验通过 | min_state_hold={min_hold} (常量) | 时间对齐=report_date (未改)\n")
    blocks = []
    for cid, (title, desc, cpar, mthr) in CANDIDATES.items():
        print("=" * 72)
        print(f"{cid} {title} — {desc}")
        cand = build_from_spec(base, cpar, mthr)
        print(f"  维度分布: momentum={cand['momentum'].value_counts().to_dict()}, "
              f"credit={cand['credit_score'].value_counts().to_dict()}, "
              f"state={cand['state'].value_counts().to_dict()}")
        evaluate_candidate(cand, name=f"{cid} {title}", out_path=None)
        blocks.append((cid, title, desc, cand))

    if save:
        import io
        from contextlib import redirect_stdout
        lines = ["# P1 单变量对照实验结果 (第一轮 C1/C2/C3 + 第二轮保守变体)\n",
                 f"> 纪律: 单变量逐一改; min_state_hold={min_hold} 恒为常量; "
                 "时间对齐 (report_date) 单独立项未混入; 不写库、不动 rev_mom_v1。\n",
                 "所有表均由 `p1_evaluate.py` 实时生成, 基线 = rev_mom_v1; "
                 "硬约束: H1 翻转<25% / H2 最短regime≥3 / H3 Test空窗风险≤基线(0%)。\n"]
        for cid, title, desc, cand in blocks:
            lines.append(f"\n---\n\n## {cid} {title} ({desc})\n")
            buf = io.StringIO()
            with redirect_stdout(buf):
                evaluate_candidate(cand, name=f"{cid} {title}", out_path=None)
            lines.append(buf.getvalue())
        with open("report/p1_candidate_matrix.md", "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print("\n[OK] 汇总: report/p1_candidate_matrix.md")
