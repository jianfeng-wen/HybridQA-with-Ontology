# FIBO 观测检索对照试点

本轮把已有审核结果接到观测检索。试点使用精算假设、无形资产、产品销售三张训练划分中的开发表。索引含 10 个观测维度映射，覆盖 81 条观测中的至少一个维度。已有审核覆盖 Product、Currency 和 Percentage。其中 Percentage 来自 FIBO 导入的 OMG Commons。无形资产的三个类别使用本轮工程核对新增的 IntangibleAsset 上位参考，每项保留表头、章节名及正文小节位置。索引保留审核用途和原文证据，映射只参与候选排序。

两组共用本地标签计分、所用图谱、规划提示词、程序算子及文本取证。FIBO 组额外按已审核术语的英文标签和定义词汇加分。同一观测使用最大的单条加分，限制泛化词叠加。两组均取前 8 个观测，将同样的图谱字段提供给 Agent，执行同样的原文与数字检查。没有用参考答案、参考单元格或原始数值作检索输入。候选无法保留分解或占比所需的完整关系时，相应关系会从候选图视图中移除。命令行原有全图入口仍可使用；试点使用候选裁剪。

## 文件和命令

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/observation_retrieval.py | 按标签及可选参考排序，构建候选图视图。 |
| src/fibo_hybridqa/__main__.py | 为 answer-observations 增加可选的 --candidate-limit 和 --fibo-observation-index。 |
| scripts/evaluate_fibo_qa.py | 构建带审核记录的索引、运行两组及输出补充排序诊断。 |
| tests/test_observation_retrieval.py | 验证定义词加分和裁剪时对不完整关系的处理。 |
| configs/fibo_qa_pilot.json | 主实验的 top_k、人工核对的 asset_additions 及 cases。 |
| configs/fibo_qa_retrieval_probes.json | 主实验之后另做的 3 个仅检索诊断题。 |
| outputs/fibo_qa_pilot/observation_index.json | 保存参考、证据和对应观测。 |
| outputs/fibo_qa_pilot/traces.jsonl | 同一道题的两组记录各一行。 |
| outputs/fibo_qa_pilot/evaluation.json | 主实验总体、分题型和逐题对照。 |
| outputs/fibo_qa_pilot/retrieval_probes.json | 单独保存探索性排序诊断及候选。 |

主配置的 asset_additions 每项含 label（原类别标签）、cell（从 0 开始的表格位置）、section（段落短编号）。cases 内 id、group、table、question 分别是题号、题型、表标识、问题；cells 是有序参考位置，value 是标准化数字，text 是需在文本答案中出现的片段，expected_abstention 标记图谱无该事实的控制题。补充诊断配置每题额外指定 top_k，cells 是无序的目标观测集合。

## 输出字段

| 字段 | 含义 |
|---|---|
| 索引 context_id、graph_sha256 | 财报标识及观测图指纹。CLI 核对后才使用。 |
| 索引 dimensions | 本地维度 ID 到参考数组的映射。每项 iri、labels、definitions 来自本地本体索引，purpose 为参考用途，review_origin 表示原审核或本轮工程补录，review_id 关联原审核条目，evidence 保存原文位置和内容。 |
| 索引 observations | cell_id 为原表位置，observation_id 是图谱观测标识，reference_dimension_ids 为该观测所关联的有映射维度。 |
| 轨迹 case_id、group、arm | 题目、组别、标签基线 labels 或增强组 labels_fibo。 |
| 轨迹 candidates | 按分数排序的位置、观测 ID、label_score（本地分）、fibo_boost（本体加分）、matches（本地匹配词）、reference_matches（加分的维度、IRI、用途、词和分值）、score（总分）。 |
| 轨迹 reference_cells、reference_ranks、all_reference_recalled | 参照单元格、其排名及是否全部进前 8。 |
| 轨迹 evidence_match、answer_match | 实际操作数是否按顺序匹配，以及是否得到参考答案或以预期理由拒答。空答案控制另记 returned_no_answer，用于区分没有返回事实与明确识别题目无证据。 |
| 轨迹 plan、execution、failure、usage、finish_reason | 沿用原问答轨迹字段。 |
| 主报告 model、top_k、planner_prompt_sha256、profile_sha256、mapped_dimensions | 模型、候选数、提示和配置指纹及映射维度计数。 |
| 主报告 arms | overall 和 by_group 按范围统计问题数、可评召回题数、全部参考召回、证据匹配、答案匹配和失败代码。 |
| 主报告 paired | case_id 定位题目；labels_ranks、fibo_ranks 比较参考排名；labels_answer_match、fibo_answer_match 比较答案。ranking_changed、candidate_set_changed、boost_applied 分别标记排序变更、候选成员变更、是否触发本体加分。 |
| 诊断 scope、items | 说明探索性质；各题 labels_candidates、fibo_candidates 是排序明细，labels_reference_hits、fibo_reference_hits 是命中的目标观测数。 |

## 本轮结果

12 道主实验题上两组均为 11/11 道题召回全部参考，11/11 道证据位置匹配，10/12 达到预期答案或拒答。5 道题触发 FIBO 加分，前 8 位顺序均相同。两道未匹配的题分别是成本题被误选成文本说明，以及实际通胀题没有在规划阶段识别精算假设与实际观测的差别。后一题最终因文本证据不足而未输出答案。

主实验保留了多道含本地名称的自拟题，基线候选覆盖有天花板。预先完成主实验后另做了三道弱化具体类别名的排序诊断。前 3 位正确观测数依次从 2 到 3、从 2 到 3、从 0 到 1。前两项的本地排序被合计行占据一席，资产上位概念加分后，三个成员进入前 3。商品项仍混入合计行。诊断来自同一批图与工程核对的映射，结果只说明排序可受影响。

## 复现

```powershell
python scripts/evaluate_fibo_qa.py
python -m fibo_hybridqa answer-observations --query "What was the signed change in Cheese net sales from 2018 to 2019?" --observations outputs/interpreted_graphs/development/78256e14c29fa388/observations.json --fibo-observation-index outputs/fibo_qa_pilot/observation_index.json
```

标签对照命令使用 --candidate-limit 8，增强组使用相同上限及映射索引。省略这两个参数会继续使用原有全图问答入口。

