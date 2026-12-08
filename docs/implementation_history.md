# FiboHybridQA

基于 FIBO 的表格与文本融合本体构建项目。已实现数据准备、本体索引、规则化结构分析与词法对齐候选；完整 pipeline 尚未实现。

## 环境

```powershell
conda activate fibo-hybridqa
cd D:\研究生\知识图谱\code\FiboHybridQA
python -m fibo_hybridqa check
```

重建环境：`conda env create -f environment.yml`。精确依赖版本见 requirements-lock.txt 和 conda-explicit.txt（已生成）。

配置见 configs/default.yaml；API 配置参考 .env.example，项目不会读取 Oak 的凭据。
FIBO 和 TAT-QA 原始数据保持外部只读引用，不复制、不修改。运行 check 不调用模型，也不进行完整 OWL 导入或一致性推理。

## 流程

0 数据准备与划分 → 1 需求分析 → 2 FIBO 对齐与 schema 起草 → 3 schema 校验 → 4 双通道抽取 → 5 跨源融合 → 6 图谱校验 → 7 函数合成 → 8 执行评估 → 9 诊断修复 → 10 冻结推理。

schema、映射、抽取策略、融合策略和函数均应版本化；答案、推导及证据标签不进入建图输入；测试集不用于修复。

## 验证结果

环境：Python 3.11、Java 17；已完成包导入、TAT-QA 训练集读取（2201 个上下文）、最小 HermiT 推理与 pip check。此检查不代表已验证整个 FIBO 导入闭包，也不代表完整 pipeline 已实现。

```powershell
python scripts/smoke_check.py
python -m pip check
```

精确重建同平台环境时，可先执行 `conda create -n fibo-hybridqa-copy --file conda-explicit.txt`，激活后执行 `python -m pip install -r requirements-lock.txt`，再执行 `python -m pip install --no-deps -e .`。conda-explicit.txt 适用于 Windows 64 位。

## 数据准备与概念索引

```powershell
python -m fibo_hybridqa prepare --split train
python -m fibo_hybridqa index
python -m fibo_hybridqa search --query "corporation" --limit 5
python -m pytest -q
```

默认产物位于 outputs/prepared/train 和 outputs/fibo_index.json。prepare 已完成时拒绝覆盖；如需重复运行，指定新的 --output 目录。可用 --limit 先处理少量上下文。

- sources.jsonl：原始单元格、零基行列坐标、段落与稳定来源 ID；无问题或答案标注。
- questions.jsonl：问题和 context_id，无答案或 gold evidence。
- supervision.jsonl：答案、尺度、推导及其他标注，只交给训练评估或诊断。
- manifest.json：原始文件 SHA256、计数及格式约定。

索引仅根据 catalog-v001.xml 解析本地导入闭包，不自动联网。closure_complete=false 时不能视为完整本体；缺失依赖列于 unresolved_imports。它保留命名类、属性、标签、定义、显式父类和属性端点。匿名 OWL 表达式未扁平化，不代替完整公理模块或 HermiT 检查。检索为词法候选召回，分数不是语义匹配置信度。

当前未推断层次表头、币种、实体或观测语义，避免在数据准备阶段凭空补全事实。不同 split 的 ID 独立命名；test 与 test_gold 不是可累计合并的独立数据集。正式建图仅以 sources 为语料输入。

## 结构分析与 FIBO 候选审核

```powershell
python -m fibo_hybridqa analyze --split train --limit 50
# 已有结果时使用新目录
python -m fibo_hybridqa analyze --split train --limit 100 --output outputs/analysis/train-100
```

默认读取 prepared/train/sources.jsonl，不读取问题、答案或推导。输出 outputs/analysis/train/：

- profiles.jsonl：单元格数值分析、年份线索、候选标题/期间表头、原始段落、带偏移的单位提及。
- alignment_review.jsonl：行标题及其证据位置、FIBO 候选定义/IRI/层级和 pending 状态。
- manifest.json：输入与索引哈希、处理计数、未解决导入与算法局限。

规则结果均为假设。百分比保留表面量级；破折号不当作零；括号数字按会计负数记为候选数值。文本的单位提及仅标记作用范围未知，不自动赋给全部单元格。数字后脚注不擅自剥离。当前只对行标题生成词法匹配候选，尚未做文本实体抽取、层次表头确认或语义等价判断。

候选得分不是置信度。selected_iri 与 mapping_relation 均为空；没有候选也不代表 FIBO 不存在该概念，尤其在索引闭包不完整时。人工审核应结合 profiles 中的表格、段落和候选定义，区分指标实例、属性与类，不能直接将行标题全部建为类。

