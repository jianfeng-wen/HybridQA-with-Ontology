# 同表同类项审核与字段说明

项目根目录运行 `python -m fibo_hybridqa review-scopes`。可用 `--pilot-dir` 指定已有审核目录，`--output` 指定本轮结果目录。默认从 `outputs/schema_hybrid_pilot` 读取原文、概念、候选以及上轮审核名单。每份财报上下文发一次请求，按原抽取角色排列本次选中的同类项。模型看到带位置的原文和各项候选。上轮决定只用于选取同一批样本和结果对照，问题和标准答案均未输入模型。

## 文件用途

若同表原文明确写有“全称（大写缩写）”，且两种写法都在审核名单内，程序计算双方候选的交集，供模型选择一致的组织类型。模型仍需为每个条目分别给出证据。对资产属性，提示还要求区分属性本身和承载这个属性的资产。

| 文件 | 用途 |
|---|---|
| `src/fibo_hybridqa/scoped_review.py` | 组装同表审核输入、调用模型、验证引用范围与证据，输出审核建议。 |
| `src/fibo_hybridqa/__main__.py` | 在已有命令行入口新增 `review-scopes` 和 `--pilot-dir`。 |
| `tests/test_scoped_review.py` | 用小样例检查倍率证据、候选越界、漏引自身证据和状态冲突。 |
| `outputs/scoped_review/scoped_review.json` | 主结果。从这里看每个概念新旧判断、引用用途和可核对的原文。完整批次通过结构校验后写出。 |
| `outputs/scoped_review/pilot_checks.json` | 本次固定 30 项的定向检查与工程抽查记录，单独保存；运行审核命令后若更换数据或提示，需要重新核对。 |
| `outputs/scoped_review/cache/<哈希>.json` | 每份上下文的有效模型答复和请求统计。相同输入、提示和模型配置可以复用；中断后重跑可接续。 |
| `docs/scoped_review_zh.md` | 本说明，供阅读 JSON 或后续接入实例化时查阅。 |

## 主结果字段

| 字段 | 含义 |
|---|---|
| `summary` | 本轮汇总对象。`contexts` 为参与审核的财报上下文数，`concepts` 为条目数，`by_status` 为各状态的实际条目数。 |
| `items` | 逐项审核结果列表。相同名称出现在不同财报上下文时可有独立条目。 |
| `concept_id` | 概念标识符，可与上轮 `concepts.json` 和 `alignment_decisions.json` 关联。 |
| `context_id` | 源财报表格及配套段落的标识符。 |
| `label` | 上游抽取的概念名称或原短语。 |
| `source_role` | 上游角色，如 `asset_category`、`metric`、`unit`，保留原值以便发现角色误标。 |
| `previous_status`、`previous_iri` | 上轮模型的决定及目标 IRI；上轮无目标时 IRI 为 null。独立于上轮后续的工程复核。 |
| `status` | 本轮模型结论。`reference` 表示按指定用途可参考；`component_only` 表示仅覆盖一个组成概念，应拆分再用；`no_candidate` 表示给定的候选中未找到合适项；`uncertain` 表示证据或语义仍有歧义。 |
| `iri` | 本轮选中的本体术语的完整标识符，取自该条目自己的候选列表。未决项为 null。 |
| `purpose` | 引用的用途。`broader_category` 为商品等类别的上位概念，`organization_type` 为组织单元类型，`unit_model` 为单位或数值表示，`concept_reference` 为有直接语义依据的概念参考，`component` 为复合表达中的某一成分。未决项为 null。 |
| `covered` | 候选具体解释了财报表达中的哪一部分。未决项为空字符串。 |
| `qualifiers` | 仍应保留的限制或修饰语，如适用子集、排除对象、直线法、预计寿命；空列表表示本轮未列出。 |
| `multiplier` | 金额呈现倍率，目前支持 1000、1000000、1000000000。原表金额乘上倍率可还原到基本货币单位。`null` 表示未确定或不适用；百分号不在这里换算。 |
| `scale_evidence_id` | 支持倍率的原表或段落位置，必须同时出现在 `evidence_ids` 中；无倍率时为 null。 |
| `evidence_ids` | 本轮引用的位置列表，至少包含概念自身的一个证据位置，也可引用同一上下文的行列标题、计量说明或段落。 |
| `source_text` | 以证据位置 ID 为键、原单元格或整段文本为值的字典。可直接核对语境。 |
| `rationale` | 模型给出的选择或暂缓理由。 |

## 缓存字段

试点检查文件中，`scope` 说明评估适用范围；`checks` 列出检查项，每项的 `check` 是检查条件，`concept_ids` 是涉及条目的 ID，`passed` 是是否满足条件。`hold_for_review` 列出抽查中应暂缓采用的内容，每条的 `concept_id`、`label` 定位原概念，`field_group` 区分引用本身（reference）与附带限定（qualifier），`reason` 给出暂缓原因。

`response.items` 为模型原始的逐项结构化决定，字段同主结果中的 `concept_id`、`status`、`purpose`、`iri`、`covered`、`qualifiers`、`multiplier`、`scale_evidence_id`、`evidence_ids`、`rationale`。其余主结果字段由程序补充。

`attempts` 按请求次序记录尝试。`finish_reason` 表示生成停止原因，`usage` 是服务商返回的 token 用量，常见的 `input_tokens`、`output_tokens` 分别为输入、输出用量。服务商可能附带缓存用量等字段。`validation_error` 仅在一次回复校验失败后出现，记录重试原因。

## 使用边界

本次服务商还返回了 `usage.cache_creation_input_tokens`（写入服务端缓存的输入用量）、`usage.cache_read_input_tokens`（从服务端缓存读取的输入用量）和 `usage.service_tier`（服务等级）。一次财报上下文可能因审核提示更新产生多个缓存文件，正式结果以主文件为准。

结构校验确认条目完整、所选 IRI 来自该项候选、所引位置存在，且倍率有匹配的数量级表达。语义是否成立仍需核对原文。该命令只产出审核建议；后续写入知识图谱时，需同时读取用途、限定和倍率，不能把所有含 IRI 的项直接当作等价概念。

