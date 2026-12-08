# 图谱工具上的 ReAct 试点

候选运行器 v11 复用 v10 的构图路径。每一轮模型接收问题、当前图谱目录、可调用工具、已观察结果和剩余预算，再选择一个动作。检索扩展当前候选视图，数值工具执行现有类型化算子，期间工具复用已有年份比较和表头取证。程序核验结果中的原文坐标与引文。结束动作引用已经执行成功且有有效证据的结果 ID，由程序复制该答案。每题最多执行 4 次工具，模型轮数另有上限。完全相同的调用在同一个工作视图中只执行一次。

这次固定既有图谱和题目，评估 6 道常规题、2 道裁剪候选的压力题和 1 道未支持的阈值计数题。常规组额外执行现有 v10 路径。单工具组与多步组使用完全相同的起始候选、工具、模型和提示词，工具预算分别为 1 和 4，均有模型结束轮。压力组把初始候选截为 1 或 2 条，用来隔离补检能力，v10 没有参加人工裁剪的对照。

| 修订协议 | v10 | 同工具单次调用 | ReAct 多次调用 |
| --- | ---: | ---: | ---: |
| 常规题答对且引齐证据 | 6/6 | 5/6 | 6/6 |
| 裁剪压力题答对且引齐证据 | — | 0/2 | 1/2 |
| 未支持的阈值计数题 | 弃答 | 弃答 | 弃答 |

常规占比题的初始候选缺 Americas 收入位置 r3c1。多步组先补检，再与已有的 r8c1 计算占比，返回约 63.92%，引用两个位置。首轮另一道压力题完成了先报告期间缺项、再补查三个年份、重做比较、引用工具结果的完整链路。修订协议回放同题时仍重复发出比较请求，直到最后一轮才补到观测，来不及计算后收束。

首轮常规题的多步成绩为 3/6，压力题为 2/2。工具协议改进基于同批题的轨迹，修订结果是同题复测。两次都保留。本试点验证运行机制，接入流水线训练阶段的自动 Judge 回路和未见题评估尚待完成。阈值筛选计数工具尚未实现。

## 新增文件和字段

| 文件 | 用途和字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/react_agent.py` | 工具合同、行动观察循环、预算和带证据的结束动作。 |
| `src/fibo_hybridqa/candidate/react_runtime.py` | v11 入口，复用 v10 构图和金额修订发布清单。 |
| `configs/react_agent_pilot.json` | `cohort` 区分常规、裁剪压力及未支持题。 `initial_limit` 设置压力题的初始候选数。 |
| `scripts/evaluate_graph_react.py` | 加载固定图谱，运行 v10、单工具和多步条件并评分。 |
| `outputs/react_agent_pilot/refined_protocol/manifest.json` | `graphs_sha256`、`sources_sha256`、`prompt_sha256` 和 `action_schema_sha256` 固定图谱、源材料与工具协议。 |
| `outputs/react_agent_pilot/refined_protocol/traces.jsonl` | `arms` 保存各组作答和评分。 `events` 逐步保存 `action`、`observation`、`execution` 和使用统计。 `added_cells` 是补检位置，`final_operand_cells` 是最终工具实际使用的位置，`final_result_id` 引用最终结果。 |
| `outputs/react_agent_pilot/refined_protocol/report.json` | `cohorts` 汇总答案与完整证据，`adaptive_successes` 记录补检所得观测实际参与正确作答的题。上一级目录保留首轮结果。 |

可在现有 Conda 环境运行 `python scripts/evaluate_graph_react.py` 重新生成修订版结果。模型调用可能给出不同轨迹。
