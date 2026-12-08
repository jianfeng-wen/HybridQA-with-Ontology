# 文本证据选择与原文片段回归

先由自然语言规划器在图谱上定位观测。文本执行从该观测的所有直接关联中构建候选，不依赖规划器选出的单一 relation 作为过滤条件。模型根据问题选择一条候选并提取连续原文。程序核对候选、链接片段和来源段落，输出段落内的位置。候选缺失、位置不唯一或片段无法逐字验证时会报告失败。结构化 query-observations 的旧调用仍使用原有按关系取文本的行为。自然语言入口 answer-observations 使用新的两阶段执行。

## 文件用途

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/text_evidence.py | 解析已关联段落、选择证据和校验原文片段。 |
| src/fibo_hybridqa/query_planner.py | 让文本计划优先定位正确的观测，并接入新的证据选择流程。 |
| src/fibo_hybridqa/qa_operators.py | 接收可选的文本执行回调，保留现有结构化入口。 |
| tests/test_text_evidence.py | 验证连续片段、偏移量、间接链接和来源不唯一时的行为。 |
| scripts/evaluate_text_revision.py | 对已知 3 题、冻结 20 题和新 8 题生成可对照的轨迹。 |
| outputs/text_qa_revision/fresh/sample.json | 新题清单。dataset_sha256 固定 dev 数据，seed 记录抽样种子 320，sampling 说明筛选，questions 保存 question_id、context_id、stratum。 |
| outputs/text_qa_revision/fresh/profile.json 和 sources.jsonl | evaluation 是构图上下文 ID 列表，sources 每行保存一份表格与段落原文。 |
| outputs/text_qa_revision/fresh/interpretation 和 graphs | 6 份新财报解释与图谱，字段沿用表格构图说明。 |
| outputs/text_qa_revision/{known,regression,fresh}_traces.jsonl | 对应组的逐题问答、证据和诊断。 |
| outputs/text_qa_revision/{known,regression,fresh}_evaluation.json | 样本、提示词指纹和各组分数。 |

## 新字段

| 字段 | 含义 |
|---|---|
| execution.steps[].text_selection.candidates | 传给选择器的候选目录，含 candidate_id、段落 source_id 和 relation。模型同时接收问题与各链接的原文 quote。 |
| text_selection.decision | 模型原始决定。status 为 answered 或 insufficient_evidence，candidate_id 和 span 为候选和摘录，拒答为 null。 |
| text_selection.usage | 证据选择调用的服务端用量。顶层 usage 仍为规划用量。 |
| text_selection.selected | 程序认可的摘录，含 candidate_id、source_id、relation、span、start、end。偏移从原段落第一个字符开始，左闭右开，以 Python 字符计数。 |
| execution.steps[].text_evidence | 最终被选用的原图谱关联。 |
| failure.code | no_linked_candidate、text_model_request_error、incomplete_span_decision、invalid_span_decision、insufficient_text_evidence、unknown_text_candidate、span_not_unique_in_link、ambiguous_quote_location 对应无候选、调用失败、输出不完整、结构不合法、模型拒答、候选不存在、摘录无法唯一定位、所引用文字在原段落中位置不唯一。 |
| graph_candidate_hit、anchor_candidate_hit | 参照段落在全图可用的直接关联或本题已定位观测的候选中是否存在。尚未进入选段时 anchor_candidate_hit 为 null。 |
| paragraph_hit、span_source_exact | 最终使用的段落是否命中标注，及原文切片是否逐字等于答案。未输出片段时 span_source_exact 为 null。 |
| baseline_match、baseline_paragraph_hit | 数值修订版的同题结果。新题没有旧版记录。 |
| diagnostic | 优先记录构图缺口、锚点缺口或段落/摘录问题，其他情况记录规划等阶段。段落覆盖缺口也可能出现在可通过表格直接回答的题里。 |
| used_table_cells、used_paragraphs、gold_paragraphs | 实际用到的表格位置、段落位置以及参照段落。 |
| answer_match、gold_answer、gold_scale | 冻结规则的答案匹配结果及数据集参考答案和尺度。 |

汇总的 stage 为 known、regression 或 fresh。sample_sha256、planner_prompt_sha256、span_prompt_sha256、model 记录输入版本。arms 下分别统计 questions、answer_match、baseline_match、paragraph_eligible（具有段落标注）、graph_candidate_hit、anchor_candidate_hit、paragraph_hit、source_verified_spans、diagnostics。计数以题为单位。

## 结果

已知 3 道文本题从 0/3 提升到 3/3。三题的参照段落都在原观测的直接候选中，最终摘录都通过原文定位核验。

重跑冻结 20 题，表格组维持 11/20，表格＋文本组从 10/20 提升到 14/20，原来正确的问题均保持匹配。新增的 4 道正确题中，3 道是上述文本题，另 1 道是平均值题的模型规划变化。纯表格计算题两组均维持 5/8。

新题来自 TAT-QA dev 中此前未用于调试的 6 份上下文，包含 4 道正文分层题及 4 道脚注分层题。分层由数据集段落关联与段首模板推定。先锁定题目，随后只用已知题调提示。新题 5/8 答案匹配，其中 2 道是直接从表格提取百分比。4 道进入摘录的题全部命中参照段落及通过原文定位，其中 3 道严格匹配，1 道摘录包含多余的日期文字。2 道题需要尚未支持的按条件筛选或排序。小样本只用于诊断本轮改动。

## 复现

使用已固定的样本并在项目根目录运行。

```powershell
python scripts/evaluate_text_revision.py known
python scripts/evaluate_text_revision.py regression
python scripts/evaluate_text_revision.py fresh
```

如需重新构图新题，使用 fresh/sources.jsonl 和 fresh/profile.json 运行 interpret-tables，再用 build-interpreted 将图写入 fresh/graphs。回归组保持使用数值修订版的同一图谱。

