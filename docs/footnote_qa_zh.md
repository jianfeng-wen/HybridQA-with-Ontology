# 表格与脚注联合问答

本轮为构图增加两类来源明确的脚注观测。授信脚注通过表格行的脚注号、报告截止日、金额符号及单位锚定到对应总额。税务脚注通过行号标记、明确年份和欧元金额锚定到对应税费。两个模板针对本轮验证的授信和并购税务表述，其他写法仍需要单独验证。

表头 2018 €m 的年度来自期间维度，€ 表明 EUR，m 表示百万。观测保留原数值、倍率、原表头证据并新增 currency。单独的 $ 不用于推断具体币种。

## 改动与输出

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/footnote_observations.py | 从与表格行关联的明确脚注提取同期间金额并建立分解关系。 |
| src/fibo_hybridqa/table_interpretation.py | 认可 €m 证据，把脚注金额和分解关系同时写入 JSON 与 RDF。 |
| src/fibo_hybridqa/qa_operators.py | 增加 remainder 操作。查得证据关系并验证期间、主体、类别、范围、单位兼容后，执行总额减去组成项。 |
| src/fibo_hybridqa/query_planner.py | 将分解关系的结果指标和双方筛选条件提供给模型，覆盖承诺、未承诺授信与税务扣除。 |
| tests/test_query_planner.py | 为既有测试提供观测 ID，覆盖新目录构建时的索引合同。 |
| scripts/evaluate_footnote_qa.py | 验证 RDF、运行倍率和关系检查、调用规划器执行问答，然后按参考答案评分。 |
| outputs/footnote_qa/graphs | 重建的税务、授信和终止经营图谱，子目录含 observations.json、issues.json 和 graph.ttl。 |
| outputs/footnote_qa/regression_development、regression_evaluation | 用更新后的构图程序重跑旧表，用于回归核对千位和百万倍率。 |
| outputs/footnote_qa/traces.jsonl、evaluation.json | 逐题规划与执行证据，以及问题与程序检查汇总。 |

## 新字段

| 字段 | 含义 |
|---|---|
| observations[].source_type | table_cell 是表格单元格，paragraph 是脚注段落。 |
| observations[].cell_id | 常规观测为 r行c列。脚注观测使用 footnote:段落短位置:年份，例如 footnote:p3:2019。 |
| observations[].source_id、evidence | 原始源位置，以及完整脚注、行标题和单位等原文证据。 |
| observations[].status | explicit_footnote 表示由明确脚注模板提取，model_interpreted 表示来自表格解释。 |
| observations[].currency | 由证据识别的具体币种，本轮支持欧元 EUR；null 表示未确定或不适用。 |
| dimensions[] | 新增脚注指标仍沿用现有 id、kind、label、evidence、unit_kind、scale 字典格式。 |
| decompositions[].id | 分解关系标识，按两个观测 ID 生成。 |
| decompositions[].whole、component | 被减数和扣除项的观测 IRI。 |
| decompositions[].result_metric、evidence | 减法结果的指标名称和支持两项分解关系的原文。 |
| issues.json 的 text_metrics、decompositions | 保存本次补入的脚注指标和关系，用于核查构图过程。 |
| 构图 summary.json 的 text_observations | 每份源表得到的脚注观测数量。 |
| plan.query.result_metric | remainder 查询要求的结果指标名称，其他算子使用 null。selectors 依次为被减数和扣除项。 |
| execution.steps[].decomposition | 算子核实并实际使用的关系及其证据。缺失、反序或对象不符时返回 unverified_decomposition。 |
| execution.operands[].source_type、currency | 操作数来源类型和已证实的币种。execution.answer.currency 在结果明确为该币种金额时提供。 |
| RDF 的 ObservationDecomposition、hasWhole、hasComponent、resultMetric、currencyCode | 分解关系类型、两端观测、结果指标和已确定的货币代码。 |

traces.jsonl 延续规划轨迹字段。添加 question_id（TAT-QA 问题编号，自拟核对为 null）、case_id（自拟核对编号）、group（回归、新题或自拟核查组）、reference_cells（有序参考位置）、expected（参考值、容差或失败码）、evidence_match（位置是否匹配）、answer_match（答案或预期拒答是否吻合）。

evaluation.json 的 checks 是倍率、币种及关系检查结果。groups 的 cases、evidence_match、answer_match 是题数、证据匹配数、答案或预期拒答匹配数。text_observations 统计脚注观测总数，failure_codes 汇总执行或规划失败原因，其中可能含预期拒答。

## 复现

```powershell
python -m fibo_hybridqa build-interpreted --analysis-dir outputs/planner/interpretation --output outputs/footnote_qa/graphs
python -m fibo_hybridqa build-interpreted --cohort development --output outputs/footnote_qa/regression_development
python -m fibo_hybridqa build-interpreted --cohort evaluation --output outputs/footnote_qa/regression_evaluation
python scripts/evaluate_footnote_qa.py
```

试点覆盖 4 道回归题、1 道此前未用的 TAT-QA 题及 2 道基于既有原文编写的补充题。税务新题来自已用于调试的财报，外推到其他财报的表现仍需验证。规划回归时修正了模型把图谱中未使用的范围标签放进查询选择器的问题，可选标签现在来自实际观测绑定。

