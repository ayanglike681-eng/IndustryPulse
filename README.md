# IndustryPulse — 行业景气度与风险状态监测仪表盘

本项目用市场分化度、营收动量和信用利差研究新能源行业的周期状态。当前版本 `rev_mom_v1` 已冻结为实验基线，仅供内部诊断，不对外输出 PE/VC 周期建议。

## 核心能力

- **行业分化度 (CSAD)**:同行业公司收益率横截面绝对离散度,分化越大越可能处于周期拐点
- **信用环境指数 (Phi)**:信用利差扩大 = 融资环境收紧,影响 PE/VC 募资与退出
- **营收动量**根据营收同比增速及其变化打分，财务数据缺失时使用价格动量。VIX 未启用。
- **行业周期四状态机**:EXPANSION / OVERHEAT / CONTRACTION / BOTTOMING
- **多方法验证**:样本外、置换检验、事件验证、策略回测,避免单一指标误判
- **半马尔可夫持续时间**:分析各状态历史平均持续期,判断煎熬期长度

## 目录结构与入口

**主入口**为 `industry_pulse.py`。当前版本已冻结，已有归档库时只读取已保存的月度状态，更新报告文件。

```
IndustryPulse/
├── industry_pulse.py          # ★ CLI 正门: 采集→指标→验证→仪表盘→报告
├── config.yaml                # 配置 (行业/股票池/阈值/状态机)
├── requirements.txt
├── src/                       # 核心引擎 (稳定层, 正门调用)
│   ├── data_fetcher.py        # 数据采集 (新浪行情 + 同花顺财务 + 中债利差CSV → SQLite)
│   ├── db.py                  # SQLite 管理
│   ├── indicators.py          # CSAD / 营收momentum / Phi / 健康度 / 四状态机
│   ├── validator.py           # 多方法验证 (样本外/置换/事件/回测)
│   ├── visualizer.py          # Plotly 核心图
│   └── report_generator.py    # CSV + MD 报告
├── build_report.py            # 中英文对照仪表盘 (R09 模板, 独立产出)
├── run_dashboard.py           # 分阶段: 状态时间轴图 + 研究简报 (调试用)
├── run_validation.py          # 分阶段: 验证报告 + 回测曲线 (调试用)
├── test_pipeline.py           # 分阶段: 新浪源抓取管道自检 (调试用)
├── docs/                      # 方法学文档 (ARCHITECTURE / VALIDATION / LESSONS)
├── data/                      # SQLite 库和行情缓存由本机保存，信用利差 CSV 纳入 Git
├── report/                    # 产出目录 (git 忽略)
├── examples/                  # 示例占位
└── tests/                     # 单元测试
```

## 安装

```bash
python3 -m pip install -r requirements.txt
```

## 使用

在项目根目录运行归档复现。建议使用 `--skip-fetch`，缺失本地数据库时会直接报错，避免联网。

```bash
python3 industry_pulse.py --skip-fetch --output ./report
```

- `baseline_only: true` 且数据库已存在时，主入口和三个报告脚本均以只读方式打开静态快照，不重算状态、不更新原表。需要包含 `industry_state` 的完整快照。如有未合并日志，先获取已完成检查点的独立副本。
- 首次建库时，省略 `--skip-fetch` 会联网采集并写入新库。上游可能修订数据，复现原始结果应使用原快照。
- `--industry`、`--start`、`--end` 用于核对配置。与配置不符时退出，避免误标报告。输出目录无需尾斜杠。
- `--skip-validate` 保留已有验证报告和回测图。双语仪表盘的验证四维仍为归档展示值，验收以验证报告为准。

| 产物 | 单独刷新入口 |
|---|---|
| `state_history.csv` 月度状态 | 主入口 |
| `industrypulse_新能源_YYYYMMDD.zh.html` 和 `.en.html` | `python3 build_report.py` |
| `validation_report.md` 和 `backtest_curve.html` | `python3 run_validation.py` |
| `investment_brief.md` 内部研究简报和 `state_timeline.html` | `python3 run_dashboard.py` |

离线测试使用标准库 `unittest` 与临时数据库，执行 `python3 -m unittest discover -s tests -v`。手动联网自检 `test_pipeline.py` 使用内存数据库。

## 设计取舍

