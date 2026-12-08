# 结构化图谱问答试点

新增命令 query-observations 从构图阶段导出的 observations.json 取数。query 参数由人工根据问题及图谱标签编写。执行时只读观测和参数，评分时再读取参考答案。

| 操作 | 参数和结果 |
|---|---|
| lookup | 单个 selector，返回匹配观测的标准化值。 |
| difference | 两个 selector 按比较期、基期排列，计算前者减后者。百分比差以比例形式保存，0.005 对应 0.5 个百分点。 |
| growth_rate | 两个 selector 按比较期、基期排列，计算（比较期减基期）除以基期，返回比率。基期为零或负值时返回无法使用的原因。 |
| sum | 两个或更多 selector，要求同一期间和可兼容的口径，显式指定不重复的明细类别。合计、缺失类别和比率会被拦截。合计检测依赖类别标签，本次覆盖 Total、Subtotal、Net Sales；无完整类别层级可供判断嵌套。 |
| text | 单个 selector 和 relation，从所选观测返回唯一直接适用的文本片段。 |

selectors 中 metric 为必填指标，period、category、subject、unit、scope 分别表示期间、类别、主体、单位及适用范围。各值按图谱维度标签匹配，忽略大小写和连续空格。每个 selector 需要定位唯一的观测。presentation 默认为 signed，保留数字正负；magnitude 输出绝对值，适用于询问流失规模等情况，轨迹同时保留原带符号结果。relation 支持 description、footnote、scope、policy，用于 text 操作。

支持结构化查询文件及 CLI。可将 qa_pilot_cases.json 中任意单个条目的 query 对象另存为查询 JSON。

```powershell
python -m fibo_hybridqa query-observations --query-file query.json --observations outputs/interpreted_graphs/development/78256e14c29fa388/observations.json
python scripts/evaluate_qa_pilot.py
```

## 文件用途与字段

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/qa_operators.py | 定义参数模型，筛选观测，检查单值匹配及计算兼容性，生成证据轨迹。 |
| src/fibo_hybridqa/__main__.py | 提供 query-observations 命令、--query-file 和 --observations 参数。 |
| configs/qa_pilot_tables.json | 固定本轮独立于先前构图调试的 3 个源上下文。evaluation 数组为上下文 ID。 |
| configs/qa_pilot_cases.json | 固定人工查询方案。id 为用例 ID，group 为分组，graph 为观测文件，query 为执行参数，question_id 指向 TAT-QA 原问题。自拟题使用 question 和 expected。probe_cell 为已知失败用例中供核对的原表位置。 |
| scripts/evaluate_qa_pilot.py | 执行结构化方案后读取问题参考答案，输出逐题轨迹和汇总。 |
| outputs/qa_pilot/interpretation 和 graphs | 三份新财报的表格解释、观测、RDF 和构图问题，字段沿用 table_interpretation_zh.md。 |
| outputs/qa_pilot/traces.jsonl | 每行一道题的选择条件、实际操作数、计算和证据。 |
| outputs/qa_pilot/evaluation.json | 分组评估汇总。 |
| docs/qa_pilot_zh.md | 本说明。 |

| 轨迹字段 | 含义 |
|---|---|
| case_id、group、question、question_id | 试点用例标识、分组、问题文本、TAT-QA 原题标识。自拟用例的原题标识为 null。 |
| graph、context_id | 输入观测文件及财报上下文 ID。 |
| query | 实际执行的结构化方案。 |
| steps | 依次保存 filters 和 matched_cells，计算时保存 formula 和 values，文本题保存 text_evidence。使用 magnitude 时记录原 signed_value。 |
| operands | 选中观测的 ID、短位置、源位置、原值、标准化值、换算系数、维度绑定与原文证据。 |
| answer | kind、value、unit 分别保存答案类型、十进制或文本结果、单位类型。百分比观测以比例保存，percentage_point_fraction 乘以 100 后为百分点。 |
| status、failure | answered 或 failed。失败时 stage 指查询参数、取数、证据或计算阶段，code 给出具体原因。 |
| expected、matched_reference | 评分参考和是否匹配。expected 包含 kind、value、可选 tolerance，或控制用例的 failure_code。 |
| source_issues | 已标明 probe_cell 时从构图问题报告读取的原表问题，帮助区分区间或倍率缺失与检索未命中。 |

evaluation.json 的 groups 中，control 测试预期拦截，development 是已有产品表，tatqa 是新财报上的抽选题。每组 cases、answered、matched_reference 分别为题数、出答案数、匹配参考数。failures_by_code 统计失败原因，mismatch_cases 列出与参考不同的题。scope 描述本轮评估边界。

本轮查询方案按已经生成的图谱标签编写，选了 TAT-QA 训练划分中的 8 道题，用于验证结构化执行。初跑发现流失规模的符号呈现需单独表达，随后加入 magnitude 并复跑。参考数值保留原数据集尺度，评分前将千位金额、百分数统一为标准化数值。百分比使用 0.00005 比例单位的容差，对应保留两位百分数小数的半个舍入单位。当前结果属于工程试点，生产条件下的自然语言规划和正式 EM/F1 仍待测量。

复现新表构图可执行以下命令。

```powershell
python -m fibo_hybridqa interpret-tables --cohort evaluation --profile configs/qa_pilot_tables.json --output outputs/qa_pilot/interpretation
python -m fibo_hybridqa build-interpreted --analysis-dir outputs/qa_pilot/interpretation --output outputs/qa_pilot/graphs
```

