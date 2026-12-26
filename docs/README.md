# docs 索引

`docs/` 里混有当前说明和历史实验记录。**先看"当前有效"，再按需查历史。**

## 一、当前有效（v6）

[分阶段提示词设计与精简](prompt_compaction_v6_zh.md) 说明实际单次提示组成、当前模板入口和长度对比；完整时间规范作为参考，不再重复拼入各阶段。

[批次需求、整批构图与函数库](batch_pipeline_v6_zh.md) 是当前正式训练说明。旧逐题流程保留为显式兼容模式。

[整批需求分析 Analyze(T, Dt)](batch_requirements_analysis_v6_zh.md) 说明任务需求、语料观察和建模假设的区别，以及来源编号还原。

[按 Schema 绑定函数参数](schema_arguments_v6_zh.md) 说明 Agent 的有类型参数、Schema ID 与原文证据的分工，以及真实 API 接口验证。

[有类型的领域函数组合](domain_function_composition_v6_zh.md) 说明完整领域调用、类型编译、输出依赖检查和逐函数验证修复。

[三题实验简报](three_question_experiment_report_v6_zh.md) 用通俗语言汇总第 2、14、29 题的设置、结果与分析，单独说明第 2 题后续复测。

[通用时间基础模块](temporal_foundation_v6_zh.md) 说明固定时间词汇、Schema 接入声明、构图连接门禁和无 API 小样例验证。

[Schema 继承兼容性与函数时间检查](schema_temporal_execution_v6_zh.md) 说明关系端点修订保护、独立任务条件、静态数据流和实际筛选回执。

[整题构图、校验修正与经验复用](segmented_temporal_review_v6_zh.md) 说明执行优先策略：仅结构错误阻断；时间、身份和覆盖质量发现仅作告警。保留共享 S/G、通用经验库和结构错误的三次反馈修正。

[第2题分段与时间复核实验](question2_segment_review_api_v6_zh.md) 区分构图完成、整图质量失败、旧图答对与新图时间判断仍失败。

[第2题兼容性与时间执行复测](question2_contracts_api_v6_zh.md) 区分范围补丁拦截、构图输出截断及固定图函数对照失败。

[第2题接入时间模块后的 API 复测](question2_timecore_api_v6_zh.md) 分开记录固定模块复用、两轮候选图、函数失败与未采纳结果。

[时间提示规范与历史复测](temporal_prompt_profile_v6_zh.md) 记录早期提示引导和第 2 题时间优化结果。

[五题整批时间建模实验](batch_five_temporal_v6_zh.md) 使用另外五题从空内核训练，并取消旧别名时间字段的兼容要求。

[文本经历、指代与时间绑定](text_episodes_v6_zh.md) 记录固定 S 下的规划取证、经历抽取和两人物反例。

[文本逐句抽取与覆盖检查](text_extraction_v6_zh.md) 记录固定 Schema 下的人物主体、球员与教练经历、时间限定及缺口对照。

[查询条件与输出绑定](query_bindings_v6_zh.md) 记录同一事件、同一球队的共享变量执行与反例测试。

[联合 Schema 构建与路径检查](joint_schema_v6_zh.md) 对比相同需求下逐题和多题联合建模，记录构图前的语义风险。

[远程模型与分阶段主键实验](staged_schema_v6_zh.md) 记录组合键语法、同格多主体反证和按行选择正文的复测。

[两级需求分析与训练接入](domain_requirements_v6_zh.md) 说明批次划分、问题条件、证据地址、需求路径检查和断点校验。

[需求规格与表格抽取实验](requirements_study_v6_zh.md) 记录 OaK、NeOn 和综述方法的对应关系，多题与领域知识的交叉对照，以及需求路径和表格取值核验。

[从实例学习类主键](key_learning_v6_zh.md) 记录候选键发现、后续反例、原表链接核对和进球纪录事件的迁移对照。

[球场身份拆分、事实迁移与函数回放](identity_migration_v6_zh.md) 记录页面主键、入边和出边迁移、名称歧义及教练查询对照。

[最大基数冲突诊断与修订试验](constraint_diagnosis_v6_zh.md) 记录上游 SHACL 修复规则、独立证据选择、选择性回放和结果失效实验。