- **固定股票池**使用 30 家公司快照，按当日有效收益率计算 CSAD。
- **混频处理**:日度市场指标捕捉短期情绪,季度财务确认基本面,前向填充 + 月度聚合对齐
- **分位数动态阈值**使用截至当月的历史数据，满 12 个月后开始计算。

## 验证框架 (rev_mom_v1)

**北极星 = PE/VC 周期雷达**: 回答"现在处于什么周期", 不是择时策略, 也不是事件预测工具。交易指标 (夏普/回撤/事件匹配率) 为**辅 KPI**, 仅作附注, 不参与验收。

以 `run_validation.py` 实时生成、`report/validation_report.md` 为准, 权威方法论见 [docs/VALIDATION.md](docs/VALIDATION.md):

**主 KPI (核心验收)**

| 指标 | 当前实测 | 说明 |
|------|---------|------|
| 状态转移提前量 | 均值 -4.5 月 (提前 0/滞后 2/漏报 3) | 拐点提示滞后 |
| 稳定性 (置换+持续期) | p<0.0001, 平均持续 5.71 月, 翻转率 16% | 信号非随机, 状态不抖 |
| 单边误判率 | CON 漏报 80%, OVH 迟滞均值 2.2 月 | 误报控制不达标 |

**漏报率核对**见验证报告第 3.3 节。冻结验收保留包含 `CON->OVH` 在内的 5 个事件，漏报 4 次（80%）。仅统计目标为 CON 的 4 个事件时漏报 3 次（75%），此诊断不参与红线。

**辅 KPI (交易对照, 仅附注)**: 夏普 0.388 vs 买入持有 0.561; 回撤 -69.2% vs -63.7%; ±2 月事件匹配率 0%。历史价格 momentum 口径曾为回撤 -51.1% vs -61.4%、匹配率 17%, 仅作对照行。

**验收判定: 实验口径** — 连续 CON 漏报 4 次触发红线 (阈值 ≥2), `rev_mom_v1` 已归档为基准线, 仅用于内部诊断, **不对外输出 PE/VC 周期建议**, 不回改本版本 (改动须升版)。退出实验口径的准入条件见 [docs/VALIDATION.md](docs/VALIDATION.md)。

> **已冻结归档 (2026-12-22)**: 项目停在「`rev_mom_v1` 实验口径基线 + 双轨分账诊断 + `promoted=false`」, 不构成已放行策略。数据源阻断说明、唯一重启信号与防误读体检见 [docs/ARCHIVE_SNAPSHOT.md](docs/ARCHIVE_SNAPSHOT.md) — 翻旧报告前请先读此快照。

**补充评估 (不参与红线)**: 事件清单在 `config.yaml validation.events` 分 `core`(6 个原极端事件, 红线判定) 与 `extended`(4 个**内生指标拐点对照**, 补齐 Test 段); 匹配率 75%、提前量均值 -0.8 月。**同源循环提醒**: extended 锚点取自项目自身财务/信用数据, 与状态机输入同源, 该数字仅作内部自洽体检, 不等同独立外部事件验证。另有**空窗误报记账**统计无事件期独走行为 (Test 段 4 空窗月/0 风险月, 样本量小), 避免无事件期成盲区。P1 降滞后须把"空窗不误报"与"拐点不迟滞"放同一张对照表联合评估, 详见 [docs/VALIDATION.md](docs/VALIDATION.md)「P1 前置方法论注脚」。

**口径冻结 + 严格分段 OOS**: `config.yaml validation` 锁定 `rev_mom_v1` 版本元信息; Train (2020-01~2023-12 校准) / Validation (2024-01~2025-06 调参) / Test (2025-07~2026-08 锁箱只跑一次) 三段严禁全样本调参。详见 [docs/VALIDATION.md](docs/VALIDATION.md)。

**禁区声明**: 当前营收 momentum 口径不承担短期择时与事件精确卡点 (±2 月)。

**方法论演进**: v1.0 全历史分位数存在 look-ahead bias (事件匹配率虚高至 50%), 已修正为滚动窗口 (expanding min_periods=12); momentum 从价格二阶导升级为营收增速后验证结论方向性变化, 旧结论保留作对照。

详见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 [docs/VALIDATION.md](docs/VALIDATION.md).

## 维护提示 (防脱节)

