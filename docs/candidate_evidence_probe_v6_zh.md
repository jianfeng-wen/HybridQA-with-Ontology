# 第33题：候选证据与开源排序隔离试验

本试验未接入主训练、Agent或OaK Judge，不改原图、Schema、函数、成绩。使用已完成的三题pilot第33题保存产物，重新执行原函数后生成候选；标准答案仅在排序结果保存后用于独立评分。

## 实际复用的组件

- [FastEmbed](https://qdrant.tech/documentation/fastembed/fastembed-rerankers/) 0.9.1 / ONNX Runtime 1.32.0：运行Apache-2.0模型Xenova/ms-marco-MiniLM-L-6-v2。无需PyTorch、Sentence Transformers整套依赖或Qdrant服务。FastEmbed为项目已有retrieval可选依赖，本次未改主环境包。
- RDFLib 7.6.0：将路径事实保留在按原始source_id区分的命名图中。证据元数据与业务Schema分开，不增加文章业务实体。
- pySHACL 0.31.0：验证每条来源断言的source、quote和factId。额外Python检查引用原文逐字存在；两者都不能证明事实真实性或答案唯一性。

## 做法与边界

1. 重新执行原函数，读取实际遍历关系、起点和候选实体，沿真实图提取到候选的最短路径。本探针仅支持向外遍历、最终实体集合投影为答案列表的情况；不宣称支持所有DSL程序。
2. 收集路径实体/事实的来源、同一表格行及其链接正文，不读取相邻候选行或gold来构造评分文本。共享城市正文可合法出现在多个候选包里。
3. 检查相同正文是否挂在不同单元格名称下。这只是来源身份待核验信号；不能证明两实体相同或其中一事实为假，不自动sameAs或删除任何事实。
4. 对问题与每个候选证据包运行CrossEncoder；交换输入顺序复验，另做仅表格/仅正文对照。保存未截断token长度；超过模型上限直接失败，防止静默截断证据。
5. 证据决策与相关性排序分开：多条路径均有合法来源时保留歧义，排序第一不自动覆盖其他候选。本实现没有做NLI事实蕴含判断，也未实现自动唯一答案准入。

## 结果

输出目录：outputs/q33_candidate_evidence_probe_v2。v1保留为初次试验，v2增加上下文长度检查及去除RDFLib弃用API，排序一致。

| 输入方式 | 排名第一 | 分数 | 第二候选分数 |
|---|---|---:|---:|
| 表格与链接正文 | Amal Atbara | -3.205578 | Al-Shimali -3.210865 |
| 仅表格 | Al-Shimali | -7.751939 | Amal Atbara -9.232372 |
| 仅正文 | Amal Atbara | 2.307933 | Al-Shimali 1.785794 |

分数不是概率，也不跨输入模式校准。混合证据分差约0.005288，不能据此认定唯一性。候选输入反序后分数/排序不变。两个混合证据包分别374和302 token，小于512上限。

原回答包含两队，官方EM=0、F1=0.8。探索性地只取混合证据排序第一，得到Amal Atbara，官方EM/F1=1；这仅是单题保存产物探针，不是新训练准确率或泛化提升。严格证据决策仍为ambiguous_multiple_source_backed_candidates，selected_answer=null。

来源检查实际发现：Stade Al-Amal Atbara与Atbara Stadium两种单元格名称分别链接到内容相同的段落；正文提及Amal Atbara。它可以解释为何正文排序有帮助，但不能独立证明表格中的Al-Shimali关系无效。

6项新检查加53项相关回归共59项通过。历史pilot全部JSON的运行前后哈希一致。无LLM API调用、无重训练、无历史成绩改写。模型权重和完整证据只保存在本地忽略目录，不提交仓库。

## 文件与复现

- src/fibo_hybridqa/candidate_evidence_v6.py：路径证据包、来源身份信号、RDF来源图、SHACL验证、歧义决策和排序适配。
- scripts/probe_candidate_evidence_v6.py：独立探针入口、排序对照、上下文与输入顺序检查、最后独立评分及历史哈希核验。
- tests/test_candidate_evidence_v6.py：无效引文/缺路径、来源结构缺失、不同锚点重复正文、排序不能替代歧义处理等检查。

在项目环境安装retrieval可选依赖后执行（output必须是新目录，首次运行会下载模型）：

```powershell
python scripts/probe_candidate_evidence_v6.py --pilot outputs/random3_v6_systematic_seed20261210_v1 --sequence 33 --output outputs/q33_candidate_evidence_probe_new --model-cache work/q33_evidence_trial/model_cache
```

下一步若接入主流程，需要独立设计完整问题的逐约束证据核验与歧义处理，再在多题和负例上验证；不能把本题的top1成绩变成通用“只取第一名”规则。
