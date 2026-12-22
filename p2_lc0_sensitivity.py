# -*- coding: utf-8 -*-
"""P2 敏感性封口 · LC0 预注册分位规则 vs 联合观察阈值 (只读对照).

目的 (回答"单链过拟合"担忧):
    把 LC0 阈值从当前联合观察出的 (-0.30/-0.20) 换成与 SI0 相同的预注册
    q10 规则 (仅 Train+Validation 定阈值), 看提前预警轨结论会不会翻车。

纪律:
    - 只读独立对照: 不修改 p2_exog_pulse.py 的阈值/门禁/报告, 不动 config.yaml
      已冻结阈值, 不动 rev_mom_v1 / 数据库原表, promoted=false 保持
    - 复用 p2_exog_pulse.py 的原生 evaluate 逻辑 (smooth/anchor/门禁), 并做
      基线自检: 联合观察阈值须复现已发布数字 (空窗 1/14=7%, 提前量 +2 月)
    - 结论用于"是否把 LC0 标为可升版候选"的封口判断, 非升版动作
"""
import sys
import yaml
import pandas as pd

import p2_exog_pulse as P
from p1_evaluate import _load_baseline

CFG = yaml.safe_load(open("config.yaml", encoding="utf-8"))
CONFIRM = CFG["dual_track"]["confirm_track"]
Q_LEVEL = CONFIRM["threshold_registration"]["q_level"]
GATES = P.GATES
MIN_HOLD = GATES["min_state_hold_months"]
CORE_ANCHOR = P.ANCHOR


def calibrate_q10(m: pd.Series) -> dict:
    """与 SI0 同构的预注册规则: q10(ret3 / ret1 | Train+Validation)."""
    tv = (m.index >= pd.Timestamp("2023-01-01")) & (m.index <= pd.Timestamp("2025-06-30"))
    r3 = m.pct_change(3)[tv]
    r1 = m.pct_change(1)[tv]
    return {
        "t3": round(float(r3.quantile(Q_LEVEL)), 3),
        "t1": round(float(r1.quantile(Q_LEVEL)), 3),
        "q": Q_LEVEL, "n3": int(r3.notna().sum()), "n1": int(r1.notna().sum()),
    }


def run_variant(m: pd.Series, slow: pd.Series, t3: float, t1: float) -> dict:
    """用 p2_exog_pulse 原生 build_alert / evaluate 评估一套阈值."""
    old3, old1 = P.RET3_TH, P.RET1_TH
    try:
        P.RET3_TH, P.RET1_TH = t3, t1
        ad = P.build_alert(m, slow.index)
        ad = ad[ad["ret3"].notna() | ad["ret1"].notna()]
        res = P.evaluate(ad, slow)
        res["alerts"] = ad[ad["alert"] == "ALERT_DOWN"].index.strftime("%Y-%m").tolist()
        res["blank_false_months"] = [
            str(t.to_period("M")) for t in ad.index
            if ad.loc[t, "alert"] == "ALERT_DOWN"
            and t.to_period("M") not in P.anchor_months()
        ]
        res["n_months"] = len(ad)
        return res
    finally:
        P.RET3_TH, P.RET1_TH = old3, old1


