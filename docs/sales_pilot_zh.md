# 产品销售图谱试点及字段说明

本次在同一批30项审核结果上应用5条工程修正，并对一份已核对的财报建立28条数值观测。数据包含6个产品类别和1个合计行，每行有2019、2018年度金额与百分比。图谱共857条RDF三元组。

年度标题位置、产品与段落的对应关系、总额行和脚注关系由工程核对后写入配置。这是固定来源的构图试点。源文件或审核结果改变时，哈希校验会要求重新核对配置。通用的表头理解和跨财报构图仍需后续实现。

## 新增和修改的文件

| 文件 | 作用 |
|---|---|
| `configs/sales_pilot.json` | 经过核对的列、行、文本关联及5条修正；同时固定输入哈希。 |
| `src/fibo_hybridqa/sales_pilot.py` | 应用修正、解析数值、复用任务schema构图、运行8项SPARQL查询。 |
| `src/fibo_hybridqa/__main__.py` | 增加 `build-sales-pilot` 命令和 `--profile` 参数。 |
| `scripts/validate_sales_pilot.py` | 检查保存后的JSON和两种RDF格式，重新运行查询，并调用已有本地HermiT校验。 |
| `tests/test_sales_pilot.py` | 检查数值解析、修正前置条件、输入保护、完整试点构图及两种格式一致性。 |
| `outputs/sales_pilot/final_review.json` | 应用工程修正的30项审核结果。 |
| `outputs/sales_pilot/observations.json` | 28条数值观测，便于直接读取和核对。 |
| `outputs/sales_pilot/graph.ttl` | 便于文本阅读和SPARQL查询的RDF图。 |
| `outputs/sales_pilot/graph.owl` | 同一张图的RDF/XML格式，供Protégé打开。 |
| `outputs/sales_pilot/query_checks.json` | 8条实际执行的SPARQL及预期、实际结果。 |
| `outputs/sales_pilot/validation_report.json` | 文件检查、查询检查及本地任务本体推理结果。 |
| `docs/sales_pilot_zh.md` | 本说明。 |

## observations.json

顶层是一个列表，每项对应原表的一个数值单元格。

| 字段 | 含义 |
|---|---|
| `id` | 该观测的稳定IRI，由财报上下文、行、列生成，对应图谱节点。 |
| `context_id` | 表格与配套文字所属的上下文ID。 |
| `row`、`column` | 原表行列坐标，从0开始。 |
| `category` | 原始行标题，保留排除词和脚注标记。 |
| `aggregation` | `category` 表示产品分类行，`total` 表示合计行。计算产品金额合计时只取category，防止重复加总。 |
| `metric` | `net_sales` 为净销售额，`net_sales_share` 为原表报告的净销售额占比。 |
| `year` | 列所对应的年度。 |
| `period` | 联合表头和文本得到的报告期间说明，如year ended December 31, 2019。 |
| `subject` | 原文中的Lifeway，在当前上下文建立本地主体。 |
| `raw_value` | 原单元格字符串，保留美元符号、逗号和百分号。 |
| `reported_number` | 去掉格式符号的数值，以十进制字符串保存。例如12%得到12。 |
| `normalization_factor` | 还原系数，同样使用十进制字符串。金额为1000，百分比为0.01。 |
| `normalized_value` | reported_number乘normalization_factor，使用精确十进制计算。例如11,459得到11459000，12%得到0.12。 |
| `normalized_unit` | 金额为currency_unit_unspecified，百分比为ratio。 |
| `currency` | 具体币种身份，本次均为null。$符号和销售地区不足以确定币种。 |
| `scope` | 观测适用范围。如excluding ProBugs、includes Lifeway Kefir Shop sales；合计行为本表所有类别。 |
| `description_applicability` | `row_description` 表示说明该产品行，`broader_description` 表示文本说明覆盖较宽类别，合计行为null。 |
| `evidence` | 证据数组，每项的source_id为原文位置，quote为该位置的完整内容。包含数值、行列标题、期间与指标说明、相关段落、倍率或脚注证据。 |

饮用开菲尔段落描述的类别较宽，表格行明确排除ProBugs。因此该段落被关联为broader_description，同时保留行的排除范围。冻结开菲尔行连接说明段落和脚注“包括Lifeway Kefir Shop销售”。

百分比来自原表的整数百分数，可能经过四舍五入。12%转换成0.12，仍保留其原始精度。原表报告占比与用金额重新计算的比例可能存在差异。

## final_review.json

原有审核字段沿用 `docs/scoped_review_zh.md` 的定义。新增及调整字段如下。

