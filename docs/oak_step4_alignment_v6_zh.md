# v6匹配与OaK Step 4审核对齐

2026-12-09。按用户提供的Step 4原文以及本机独立Oak复现代码核对。此次没有调用模型、没有新实验、没有Git操作，不改写历史Schema、图或评分。

## OaK这一步实际要求什么

先Agent给出答案At，再按数据集协议计算st=Eval(At)，然后Judge联合检查St/Gt/Ft、答案/轨迹及st。Judge不是只验JSON、函数能否执行或OWL逻辑一致，也不是看到低分就自动删除函数。

建议σ=(u,a,δ,ρ)分别对应目标、add/delete/modify、定义/补丁、诊断理由。建议按实体类型E、关系类型R、函数F分组；Schema组E+R进入后续Schema构建，函数组进入函数合成。应用经过验证的修复后再次评估。停止要区分Judge没有阻塞故障与迭代预算耗尽；预算耗尽不证明本体正确。

本机相邻Oak目录的oak/pipeline.py已有evaluate→judge→feedback→make_kernel循环与rounds预算；judge返回target/action/delta/reason，空反馈停止，预算耗尽保存unresolved_feedback。其SOURCE_NOTICE明确这是独立复现，且pipeline含演示性故障注入，不能把它称为论文作者官方代码。本项目运行仍只导入自己的_vendor/oak；本次只读取相邻代码核对，没有引入依赖。

## 原实现的缺口和本次修改

| 环节 | 原实现 | 现在 |
|---|---|---|
| Eval→Judge | 已实现，Judge看到官方分数、全图/S/F、轨迹和测试 | 保留，并统一封装审核输入 |
| 建议结构 | issues、repair_action文字；定义补丁由Repair再生成 | Judge新增target_kind/target_id/action/delta/reason/issue_ids |
| 建议类型 | 没有明确E/R/F分组 | E为类；R含对象/数据属性；F为函数；保存分组并校验目标存在性/动作 |
| 修复后审核 | 只做逻辑/执行验证和重新作答，没有再次Judge | 对实际采纳S/G/F、答案及官方分数复审 |
| 下一题反馈 | Draft收到旧诊断；Compose没有显式收到ΨF | Draft只收Schema建议；Compose只收函数建议 |
| 停止语义 | 一次修复后继续，未区分问题是否解决 | 保存no_blocking_fault、iteration_budget_exhausted、repair_failed或runtime_intervention_required |
| 修改是否应用 | 记录候选采纳，但未把各Judge建议与实际变更对应 | 记录建议动作是否实际出现；不把“建议已输出”当成“定义已修改” |
| 函数语义证据 | 执行通过容易被误说成意图正确 | 独立、无gold的数据流观察进入Judge；不改变execution_only准入 |

重要边界：仍是原35题顺序训练，每题默认最多一次联合修复（初答Judge＋修复后Judge），不是擅自改成多轮无限优化。论文的迭代t与本项目的数据序号n也不是完全相同的调度概念。本次补齐Step 4反馈结构与复审，不声称完整复现论文的采样、所有迭代调度或结果。

## 匹配修正

新增matching_policy_v6.py，仅在v6运行边界生效，vendor算子文件不变。

- 文本分类相等比较采用Unicode NFKC、空白折叠和casefold；只把查询映射到图中已有的等价字符串，不改写事实/引文，不推导未出现的别名或时态。
- 名称查询优先保留全部规范化完全匹配；有两个完全同名实体仍返回两个，不取第一条。没有完全匹配时模糊阈值默认0.8；显式阈值仍有效。
- query槽位的实体解析也使用同一v6边界，避免Agent与函数测试各走一套策略。旧版本默认dispatcher不变。
- 显式property_filters/primary_key的相等语义、数值、布尔和ID不被文本分类归一化放宽。

因此第1题southern Europe现在能匹配现有Southern Europe，但不会自动把“场上位置”改成“职业”。第2题全称不会再因为默认模糊搜索选中所有相似球队；当前名与历史别名仍需要业务Schema和函数明确区分。

## 函数语义观察，而不是偷偷改准入

新增function_semantic_audit_v6.py：追踪output_step的数据依赖，报告未影响输出的aggregate_values/calculate；同时暴露实际名称查询的多候选结果、测试purpose、真实返回值和是否经历query绑定。它不读取标准答案，不改变test.status，不以gold/EM决定F准入。