真实数据试运行：50 上下文，422 行标题候选，296 个有检索候选，0 个自动确认映射。这是覆盖计数，不是质量准确率。6 项测试通过。

## 最新进展：完整依赖与上下文审核

历史记录中的 22 个缺失依赖现已通过项目内 overlay 补齐，原始 FIBO 未修改。固定 OMG Commons 20250801 和 LCC 20211101 文档，逐一验证 ontology IRI、保存来源 URL 和 SHA256。当前入口闭包 131 文件、3054 命名术语，无缺失导入；不等同于 OWL 一致性证明。

```powershell
python -m fibo_hybridqa sync-deps
python -m fibo_hybridqa index
python -m fibo_hybridqa search --query "discount rate" --limit 5
```

默认索引已切换 outputs/fibo_index_complete.json；旧索引和试验保留以便追溯。

重新分析和导出审核包时使用新目录，避免覆盖历史产物：

```powershell
python -m fibo_hybridqa analyze --limit 50 --output outputs/analysis/new-run
python -m fibo_hybridqa review-packets --analysis-dir outputs/analysis/new-run --output outputs/review/new-run --limit 20
```

现成审核包：outputs/review/train-complete/packets.jsonl。审核说明见同目录 review_instructions.txt。复制 decisions.template.jsonl 为 decisions.jsonl 后填写并删除未完成的决策行；pending 不能作为完成审核的结果提交。

```powershell
python -m fibo_hybridqa validate-review --packets outputs/review/train-complete/packets.jsonl --decisions outputs/review/train-complete/decisions.jsonl --output outputs/review/train-complete/validated.json
```

审核决策有 approve_candidate、reject_candidates、needs_extension、uncertain。支持 reuse、subclass_of、subproperty_of、related_only。指标实例不能直接 reuse 一个类。即使通过决策校验也仅产生 proposal，不自动修改本体；真实语义正确性和后续公理检查仍需单独完成。

未配置本项目模型 API，未调用模型。当前提供人工审核和未来模型输出共用的校验接口，并未实现模型请求客户端。14 项测试通过。依赖下载需要 curl.exe，仅 sync-deps 联网；其余阶段离线执行。

## 大模型文本抽取与跨源连接

```powershell
python -m fibo_hybridqa link-sources --limit 3
```

读取项目 .env，不读取 Oak 凭据；支持 OpenAI 和 Anthropic 兼容入口。LLM_PROTOCOL=auto 时根据基础路径中的 /anthropic 判别协议，也可显式设为 openai 或 anthropic。Anthropic 入口下 DeepSeek 模型默认禁用 thinking，以避免结构化抽取预算耗尽；可用 LLM_THINKING 覆盖。LLM_MAX_TOKENS 默认为 6000。当前 OpenAI 分支使用 JSON mode；API 兼容性以供应商支持为准。

输出 outputs/semantic_links/train/summary.json 和每上下文的哈希文件。首次真实试运行仅使用少量训练语料；不输入 QA 问题、答案、推导或证据标签。

抽取 subject、metric、period、unit、scope、section、footnote 等提及，覆盖表格和段落；跨源连接仅作为 candidates，保留原文引句与单元格/段落 ID。Pydantic 与证据检查拒绝未知端点、角色或方向不兼容、原文不存在的引用和截断输出。允许无连接，不能强制补全。

缓存键包含语料、提示、输出 schema、模型、基础地址、协议和配置参数，不包含密钥。成功结果落盘后重复运行复用，避免重复计费。配置与 SDK 错误仅记录异常类型，不写入认证头或错误响应正文。每上下文最多两次内容尝试，API 错误停止该上下文；失败不计为成功。

注意：原文引用存在不等于语义结论正确。连接与规范化标签尚待审核，不生成 owl:sameAs，不自动写入正式 schema、实例图或 FIBO。抽取输出的提及标签可以在后续用于 FIBO 候选检索；本命令本身不执行本体对齐。

最新真实模型冒烟运行：3 个训练上下文全部通过证据与结构校验，共 61 个提及、24 个连接候选；不是抽取准确率评测。查看 outputs/semantic_links/train/preview.txt 可读摘要，原始结构化结果及 token 用量在同目录哈希 JSON 中。22 项自动化测试通过。前期接口和输出校验故障已修正；未进行全量运行。

## Semantic v2：角色修订与回归评估

当前 semantic_linking.py 使用 schema_version=semantic-v2；旧版代码保存在 semantic_linking_v1.py，旧输出 outputs/semantic_links/train 保持原样。

