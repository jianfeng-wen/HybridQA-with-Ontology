# v6修复提案失败的隔离与五题续跑

五题v2已完成17、20题，在23题第二轮修复停止。Repair连续三次生成的find_stadium_by_type_location_and_former_hosting，将实体记录集合直接用作hosting_stadiums步骤的start_entity_ids。正确操作需要先select_ids，不能直接把记录集合当ID列表。

类型拒绝是正确行为。控制流缺陷在于：第一轮提案校验失败原本按局部失败处理，额外轮却显式重新抛出ModelResponseValidationError，导致整个训练退出。

## 修改

1. v6静态集合/ID类型检查移到符号占位参数校验之前，明确反馈步骤名、需要的ID列表及select_ids提示，不再仅返回占位字典的Pydantic错误。未自动改写模型程序，也未放宽执行契约。
2. 仅当Repair提案自身耗尽三次结构/类型验证尝试时，保留实际采纳的S/G/F、原答案及原分数，保存repair_proposal_rejected回执和原响应缓存地址；结束未改变上下文的同题修复尝试，记录repair_failed及未解决诊断，继续下一题。不把它算作修复成功或答对。
3. 网络/输出截断仍按原基础设施保护停止；额外轮Judge审核协议失败也不会被误认成修复提案失败。程序没有广泛吞掉所有异常。
4. 版本化恢复入口继承父实验修复预算与候选证据配置，并检查本地模型配置未变；不再错误回落到一次修复或关闭新增模块。

## 验证与恢复

62项针对性检查通过，包括首轮/额外轮提案失败后实际完成下一题、无效候选不采纳、失败回执、网络/截断/审核异常仍传播、模型/预算继承及静态类型反馈。原失败请求三个提案均被明确识别为PROGRAM_TYPE hosting_stadiums，真实类型错误没有被“修好”为通过。

旧目录outputs/random5_v6_candidate_review_seed20261211_v2_action_resume保持停止且不改写。

新目录outputs/random5_v6_candidate_review_seed20261211_v3_repair_resume，继承完成的17/20题S/F、定义来源、执行探针及反馈；当前代码重新执行剩余23/29/30，仅本段三题参与新段评分。每题最多三轮、候选证据开启。已有请求缓存只作响应复用，当前校验、执行、评分仍重新运行。父题目成绩不冒充新版本重测成绩，不能将两段称为单一版本的五题成绩。

initial_state.json、pilot_manifest.json及parent_integrity.json记录继承来源与哈希；train/questions、train/summary.json、run_state.json和stdout.log用于查看当前进度。
