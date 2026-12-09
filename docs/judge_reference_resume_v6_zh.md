# Judge引用协议修复与分段恢复

2026-12-09。随机五题v2在第24题初审停止，18/19题已完成。服务请求均正常结束；Judge三次把图事实ID写入evidence.source_id，并把规范化日期或序列化字段当作原文引文，被严格校验拒绝。

## 修复

- 原文证据仍必须来自真实表格单元格或正文，quote必须逐字匹配。没有把图值包装成原文，没有静默迁移或删除模型的错误证据。
- Judge输入提供evidence_reference_policy.source_ids，明确合法来源ID集合。
- execution_index增加逐条graph:entities:<id>、graph:object_facts:<id>、graph:data_facts:<id>和question入口。图值、目录状态、问题文本和执行轨迹通过execution_refs引用。
- 校验反馈指出具体issue、错误source_id及正确引用通道；遇到有效执行键时直接指出可使用的execution_refs键。原文quote错误会明确禁止加标签、改日期格式或自行添标点。
- 审核协议仍有原来的三次上限，失败后保存review_failure和具体缓存指针，不跳过Judge，不伪造通过。

## 恢复方式

新增scripts/resume_random_five_pilot_v1.py。先核验父运行代码快照、原始数据哈希、历史快照保护及累计S/F检查点链，拒绝断链或中间缺题但后续已完成的输入。

在新目录导入第19题结束时的Schema、函数、来源材料、探针、诊断和定义起源；只续跑24/27/35。不复制前两题成绩到新段的EM/F1。旧运行的18/19成绩仍是旧版本历史记录。成功的原始请求缓存按原请求键导入，排除Judge及失败缓存，减少重复请求；新引用协议会得到新的Judge请求键。

主训练入口增加可选initial_state，默认仍从空S/F开始。RoundAudit支持初始状态中的定义起源，避免把继承定义误记为第24题才新增。

新目录：outputs/random5_v6_review_seed20261209_v3_reference_resume。

- pilot_manifest.json：父运行、检查点哈希、继承题号、续跑题号、代码哈希与分段评分口径。
- initial_state.json：继承的S/F、来源材料、诊断、探针与定义起源，不包含前两题成绩。
- train/summary.json：仅续跑三题的完成数和分数。
- run_state.json、failure_receipt.json：当前状态与脱敏异常定位。

68项相关离线检查通过，覆盖原文与执行引用分离、原文逐字检查、恢复链、快照篡改拒绝、历史评分隔离、继承定义审计、原训练控制器、流式和输出预算。不改本轮日期匹配、函数合成、负例准入或评分算法；这些语义问题仍由训练与审核如实暴露。

真实Judge预检：同一第24题保存轨迹的一次30.8秒请求通过新引用校验；响应缓存供续跑复用。这只是审核协议通过，不是该题训练完成或答对。父运行题目JSON哈希复核不变。
