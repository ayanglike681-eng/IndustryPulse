# -*- coding: utf-8 -*-
"""报告生成: 月度状态历史与内部研究简报."""
from pathlib import Path

import pandas as pd


def calculate_state_duration_stats(df_monthly: pd.DataFrame) -> dict:
    """统计各状态历史平均/最长持续时长 (半马尔可夫简化版).

    找状态切换点 → 切分 episode → 按状态聚合持续月数.
    """
    df = df_monthly.copy()
    df["state_change"] = df["state"] != df["state"].shift(1)
    df["episode_id"] = df["state_change"].cumsum()
    stats = {}
    for state in ["EXPANSION", "OVERHEAT", "CONTRACTION", "BOTTOMING"]:
        episodes = df[df["state"] == state].groupby("episode_id").size()
        if len(episodes) > 0:
            stats[state] = {
                "mean_duration": float(episodes.mean()),
                "max_duration": int(episodes.max()),
                "count": int(len(episodes)),
            }
    return stats


def generate_investment_brief(df_monthly: pd.DataFrame, stats: dict, cfg: dict = None) -> str:
    """仅展示样本观测，不输出配置中的投资策略。"""
    if cfg is None:
        import yaml
        cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    val = cfg["validation"]
    current = df_monthly.iloc[-1]
    state = current["state"]
    trade_date = pd.to_datetime(current["trade_date"])
    duration = df_monthly.groupby(
        (df_monthly["state"] != df_monthly["state"].shift()).cumsum()
    ).size().iloc[-1]
    return f"""# {cfg['industry']['name']}行业研究简报（{trade_date:%Y-%m}）

> `{val['spec_version']}` · **{val['status']}** · 仅供内部诊断。{val['external_use']}。

## 样本末月

- 模型状态为 `{state}`，已持续 {duration} 个月
- 健康度为 {current['health_score']:+.0f}，取值范围为 −3 至 +3
- 行业分化度（CSAD）为 {current['csad']:.4f}
- 信用利差（Phi）为 {current['phi']:.4f}

## 历史参考

该状态在样本内共出现 {stats[state]['count']} 段，平均持续 {stats[state]['mean_duration']:.1f} 个月，最长持续 {stats[state]['max_duration']} 个月。

行情样本截至 {cfg['data']['end_date']}。月末日期是统计标签。模型仅用于回顾样本内的周期状态，无法可靠预测拐点。
"""


def write_brief(monthly, cfg, output):
    path = Path(output) / "investment_brief.md"
    stats = calculate_state_duration_stats(monthly)
    path.write_text(generate_investment_brief(monthly, stats, cfg), encoding="utf-8")
    return path


def write_state_history(monthly, output):
    path = Path(output) / "state_history.csv"
    monthly.to_csv(path, index=False)
    return path


class ReportGenerator:
    """兼容原有调用，跳过验证时保留已有报告。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg

    def run(self, features, validation_result, args) -> dict:
        Path(args.output).mkdir(parents=True, exist_ok=True)
        outputs = {
            "state_history": self.generate_state_history_csv(features, args),
            "investment_brief": self.generate_investment_brief(features, validation_result, args),
        }
        if validation_result:
            outputs["validation_report"] = self.generate_validation_report(validation_result, args)
        return outputs

    def generate_state_history_csv(self, features, args) -> str:
        return str(write_state_history(features, args.output))

    def generate_validation_report(self, validation_result, args) -> str:
        from run_validation import write_validation_report
        write_validation_report(self.cfg, validation_result, args.output)
        return str(Path(args.output) / "validation_report.md")

    def generate_investment_brief(self, features, validation_result, args) -> str:
        return str(write_brief(features, self.cfg, args.output))