- **验证数字单一数据源**: `run_validation.py` 调用 `src/validator.py` 实时计算, 写入 `report/validation_report.md`; `config.yaml validation` 存口径元信息/状态与准入条件/分段/红线/事件清单/空窗规则/历史基线。`docs/VALIDATION.md` 是权威方法论, 快照数字需与报告对齐。
- **扩充事件 ≠ 改口径**: 事件清单分 `core`(红线判定, 冻结) 与 `extended`(内生指标拐点对照, 同源循环, 仅自洽体检); 红线只用 core, extended 与空窗误报单独记账。仪表盘角标从 `validation.status` 动态读取口径状态。
- **口径变更必须升版**: 改 momentum/股票池/分位数/区间任一项 → 更新 `config.yaml validation.spec_version` 与 `frozen_rules`, 重切分段, 重新冻结。锁箱段跑过后不得回头改口径。
- **仪表盘 KPI 动态**: `build_report.py` 的 `build_kpi()` 读实时状态/健康度/CSAD/持续期; 验证四维 (`VALIDATION`) 为阶段性展示值, 改结论需同步 `docs/VALIDATION.md`。
- **P1 工具 (只读, 不动 rev_mom_v1)**: `p1_diagnose.py` 滞后归因诊断 (`docs/P1_DIAGNOSIS.md`); `p1_evaluate.py` 提供 `evaluate_candidate(monthly, name)` 三侧验收矩阵; `p1_candidates.py --save` 单变量对照实验 C1/C2/C3 + 第二轮保守变体 (`docs/P1_EXPERIMENTS.md`, 同框表 `report/p1_candidate_matrix.md`); `p1_evaluate.py` 硬约束 H1 翻转<25% / H2 最短regime≥3 / H3 Test空窗≤基线; `p1_time_alignment.py --save` 第 3 步时间对齐专项 (去抢跑 / C3v 防作弊复测 / C4 判据, `docs/P1_TIME_ALIGNMENT.md`, 表 `report/p1_time_alignment.md`)。
- **P1 阶段性结案**: 时间对齐后真实提前量 -6.5 月、CON 漏报 80%, C3v 去抢跑后 Test 空窗 25% (H3 FAIL), C4 治不了漏报 → 触发结案条件, **不升 rev_mom_v2**, 结论为「营收口径在当前数据源下不适合做高频拐点雷达」(问题在数据/信号源层, 非参数层); `rev_mom_v1` 维持实验口径基准线。
- **P2 双轨架构 (只读, 不动 rev_mom_v1)**: 按 [docs/DUAL_TRACK.md](docs/DUAL_TRACK.md) 分账冻结 — 慢轨道 (`rev_mom_v1` 归档基线, 禁宣称提前预警) + 快轨道 A 提前预警轨 (LC0 锂电链, `p2_exog_pulse.py`: 2024-01 提前 +2 月、空窗 7%、门禁全过但 Train 仅 6 月未严格分段冻结) + 快轨道 B 同步确认轨 (SI0 光伏链, `p2_si0_probe.py`: 自身 q10 预注册阈值 T3=-0.214/T1=-0.116 仅 Train+Val、空窗 0%、翻转 9%, 噪声侧全过而提前量降为诊断项; 禁抄 LC0 阈值、不与 LC0 合成)。两源缓存于 `data/exog/` 与主库隔离, 写死三条防升版护栏 (角色不同门禁不同 / 禁止默认合成 / 分账冻结≠升版放行), `promoted=false` 不升 `exog_v1`/`pulse_v2`; 敏感性封口 `p2_lc0_sensitivity.py --save` 把 LC0 换成与 SI0 同构的 q10 预注册规则即翻车 2 项门禁 (空窗 7%→14%、提前量 +2→0 月), 证明单链过拟合风险、不标可升版候选, 见 `report/p2_exog_pulse.md`、`report/p2_si0_probe.md`、`report/p2_lc0_sensitivity.md`。`config.yaml` 另含 `disclosure_alignment` 可用时点规范。
- **数据区间**: `config.yaml` 的 `end_date` 决定采集终点; SQLite 在 `data/` (git 忽略), 换机器需重新采集或拷贝库文件。
- **归档复现**使用 `python3 industry_pulse.py --skip-fetch`。引擎改动需在独立版本和独立数据库中验证。
