# 冻结 v14 的正文证据专项评估

本次固定 24 道题、16 个财报上下文，未复用留档的试验上下文或完全相同的表。定义组为八道数据集原题，其中 test_gold 3 道、dev 4 道、train 中单独留出 1 道。财务部分来自 8 个未参与本项目试验的 train 上下文，每份各写一道需要识别口径的取数题和一道缺证据或口径冲突反例。财务题按原文和表格核对金额、段落和单元格。此为定向专项，财务样本需要的关系彼此相似，报告不估计发行人级迁移或整个 TAT-QA 的准确率。

同一模型、每题最多四次工具调用和六次模型决策。v13 与冻结 v14 共用构图结果。原始组使用同一正文检索与摘录接口，财务题直接向模型提供原表。模型运行阶段只读取问题和源证据，评分字段和失败标签在记录预测之后读取。16 个上下文均生成了结构解释并进入图谱输出。

## 结果

| 指标 | v13 | v14 | 同正文工具的原始表文组 |
| --- | ---: | ---: | ---: |
| 定义严格匹配且引用标注段落 | 1/8 | 6/8 | 6/8 |
| 混合题数值严格匹配 | 7/8 | 3/8 | 8/8 |
| 混合题数值正确且覆盖所需段落与单元格 | 0/8 | 3/8 | 8/8 |
| 反例查到标注段落并明确拒绝 | 0/8 | 8/8 | 7/8 |

原始组有一题同时引用数值和列头。只接受完全相同的细粒度单元格列表时是 7/8，允许附加证据则为 8/8。v13 的独立检索日志中没有检索段落动作，因此跨组对比使用实际引证或在 ReAct 轨迹看到了哪个段落。

v14 在定义组命中全部八个参考段落。两题因为比严格参考摘得更短而失分。例如 TCE 收入题省略了比较航次租船与定期租船收入的用途。另一题省略了定义句的主语和引导表达。原始组的相同正文路径表现一致。

v14 在全部八道混合题都找到参考正文。三个带独立注号的重述列全部建成合格关联并答对。其余五个未得到从正文覆盖期望观测的口径链接，涉及一张行内编号重述、两张叙述式重述、两张准则反事实列。v13 在七题读到了正确金额但没有同时引用所需正文。v14 拒绝使用无法验证的关联完成金额问答。

八道反例中，v14 全部在看到参考正文后弃答，只有一道实际调用财务工具并触发口径保护。另七道由模型基于已见证据主动停止。原始组有一道返回了重述金额来回答原报金额；v13 有一道返回准则说明而未显式拒绝，未产生错误的数值结果。这些指标区分了安全停止与程序校验是否被实际触发。

## 新增文件和字段

| 文件 | 用途和字段 |
| --- | --- |
| `configs/scoped_evidence_independent.json` | `definitions` 固定各划分配额，`financial` 保存逐表混合题和配对反例，`layout` 是表头或脚注写法。 |
| `scripts/prepare_scoped_independent.py`、`scripts/evaluate_scoped_independent.py` | 固定样本、建共用图谱、运行三组预测并按证据与执行阶段评分。 |
| `outputs/scoped_evidence_independent/manifest.json`、`prediction_manifest.json` | `dataset_sha256`、`release_sha256`、`graphs_sha256` 绑定数据、冻结版本和共享图谱，`budgets` 约束工具与模型轮数。 |
| `outputs/scoped_evidence_independent/predictions.jsonl` | 每条的 `trace.events` 记录检索候选、片段选择、绑定、取数、返回或放弃。 |
| `outputs/scoped_evidence_independent/scope_links.json` | 根据源证据生成的 `binding_id`、表头 `anchors` 及覆盖的 `observations`。 |
| `outputs/scoped_evidence_independent/scored.jsonl`、`failure_queue.jsonl` | `paragraph_retrieved`、`paragraph_cited` 记录召回和引证，`link_covers_expected_operands`、`operand_cells` 记录覆盖和实际选择，`grounded_refusal`、`observed_tool_failures` 区分模型弃答与工具校验。 |
| `outputs/scoped_evidence_independent/report.json` | `summary` 分组汇总三条路径，`hybrid_layouts_v14` 展示布局覆盖。 |

使用当前 Conda 环境运行 `python scripts/prepare_scoped_independent.py` 和 `python scripts/evaluate_scoped_independent.py run`。有预测存档时可执行 `score` 离线复算。
