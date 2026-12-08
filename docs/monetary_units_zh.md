# 建图候选修复：货币单位缩写与倍率

这次处理的是建图阶段。冻结版已经能从原表找到单位引文，但部分原表使用 `£m`、`$M`、`USDm`，旧校验未认可这些缩写提供的倍率证据，对应金额因此没有成为观测。候选规则只恢复通过原表核验的金额，在独立的 JSON 观测图中供冻结版推理入口使用。

## 校验规则

1. 冻结版将一个金额格过滤且唯一的错误是 `unsupported_scale` 时，检查表格解释里绑定的货币单位。
2. 单位缩写必须有直接引文。限定到本行行名、同列上方或明确作为整表单位的左上角单元格。倍率必须与解释里的单位一致。冲突币种、冲突倍率、百分比和每单位口径会阻止恢复。
3. 用 Decimal 对原表金额乘以明确倍率。原文值、数值符号、稳定 ID、作用域和证据仍由原建图逻辑提供。`£m` 与 `USDm` 分别标为 GBP 与 USD；只有 `$M` 时币种字段为 null。
4. 没有明确单位的行权价继续记为 `unknown_unit`。候选观测图供本轮 Agent 回放使用，当前导出范围是 JSON。

## 验证结果

| 开发集原表单位 | 冻结版观测数 | 候选观测数 | 新增 |
| --- | ---: | ---: | ---: |
| £m | 0 | 8 | 8 |
| $M | 0 | 10 | 10 |
| USDm | 3 | 23 | 20 |
| 合计 | 3 | 41 | 38 |

每种写法选择一份开发集原表，对其中两道原始计算题使用同一个模型和相同的冻结 Agent。原图得分 0/6，候选图得分 6/6。这些是针对缩写行为选择的小样本。

已诊断测试题中，4 道因缺少金额而受影响，修复后有 3 道补齐了全部标注操作数。现金股息得到 543,000,000，并通过原评分。实际现金生成与目标值都有了金额，但同期间、不同实际/目标类别的差额被原算子拒绝。实际营业利润与目标值算出了 1.025897…，两位小数为 1.03，原严格评分将其记为未匹配。行权价没有可验证的货币或数量级标注，继续缺失。专项回放单独记录，原正式评估报告的摘要已复核。

## 文件和字段

| 文件 | 用途和字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/monetary_units.py` | 识别源表中的缩写，复用冻结构建校验，返回原图、候选观测图和审计事件。 |
| `scripts/prepare_unit_revision.py` | 准备三份开发集源表、题目、建图清单和冻结版建图产物。 |
| `scripts/evaluate_unit_revision.py` | 比较改动前后的观测图，从原问题重跑冻结版 Agent 并记录两组结果。 |
| `tests/test_monetary_units.py` | 核验带符号金额和未知币种保留策略，以及跨列、倍率冲突、币种冲突和每单位口径等拒绝条件。 |
| `outputs/unit_revision/report.json` | `development.contexts` 给出每张表的观测变化，`correct` 给出答对数。`test_diagnostic` 记录测试回放中的补齐情况、严格匹配结果和失败码。 |
| `outputs/unit_revision/dev_sample.json`、`dev_replay.jsonl` | `notation` 区分开发集原表写法，`frozen` 和 `candidate` 保存各组的轨迹和逐题匹配判定。 |
| `outputs/unit_revision/test_diagnostic.jsonl` | `recovered_cells` 保存恢复单元格的归一化值和币种，`still_missing` 记录尚缺失的标注坐标，`candidate_trace` 保存候选问答过程。 |
| `outputs/unit_revision/candidate_graphs/*/observations.json` | Agent 实际读取的候选观测图。新增观测的 `status` 为 `source_verified_unit`，`reported_number` 是原值，`normalization_factor` 是倍率，`normalized_value` 是换算后的金额。 |
| `outputs/unit_revision/candidate_graphs/*/unit_audit.json` | 每份图的审计事件。`status` 表示恢复或阻断，`anchors` 是引文证据，`multiplier`、`currency` 记录倍率和币种，`reason` 说明阻断原因。 |
| `outputs/unit_revision/sources.jsonl`、`source_profile.json`、`interpretation/`、`graphs/` | 对应开发集的源数据、选用范围、结构解释和原始冻结构图产物，可用于复跑。 |

