# 同期间类别占比的函数合成与修复

本轮试跑第 5 阶段函数合成及第 8 阶段函数诊断。模型根据已有操作说明和输出结构生成一次可复用的 JSON 定义。模型未收到任何真实财报、单元格、参考问题或答案。执行器接受限定步骤，调用既有 lookup 与 share 算子。待验证版本先单独回放，只有校验和修复回归均通过后进入试用注册表。

固定资产以外，本轮选择产品销售表和存货表。根据原表核对两年的完整明细与清楚标示的总额，并按来源生成分解成员关系。两个原图谱文件保持原版本；试验版本保留所有观测，只添加经核对的 partitions。函数依次解析分子和分母、核对实际期间绑定，然后用既有占比算子检查合法成员并计算。自然语言试点使用本地目录和图谱关系规划 share，把选择器参数绑定给这个已指定的注册函数。

## 文件用途

| 文件 | 用途 |
|---|---|
| configs/function_share_pilot.json | 两张经核对的表、构图来源、要验证的原表明细和总额。 |
| src/fibo_hybridqa/function_library.py | 定义输入格式、模型合成、执行、试用注册表校验，以及函数约束缺失的诊断与修复。 |
| src/fibo_hybridqa/query_planner.py | 提供可选执行回调，使原规划器能把计划交给注册函数。 |
| src/fibo_hybridqa/__main__.py | 增加 run-function，支持结构化参数及自然语言。 |
| scripts/evaluate_function_library.py | 生成经核对的试验图谱、生成函数、正反校验、模拟缺约束及复测。 |
| tests/test_function_library.py | 检查缺少期间约束的定义不能进入普通执行，诊断需要有实际反例。 |
| outputs/function_share_pilot/{sales_graph,stock_graph}.json | 带经核对成员关系的独立图谱。 |
| outputs/function_share_pilot/synthesized_definition.json | 模型合成的结构化定义与用量。 |
| outputs/function_share_pilot/validation_traces.jsonl、evaluation.json | 4 个正例和 5 个反例的实际轨迹与计数。 |
| outputs/function_share_pilot/repair_replay.json、registry.json | 修复提案、回放及最终收录的试用条目。 |
| outputs/function_share_pilot/agent_traces.jsonl、agent_evaluation.json | 同一函数在两个财报的自然语言参数选择与执行。 |

## 字段

- 配置每项 graph、interpretation 是旧观测图与来源文件；graph_sha256、source_sha256 固定它们；columns、detail_rows、whole_row 记录金额列、连续明细行和总额行，位置从 0 开始。试验图 partitions 的 kind 为 reviewed_category_total，id 为关系编号，whole、members 为总额和成员观测 IRI，evidence 带源位置及原文。
- definition.name 为函数名，description 是模型生成的用途说明，inputs 指明接受 members 和 whole，output 指明返回比率与证据。steps 依次为 lookup_members、lookup_whole、check_same_period、share。finish_reason、usage 记录模型调用。
- 函数参数 members 是分子选择器列表，whole 是分母选择器。单个选择器沿用指标、类别、期间、单位等字段。函数轨迹 function、context_id、arguments 记录函数与输入，resolved_period_ids 来自实际匹配的观测，steps 内按步骤保存 lookups、passed 或 execution。answer 为精确小数比例和单位 ratio。failure 包括 step、stage、code。
- validation_traces 每项增加 case_id、expected_code、expected_answer、passed。evaluation 保存 model、tables、positive_passed、positive_total、negative_passed、negative_total、repair_accepted。
- repair_replay 中 controlled_fault 说明人工移除了期间检查；suggestion 含 status、code、before_steps、after_steps、insert_before、observed_period_ids 和修复定义。before、after 是同一反例的前后执行。positive_replays 保存 table、whole、before、after、same_answer。accepted 表示错误回放被阻断且原正例仍通过。
- registry.status 为 validated_trial，functions 按名称保存 definition、definition_sha256、validation_report、validation_report_sha256、repair_report、repair_report_sha256。加载时核对指纹并要求同期间检查。
- agent_traces 保留自然语言问答的 question、plan、execution、failure 和用量记录，增加 table、expected_answer、passed。agent_evaluation 保存通过数和总数。

## 结果与复现

两份财报、两个年度的 4 个结构化正例均通过。自然语言两题均通过。5 项反例覆盖跨年、重复明细、合计作为成员、关系缺失和零分母。受控故障是为了验证 Judge 而注入的：原始生成定义包含期间约束，删除该约束后债务到期分档的跨期间关系可以正常参与旧 share 计算。Judge 依据实际期间绑定生成补丁。修复后这次执行返回 function_period_mismatch，原有正确案例的结果一致。受控反例展示的是函数专用约束，债务期限分档操作本身依然适用于原有占比算子。

```powershell
python scripts/evaluate_function_library.py
python -m fibo_hybridqa run-function --query "What share of 2019 total net sales came from Cheese together with Cream and other?" --observations outputs/function_share_pilot/sales_graph.json --function-registry outputs/function_share_pilot/registry.json
python -m pytest -q
```

通过 --query-file 可以传入结构化 members、whole。自然语言入口由调用者指定函数注册表与函数名称，本轮只验证这一种组合。两张表的成员关系经过工程核对，尚未评估自动合成在更多任务和财报上的表现。

