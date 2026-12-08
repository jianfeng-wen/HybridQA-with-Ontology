# OAK 算子与联合修复 v2

本版保留 v1 的结果，从空 Schema 和空函数库重新运行原 35 题。没有预设财报类、关系或 FIBO 映射。

## 改了什么

1. 直接导入本地 `D:/研究生/知识图谱/code/Oak/oak/operators.py`。查询、遍历、投影、分类过滤、数值过滤、集合过滤、关系过滤、聚合实际运行这份代码。另接通带问题原文证据的运行时参数提取。它是本地复现代码，并非原论文未公开的源码。
2. 模型合成的函数可包含这些算子，按依赖顺序取用上一步结果。调用函数时不必先由 Agent 找齐每个数值。
3. 每条数值事实保留原值、单位、倍率和证据。运行时按来源倍率转为基本单位；百分数转小数。未知单位保留但拒绝参与数值计算，不从测试答案补单位。
4. 允许显式计算别名绑定；没有绑定时返回实际可用变量名。重复动作第二次报错，第三次停止并记录原因。
5. Compose、Agent、Judge、Repair 共用基本单位答案约定。Judge 能看训练参考答案，Build/Agent 不能看参考答案。
6. 函数测试区分能否执行和是否回答当前题；明确标为当前题答案的测试才对照训练参考答案评分。普通辅助函数的执行通过不代表语义正确。
7. 联合修复先通过证据、类型、HermiT 检查，再要求当前题 EM/F1 不退化，并重放此前正确的任务答案函数用例。未实现所有旧题的完整重建图及 Agent 重跑。
8. Build 只接收当前上下文语料和 Schema，不接收问题或答案。不会将一组上下文混在一起。Schema 有覆盖缺口时仍会报告，不能保证抽取完整。

## 新代码文件

- `src/fibo_hybridqa/sequential_schema_v2.py`：v2 数据结构、Schema 补丁、类型/原文证据/数值单位校验、OWL 导出与模型调用。
- `src/fibo_hybridqa/oak_runtime.py`：本地 OAK 算子适配、函数执行、单位归一化和 ReAct。记录导入位置与源文件哈希，防止误用同名包。
- `prompts/sequential_schema_v2/`：独立的 draft/build/compose/agent/judge/repair 提示词，不改 v1 提示词。
- `scripts/run_sequential_schema_v2.py`：原35题逐题联合训练入口。
- `scripts/run_frozen_sequential_15_v2.py`：冻结训练结果，在原15题上只构图、推理和评分。
- `tests/test_oak_runtime_v2.py`：验证真实算子调用、继承、逆向遍历、函数内查询、单位、显式变量绑定、重复终止与历史用例门禁。

## Schema 新字段

`data_properties[].numeric_role`：模型判定该数值属性的用途。`quantity` 是带单位度量，`identifier` 是年份或编号，`scalar` 是真正无量纲标量，`unspecified` 表示尚未标注。它是程序使用的类型说明，不是新添领域类；当前没有导出为独立 OWL 逻辑公理。

## 图谱数值事实新字段

`data_facts[].value`：原报告数值，不预先乘倍率。

`data_facts[].unit`：数值类型注解，非数值事实为 null。

| 字段 | 含义 |
|---|---|
| `kind` | currency金额、count数量、percent百分数、ratio比率、scalar标量、unknown未知 |
| `unit` | 来源标明的单位，例如 USD、$、shares、year；$ 不自动当作 USD |
| `multiplier` | 原值到基本单位的倍率，例如 1000000；百分数用0.01 |
| `evidence` | 支持单位/倍率的原始 source_id 和逐字 quote |

`query_graph` 返回的 `base_value` 是运行时归一化结果。例：value=12，multiplier=1000000，base_value=12000000。函数与算子里的数值属性都已归一化，不能再乘一次百万。

图谱转 OAK 时 `properties` 保存按 Schema 声明的数据属性，`relations` 保存对象属性。相同属性有多个值时保留列表，不覆盖旧值；标量函数遇到多值会要求先消歧。

## 函数新字段

| 字段 | 含义 |
|---|---|
| `parameters[].kind` | fact事实、schema_element本体项、string选择条件、entity实体、entity_ids实体列表、number标准常数 |
| `steps[].operator` | OAK 算子或 lookup_fact/lookup_schema/calculate/select_value/select_ids |
| `steps[].arguments` | 算子的命名参数 |
| `steps[].arguments` 内的 `$param` | 读取调用函数时的参数 |
| `$step` | 读取前面某一步的返回值 |
| `path` | 可选，读取该返回值里的字段或数组位置 |
| `output_step` | 函数最后返回哪一步 |
| `output_kind` | numeric、text、list |
| `answer_ready` | 返回值是否已能作为该函数所解决问题的答案；辅助检索通常为false |
| `tests[].answers_question` | 此用例的输出是否声称就是当前训练题的答案 |

例如 `{"$param":"metric"}` 读取 metric 参数，`{"$step":"found"}` 读取 found 步的结果。不是自由 Python 代码。

## 测试与门禁文件

`function_tests.json`：`status` 是执行 passed/failed；`semantic_status` 是任务答案 passed/failed 或 not_task_answer_test；`semantic_metrics` 是该答案相对于训练参考答案的 EM/F1。

`repair_gate.json`：`accepted` 表示是否接受联合修复；`failures` 记录当前题退化或历史函数用例变化；`policy` 解释门禁覆盖范围。

