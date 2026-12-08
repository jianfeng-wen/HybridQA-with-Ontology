# 自然语言查询规划试点

answer-observations 对指定的单份观测图谱执行问答。模型收到问题、指标等标签、维度组合、每个组合的记录数和直接文本关联类型。模型输出一次结构化计划，算子随后读取原始观测完成计算和证据回溯。模型请求没有单元格数值、标准答案和人工查询方案。标签本身可能含日期、单位或范围文字。当前查询使用单份上下文及已有图谱标签。

## 文件

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/query_planner.py | 生成可用维度目录、调用模型、校验计划、接入算子。 |
| src/fibo_hybridqa/__main__.py | 新增 answer-observations 子命令，沿用 --query、--observations、--env-file。 |
| tests/test_query_planner.py | 检查规划请求不传入观测值，且不存在的标签在执行前被拦截。 |
| configs/planner_tables.json | evaluation 列出 3 个新构图的 TAT-QA 财报上下文 ID。 |
| configs/planner_cases.json | 固定新题名单及工程核对信息。question_id 是题目 ID，operation 和 cells 是参考操作与有序原表位置。operation 为 null 表示本轮检查是否正确识别能力边界。expected_failure_codes 可列出该题允许的拒答案原因。 |
| scripts/evaluate_planner.py | 回归组读取人工计划轨迹作对照，新题组读取数据集参考答案并统一缩放后评分。 |
| outputs/planner/interpretation 和 graphs | 新财报的解释、图谱与问题报告，沿用 table_interpretation_zh.md 的字段。 |
| outputs/planner/regression_traces.jsonl 和 fresh_traces.jsonl | 每行一个问答轨迹。 |
| outputs/planner/regression_evaluation.json 和 fresh_evaluation.json | 两组的评估汇总。 |

## 问答轨迹字段

| 字段 | 含义 |
|---|---|
| question、context_id | 问题原文和当前图谱上下文 ID。 |
| plan.status | planned 提交计划；insufficient_information 表示缺少必要信息；ambiguous 表示题意或匹配有歧义；unsupported_operation 表示算子不能表示所需操作。 |
| plan.query | 现有算子接受的查询对象。operation 是操作，selectors 是每个操作数的指标、类别、期间等筛选条件，relation 是文本关系，presentation 是有符号或绝对值输出。拒答案时为 null。 |
| plan.reason | 模型给出的计划或拒答理由，供诊断。 |
| finish_reason、usage | 模型停止原因和服务端用量统计。 |
| execution | 原算子轨迹，含 query、steps、operands、answer 和 failure。operands 带原值、标准化值和位置，steps 可含计算公式或命中的文本证据。 |
| failure | 顶层失败信息。stage 是规划、取数、计算等阶段，code 是原因，部分错误带 detail。 |
| case_id、control | 评估用例 ID 及是否属于预期拒答组。 |
| reference_operation、reference_cells、reference_text_evidence | 参照算子、操作数的单元格顺序及相关文本引用。加总比较位置集合，差额和增长率比较顺序，文本题同时核对原文引用。 |
| missing_reference_cells | 对照位置中未进入图谱的单元格，可用于定位构图覆盖问题。 |
| expected | 参考数值或文本，或上一轮控制用例的预期失败码。 |
| valid_query、operation_match | 计划进入算子且参数形状合法，以及算子名是否匹配。 |
| evidence_match、answer_match | 原文位置或片段是否与对照吻合，以及答案是否匹配。控制题相应评分为 null。 |
| control_passed | 控制题是否以预期原因拒答，普通题为 null。 |

汇总文件中 group、prompt_sha256、model 分别记录实验组、提示词哈希和模型。cases 是总数，scored 是常规题数，controls 和 control_passed 是控制题总数和通过数。valid_query、answered、operation_match、evidence_match、answer_match 均是常规题计数。missing_graph_coverage 统计至少缺少一个参考单元格的常规题，failure_codes 统计两类题的失败原因。

## 本轮结果与边界

回归组 11 道常规题均选中正确算子和证据，10 道答案匹配。剩余题的跨年口径不同，触发 incompatible_scope。4 道控制题通过。根据回归发现调整了提示词，区分商品描述、金额脚注及净损失规模的呈现方式。

新题组覆盖此前未参与构图调试的 3 份财报。其中 4 道常规题有 3 道证据和答案均匹配。未匹配的税务题因构图尚未认可 €m 的百万倍率，参考单元格 r2c2 缺失。4 道控制题中 1 道以预期理由拒答，2 道虽未出答案但理由与标注不同，1 道误把未使用授信当作未承诺授信。承诺额度来自段落脚注，未承诺额度需要结合总额度和脚注数值计算。两题的参考口径通过原文核对后修订，提示词在新题组运行阶段保持固定。本轮使用 TAT-QA 训练划分的少量题，结果用于诊断这条执行链。

## 复现

```powershell
python -m fibo_hybridqa answer-observations --query "奶酪2019年净销售额较2018年变化多少？" --observations outputs/interpreted_graphs/development/78256e14c29fa388/observations.json
python -m fibo_hybridqa interpret-tables --cohort evaluation --profile configs/planner_tables.json --output outputs/planner/interpretation
python -m fibo_hybridqa build-interpreted --analysis-dir outputs/planner/interpretation --output outputs/planner/graphs
python scripts/evaluate_planner.py regression
python scripts/evaluate_planner.py fresh
```