- semantic_role：subject、metric、period、unit、scope、asset_category、accounting_policy、measurement_basis、asset_attribute、other、unknown。
- structural_role：row_header、column_header、section_header、footnote、body、cell、unknown。
- period_kind：time_point、time_interval、year_label、unknown；仅 period 非空。
- interpretation_reason：提及角色的判断依据。
- link.applicability：explicit_target、subset_only、uncertain；仅为模型提出的适用范围，不是已验证事实。

连接逐条验证，错误连接保存在 rejected_links，绝不进入 result.links；任何提及或原文引用错误仍会拒绝整个候选输出。quality_status=partial 表示提及可用但有连接被隔离；summary.partial 是 succeeded 的子集。succeeded 表示提及/保留连接通过结构与引用检查，不代表全部语义正确。

```powershell
python -m fibo_hybridqa link-sources --limit 5 --output outputs/role_eval/v2
python scripts/evaluate_roles.py
python -m pytest -q
```

v2 输出、逐项对照分别在 outputs/role_eval/v2 与 outputs/role_eval/comparison.json、comparison.txt。旧版执行记录在 outputs/role_eval/v1。提示设计使用了问题案例，相关9项只作开发回归；另外两个上下文的6项为预设冒烟检查，不是独立大样本准确率。旧版在这两个新上下文未通过连接校验，因此角色评估不可用，不能当成0%角色准确率。模型调用具有随机性，旧缓存与新请求预算不同，不能将对照解释为严格受控性能排名。

本轮结果：开发检查v1为3/9，v2为8/9；新增样例v2为6/6。新版5上下文有3个完整契约通过、2个部分通过，保留141个提及与33个连接，隔离6个连接。26项测试通过。剩余明确错误：内部开发新增额仍未单独提取 internally developed 限定；部分指标标签仍携带日期，后续规范化需保留原文而分离组合语义。不能据此直接冻结本体或宣称整体抽取准确率。

结构较细，输出预算默认提升至10000 tokens（配置LLM_MAX_TOKENS可覆盖），原始语料无监督标注泄漏。用户.env未修改。

## 审核、对齐与任务草稿试点

```powershell
python -m fibo_hybridqa draft-schema --concept-limit 30
python scripts/validate_schema_pilot.py
```

默认只读取已有 outputs/role_eval/v2 的5个上下文，使用原文与当前提案重新审核，不输入问答监督。输出 outputs/schema_pilot：

- reviewed_contexts.jsonl：模型审核后的提及和连接；不是人工金标准。
- concepts.json：上下文范围内去重的概念候选、词法召回和来源证据；不同上下文的同名主体不自动合并。
- alignment_decisions.json：模型对30项候选的接受/拒绝/不确定及理由。未被选择的概念不能被解释为 FIBO 缺失。
- schema.json / task.owl：受控通用骨架加来源支撑词汇条目的初稿，不是全自动发现的领域本体。指标定义是词汇实例，不是为每个行标题新建类。
- regression_report.json：此前9项开发检查和6项冒烟检查。已反复调试这些样例，不再视为独立留出集。
- validation_report.json：草稿自身与FIBO合并的独立推理状态。
- cache/：按输入、提示和模型配置哈希保存的成功响应，记录token用量。

本轮：5上下文，160提及、38保留连接；99个上下文限定概念；30项对齐决策无选中引用。当前检索包含错误领域候选，财报细节也未必由FIBO覆盖，不能强行对齐。下一步优先改进定义/类型召回与本体适用性分析，而非建立等价公理。

已知类型风险：模型将产品类别误标为资产类别。原始提案保留供审核；草稿用一般CategoryDefinition并标注review_flags，不自动认定为资产类别。review_flags与unresolved未解决前不得冻结。

HermiT：task.owl一致且无不可满足类；完整131文件FIBO合并因rdf:langString数据类型兼容问题未完成。没有忽略不支持类型或删改FIBO公理来制造通过结果。外部引用仅为注释，即使一致性通过也不能证明映射语义正确。

这轮不生成财务观测实例，不运行函数合成和问答评估；FIBO原文件保持只读。日期字段在草稿中采用OWL2可处理的dateTime类型，但未从日期字符串擅自生成时刻或时区值。

## HermiT langString 兼容修复

Commons/TextDatatype 的 Text 定义使用 xsd:string 与 rdf:langString 的联合。当前随 Owlready2 部署的 HermiT 不接受显式 rdf:langString 数据范围。reasoner_compat.py 只在推理副本中，将这一精确联合表达式编译为 rdf:PlainLiteral（W3C定义覆盖普通字符串与带语言标签字符串）。不把langString简单改成string，不删除语言标签，不启用ignoreUnsupportedDatatypes，不改写原始FIBO或下载依赖。

