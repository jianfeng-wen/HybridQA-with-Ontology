# 随机五题失败链修复

2026-12-09。旧试跑 random5_v6_review_seed20261209_v1 在首题（原训练第18题）初审阶段停止，未完成任何一道完整训练轮次。

## 原因与修复

1. 手填参数 Play-off winner 能返回 England，真实槽位却提取 playoff，分类过滤首次得到空集。新增 slot_candidates_v6.py：只分析函数 filter_categorical 的直接字符串参数引用，从相应 Schema 数据属性在当前图中的已有字符串取值构成完整枚举。仅供内部槽位提取，不向 Agent 暴露整张图，不读 gold，不修改函数定义和实例事实。
2. 沿用现有槽位提取的 enum 映射与原问题逐字证据验证，不引入针对题目的同义词表。每个字段最多32个不同值，整个函数候选最多4096个序列化字符；超限则明确记录 vocabulary_too_large_unconstrained，不截取前若干值，不声称已实现语义检索。负向过滤和同一参数绑定多个字段不自动约束。已有声明枚举取精确交集，不扩大；交集为空则 SLOT_CANDIDATE_CONFLICT，停止该调用。
3. 空答案列表单独报 EMPTY_RESULT，记录首次空集合的 step、参数、解析后的过滤条件、输入数量及对应字段的已有值；复杂结构仍报 OUTPUT_TYPE。首次空集合只是诊断观察，不证明函数本身有错；合法辅助函数仍可返回空列表。
4. 函数测试与 Agent 调用失败均保留实际 parameter_extraction，包括候选枚举、原文证据和请求键，避免只保存成功调用的参数。
5. Judge 输入新增 repair_target_inventory，明确 existing_kernel 与 pending_candidate_not_in_F 的允许动作。校验错误指出具体目标、状态、请求动作和 add 修正方向，不自动改写模型建议，不放宽准入。存在已入库旧版本时仍允许 modify，不把它误认成全新候选。
6. 三次审核协议校验失败仍停止，保存 review_failure.json 和精确 failed-response 缓存指针，明确 review_passed=false、question_complete=false；不把失败当作审核通过或完整实验成绩。
7. 随机试跑入口新增 failure_receipt.json：脱敏错误详情、最后请求阶段/状态、精确响应缓存及堆栈文件/行号；不复制原始模型响应到错误摘要，传输失败才进入原有有界重试。

## 文件与字段

| 文件/字段 | 用途 |
|---|---|
| src/fibo_hybridqa/slot_candidates_v6.py | 字段级候选生成、完整性/大小限制、声明枚举交集 |
| parameter_extraction.categorical_candidates | 参数、字段、候选数量、状态、是否完整与实际提供的枚举 |
| function_tests.json / empty_result_diagnostic | 首次变空的位置、实际参数、过滤条件、输入数量和字段已有值 |
| Agent observation.parameter_extraction | 失败调用的绑定证据；和成功调用保持可追溯 |
| ontology_evaluation_v6.repair_targets | 给 Judge 的目标状态和允许操作清单 |
| review_failure.json | 审核协议失败，不代表审核结论 |
| failure_receipt.json / run_state.error | 本地脱敏失败详情及定位指针 |

## 验证边界

离线测试覆盖正确枚举映射、无关字段隔离、不改写图/函数、无效证据/值拒绝、大词表与长字符串不截断、负过滤、多字段、声明enum冲突、空结果/类型错误区分、失败参数保留、候选/已有函数操作校验、三次失败回执和密钥脱敏。

对第18题原产物离线回放：playoff 确实在 playoff_teams 步骤首次变空；显式规范值仍返回 England；旧三份 Judge 建议现在得到带具体函数目标及 add 指引的错误。旧目录全部 JSON 哈希核对未变。

真实主模型只做一次槽位请求（未重新构图、未提供参考答案）：qualification_route=Play-off winner，证据为问题中的 playoff team；旧函数在旧图上返回 England。此探针不是完整 Agent/Judge 训练轮次成绩，也不能证明所有措辞映射均正确。

新五题实验使用原种子20261209、题号18/19/24/27/35，在全新目录从空S/F开始。仍是逐题共享累计S/F，每题独立实例图和一次联合修复预算，不是五轮批次训练；旧目录和旧成绩不覆盖、不混用。

最终相关离线检查103项通过（5.18秒）。原产物零模型核验再次通过。
