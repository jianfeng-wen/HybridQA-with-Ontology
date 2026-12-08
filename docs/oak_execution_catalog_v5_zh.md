# 按Oak分离函数验收与任务评分

当前默认入口scripts/run_hybridqa_pipeline.py已转到run_hybridqa_function_v5.py。继续使用需求分析、无Data Cube的TBox策略、属性复用与增强约束；旧实验产物不改。

## 阶段顺序

$$
\widehat F_t=\operatorname{Compose}(O,S_t,G_t,Q_t,F_{t-1},\Psi_{t-1})
$$

新增或修改的每个函数都必须有当前图上的执行测试。检查类型、Schema依赖、算子参数、来源，以及实际执行是否成功，不输入标准答案，不计算函数输出的EM/F1。

$$
F_t=\operatorname{ExecutableCatalog}(\widehat F_t,G_t)
$$

辅助函数与整题函数都可保留。当前函数版本的声明测试全部执行通过即可准入；失败候选保存在候选文件，旧的已验证版本在契约兼容时继续保留。已有函数在新上下文中不适用，并不自动证明它在旧上下文中的定义错误。Compose/Judge可以通过显式remove_ids删除工具。

$$
A_t=\operatorname{Agent}(Q_t,S_t,G_t,F_t),\quad
s_t=\operatorname{Eval}(A_t),\quad
\Psi_t=\operatorname{Judge}(S_t,G_t,F_t,A_t,s_t)
$$

Agent运行后才对最终答案计算EM/F1。Judge结合Schema、图、验证目录、候选定义、执行测试、轨迹及任务评分，判断语义错误并提出修复。即使EM为0，也不自动删除可执行函数。修复后的函数仍需执行验证，但不要求修复后EM先变为1才能保留。

执行成功不等于语义正确；这正是Eval/Judge保留的职责。本次对齐的是函数验收、Agent、Eval/Judge的分工，不意味着其余采样/构图/迭代细节已完整复现原论文。

## 移除的旧门槛

- 不再要求每个函数有完整问题测试arguments=null。
- 不再要求answers_question=true。
- 不再要求answer_ready=true作为目录/finish准入条件。底层执行器仍按旧声明检查空结果及输出形状，辅助函数应设置false。
- 不再对函数测试结果计算semantic_metrics或semantic_status。
- 不再用EM/F1、整题答案匹配或旧答案完全不变，决定函数能否保留。
- 图中闭世界constraint_issues仍交给Judge，但不单独否决一个能正确执行契约的函数。Schema的正式逻辑校验、函数类型/Schema依赖、单位和来源检查仍执行。

## Agent如何使用辅助函数

可使用多个函数，上一函数输出可作为下一函数的有类型输入。示例动作：

```json
{
  "action": "call_function",
  "function_id": "playerNicknames",
  "arguments": {
    "player": {"$result": "result1", "path": [0]}
  }
}
```

path从result1.value开始；[0]表示取列表第一个元素。只有已实际执行的结果可以引用，实体参数还检查图中编号与Schema类型。问题中明确给出的参数可以省略，由槽位提取器填写；Agent也可以填写字面建议，但必须与重新提取的有证据参数一致，不能直接相信模型输入。

辅助函数返回记录或列表后，Agent可以选择其中的值或文本片段作为答案；不再要求最终答案只能复制answer_ready函数的结果。最终答案仍需引用已观察结果，计算仍由F完成，不开放任意代码或直接原文回答。

当前中间结果传参受既有类型、数值来源和单位检查约束；不是任意对象/任意派生数值都能无条件传给任何函数。

