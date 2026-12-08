# Agent 期间推理

回放 7 道由维度补足表格证据的旧题。三道需要比较同一指标的期间数值并返回年份，两道读取期间表头。另两道分别需要枚举组件与按阈值计数，交由原路径。

新增期间操作从候选观测读取报告年份和共同财年截止日。比较题由模型选择图谱中的指标和口径，以及比较方向。程序检查各期观测均处于候选子图且口径、单位、币种兼容，再比较已归一化数值。比较亏损大小时可以使用绝对值。候选缺项、并列、混合口径或缺少可核验的年份表头时返回故障。共同日期需要候选中的原文以及完整图谱中没有相冲突的日期。

| 数据 | 旧路径答对且引齐表头 | 新路径答对且引齐表头 |
| --- | ---: | ---: |
| 7 道旧题 | 0/7 | 5/7 |
| 3 张新表的 6 道自拟题 | 0/6 | 5/6 |

旧题沿用保存的 Top-8 候选和旧轨迹。新题两组使用同一 Top-8。完整图谱额外用于检查期间与比较序列是否有遗漏，比较只对已召回的观测执行。新表按已留档上下文 ID 及完整表内容查重，题目和表头证据在构图及推理前固定。金融摘要表的净利润题因图谱共享一个合并期间维度而弃答。该小样本专门评估期间操作，不适于估计整体问答准确率。

## 文件和字段

| 文件 | 用途与字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/period_reasoning.py` | 识别期间问句，核对表头，并执行最大或最小值对应年份的比较。 |
| `src/fibo_hybridqa/candidate/period_reasoning_runtime.py` | 集成候选版 v9 入口，期间之外的问句沿用已有候选推理路径。CLI 使用金额解析修复版清单。 |
| `configs/period_reasoning_validation.json` | `uid` 标识新表，`cases` 固定问句；`answer`、`cells` 分别是评估用答案和表头坐标。 |
| `scripts/prepare_period_reasoning.py`、`scripts/evaluate_period_reasoning.py` | 前者核对新样本、生成共享解释和图谱，后者在固定候选上执行并评分。 |
| `outputs/period_reasoning/manifest.json`、`evaluation_manifest.json` | 样本与评估锁定清单。 `old_graphs`、`new_graphs` 是图谱指纹，`fixed_trajectories_sha256` 绑定旧题轨迹。 |
| `outputs/period_reasoning/sources.jsonl`、`source_profile.json`、`interpretation/`、`graphs.json` | 新表原始输入、解释批次索引、已验证解释和供回放的观测图。 |
| `outputs/period_reasoning/traces.jsonl` | `candidate_cells` 保存两组共用候选，`period_route` 表示是否路由到新模块，`plan` 和 `execution` 保存指标选择、比较值和故障，`citations` 保存原文引用。 |
| `outputs/period_reasoning/report.json` | `cohorts` 汇总旧题与新表，`correct_with_header_evidence` 要求答案正确且标注坐标全部被引用，`cases` 保存逐题成败。 |

在项目 Conda 环境中运行 `python scripts/prepare_period_reasoning.py` 和 `python scripts/evaluate_period_reasoning.py` 可以复跑；评估会调用已配置的模型生成新计划。
