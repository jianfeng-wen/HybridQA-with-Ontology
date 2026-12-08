# 单位、需求映射与图编号修复 v6

当前默认入口run_hybridqa_pipeline.py转到run_hybridqa_function_v6.py。保留需求分析、TBox样例边界、无Data Cube、属性复用、增强约束和execution_only函数目录；不覆盖v5实验。

## 修复一：单位目录与局部错误

前置模型仍负责表头、币种、数量级、计数等语义单位。程序另外扫描当前完整语料中的明确“数字＋物理单位”，例如505,990 km2，将遗漏的物理单位补入目录。支持面积、距离、质量、时间等一组明确词形，不从问题或答案推断单位。

新增unit.kind=physical。unit.unit为原单位的规范写法，如km2、m2、mi2；multiplier=1表示保留原单位，不自动转成平方米。不同物理单位不能直接混合比较/汇总，需要显式支持的换算。这里不是完整单位本体或通用换算系统。

构图时，错误unit_ref可根据已验证的单元格绑定、匹配的原文数字及相邻单位修复。没有足够证据时保留数值并标unknown，不当作0，也不允许用它计算。数值与引用单元格的报告值不同、物理单位与Schema标识符角色冲突等情况，只隔离该事实。未知单位引用不再直接清空整图。

单位模块只给真实numeric_cells分配绑定。缺失或冲突的绑定标unknown，原文中不存在的数字别名丢弃并记录；不是放宽成任意数值/单位都通过。畸形JSON、严重结构错误等仍可能让整次抽取失败。

## 修复二：需求是目标，不强制一种建模方式

需求到Schema的编号引用必须存在、不能空报covered，这些结构错误仍拒绝并返回具体需求编号和缺失元素。

relation类型的需求也可能由同一实体的主键/名称/链接实现身份对齐，或由字面值属性实现查询。新增Coverage.realization说明表达方式。表达类型与需求类别不同但结构可用时，报告review_required并交给Judge，不再机械拒绝整份Schema。

例如第3题：表格Sampdoria与正文Unione Calcio Sampdoria可以使用同一FootballClub实体的简称、全名和身份键，无须为了形式一致强加一个自关联对象属性。

这不是所有映射自动正确：semantics_verified仍为false，all_required_covered不会把review_required算成已经确认覆盖。模型仍输出covered或unsupported；review_required是程序审核报告的状态。

同时去掉属性对自身的equivalentProperty声明。它是无信息的恒等声明，不是实质公理冲突。只清理自等价；不同domain/range/语义角色的等价声明仍然拒绝。

## 修复三：程序生成图编号

模型编号只作为本次响应中的临时端点引用。程序依据当前语料上下文、实体类型、可用的Schema身份键生成实体ID；没有完整键时使用名称及来源证据作为回退。对象事实和数据事实依据解析后的主体、谓词、值/对象和单位内容生成ID，区分E_/O_/D_前缀。

同一实体的相同键可合并，重复的同一事实合并来源证据。不同事实即使模型都叫dfChemelilName，也得到不同ID。原模型编号若对应多个无法区分的同类实体，相关引用被隔离，不随意选一个对象。这里不承诺任意Schema变更或不同抽取内容下的全局实体消歧已完全解决。

## 新代码

| 文件 | 用途 |
|---|---|
| physical_units_v6.py | 明确物理单位识别、来源校验及事实级隔离。 |
| source_units_hybridqa_v6.py | 补全单位目录、修复单位引用、保留未知值并记录诊断。 |
| graph_identity_v6.py | 生成实体/事实编号、重接端点、处理重复和歧义引用。 |
| coverage_policy_v6.py | 灵活的需求表达审核与详细结构错误。 |
| schema_policy_v6.py | 保留旧TBox规则，仅清理自等价声明。 |
| requirements_v6.py、graph_policy_v6.py | 将上述策略接入起草、修复、构图和增强约束检查。 |
| oak_runtime_v6.py | 保留通用算子执行，增加物理单位混用保护。 |
| function_calls_v6.py、function_catalog_policy_v6.py、paper_function_agent_v6.py | 在验证目录和Agent调用中使用新执行器；准入仍只看执行。 |
| scripts/run_hybridqa_function_v6.py | 新完整流程。 |
| scripts/replay_graph_failures_v6.py | 只读重放旧第1/3/5题原始失败响应，不调用LLM、不计算问答成绩。 |

