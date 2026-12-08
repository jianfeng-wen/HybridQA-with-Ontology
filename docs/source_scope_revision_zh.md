# 观测范围与子集限定

这次修复 3 类可从原文验证的口径。代码在原候选图的构图输出上应用规则，保留原始数值、归一化值及来源单元格。

- **分部合计。** 识别分部至公司抵销项的连续明细，并检查相同期间、金额单位、主体、指标和原文金额。明细必须精确加总。候选图保存合计覆盖全范围的绑定以及 `scope_rollups`。负数的公司成本或抵销保留参与加总。这里的成员关系用于范围核验，现有占比函数的输入关系仍遵循原规则。
- **FNF 脚注。** 从原文核验相关交易对象和截止日，结合明确标注的年度列绑定单独的子集限定。2019 年完整观测仍然是关联方收入；其中 FNF 交易统计至 2019-11-30。适用于 FNF 的注记标为 `subset`，期间列上的年度照旧。
- **发运目的地。** 当正文明确说明收入按发运目的地统计时，把原句证据绑定为 `By shipment destination`。原先存在的其他口径保持原语义。

## 结果

使用先前冻结的 24 条观测回放，21 条的统计口径适用。完整正确由 6 条增至 11 条。其中 4 条补齐发运目的地，1 条修复包含公司抵销的分部资产合计。9 条仅部分保留，1 条仍缺失。FNF 的限定另验收，因为整体关联方口径原来就正确。

- 2019 年分部资产总额复算为 2,000,883（表内单位为千）。包含 AMER、APAC、EMEA 和 Corporate and eliminations。两期都正确。
- FNF 限定准确绑定 2019 年的 3 条观测，2018 和 2017 年共 6 条对照未获得该限定。
- 3 张新报告的 4 项核查通过。另一份分部营业利润的两列合计均包含负数公司成本。季度重述和零售用户范围说明保持原语义。
- 9 张表上，144 条构建出的观测数值与来源未变。这个样本只验证以上三种口径，表文直接金额链接和比较列基期属于后续验证范围。

## 代码与字段

| 文件 | 用途和字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/source_scopes.py`、`scope_runtime.py` | 根据原表及正文构建指定口径，接入原表问答入口。 |
| `scripts/prepare_scope_revision.py`、`scripts/evaluate_scope_revision.py` | 准备新表，复核旧审计样本及新表，检查金额与来源完整性。 |
| `tests/test_source_scopes.py` | 检查含负数的分部合计、错误年份脚注的移除、非相同脚注的保护。 |
| `outputs/scope_revision/graphs/*.json` | `scope_rollups` 保存 `whole`、`members`、`scope_id` 和原值证据。`scope_qualifiers` 记录 `covered_entity`、`cutoff_date`、`period_year` 和 `applicability`。 |
| `outputs/scope_revision/report.json` | `audited_scope` 汇总原 24 条观测的前后口径评级，`events` 记录范围绑定与限定次数，`guard_checks` 区分新旧表验收。 |
| `outputs/scope_revision/observation_replay.jsonl`、`scope_checks.jsonl` | 旧观测的前后语义和逐项验收。 `expected_included` 表示该单元格是否应该拥有 FNF 限定，`period_and_scope_preserved` 校验原年度及整体范围。 |
| `outputs/scope_revision/construction_audit.jsonl` | 逐表的范围修复项和原文证据。 |
| `outputs/scope_revision/sources.jsonl`、`source_profile.json`、`interpretation/` | 新表源文件、输入清单与模型结构解释。 |

可通过 `python -m fibo_hybridqa.candidate.scope_runtime` 使用候选入口，参数与已有候选入口相同。原审计报告和先前问答报告保持原结果。

