# 在原15题上运行冻结推理

## 与OAK冻结推理对应的流程

```text
训练结束：冻结S*和F*
每一道测试题：当前完整表格+正文 → 按S*构建Gq
ReAct读取q、S*、Gq及F*，调用查询、计算和已学习函数回答
答案产生后才交给官方评分器
```

测试阶段没有Draft、Compose、Judge或修复，不加入待审核FIBO候选，不复用旧15题实验的实例图，也不根据测试答案修改内核。

固定原94类、81对象属性、57数据属性、54约束。训练最终54个候选函数中，只有50个最终版本在保存的训练图测试里成功执行过；本轮只开放这50个。4个未通过的版本在function_eligibility.json说明，不修改原训练文件。

函数只在调用时绑定当前图中的实际参数，并执行类型检查；不重新生成函数。构图遇到Schema无法表达的信息时记录问题或隔离，不偷偷增加类型/属性。

ReAct默认最多20步，记录于manifest；与之前35题训练最多5步不同，因此不能把两组成绩当作严格单因素消融。仍是用户指定的旧15题，不宣称全新独立测试集。

## 入口

```powershell
& 'D:\conda_envs\envs\fibo-hybridqa\python.exe' scripts/run_frozen_sequential_15.py --stage prepare
& 'D:\conda_envs\envs\fibo-hybridqa\python.exe' scripts/run_frozen_sequential_15.py --stage run
```

默认输出 outputs/frozen_sequential_15_v1。prepare只做本地准备，不调用模型；run从未完成题目继续。

## 文件及字段

| 文件 | 用途 |
|---|---|
| manifest.json | 冻结协议、资源版本、题量、步数、函数选择规则及输入哈希 |
| schema_frozen.json | 训练最终Schema的原样快照 |
| functions_frozen.json | 50个训练验证过的最终函数定义 |
| function_eligibility.json | 最终54个函数是否有同版本成功训练测试记录 |
| inputs/sources.jsonl、questions.jsonl | 原15题的语料与问题副本 |
| questions/001…015/graph.json、graph.ttl | 使用冻结Schema重新构建的当前题实例图 |
| agent_trace.json | ReAct真实动作、工具结果、最终答案和依据 |
| result.json | 当前题的评分、内核哈希、事实数及动作统计 |
| summary.json、report_zh.md | 完成状态及完整15题EM/F1 |
| model_configuration.json | 当前模型名称、协议、温度和步数预算；不含密钥 |
| audit_report.json | 资源冻结检查、官方重算、分组得分、调用统计与逐题结果 |
| failure_analysis_zh.md | 根据实际轨迹区分Schema、变量绑定、单位和措辞问题 |
| cache | 构图和Agent调用缓存，便于恢复 |

manifest的关键字段：

- expected_questions为15，max_agent_turns默认20。
- schema_sha256、functions_sha256锁定实际冻结内容。
- source_function_count为训练候选数54，frozen_function_count为验证后可用数50。
- excluded_functions列出未通过同版本训练测试的函数。
- test_time_updates、test_time_function_synthesis、fibo_mapping_used均为false。
- input_hashes、gold_sha256、prompt_hashes锁定原文件、仅供评分的参考数据和提示词。
- limitations明确旧测试集和步数差异等限制。

function_eligibility每项的function_id是函数编号，definition_sha256是该最终定义的哈希，eligible表示是否允许开放，passed_training_test_files列出真实训练测试依据。只检查同名函数不够，必须是同一份最终定义。

graph.json的context_id为当前题上下文，schema_sha256说明使用的冻结版本；entities、object_facts、data_facts、issues和quarantined沿用逐题试验的含义。未通过类型/证据检查的事实不进入实际图。

result.json包含question_id、context_id、metrics（官方EM/F1与预测答案）、schema_sha256、functions_sha256、graph_facts、quarantined和actions。所有结果必须使用相同冻结内核。

summary的status为prepared_or_running、blocked或completed；completed_questions为真实完成数；blocked_reason保存错误类型/HTTP状态。完整15题尚未完成时，em和f1保持null，不能把接口故障算成0分或报告成完整成绩。schema_frozen/functions_frozen及test_time_kernel_changes说明内核是否冻结。

## 当前状态

最初API返回402，用户充值后已真实完成15/15题。官方重算EM为0.00%、F1为6.07%，9题步数耗尽。结果和失败分析已保存，没有拿旧实验结果充当本轮结果。

audit_report的passed表示完整性、资源哈希、来源和评分重现检查通过，不表示答案正确；case_checks逐题核对版本与上下文，groups按原分组汇总，actions记录动作数，cases_using_functions记录实际用过函数的题数。rows包含预测、标准答案原值及单位、图事实数、步数、拒答状态及工具错误。limitations说明构图器仍按问题筛选事实、数据集已用于开发等限制。

离线复核命令：`python scripts/audit_frozen_sequential_15.py`。它不会调用模型，也不会修改预测或冻结内核。
