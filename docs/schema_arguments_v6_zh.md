# v6 按 Schema 绑定函数参数

落实用户提供的 OaK 描述：Agent 将 F 中的函数作为工具，按 S 绑定有类型的参数，在 G 上执行；轨迹 A 保留算子执行、函数输出和最终答案，交给后续评审。本次改造针对参数绑定，不宣称复现论文全部实现。

## 当前行为

1. Agent 同时读取当前 S 和 F 的参数定义。`schema_element` 参数传当前 S 中的正式 ID，无须该 ID 逐字出现在问题中。
2. 执行器验证 Schema ID 存在、无歧义且符合参数声明的枚举，记录参数名、取值、元素类别、绑定来源和 S 摘要。来自前序结果的 Schema 参数也经过同样校验。
3. 缺省的 Schema 参数交给单独的绑定调用。输入为问题、当前 S、函数描述和参数候选；模型输出正式 ID、问题原文证据和选择理由。未知 ID、无原文证据或未解决的必需参数拒绝执行。此调用不接收 G、语料答案或参考答案。
4. 数字、字符串、布尔值、实体提及仍走原有问题证据抽取；实体提及通过声明的 resolver 解析为 G 中的实体 ID。中间结果仍使用 `$result` 引用传递，不能编造实体或计算结果。
5. 函数在当前 G 上执行。原有算子类型与属性检查、数值证据检查、答案证据检查保持有效。成功调用轨迹包含 `parameter_extraction.schema_bindings`、算子 `trace`、函数 `value` 和 `fact_ids`；最终回答及其支持结果保存在同一 Agent 轨迹中，供整批 Judge 审查。

Schema 声明是参数的类型和语义依据，不能作为实例答案的证据。ID 合法也不意味着语义选择一定正确：Agent 仍可能选错一个合法属性，需结合执行结果与后续评审发现。

## 函数专属调用格式与默认取参

Agent 的动作接口现在根据当前 F 动态生成：`function_id` 对应自己独立的参数对象，未知函数、未知参数和跨函数误传会被拒绝。数字参数使用严格 JSON 数值类型，不能传 `"2.5m"`、数字字符串或布尔值；Schema 参数候选由当前 S 限定；辅助输入使用 `$result` 引用，保持前序结果来源。类型检查发生在模型响应验收时，执行阶段仍保留来源、Schema、单位和结果校验。当前 API 使用提示中的 JSON Schema 与本地验证，并非提供商保证的约束解码，不能保证模型永不生成错误响应。

查询参数默认省略，全部来自问题时 Agent 只需发送 `arguments={}`。这表示执行器继续读取原问题，按函数槽位提取类型化数值和原文证据，再统一做单位换算，不表示函数运行时缺少参数。每个函数的 `argument_binding` 明示查询、Schema、前序结果三种来源。也保留合法类型的建议值接口，建议值必须与独立取证一致。

真实 API 验证：固定第19题已保存的 S/G 和修订后的 F，使用 `.env`，在独立缓存中连续执行3次，全部首次调用成功、返回1257，EM/F1均为1；耗时10.598、7.682、7.592秒。3次均由 Agent 首次输出 `arguments={}`，执行器将有原文证据的111.9百万转换为111900000。检查模型响应缓存，每个 Agent 回合均只有一次响应且无校验重试。记录位于本机 `outputs/question19_typed_agent_calls_20261226_165241`。这是同题调用接口诊断，不是多题泛化或从头训练结果。

## 修复的接口冲突

旧流程中 Agent 已给出 `playerNationality`，后置槽位抽取却只从原文得到 `nationality`，两者因字符串不同被拒绝。现在 Schema 参数不进入这条逐字槽位比较；普通原文参数仍保留证据约束。没有添加针对国籍、昵称或样本题目的词语映射。

实现文件：

- `src/fibo_hybridqa/schema_arguments_v6.py`：Schema 参数校验与缺省绑定。
- `src/fibo_hybridqa/function_calls_v6.py`：分离 Schema 参数和普通原文参数。
- `src/fibo_hybridqa/paper_function_agent_v6.py`：Agent 的 Schema 参数直接按 S 校验，绑定收据进入轨迹。
- `src/fibo_hybridqa/oak_runtime_v6.py`：执行入口使用同一 Schema 参数校验。
- `prompts/function_pipeline_hybridqa_v6/agent.md`：明确按类型绑定规则。
- `scripts/study_schema_arguments_v6.py`：在不可变历史 S/G/F 上诊断调用，使用独立输出目录，不认证冻结资格。

## 验证

14 项专项测试覆盖正式 ID 不经逐字抽取、未知 ID 与错误类型拒绝、枚举约束、缺省绑定读取 S、问题证据核验、普通参数防伪、前序结果校验，以及完整 Agent 轨迹中的绑定、算子、函数输出和答案。全套 665 项测试及 P0 回归通过。

真实 API 诊断使用 `.env`，固定 `outputs/batch_kernel_20261219_v12` 的第一批已保存 S/G/F，不重建、不修改输入。新记录位于本机 `outputs/schema_arguments_20261219_v2`；v1 为开发记录，不合并计分。两个问题完成调用并答对，分别输出 `Jamaican` 和 `Bibo`，EM/F1 均为 1，轨迹无执行错误，输入摘要不变。

这只是同一历史内核上的两题参数接口验证，没有重新训练、全量评审或冻结认证。历史训练的 `freeze_ready=false` 保留，不能把诊断结果改记为历史训练已通过，也不能据此宣称跨领域泛化成立。

复现（输出目录必须未被使用）：

```powershell
python scripts/study_schema_arguments_v6.py --training outputs/batch_kernel_20261219_v12 --output outputs/schema_arguments_new
```