| 字段 | 含义 |
|---|---|
| `summary.concepts` | 30个审核条目。 |
| `summary.by_status` | 修正后各状态数量，本次reference为12，component_only为2，no_candidate为14，uncertain为2。 |
| `summary.patches` | 应用的工程修正条数，本次5。 |
| `summary.review_level` | engineering_pilot，说明本次审核层级。 |
| `items[].reference_usable` | 是否允许按purpose复用参考注释。只对reference为true；component_only仍待拆分。 |
| `items[].engineering_note` | 该项工程修正原因，无修正时为空。 |
| `status`、`purpose`、`iri`、`covered` | 两项引用被暂缓后，状态改为uncertain，purpose和iri为null，covered为空。 |
| `qualifiers` | 删除两处“不计提摊销”；货币项删除“上下文为美国公司”这一推断。 |

五条修正只针对已发现的问题。原模型rationale仍保留，涉及改动时以engineering_note和修正后的结构化字段为准。

## configs/sales_pilot.json

| 字段 | 含义 |
|---|---|
| `context_id` | 本次选定的源财报上下文。 |
| `source_sha256` | 排序序列化后的source对象哈希，核对表格和文字是否变化。 |
| `review_sha256` | scoped_review.json原始文件哈希，核对待修正输入是否变化。 |
| `engineering_patches` | 修正列表。每项concept_id定位条目，reason说明依据，before记录必须满足的旧字段，after记录替换值。 |
| `columns` | 数值列配置。column为数值列，year_column为年度标题所在列，year为年份，kind为money或percent。 |
| `rows` | 6个产品行配置。row为行号，label为原行标题，description_id为说明段落，applicability为说明覆盖范围，scope为额外限定。 |
| `total_row` | 合计行号。 |
| `metric_evidence_id` | 同时说明净销售额和年度截止日的段落。 |
| `subject_evidence_id` | 支持Lifeway作为本地报告主体的段落。 |
| `footnote_id` | 冻结开菲尔行标记(a)对应的脚注。 |
| `namespace` | 任务本体IRI前缀。 |

## 图谱中的类和属性

复用原schema的Observation、ReportingEntity、MetricDefinition、ReportingPeriod、UnitDefinition、ScopeDefinition和SourceEvidence。ProductCategory继承CategoryDefinition，表达产品分类。DescriptionLink记录类别与文本的关联以及适用范围。

| 属性 | 含义 |
|---|---|
| `inContext` | 观测所属财报上下文。 |
| `hasSubject` | 报告主体。 |
| `hasCategory` | 观测对应的产品类别或本表合计类别。 |
| `hasMetric` | 净销售额或销售额占比。 |
| `hasPeriod`、`hasUnit`、`hasScope` | 观测的期间、单位表示、适用范围。 |
| `rawValue`、`reportedNumber`、`normalizationFactor`、`numericValue` | 原字符串、原数值、还原系数、标准化值。后三者使用xsd:decimal。 |
| `supportedBy` | 观测所依据的原文位置节点。 |
| `hasSource` | 主体、期间或描述关联使用的原文位置节点。 |
| `sourceLocator`、`quote` | 证据节点的源位置和原文本。 |
| `year`、`periodKind`、`periodLabel` | 期间的年度、类型和可读说明。 |
| `aggregation` | 类别节点是否代表合计。 |
| `hasDescriptionLink` | 产品类别连接到描述关联节点。 |
| `applicability`、`reviewMethod` | 描述的覆盖范围及本次工程核对方式。 |
| `externalReference`、`referencePurpose` | 通过审核的本体参考IRI及用途，写为注释。只有具备本轮审核结果的对应类别和单位添加这些注释。 |
| `rdfs:label` | 节点的可读名称。 |

图谱保留原任务schema中的其他类和属性，供后续阶段复用。本轮使用hasCategory表达商品分类。数量模型、属性抽取和schema自动修复需要通过更多样本验证。

## query_checks.json和validation_report.json

query_checks顶层为列表。每项check为检查名称，sparql为实际查询，expected为根据原表独立核对的预期结果，actual为图谱返回结果，passed为是否吻合。数值比较使用Decimal，避免字符串末尾零数影响结果。

validation_report的artifact_checks是检查名到布尔结果的字典。observation_count检查28条观测，unique_ids检查ID无重复，decimal_scaling检查还原值，evidence_exact逐条核对原文，currency_unresolved检查币种保持待定，same_rdf_in_both_formats检查TTL与RDF/XML表达同一张图。

query_checks_passed和query_checks_total是通过数与总数。local_task_reasoner中status为执行结果，consistent为是否一致，unsatisfiable_classes为不可满足类列表，seconds为耗时。scope说明本次验证范围。

本轮8项查询和文件检查通过，本地任务图谱HermiT一致性检查通过。FIBO参考是注释，推理结果不能验证参考语义是否准确。完整FIBO导入闭包的一致性仍沿用先前未完成的状态。

## 复现

在项目根目录执行，输出目录需选择新的路径。

```powershell
python -m fibo_hybridqa build-sales-pilot --output outputs/sales_pilot_repeat
python scripts/validate_sales_pilot.py --output outputs/sales_pilot_repeat
```

构图过程读取已有源材料、审核结果和工程配置；不调用模型。可用--profile、--pilot-dir和--decisions指定输入。该试点配置和校验脚本面向本次固定财报。