[主体类型、多值关系与表文时间融合](evidence_fusion_v6_zh.md) 记录 pySHACL 推断、CSVW 对照、最大基数调整和时间证据隔离实验。

[函数依赖、表格列映射与整表回读](slot_binding_v6_zh.md) 记录历史角色冲突、三组列映射对照、证据撤回与主场关系补充实验。

[官方 OntoGPT 接入与 SPIRES 对照实验](spires_v6_zh.md) 说明安装、模板编译、递归与单次抽取、直接读取表格及正文补充实验。

[从综述到 LinkML 表文抽取实验](linkml_study_v6_zh.md) 对照可复用的方法、列别名和带来源的容量观测。

[S、F、G 依赖传播与失效实验](dependency_replay_v6_zh.md) 对比历史调用的全量与选择性重算，并验证规则撤销、替代推导、关系删除和证据缺失。

[训练观察与同表实体对齐](identity_alignment_v6_zh.md) 说明训练检查点后的只读诊断、跨视图函数执行和跨表同名冲突实验。

[Schema 演化与选择性历史回放](schema_impact_v6_zh.md) 记录顺序筛选、两项候选修复、主键风险对照和后续原图上的迁移检查。

[赛季、传记主体和自动计划试验](schema_plan_study_v6_zh.md) 给出 35 轮离线复核结果与候选方案的适用边界，尚未改动线上构图决策。

**先看 [足球领域内核与表文融合](domain_kernel_v6_zh.md)**。旧组会材料第六节的训练退化计数及函数删除归因已撤回，见 [研究审查与历史勘误](research_review_v6_zh.md)。

| 文档 | 内容 |
|---|---|
| [project_structure_v6_zh.md](project_structure_v6_zh.md) | 项目结构：目录职责、四条链路、模块表、产物约定 |
| [current_pipeline_zh.md](current_pipeline_zh.md) | 当前流程总览 |
| [build_contract_v6_zh.md](build_contract_v6_zh.md) | 构图契约：输入、字段、失败分类 |
| [named_axioms_v6_zh.md](named_axioms_v6_zh.md) | 公理与字段说明（继承、等价、互逆、数量约束） |
| [function_grounding_patterns_v6_zh.md](function_grounding_patterns_v6_zh.md) | 函数落地模式 |
| [repository_maintenance_zh.md](repository_maintenance_zh.md) | 仓库维护与上传范围 |

## 二、本周（2026-12-12 ~ 12-13）实验与汇报

| 文档 | 内容 |
|---|---|
| [week_first_experiment_seven_arms_2026-12-12_zh.md](week_first_experiment_seven_arms_2026-12-12_zh.md) | 第 1 次：七臂横向对比（direct 9/15，最好结构化 4/15） |
| [week_second_experiment_overlay_ledger_2026-12-12_zh.md](week_second_experiment_overlay_ledger_2026-12-12_zh.md) | 第 2 次：列清单门控的端到端流程（13/15 作答，F1 36.78%） |
| [week_third_experiment_ledger_arms_2026-12-12_zh.md](week_third_experiment_ledger_arms_2026-12-12_zh.md) | 第 3 次：七臂全部走新检查（共同 12 题上与第 1 次一致） |
| [group_meeting_three_experiments_2026-12-12_zh.md](group_meeting_three_experiments_2026-12-12_zh.md) | 历史组会汇报。第六节已勘误，勿引用其归因 |

## 三、v6 建设过程记录（按时间）

`foundation_status.md`、`frozen_runtime_zh.md`、`frozen_sequential_15_zh.md`、`build_generalization_12_zh.md`、`build_hardening_v2_zh.md`、`construction_quality_zh.md`、`answer_review_zh.md`、`candidate_review_integration_v6_zh.md`、`candidate_evidence_probe_v6_zh.md`、`function_share_pilot_zh.md`、`requirements_and_reusable_functions_v2_zh.md`。

## 四、早期实验与恢复

[历史实现记录](implementation_history.md) 保留了早期实验的背景。部分旧文档、入口脚本、提示词和专项测试已清理。如需查阅清理前的文件，可用 `git show 656ac7f:相对路径`。第二轮清理前的源码可用 `git show c92c457:相对路径` 查看。本机实验产物不在 Git 中。