## 文件及字段

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/function_catalog_policy_v1.py | 无标准答案的执行测试及目录准入；保留契约兼容的已验证工具。 |
| src/fibo_hybridqa/paper_function_agent_v1.py | 在只读S/F下进行ReAct、结果传参及有证据的最终输出。 |
| src/fibo_hybridqa/paper_acceptance_v1.py | 取消修复采纳中的EM与旧答案锁定门槛。 |
| scripts/run_hybridqa_function_v5.py | 将执行验收、Agent、Eval、Judge和修复接成完整流程。 |
| prompts/function_pipeline_hybridqa_v5 | 不再强迫每个函数独立回答整题，允许辅助函数。 |
| scripts/validate_oak_catalog_agent_v5.py | 只读加载单题冒烟的S/G/F，验证调用修复后的Agent，不重新训练。 |

每轮initial/candidate中：

| 文件/字段 | 含义 |
|---|---|
| function_candidates.json | 合成的候选定义，包括没有通过执行测试的版本。 |
| functions.json | 真正提供给Agent的验证目录。 |
| function_tests.json → tests[].status | passed/failed只表示执行检查；不表示答案正确。 |
| tests[].arguments | 显式测试参数；null表示可选的原问题参数提取测试。 |
| tests[].result / error / function_trace | 实际结果、错误及算子轨迹。 |
| tests[].acceptance_basis | execution_only。 |
| tests[].answers_question | 历史结构的说明字段，不参与准入，也不触发评分。 |
| catalog_validation.json → validated_function_ids | 验证目录中的函数编号。 |
| accepted_upsert_ids | 本次执行通过并采纳的新增/修改函数。 |
| pending_upsert_ids | 执行验证未通过的候选，未覆盖旧的有效版本。 |
| removed_ids | 明确删除的函数。 |
| incompatible_retained_functions | 与当前Schema契约不兼容、不能继续保留的旧函数及原因。 |
| uses_gold / uses_em_f1 / requires_answer_ready | 均为false，明确没有这些准入门槛。 |
| acceptance_basis | execution_only，表示验收依据。 |
| evaluation.json | Agent结束后的最终答案EM/F1。 |
| diagnosis.json | Judge对整个S/G/F/轨迹/评分的诊断。 |

轨迹新增/调整：action.arguments允许$result/path引用；observation.parameter_extraction.result_bindings记录参数来自哪个结果和哪条路径；query_extraction记录原问题槽位证据；verified_query_suggestions记录已独立核对的模型字面建议。最终support_result_ids列引用结果，answer_functions列支撑答案的函数。answer_ready不再是finish门槛。

manifest新增function_admission=execution_only、task_scoring_stage=after_agent、helpers_in_catalog=true；data_cube_enabled仍为false。execution_regression_diagnostics.json仅记录历史图执行错误，不锁定历史答案，也不作为旧答案保持不变的采纳门槛。

## 验证范围

55项相关检查通过，包含辅助函数执行准入、无完整问题测试/无槽位的辅助输入、错误候选不覆盖旧工具、F1结果传给F2、无依据参数/答案被拒绝、整题EM=0仍保留F，以及旧错误答案不会被回归探针锁定。

真实API使用原训练第10题完成一轮：初始与修复后的最终EM均为0，但最终2个可执行函数均保留。初次Agent调用填写字面参数导致协议错误，原始记录保留。完善问题参数的独立核对及JSON输出提示后，只读加载同一份S/G/F重跑Agent，EM/F1=1。没有为这次重跑改Schema、图或函数，也没有启动完整35/15实验。

原始单题目录outputs/hybridqa_football_oak_catalog_v5/smoke/train；修正调用兼容后的只读轨迹位于smoke/agent_recheck。第一轮实现快照位于smoke/implementation_snapshot，保留其实际使用的Agent/driver源码。

原始单题的runtime_blockers记录保持不变，不能将它的freeze_ready当作已完成工程复核。smoke/validation.json记录执行准入与无评分检查、EM=0时保留函数数、只读Agent重测结果、S/G/F相同、原288输入摘要和55项相关测试。historical_runtime_blocker_preserved=true明确历史报错未被覆盖。该文件是验证摘要，不是新训练成绩。