新增graph_value_observations：聚合同一主体/谓词的多个字面值及各自原文证据，交给Judge审查身份、时态和语义角色。程序不把多值直接判为错误，也不自动选择第一个值。

Judge必须写task_assessment（supported/unsupported/ambiguous及reference_alignment），对比问题目标、参考答案、需求分析和执行证据；不能给题目添加未提及的“出场最多”等条件来制造唯一解。它仍是模型语义判断，契约校验不能保证模型每次判断正确。

## 新文件与字段

| 文件 | 内容/主要字段 |
|---|---|
| src/fibo_hybridqa/matching_policy_v6.py | v6比较策略与实际提供给模型的算子契约默认值 |
| src/fibo_hybridqa/function_semantic_audit_v6.py | 依赖分析、多候选及多值原文证据观察；uses_gold=false、affects_catalog_admission=false |
| src/fibo_hybridqa/ontology_evaluation_v6.py | 结构化Judge模型、建议目标校验、E/R/F分组、审核及停止回执 |
| 每题initial_review/ontology_evaluation.json | 初答官方分数、task_assessment、建议分组、blocking_issue_ids |
| 每题final_review/ontology_evaluation.json | 修复后实际采纳kernel的复审；无实际修复时沿用初审，不额外调用同一Judge |
| 每个review目录/function_semantic_audit.json | 函数逐项观察，findings、tests、semantics_verified=false |
| 每个review目录/graph_value_observations.json | 多值对应的真实source_id/quote；不猜当前值 |
| diagnosis_final.json | 最终审核诊断，下一题反馈以此为准 |
| repair_suggestion_application.json | requested_action_observed说明目标增删改是否发生；delta_semantics_verified=false，具体修复是否正确由复审决定 |
| review_stop.json | review_passed、stop_reason、repairs_used、repair_budget、blocking_issue_ids与next_round_feedback |
| next_round_feedback.json | entity_types/relation_types/schema/functions分组及operational_issues |
| result.json/summary.json | 增加ontology_review_passed、review_stop_reason及未解决阻塞轮次信息，不改EM/F1 |

字段对应：target_id=u，action=a，delta=δ，reason=ρ；target_kind用于E/R/F分组。修改/删除只能指向实际已有kernel元素；未入库的失败函数需要add建议，不能伪装成已存在的可调用函数。blocking的Schema/函数问题必须有正确类型的结构化建议。δ是候选提案，不是未经校验直接执行的代码；后续Repair仍需输出完整标准S/F补丁，并走已有类型、来源、逻辑与执行校验。

graph、slot、executor等是对产物的操作性问题，不能为了凑Ut的类型虚构Schema类；其观察保留在operational_issues并由已有graph_feedback/参数/实现修复路径处理。确凿executor问题需要实现介入，不靠模型改Schema绕过。

保留的legacy freeze_ready目前仍表示函数非空且没有执行器阻塞，不能解释为整个Step4语义通过。新ontology_review_passed及review_stop才表示此次复审结论；本次未悄悄更换正式冻结门槛或把旧轮次结果变成金标准锁。

## 离线验证

相关97项检查通过，覆盖v6匹配、query实体解析、依赖审计、完整Judge输入、σ目标/动作/分组、建议与应用区分，以及真实train控制器的三条路径：初审无阻塞不修复；修复后无阻塞；修复后仍有故障而预算耗尽。流式、截断保护、函数执行准入、需求、公理、历史快照和回放检查亦通过。

对既有两题产物做了零模型回放，不改原文件：

| 探针 | 结果 |
|---|---|
| 第1题原小写region参数 | 查到1个国家，大小写障碍消除 |
| 第1题topPlayerForNation | 未使用最大值的计算被报告给Judge；没有把原F偷偷改成新函数 |
| 第2题原函数 | 名称匹配从10队变1队；完整函数仍因目标球场两个名字报Multiple property values |
| 第2题两个球场名 | 两个值及原文证据均可供复审，没有自动取首个名称 |

旧14题实验与两题流式pilot的已采纳产物哈希均核对通过。没有重新计算成绩，没有付费模型调用，因此不能宣称新代码已经提升准确率。后续试跑须另开目录、空S/F开始；pilot默认目录已改为prompt_v6_cleanup_smoke_q01_q02_v3_review，但本次没有启动。
