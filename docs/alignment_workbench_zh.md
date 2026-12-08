# Schema/FIBO匹配工作台

日期：2026-12-04。已完成26项正式检索及DeepSeek首轮判断，并对3项理由可疑的结果单独复核。结果见`outputs/alignment_workbench_v1/retrieval_report_zh.md`与`review_report_zh.md`。作者会议本体示例未运行，没有自动写入映射或启动CAT。

## 入口

- 界面：http://127.0.0.1:8890/lab/tree/FIBO_schema_alignment.ipynb 。服务保留Jupyter默认登录令牌验证，首次启动会尝试打开本机浏览器。
- Notebook：`D:\研究生\知识图谱\code\ComplexOntologyMatching-SEMANTiCS2024\FIBO_schema_alignment.ipynb`。
- 内核：`Python (fibo-hybridqa)`，解释器为`D:\conda_envs\envs\fibo-hybridqa\python.exe`。
- 当前数据：四题最终Schema，9类、5对象属性、12数据属性；FIBO的本地Prod导入闭包，索引3054术语、131个本地文件。
- 模型：读取项目`.env`中的`OPENAI_MODEL/OPENAI_BASE_URL/OPENAI_API_KEY`，当前为DeepSeek。协议按已有客户端自动选择；不复制密钥到Notebook或配置文件。

## 各阶段

1. **preflight**：检查输入、Schema OWL、FIBO闭包和DeepSeek配置。仅检查，不调用API。
2. **retrieve**：OLaLa思想的多视图召回。名称与定义分别编码，两侧使用最佳视图余弦；增加BM25/RRF。只检索相同建模类型，读取原始RDF去除废弃术语；不自动写映射。
3. **review_simple**：DeepSeek判断已保存候选。模型可以给出等价、上位、相关、需重建模、不匹配或不确定；结果仅为建议。
4. **detect_cat**：参照Zamazal的CAT模式用本地OWL/SPARQL寻找复杂候选；必须先提供经核对的简单类等价锚点。
5. **review_cat**：DeepSeek核对CAT结构及对应方向，仍不自动写OWL。

Notebook中RUN_RETRIEVAL/RUN_API_REVIEW/RUN_CAT_DETECTION/RUN_CAT_API_REVIEW默认False。保持默认运行全部单元格，只进行配置检查。首次API判断的REVIEW_LIMIT=1；改为None才处理全部元素。

## 与作者实现的区别

这是方法适配版，不能称作原论文的完全复现：

- OLaLa原工程在MELT里调用本地大模型；此入口复用多文本表示的检索思想，使用已有BGE-small-en-v1.5和DeepSeek API，并增加BM25/RRF。不使用原论文的本地70B、token概率置信度、同名直接匹配或强制一对一过滤。
- 本地Schema仅26项，目标本体规模大得多，因此双向检索默认关闭。开启后，反向搜索结果作为额外候选加入，不把Embedding重复计入RRF。
- 不把完整财务定义域说明混进单一检索向量；定义域、值域、父属性、匿名OWL限制和废弃标记用于后续核对。
- CAT当前仅检测“本地直接子类”对应“目标锚点类 and (关系 some 目标值域直接子类)”这一方向的一跳模式。需要输入已确认的简单等价锚点。
- CAT不是通用图匹配器，当前不实现金额属性到数量值实体的重表示模式、不自动发现所有复杂映射，也不自动证明逻辑等价。
- 原作者Notebook、原MELT源码、冻结训练Schema/函数/实例图不改写。

参考：OLaLa，https://github.com/dwslab/melt/tree/master/examples/llm-transformers ；Zamazal，https://github.com/OndrejZamazal/ComplexOntologyMatching-SEMANTiCS2024 。Zamazal原件及其MIT许可证保留在原仓库；本工作台的SPARQL检测根据其CAT模式重新适配到本地输入。

## 新文件用途

| 文件 | 用途 |
| --- | --- |
| `configs/alignment_workbench.json` | 运行路径与检索参数 |
| `configs/alignment_approved_anchors.json` | 已经核对的类等价锚点，当前为空 |
| `src/fibo_hybridqa/alignment_workbench.py` | 多视图检索、DeepSeek判断、CAT检测与缓存实现 |
| `scripts/run_alignment_workbench.py` | 命令行分阶段入口 |
| `tests/test_alignment_workbench.py` | 验证视图聚合、RRF、无网络检查、锚点约束及API输出校验 |
| 原Zamazal目录中的`FIBO_schema_alignment.ipynb` | 我们的数据和API入口，所有实验开关默认关闭 |
| 原Zamazal目录中的`README_our_schema_zh.md` | 简要打开说明 |

## 配置字段