编译器检查表达式和RDF列表没有共享或额外语义；出现其他显式langString用法则拒绝处理，需单独审查。转换记录、文件哈希和依据写入 outputs/schema_pilot/datatype_compatibility_report.json。原始合并文件与编译副本分别为 task_with_fibo_local.owl 和 task_with_fibo_owl2_compatible.owl。

validation_report.json 同时保留 combined_fibo_and_task_original 与 combined_fibo_and_task；后者针对兼容副本，联合检查仅请求全局一致性，不声明已完成所有类可满足性检查。默认120秒超时后终止子进程，status=timeout、consistent=null；退出码为0但没有明确结论也不能标记通过。task_only仍执行小型草稿分类检查。

正反例真实HermiT验证：普通字符串、英文和中文语言标签接受；数值作为文本拒绝；函数性属性上相同文字的不同语言标签、普通与带语言标签文字均不错误合并。全部38项自动化测试通过。数据类型错误解决不代表完整联合推理一定能在当前时限内完成，最终状态以报告为准。

规范依据：https://www.w3.org/TR/rdf-plain-literal/ 与 https://www.w3.org/TR/rdf11-concepts/#section-Graph-Literal

本次实际结果：原始联合图仍复现langString错误；兼容推理副本越过该错误，但全局一致性检查在120秒预算内未结束，报告status=timeout、consistent=null。任务草稿单独检查通过。不要将兼容转换测试通过解释为完整FIBO联合检查通过。

## 类型分流与混合召回 v1

安装可选依赖：`python -m pip install -e ".[retrieval]"`。环境已安装FastEmbed/ONNX Runtime并下载BAAI/bge-small-en-v1.5到data/models；不需要PyTorch，使用CPU。环境文件和依赖锁已更新。

```powershell
python -m fibo_hybridqa build-vectors
python -m fibo_hybridqa hybrid-search --query "$" --role unit --limit 5
python -m fibo_hybridqa hybrid-search --query "currency denomination" --target-kind object_property --limit 5
python -m fibo_hybridqa hybrid-concepts --output outputs/hybrid_retrieval/new_candidates.json
python scripts/evaluate_retrieval.py
```

检索材料包含标签、定义、命名父类标签、类型、属性端点。BM25、规范化名称相似度和语义向量各召回候选，类型池过滤后以RRF融合，保留精确规范化标签锚点。返回routing、query_variants和逐通道排名。向量矩阵、文档与本体索引有SHA256核验，已记录模型权重文件哈希。

routing区分type_assignment、class_mapping、property_mapping、metric_reference、unit_model_reference、decomposition_or_related_reference、category_type_review。主体名称只用于寻找可能类型，不当作本体类名称等价匹配。美元符号不等于USD。政策与口径不强制一对一映射。不确定的角色保留cautions。

本轮候选文件：outputs/hybrid_retrieval/concepts_candidates_exact_anchor.json；原始多路版保留在concepts_candidates.json。99项概念只生成候选，没有确认映射。

参考集：data/references/retrieval_reference_v1.json，共40项：30项根据索引定义构造的别名/释义自检，10项来自真实样例（其中5项目标暂不确定，不评分）。由助手工程检查建立，仍待用户或独立标注者复核。检索程序只接收查询、类型和来源，不读取expected_iris和参考判定理由。

结果：35条已指定参考目标的开发记录，旧版Recall@5=10/35，新版=21/35；新版Recall@20=33/35。真实来源的5条可评分记录，旧版Recall@5=1/5，新版=3/5，后者Recall@20=4/5。旧实现最多返回5项，不能把其Recall@20与新版20项预算当作等预算比较。剩余漏召回包括borrowing rate与Rights and licenses的参考目标。不得据此声称独立测试准确率或映射准确率；人工构造检索自检不是领域基准。

对照报告：outputs/hybrid_retrieval/evaluation.json、evaluation.txt；保留精确锚点修正前的evaluation_before_exact_anchor.json。43项测试通过，pip check无依赖冲突。

若要接入后续模型对齐，显式启用并使用新输出目录（会调用模型，不是本轮自动执行的步骤）：

```powershell
python -m fibo_hybridqa draft-schema --retrieval-mode hybrid --concept-limit 30 --output outputs/schema_hybrid_pilot
```

旧的draft-schema默认仍为lexical以保持实验可比。当前新候选还没有经过LLM对齐审核，不修改原schema、FIBO或已保存的30条决策。
