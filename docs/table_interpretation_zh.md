# 自动表格解释与构图

本阶段新增两个入口。interpret-tables读取表格和配套段落，调用模型输出可复用维度和单元格绑定。build-interpreted读取解释结果，解析原始数值、检查必要字段、生成观测和RDF图谱。

开发集选择已经检查过的精算假设、无形资产变动、产品销售三份上下文。评估集选择原训练文件第6、7、8份上下文，均未用于此前的提示词调整。它们属于项目内部小样本评估，未构成独立标注基准。模型输入通过既有payload白名单生成，只包括源表格和配套文字。

## 文件与入口

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/table_interpretation.py | 输出结构、提示词、来源校验、数值解析、逐单元格构图及问题报告。 |
| src/fibo_hybridqa/__main__.py | 新增interpret-tables和build-interpreted命令，增加--cohort和--schema选项。 |
| configs/table_pilot.json | 固定本次样本。development和evaluation分别存储各3个context_id。 |
| tests/test_table_interpretation.py | 验证负数、缺失值、候选覆盖、证据、单位倍率和文本子集限定。 |
| outputs/table_interpretation/<cohort>/summary.json | 模型解释运行清单，定位成功结果和失败原因。 |
| outputs/table_interpretation/<cohort>/<上下文哈希>/interpretation.json | 某份财报的原文、模型解释及缓存标识。 |
| outputs/table_interpretation/<cohort>/cache/<请求哈希>.json | 模型答复和调用用量，支持相同输入重跑复用。 |
| outputs/interpreted_graphs/<cohort>/summary.json | 构图清单，定位每份财报的输出目录。 |
| outputs/interpreted_graphs/<cohort>/<上下文哈希>/observations.json | 可构图的数值观测及维度字典。 |
| outputs/interpreted_graphs/<cohort>/<上下文哈希>/issues.json | 未决单元格、阻断原因和文本范围提示。 |
| outputs/interpreted_graphs/<cohort>/<上下文哈希>/graph.ttl | 保存本份财报的RDF图，可用Protégé或RDFLib读取。 |
| outputs/interpreted_graphs/pilot_validation.json | 本次六份财报的文件核查、问题统计及与人工核对版产品销售表的对照。 |

## interpretation.json

| 字段 | 含义 |
|---|---|
| context_id | 原始财报上下文ID。 |
| cohort | development或evaluation，表示本次分组。 |
| source | 输入原文。table.cells中id、row、column、raw_text分别为源位置、行、列和原字符串；table.row_lengths为每行列数，uid为源表ID。paragraphs中id、order、text为段落位置、顺序和正文。 |
| source_sha256 | 源对象排序序列化后的哈希。构图时再次核对。 |
| prompt_sha256 | 本轮提示词哈希，用来判断开发和评估是否采用同一提示。 |
| request_key | 输入、提示词、输出结构和模型配置共同形成的缓存键。 |
| interpretation.dimensions | 可被多个单元格复用的语义维度列表。 |
| interpretation.cells | 对每个数值候选单元格的分类和维度绑定。 |
| interpretation.text_links | 表格单元格与配套段落的关系建议。 |

模型使用短位置名降低重复文本开销。r3c1表示从0开始的第3行第1列；p0表示source.paragraphs数组中的第0项。结果中的source保存完整源ID，观测的evidence也展开了源ID和原文。

dimensions的每个条目具有以下字段。

| 字段 | 含义 |
|---|---|
| id | 当前上下文内的维度ID，如d_unit。 |
| kind | metric为指标，period为期间或时点，unit为单位，subject为报告主体，category为产品或资产等分类，scope为适用范围。 |
| label | 模型根据原文给出的维度名称。 |
| evidence | 证据数组。source为短位置，quote为该位置中可逐字找到的原文片段。 |
| unit_kind | unit维度的单位类型，money、percent、count、ratio或unknown；其他维度必须为null。 |
| scale | unit维度的数量级，1、1000、1000000、1000000000；未知为null。百分比必须为1，构图程序单独乘0.01。其他维度为null。 |

cells的每个条目具有以下字段。

| 字段 | 含义 |
|---|---|
| cell_id | 表格短位置。 |
| classification | observation表示数值观测，header表示标题数字，identifier表示编号，unresolved表示未能确定。 |
| dimension_ids | 本单元格使用的维度ID列表。 |
| reason | 模型解释绑定或分类的简短理由。 |

text_links的每个条目具有以下字段。

| 字段 | 含义 |
|---|---|
| cell_ids | 此段文本关联的数值单元格位置列表。 |
| relation | description为类别说明，footnote为脚注，scope为范围，policy为会计政策。 |
| applicability | direct表示覆盖该观测整体，subset表示只覆盖其中一部分，broader表示说明范围更宽，uncertain表示无法确定。 |
| evidence | source为段落短位置，quote为原文片段。 |
| reason | 模型给出的关联理由。 |

## observations.json

顶层context_id定位财报，dimensions保留本轮完整维度列表，observations为通过构图检查的记录。

| 观测字段 | 含义 |
|---|---|
| id | 图谱观测IRI，基于上下文及单元格生成。 |
| cell_id、source_id | 短位置和完整源位置。 |
| raw_value | 原数值字符串。 |
| reported_number | 从原字符串解析的十进制数，括号负数保留负号。 |
| normalization_factor | 还原系数，百分比为0.01，其他量取单位scale。 |
| normalized_value | reported_number乘normalization_factor，以字符串精确保存十进制数。 |
| bindings | 按metric、period、unit、subject、category、scope分组的维度ID数组。 |
| text_links | 适用于本单元格的文本关联建议，保留覆盖范围。 |
| evidence | 全部关联来源。source_id为完整源位置，quote为该位置的完整原文。 |
| status | model_interpreted，表明语义来自模型解释并通过了程序结构检查。 |

