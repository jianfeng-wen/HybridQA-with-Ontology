# v6候选证据核验接入主流程

新增候选证据检查已从独立探针接入逐题训练，可通过试跑入口的 `--candidate-evidence` 显式开启；默认不开启，以免旧实验配置被悄悄替换。

## 流程

Agent作答 → 候选路径/来源检查及可选CrossEncoder排序 → 官方EM/F1 → Judge → 确定性的待核验要求 → Repair → 重答并重新检查 → 复审。

检查不改变Agent答案，不按排序第一名删掉其余候选，不使用gold做选择，也不影响函数执行准入。多候选本身不是错误，合法复数答案允许保留。是否真正改善答案，要看新实验成绩。

每次初答、修复重答和最终采纳状态的重答均使用当前图重新生成诊断。完整证据包和RDF命名图保存在本题本阶段目录，Judge仅接收紧凑的候选路径fact IDs、来源身份信号、验证与排序结果，作为执行轨迹的一部分；不向Judge重新发送完整原始语料或gold。Repair仍可读取原始表格/正文，并新增收到candidate_evidence供定位。

## 审核边界

模型意见与程序的待核验要求分开存档：

- judge_model_diagnosis.json：模型诊断，保留与程序检查的区别。
- deterministic_evidence_obligations.json：当多个答案候选涉及不同锚点挂相同正文时，追加来源身份待核验要求；若模型自己认定task ambiguous却无阻塞问题，也保留未解决要求。
- diagnosis及ontology_evaluation：用于实际修复/停止判断的合并结果。

“待核验”不代表已证明事实错误或实体相同，不允许因此直接合并实体。原始来源身份信号仍存在且影响多个候选时，不能仅凭“图中路径存在”消除这项待核验状态。若无法从原文解决，应保留未解决并在预算耗尽时如实结束。

## 覆盖范围与失败处理

当前适配器只处理实际作答函数末尾用column_values从实体集合投影规范名称、答案完整保留该投影、单一支持结果、向外关系遍历的情况。不支持的标量/文本、嵌套程序、入向/双向路径等记录not_applicable及原因；没有猜测映射实体。这是有限覆盖的接入版本，不是所有函数形态均已支持。

候选超过32个时显式跳过；包长度超过MiniLM的512 token上下文时保留路径检查但跳过排序，避免静默截断。诊断中的数据形状错误单独记录diagnostic_failed，不伪造空图或改掉原答案。排序分数不是概率，不是NLI事实蕴含验证，也不是唯一性证明。

开启前预检本地ONNX模型及依赖，记录模型文件SHA256、包版本、配置和代码快照。本机复用此前下载的Apache-2.0模型Xenova/ms-marco-MiniLM-L-6-v2，不额外部署模型服务。

## 验证与新实验

- 165项相关回归通过；补充检查了配置及诊断贯穿多次修复、每次作答后先检查再评分、Judge引用地址、关闭开关、上下文上限与不改答案。RDFLib自身TriG序列化器有弃用提示，不影响验证结果。
- 第33题保存产物真实函数重执行＋真实Judge验收：outputs/candidate_review_integrated_acceptance_v3。诊断及排序正常，官方答案仍是原来的两队，未宣称已答对；合并审核结果为阻塞待核验，不再错误报告无阻塞。v1、v2保留为接入过程中发现审核忽略信号的失败尝试。
- 已预选剩余题中的[17,20,23,29,30]，seed=20261211，排除1—15及18/19/22/24/27/28/33/35。计划在outputs/random5_v6_candidate_review_seed20261211_v1从空S/F顺序共享训练，每题最多修复3次，不导入历史请求缓存或成绩。

## 主要文件与复现入口

- src/fibo_hybridqa/candidate_review_v6.py：实际轨迹适配、本地模型预检、证据检查与排序。
- src/fibo_hybridqa/candidate_evidence_v6.py：路径证据、RDF与SHACL组件。
- scripts/run_hybridqa_function_v6.py：每次作答后接入，并将诊断送修复及结果汇总。
- src/fibo_hybridqa/review_packet_v6.py、ontology_evaluation_v6.py：紧凑Judge输入、模型与程序要求分开保存及合并。
- prompts/function_pipeline_hybridqa_v6/judge.md、repair.md：按完整约束核验证据，禁止通过排序/取首个/虚构唯一性强行作答；无实际构图修复时graph_feedback为空。

```powershell
python scripts/run_random_five_pilot_v1.py --output outputs/random5_v6_candidate_review_new --seed 20261211 --repair-budget 3 --count 5 --exclude 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 18 19 22 24 27 28 33 35 --candidate-evidence --reranker-cache work/q33_evidence_trial/model_cache
```

结果文件另记candidate_evidence_status、candidate_evidence_decision、candidate_ranking_status、task_assessment_verdict，以区分未适用、实际检查/排序、审核与官方答对。

## 已有审核目标的动作冲突恢复

五题v1在第17题修复后复审停止：Judge对已存在的FootballClub及has_home_stadium提出add，三次协议验证均失败。当前将“对当前同类同ID已有对象提出add”的声明性建议规范为modify，保留delta和ACTION_NORMALIZED说明，并保存suggestion_action_normalizations.json；原始模型响应仍在请求缓存。这里只转换建议动作，不修改Schema/图/函数；真正Repair补丁仍须完整通过原有校验。对缺失目标的modify/delete、未知引用和无效原文引文等校验未放宽。

47项相关检查通过，原失败请求在当前完整审核校验下零API复验通过。由于第17题尚无result.json、无已完成前缀，新目录outputs/random5_v6_candidate_review_seed20261211_v2_action_resume从空S/F重放已缓存阶段，再继续未完成步骤；不复制旧分数或题目结果。resume_receipt.json记录父清单、失败响应来源及历史JSON哈希。旧v1保持停止，不能覆盖或伪称已有题目已完成。