def main(save: bool = False):
    m = P.monthly_series(pd.read_csv(P.CACHE, parse_dates=["date"]))
    slow = _load_baseline().copy()
    slow["trade_date"] = pd.to_datetime(slow["trade_date"])
    slow = slow.set_index("trade_date")["state"]

    q10 = calibrate_q10(m)
    base = run_variant(m, slow, -0.30, -0.20)
    sens = run_variant(m, slow, q10["t3"], q10["t1"])

    # 基线自检: 必须复现已公布的 LC0 门禁数字, 否则本次对照不成立
    assert base["all_blank"]["false"] == 1 and base["all_blank"]["blank"] == 14
    assert base["lead"] == 2 and base["passed"] is True
    assert base["flips"] == 2 and base["min_hold"] == 2

    print("=" * 72)
    print("P2 敏感性封口 · LC0 预注册分位规则 vs 联合观察阈值 (只读对照)")
    print("=" * 72)
    print(f"q10 预注册规则 (仅 Train+Validation): T3={q10['t3']:.3f}, T1={q10['t1']:.3f} "
          f"(n3={q10['n3']}, n1={q10['n1']})")
    print(f"当前联合观察阈值:                      T3=-0.300, T1=-0.200\n")
    for name, th, r in [("联合观察", (-0.30, -0.20), base),
                        ("q10 预注册", (q10["t3"], q10["t1"]), sens)]:
        print(f"--- {name} (T3={th[0]:.3f} / T1={th[1]:.3f}) ---")
        for k, v in r["checks"].items():
            print(f"  [{'PASS' if v else 'FAIL'}] {k}")
        print(f"  全样本空窗 {r['all_blank']['false']}/{r['all_blank']['blank']}="
              f"{r['all_blank']['rate']:.0%} | Test {r['test_blank']['false']}/{r['test_blank']['blank']}="
              f"{r['test_blank']['rate']:.0%} | 翻转 {r['flips']}/{r['n']}={r['flip_rate']:.0%} | "
              f"驻留 {r['min_hold']} 月 | 2024-01 提前量 {r['lead']} 月")
        print(f"  触发月 {r['alerts']} | 空窗误报月 {r['blank_false_months']} | "
              f"门禁 {'全部通过' if r['passed'] else '未全部通过'}\n")

    flipped = [k for k in base["checks"] if base["checks"][k] != sens["checks"][k]]
    print("翻车门禁项:", flipped if flipped else "无")
    print(f"敏感性结论: {'结论翻车 → 不支持升版候选' if flipped else '结论稳健'} → "
          f"promoted={str(CFG['dual_track']['fast_track']['promoted']).lower()} 保持不变")

    if save:
        lines = [
            "# P2 敏感性封口报告 (LC0 预注册分位规则 vs 联合观察阈值)\n",
            "> 只读独立对照: 不修改 `p2_exog_pulse.py` / `config.yaml` 冻结阈值 / "
            "`rev_mom_v1` / 数据库原表; `promoted=false` 保持。",
            "> 目的: 回答「LC0 是否存在单链过拟合」—— 换一条与 SI0 同构的预注册规则, "
            "提前预警轨结论会不会翻车。\n",
            "## 两套阈值\n",
            "| 方案 | 定法 | T3 | T1 | 分段 |",
            "|------|------|----|----|------|",
            f"| 当前基线 | 覆盖窗口内按空窗误报+提前量联合观察 | -0.300 | -0.200 | 未做严格 Train/Val 冻结 |",
            f"| 敏感性对照 | 与 SI0 同构的预注册 q{Q_LEVEL:.2f} 规则 | {q10['t3']:.3f} | {q10['t1']:.3f} | "
            f"仅 Train+Validation (n3={q10['n3']}, n1={q10['n1']}); Test 只读 |",
            "",
            "> 基线自检: 联合观察阈值经 `p2_exog_pulse.evaluate()` 复现已发布数字 "
            "(空窗 1/14=7%、提前量 +2 月、翻转 5%、驻留 2 月), 对照成立。\n",
            "## 门禁对照\n",
            "| 门禁项 | 门槛 | 联合观察 | q10 预注册 | 是否翻车 |",
            "|--------|------|---------|-----------|---------|",
        ]
        gate_th = {
            "空窗误报率 <= 8%": "<= 8%",
            "Test 空窗误报率 <= 8%": "<= 8%",
            "最小驻留 >= 2 月": ">= 2 月",
            "翻转率 < 25%": "< 25%",
            "core 提前量为正 (2024-01)": "> 0 月",
        }
        for k in base["checks"]:
            b, s = base["checks"][k], sens["checks"][k]
            lines.append(f"| {k} | {gate_th.get(k, '—')} | {'PASS' if b else 'FAIL'} | "
                         f"{'PASS' if s else 'FAIL'} | {'**是**' if b != s else '否'} |")
        lines += [
            "",
            "## 关键实测\n",
            f"- 联合观察: 空窗 {base['all_blank']['false']}/{base['all_blank']['blank']}="
            f"{base['all_blank']['rate']:.0%}, Test {base['test_blank']['false']}/{base['test_blank']['blank']}="
            f"{base['test_blank']['rate']:.0%}, 翻转 {base['flip_rate']:.0%}, 驻留 {base['min_hold']} 月, "
            f"2024-01 提前量 **+{base['lead']} 月**, 触发 {', '.join(base['alerts'])}。",
            f"- q10 预注册: 空窗 {sens['all_blank']['false']}/{sens['all_blank']['blank']}="
            f"{sens['all_blank']['rate']:.0%} (破 8% 门槛), Test {sens['test_blank']['false']}/{sens['test_blank']['blank']}="
            f"{sens['test_blank']['rate']:.0%}, 翻转 {sens['flip_rate']:.0%}, 驻留 {sens['min_hold']} 月, "
            f"2024-01 提前量 **{sens['lead']} 月 (提前量归零)**, 触发 {', '.join(sens['alerts'])}。",
            "",
            "## 为什么会翻车 (边界敏感性)\n",
            "- q10 的 `T3=-0.326` 恰比 2023-10 的 `ret3=-0.325806` 严 **0.000194**: "
            "原本 2023-10/11 的干净提前预警被抹掉。",
            "- q10 的 `T1=-0.170` 比基线 -0.200 松: 2023-08 (ret1=-0.1807)、"
            "2023-09 (ret1=-0.1972) 连续触发, 放出 **2 个空窗误报** "
            f"({', '.join(sens['blank_false_months'])})。",
            "- 事件当月 2024-01 才重新触发 (与事件同步), 故提前量从 +2 月归零。\n",
            "## 结论与护栏\n",
            f"- **翻车门禁 {len(flipped)} 项**: {', '.join(flipped) if flipped else '无'} → "
            "LC0 的「+2 月提前量」对阈值高度敏感, 存在单链过拟合风险。",
            "- **不把 LC0 标为可升版候选**: 换一条同样合理、与 SI0 同构的预注册规则即破门禁, "
            "说明当前 -0.30/-0.20 的提前量尚不能作为稳定证据; 且 LC0 上市时间决定 "
            "2023-07 前历史客观不存在, Train 仅 6 月, 强行冻结统计效力仍弱。",
            "- **维持护栏 3**: `promoted=false` 不变, 不升 `exog_v1`/`pulse_v2`; "
            "当前版本继续以「双轨诊断 + 冻结基线」表述, PS0 留远期观察位。",
            "- **后续若冲升版**: 须先解决 LC0 样本长度不可补的客观约束 "
            "(如引入更早可得的锂产业链价格/价差代理), 再做严格 Train/Validation 参数冻结与锁箱复测。\n",
            "## 复现\n",
            "```bash\npython p2_lc0_sensitivity.py            # 控制台\n"
            "python p2_lc0_sensitivity.py --save     # 同时写 report/p2_lc0_sensitivity.md\n```\n",
        ]
        with open("report/p2_lc0_sensitivity.md", "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print("[OK] 报告: report/p2_lc0_sensitivity.md")


if __name__ == "__main__":
    main(save="--save" in sys.argv)