原始单元格的解析由程序执行。模型无法通过输出一个任意金额来替换原始值。当前支持普通数字、逗号千分位、百分号、常见币种前缀和括号负数；不支持的写法进入问题报告。

## issues.json

顶层context_id定位财报，candidate_cells是本轮候选数，classifications统计模型的分类，built_observations为实际构图数量，issues为问题列表。

每个问题包含cell_id、code、detail、severity，分别表示位置、问题类型、说明和严重程度。severity为error时该单元格不构图；warning允许保留观测并提示范围或缺失信息。

| code | 含义 |
|---|---|
| unresolved | 模型无法确定候选单元格含义。 |
| ambiguous_metric、ambiguous_period、ambiguous_unit | 对应必需维度缺失或有多个冲突绑定。 |
| unsupported_number | 原值无法由数值解析器解析。 |
| unknown_unit | 单位类型或数量级未知。 |
| unsupported_scale | 数量级缺少相符的原文单位证据。 |
| unsupported_percent | 百分比单位缺少百分号证据，或数量级设置冲突。 |
| unit_conflict | 单元格含百分号但单位绑定冲突。 |
| missing_subject | 报告主体未能识别，保留上下文边界。 |
| limited_text_link | 文本只覆盖部分、覆盖更宽范围或适用范围不确定。 |
| unsupported_range | 发现区间值，当前保留原文并等待上下界建模。 |
| missing_value | 原表标记 N/A 等无可用数值的情况。 |
| inferred_share_unit | 指标和同列列头明确为 NUMBER OF SHARES，构图补入股数单位，倍率为 1。 |

顶层 inferred_units 保存程序根据列头补入的单位，结构与解释结果的 dimensions 相同，并纳入观测文件的维度字典。证据遇到不换行空格等排版差异时，程序匹配后保存原文片段。

候选规则覆盖独立数值、纯数值格式字符串及破折号。包含日期或数字的长文本标题仍作为解释证据提供。candidate_cells不能视作数据集中所有数字的数量。

## 图谱属性

复用既有任务schema的Observation、MetricDefinition、ReportingPeriod、UnitDefinition、ReportingEntity、CategoryDefinition、ScopeDefinition、SourceEvidence。hasMetric、hasPeriod、hasUnit、hasSubject、hasCategory、hasScope连接相应维度；inContext保留财报边界。

rawValue保存原字符串，numericValue保存标准化数值，normalizationFactor记录还原系数。supportedBy连接观测证据，hasSource连接维度和文本关联的原文位置，sourceLocator和quote保存源ID及原文。

hasTextLink连接TextLink节点，relation和applicability记录文本用途和覆盖范围。模型的部分适用政策保留在关联节点中，后续推理须检查applicability。

本阶段复用任务schema并生成实例。新增维度的FIBO语义对齐仍需接回前面的审核流程。

## 运行与缓存字段

### 试点核查结果

本次共生成 107 条观测，开发组 81 条，评估组 26 条。产品销售表的 28 条观测在数值、年度和单位类型三项上与人工核对版逐格一致。股本变动表从明确列头补齐 10 条股数观测，股本金额仍待核对单位。养老金假设表的 6 个区间值保存在问题报告中，等待上下界建模。

pilot_validation.json 的 contexts 是逐表结果。cohort、context_id、folder 分别是分组、源表上下文、构图子目录。candidate_cells 是交给模型分类的候选数，classifications 按模型分类计数，built_observations 是实际写入图谱的观测数，inferred_share_observations 是使用列头补齐单位的股数观测数，issues_by_code 按问题代码计数。artifact_integrity 表示观测ID、JSON与RDF数值以及原文证据的一致性均通过。sales_reference_comparison 的 matched_value_year_unit 和 reference_observations 分别是三项同时匹配的观测数和参考记录总数。scope 说明本轮核查边界。

两组使用同一提示词。评估运行中根据样本调整了空格校验、区间报告和股数单位补齐规则，因此本结果属于工程试点，泛化表现需要在新样本上测量。报告的文件一致性检查与语义逐格对照分开计量。

解释summary包含cohort、prompt_sha256、results。每个result的context_id定位上下文，status为success或failed，成功时file为解释文件相对路径，失败时error_type为错误类型，validation_detail为可用的结构校验原因。

构图summary包含schema_sha256与results。每个结果的folder是输出子目录，built_observations是构图数量，issues是问题条数。status为success表示处理已完成，具体观测仍须读取issues判断。

缓存的response是模型原始结构化答复。attempts记录每次尝试的finish_reason、usage以及可选validation_error。usage中的input_tokens、output_tokens和服务端缓存字段含义同前一阶段。请求中不保存API密钥。

在项目根目录运行。

```powershell
python -m fibo_hybridqa interpret-tables --cohort development
python -m fibo_hybridqa build-interpreted --cohort development
python -m fibo_hybridqa interpret-tables --cohort evaluation
python -m fibo_hybridqa build-interpreted --cohort evaluation
```

--profile指定上下文名单，--sources指定sources.jsonl，--output指定输出目录。构图支持--analysis-dir指定解释目录和--schema指定任务schema.json。相同模型输入复用缓存。提示词变化会产生新的缓存键；运行清单定位当前有效输出。