## 新字段

| 字段 | 含义 |
|---|---|
| unit.kind=physical | 有明确来源的物理量单位。 |
| source_units.catalog_repairs | 单位目录/别名/缺失绑定的程序修复记录；code说明类别。 |
| source_units.physical_mentions | 原文数字、规范单位及source_id/quote。 |
| scalar_unit_id / unknown_unit_id | 程序提供的无量纲和未确认单位目录编号。 |
| 图.unit_resolution_issues | fact_id、模型原unit_ref、修复后的目录编号及单位；unit_unverified表示未确认。 |
| 图.identity_normalization.id_map | 模型临时编号到程序编号的映射，kind区分实体/事实。映射本身不代表该项已通过后续事实校验。 |
| quarantined_references | 无法确定端点的事实及隔离原因。 |
| 图.quarantined | 被隔离的局部事实/实体及原因，其他有效内容继续使用。 |
| coverage[].realization | schema_elements、shared_identity、literal_value或predicate_path。 |
| coverage报告status=review_required | 结构可用但表达不同，需要Judge判断是否满足需求。 |
| actual_kinds / representation_note | 实际引用元素类型及替代表达说明。 |
| schema_normalization.json、schema_normalization_candidate.json | 清理自等价的记录，property_id说明涉及属性；空数组表示无此类清理。 |

函数执行验收不使用标准答案/EM/F1。替代表达和未知单位会暴露给后续诊断，不能把“未再中断”解释为语义正确或实例完整。

## 验证

66项相关检查通过，包括三道旧失败的实际原始响应。重放产物在outputs/hybridqa_football_robust_v6/failure_replay：q001_graph/q001_units为面积单位恢复结果；q003_schema/coverage/OWL为身份表达不再被机械拒绝的结果；q005_graph为重新编号的图。summary.json仅是阻塞回归结果，不是问答正确率。

相同原序前5题的重新训练另存outputs/hybridqa_football_robust_v6/pilot5。与v5相同输入、空S/F开始、每题最多一次联合修复；没有测试集评测。重新训练涉及LLM输出变化，不能把正确率差异直接当成严格消融因果证据。

重跑结果：第2、4、5题正确，EM/F1均60%，v5为40%。最终6函数含3辅助、14类19对象属性23数据属性14约束（5exact、3max、6disjoint）。5张采纳图均非空且编号唯一，保留事实的类型/原始证据检查通过；不等于事实全部抽齐。第1题仍因函数参数格式错误失败，第3题仍缺目标夺冠记录。

第5题保存执行回归记录时曾发生StopIteration：某候选部分测试通过但未进入F，保存逻辑却查找该函数。已修复为仅记录“已保留且定义摘要一致”的测试，从第5题恢复，前4题结果保留。tests[].definition_sha256是实际执行的函数版本摘要；不匹配最终F的记录不生成探针。engineering_recovery.json记录错误原因、保留轮次、改动文件和恢复方式，implementation_revisions/原始快照/模型缓存保留；第5题当前阶段文件来自恢复后的运行。

pilot5/artifact_validation.json中graphs逐题记录实体/关系/属性事实数量、编号唯一、来源/类型校验、未知单位和隔离数量；v5_metrics/v6_metrics为相同5题训练结果；same_selected_inputs_as_v5确认输入相同；final_schema_hermit为最终OWL结果；engineering_recovery为中断修复记录。模型原先的executor标签与freeze_ready标记保留，不能据此把全部诊断当作已证实的执行器缺陷。