`agent_trace.json`：`events` 保存每步动作和反馈；`bindings` 明确将计算变量映射到事实编号；`results` 在模型输入中保存已取得的结果；`reason` 说明停止原因。三次重复动作会记录 repeated_action_no_progress，不会伪装为成功。

`implementation_lock.json`：本次运行核心代码与提示词的 SHA256。它防止同名结果目录混用不同实现。

## 结果边界

35题是在线逐题训练结果，不能代替冻结评估。原15题已在此前开发中看过，属于开发回归集，不能称为全新独立测试集。v2同时修改了多个环节，与v1的对比不能单独归因为 OAK 算子。仍需更大且未参与开发的测试集、独立本体质量标注和完整历史 Agent 回归。


## 补充：来源单位目录（试跑后修正）

前三题工程试跑发现，只有字段并不足够：模型仍可能用美元符号代替倍率证据。该试跑保存在 `outputs/sequential_schema_35_v2`，`trial_status.json` 明确标为已被替代，不作为正式实验。

新增 `src/fibo_hybridqa/source_units.py` 和 `prompts/sequential_schema_v2/units.md`。模型先只看原文表格，判断哪些表头/正文单位说明适用于哪些数值单元格；再构图。没有问题或参考答案参与这一步。正式目录是 `outputs/sequential_schema_35_oak_v2`。

`source_units.json` 字段：

| 字段 | 含义 |
|---|---|
| `request_key` | 单位解释模型调用的缓存编号 |
| `units` | 单位目录；每项有id、kind、unit、multiplier、evidence |
| `bindings` | 每组单元格短别名cell_aliases对应哪个unit_id；每个数值单元格恰好分配一次 |
| `issues` | 单位或适用范围仍不确定的说明 |

`c0/c1` 只是当前来源中数值单元格的短编号，不是图谱实体。程序保留它们到原始单元格 source_id 的对应。年号可绑定scalar，金额可绑定million，不会给所有数字统一乘百万。

模型构图响应中的 `unit_ref` 必须引用目录，且不能与该数值单元格的绑定冲突。最终落盘的 `graph.json` 已把引用展开为 `unit` 对象，字段说明保持不变。这样避免同一倍率在每条事实重复生成，也减少长响应截断。

所有单位范围仍由模型判定，不能据此声称单位解释已百分之百正确；程序保证不再忽略已绑定的单位范围。


## Schema 中实际执行的跨期口径绑定

`data_properties[].period_path` 是从金额所属实例走到期间的谓词路径，由模型选择自己生成的谓词ID，例如“某条观测→期间→年份”。

`data_properties[].comparison_keys` 是跨期运算必须一致的维度路径，例如“某条观测→口径→口径名称”。程序不写死财报属性名，检查模型声明的实际路径。路径须在Schema中存在且类型兼容。跨期时口径不一致或不能唯一绑定，就拒绝计算。相同期间内不同项目的运算不按跨期比较处理。

它们目前是执行器使用的Schema注解，不是HermiT证明的完整金融比较公理。缺少这类注解仍是可诊断的建模缺口，不能声称任意跨期比较已自动安全。

`draft_gate.json` 记录新起草版本是否保持以前正确的任务答案函数用例；失败时保留 `rejected_draft_snapshot.json` 并回到上轮Schema，再由联合修复处理本题需求。

数值参数可用于年份/阈值等筛选；参与算术时必须来自有证据的基本单位数值或标准常数。实体标签也有 `entity:<id>` 来源支持。连续四个执行错误会停止并注明原因；不能把这种停止当作已证明的业务拒答。


## 完整重训与回归入口（v3输出）

本轮增加矛盾检查：跨期比较允许期间不同，不能把同一期间/年份再次放入comparison_keys要求相等。错误候选会反馈给模型重写，程序不按题号修改本体。

- 统一入口：`scripts/run_oak_retrain_35_15.py`。按“35题训练→训练审计→冻结15题推理→测试审计→汇总报告”顺序执行，失败立即记录状态，不把缺失结果记0。
- 新训练目录：`outputs/sequential_schema_35_oak_v3/`，从空Schema/函数重新训练，旧四题目录保持不变。
- 新冻结测试目录：`outputs/frozen_sequential_15_v3/`。
- 总状态：`outputs/oak_retrain_35_15_v3/status.json`。`status`为running/incomplete/completed，`phase`为当前阶段，`completed_phases`为已完成阶段，`exit_code`只在失败时记录，`updated_utc`是执行状态更新时间。

代码入口仍沿用v2文件名；v3表示本次独立重跑的输出版本。训练问题、训练参考答案和测试问题保持原35/15，不增加测试时Schema或函数修复。

本次完整运行中的兼容性修正记录在训练目录implementation_lock_history.json：累计本体/函数诊断可核对已见训练证据；支持$m/$836.3m等源倍率缩写；未定义类的反馈包含确切ID；有百分数证据的无量纲scalar可按0.01转小数。原始单位和百分数仍保留在graph.json，运行时值归一化。总汇报保存于outputs/oak_retrain_35_15_v3/report_zh.md。

最终完整15题结果在outputs/frozen_sequential_15_v3_full；旧frozen_sequential_15_v3仅是中断记录。新增execution_error.json的stage为build或agent，error_type为异常类别，detail为校验原因；该题明确无答案/零分并继续，计费或网络失败仍会中断。总目录新增failure_analysis.json/zh.md，只记录事后失败原因，不修改冻结内核。198项测试通过。
