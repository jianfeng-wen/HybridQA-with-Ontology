# 表格计算错题诊断与候选修复

本轮回放冻结版独立评估里全部 8 道表格计算题。以原表单元格、构图问题、规划和操作数顺序为诊断依据。候选规则和验证产物独立存放，仍可用原发布清单载入冻结版及原测试报告。

| 主因 | 题数 | 证据 |
| --- | ---: | --- |
| 观测缺失 | 4 | 现金股息和实际值与目标值比较，涉及 `unsupported_scale`。行标签 `£m` 的倍率未获冻结版接受。行权价涉及 `unknown_unit`。股息题在金额观测缺失后误选了每股分值。 |
| 差额方向与标注不同 | 1 | 原表的无风险利率从 2.46% 变为 1.59%。冻结版按新值减旧值返回 −0.87 个百分点，标注相减顺序相反。 |
| 跨年求和被拦截 | 1 | 已取到同一营收行两年的金额，原算子返回 `incompatible_period`。 |
| 缺少合计关系 | 1 | 已取到分子和分母，占比函数返回 `unverified_membership`。 |
| 冻结版正确 | 1 | 两年每股分值求平均，答案和操作数均匹配。 |

## 候选规则

- 年度营收求和复用原算子定位操作数。原算子报期段不兼容时，再核对源表年度标题、同一营收行、请求年份、年份连续性，以及金额和单位是否一致。年度标题及每个操作数均保留在轨迹里。候选范围覆盖直写的营收或销售行，余额、不同指标及更复杂的分类营收行仍走原有校验。
- 营收合计归属从原表的总营收或总销售行向上核对连续明细。要求金额可追溯，币种、倍率、期段、指标和作用域一致，各行类别有区分，且明细精确加总。关系写入候选图后，调用原先已验证的占比函数。缺失明细、重复类别或不一致的作用域会阻止添加。
- 其中一道利率题的原始差额方向按现有定义保留。四道观测缺失题的单位与倍率问题留待构图阶段处理。

## 对照结果

原测试集中，跨年求和和缺关系的两道题分别重放原计划，得到 485,257,000 和约 93.37%，均匹配标注。这是利用已诊断的试题验证修复机制，正式测试分数仍引用原报告。

开发集使用 4 道原题进行同模型检查，原版严格匹配 0 道，候选匹配 1 道。命中的是 2018 与 2017 财年净营收求和。另用一份开发集原表自拟了一道可核对的占比题，客户端业务收入 404 除以总营收 9,845，候选执行得到约 4.10%，使用原表核验的关系后恢复计算。此题单独记录。开发集原题中关于缺失明细的占比题继续拒答。

## 文件与字段

| 文件 | 内容 |
| --- | --- |
| `src/fibo_hybridqa/candidate/arithmetic.py` | 保守的跨年营收求和与营收合计关系规则，提供来源核验和执行函数。 |
| `scripts/prepare_arithmetic_revision.py`、`scripts/evaluate_arithmetic_revision.py` | 源内容构图和开发集准备，以及旧轨迹诊断、原计划回放、同模型候选验证。 |
| `tests/test_arithmetic_revision.py` | 回归测试覆盖期间和金额证据，检查缺失年份、非同一行、空金额和作用域冲突。 |
| `outputs/arithmetic_revision/test_arithmetic_diagnosis.jsonl` | `classification` 是主因，`operand_order` 是实际操作数顺序，`gold_cells` 是标注数值坐标，`missing_cells` 和 `construction_issues` 跟踪被过滤的观测，`candidate_replay` 记录用冻结计划重放的结果。 |
| `outputs/arithmetic_revision/dev_sample.json`、`dev_replay.jsonl` | 开发集原题、数据指纹、开发集标签 `role`，以及 `frozen`、`candidate` 两组逐题轨迹和匹配判断。`added_partitions` 是候选增加的已核对关系数。 |
| `outputs/arithmetic_revision/dev_share_probe.json` | 自拟占比核查题。 `reference_cells` 定位分子分母，`before` 和 `after` 是固定选择器回放，`live_candidate` 是从问题重新生成计划的结果。 |
| `outputs/arithmetic_revision/report.json` | `root_causes` 按原因计数，`retrospective_replays` 汇总原测试题回放，`dev_original` 汇总开发集原题，`dev_source_derived_share` 保存单独验证的占比。 |
| `outputs/arithmetic_revision/sources.jsonl`、`source_profile.json`、`interpretation/`、`graphs/` | 开发集原表与段落、建图输入清单、结构解释和观测图。Schema 与冻结版一致，开发验证的增强关系由候选执行脚本产生。 |