| 字段 | 含义 |
| --- | --- |
| `schema / schema_owl` | 当前Schema JSON及其OWL导出 |
| `fibo_index / existing_vectors` | 本地术语索引及已有向量索引，后者还用来核对模型和本体版本 |
| `model_cache` | 已下载的Embedding模型位置 |
| `output` | 新实验输出目录，不覆盖旧检索结果 |
| `env_file` | DeepSeek配置文件路径，只保存路径 |
| `anchors` | 已核对锚点JSON路径 |
| `top_k` | 每元素保留的融合候选数，当前10；开启双向补充时最多再加10个候选 |
| `rank_constant / channel_window` | RRF常数60、每路前50 |
| `max_tokens` | 每次API调用的最大输出token数，当前3000 |
| `bidirectional_dense` | 是否增加反向检索候选，默认false |

锚点文件的`mappings`为列表；每项`source_id`为本地类ID，`target_iri`为FIBO/导入类地址，`relation`必须是equivalent，`approved`必须为true。**不是把模型声称exact的条目自动复制进去**，需要确认后再填写。

## 正式运行后产生的文件和字段

默认输出为`outputs/alignment_workbench_v1`。目前已生成检索、26项首轮API判断及3项针对性复核；CAT未运行。`scripts/summarize_alignment_retrieval.py`检查检索产物，`scripts/recheck_alignment_borderlines.py`保存并调用3项复核请求，`scripts/report_alignment_review.py`检查引用并整理最新建议。`retrieval_report_zh.md`与`review_report_zh.md`分别解释检索和判断的新文件字段。所有API建议仍未批准。

| 文件 | 内容 |
| --- | --- |
| `candidates.json` | 每项schema_id/kind/element表示本地ID、类型、原定义；candidates为候选列表 |
| 候选的`term` | 本体IRI、名称、定义、类型、父项、定义域、值域、来源文件；额外含namespace来源、deprecated废弃标记、restrictions匿名限制、endpoint_labels端点名称 |
| 候选得分 | dense_cosine最佳视图语义分数、bm25_score最佳视图BM25分数、rrf_score融合分数、channel_ranks前50排名；reverse_backfill标明是否是额外反向候选，均不是正确概率 |
| `source_views.json / target_views.json` | row指向实体/术语行；text为实际编码文字；目标还含iri |
| `source_view_vectors.npy` | 本地各文字视图的归一化向量 |
| `target_views/vectors.npy` | FIBO各文字视图的归一化向量；manifest记录模型、文字摘要、行对应 |
| `scores.npz` | dense、bm25完整分数矩阵；目标列按target_views中row所对应IRI排序 |
| `retrieval_manifest.json` | signature包含输入摘要/配置/模型/格式；其余字段记录产物摘要及元素/视图规模 |
| `simple_decisions/元素ID.json` | 单项API建议，便于中断后保留 |
| `simple_review.json` | 本次调用已完成项的汇总；input_hashes、model、items记录输入、模型、判断 |
| `cat_candidates.json` | approved_anchors锚点数，status准备状态，candidates结构候选，scope模式边界 |
| `cat_review.json` | CAT候选的API判断结果 |
| `api_cache / api_cache_cat` | 模型响应与验证反馈缓存，不保存API密钥或HTTP请求头 |

简单判断字段：`schema_id`本地元素；`selected_iri`选中候选或null；`relation`建议关系；`reason_zh`理由；`source_evidence_ids`引用原文位置；`required_changes`必要改动；`request_key`模型缓存键；`approved:false`明确尚未批准。

结构候选字段：`candidate_id`稳定标识；`pattern:CAT`模式；`anchor`已核对起点；`source_id`本地子类；`target_class/target_property/target_filler`组成目标表达式；`source/target`保留双方定义；`manchester`仅是候选表达式，`status:candidate_not_asserted`表示未写入本体。

结构判断中的relation为equivalent、source_narrower本地更窄、source_broader本地更宽、none或uncertain。模型建议不等于HermiT证明或业务语义确认。

## 命令行入口

在FiboHybridQA目录执行，使用既有解释器：

```powershell
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_alignment_workbench.py --stage check
# 以下阶段需要主动执行；review/review-cat会调用API
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_alignment_workbench.py --stage retrieve
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_alignment_workbench.py --stage review --limit 1
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_alignment_workbench.py --stage cat
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts/run_alignment_workbench.py --stage review-cat --limit 1
```

如果修改输入或检索配置，请使用新output目录。API模型从.env读取，不把密钥粘贴到Notebook。

服务状态记录在`outputs/alignment_workbench_server/server.json`：pid进程号、port端口、notebook打开文件。`notebook_preflight.ipynb`是默认开关关闭状态的配置检查副本，不是正式检索/API实验。该目录的Jupyter日志可能含本地登录令牌，不作为实验报告分享。
