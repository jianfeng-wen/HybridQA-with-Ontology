# 受约束的正文证据工具

本轮用四张训练表测试六道题，并保留 v13、v14 证据图谱组、使用同一正文检索的原始表文组三条路径。三道定义题来自训练集原题，表文题和混口径反例依据原表自拟。问答模型只收到问题、源证据或图谱目录，评分参考留在实验配置中。

正文检索在当前财报中返回带段落坐标、引文和字符区间的候选。有证据的口径关联会附上；其余段落可供定义题引用。定义输出必须是已观察句段中的一个连续子串。数字题要求 Agent 先观察口径关系，再选择其授权的图谱观测，由已有取数或差值算子执行。比较前还核验问句明确的原报约束和期间顺序。

自动规则覆盖两种现有表头模式。第一种是成套的原报、调整、重列列，加上正文对重分类与年份的明确说明。第二种是带有独立注号的重述列，加上同编号且开头说明重述条件的脚注。关联以段落和表头为证明依据，图谱观测还须与源单元格金额吻合。验收范围仅限这两类模式、短文本定义和取数或差值操作。

## 训练试点结果

| 指标 | v13 | v14 证据图谱 | 同正文工具的原始表文 |
| --- | ---: | ---: | ---: |
| 三道定义严格匹配 | 0/3 | 3/3 | 3/3 |
| 两道表文题答对、引到正文且用对单元格 | 0/2 | 2/2 | 1/2 |
| 混口径反例拒绝比较 | 0/1 | 1/1 | 0/1 |

养老金重分类题中，Agent 先查到 p4，工具依据它及两处重列表头将候选限制到重列列，再对财政 2018 与 2017 的 Operating Income 两笔金额作差，得到 111000000。首轮混口径题中模型改成了两笔重列值。保存初轮后，程序加入显式原报约束检查，训练复测中工具返回 incompatible_reporting_basis，Agent 弃答。程序反例同时核对了未观察到脚注时不能调用口径计算。

财年截止日、金额查找、同比阈值计数三道回归通过。此后冻结 v14，并用两张此前未进入试点的表执行复跑。一道来自 test_gold 的定义题找对 p2，但答复带有多余句首和句尾，严格匹配失败。另一份表来自训练划分中单独留出的报告，明确用 IFRS 16 脚注绑定 2018 重述列，得出 61111000000 欧元并引齐脚注与金额。它是新报告上的专项核验。当前样本不足以估计通用财报上的迁移表现。

## 文件与字段

| 文件 | 用途和字段 |
| --- | --- |
| `src/fibo_hybridqa/candidate/scoped_evidence.py` | `build_scope_links` 建立原文到图谱观察的口径关联，`retrieve_passages` 召回句段，`execute_scoped` 核验范围并执行既有算子。 |
| `src/fibo_hybridqa/candidate/scoped_evidence_react.py`、`scoped_evidence_runtime.py` | 实现 `find_evidence`、`extract_span`、`scoped_calculation` 和可冻结 v14 入口。 |
| `configs/scoped_evidence_pilot.json`、`scoped_evidence_holdout.json` | 数据划分和定向题。 `paragraph` 为核对位置，`operands` 为期望实际使用单元格，`answer` 为严格评分参考。 |
| `scripts/prepare_scoped_evidence.py`、`evaluate_scoped_evidence.py`、`freeze_scoped_evidence.py` | 构图准备、三组训练试点、回归门槛、冻结及留出评估。 |
| `outputs/scoped_evidence_pilot/scope_links.json` | `binding_id` 标识口径关联，`paragraph`、`quote` 保留原文，`anchors` 保存表头，`observations` 是范围内的单元格和选择器。 |
| `outputs/scoped_evidence_pilot/traces.jsonl` | `events` 记录每轮工具行动，`evidence_id`、`start`、`end` 标识片段，`operand_cells` 是实际用于取数或计算的位置。 |
| `outputs/scoped_evidence_pilot/report.json`、`training_initial/` | `paragraph_retrieved`、`paragraph_cited`、`operands_match` 分别核对段落召回、引证与取数，`basis_guard_observed` 表示实际触发冲突检查。子目录保存第一次训练结果。 |
| `outputs/scoped_evidence_pilot/regression.json`、`release.json`、`heldout/report.json` | 保存回归结果、冻结代码与资源的清单和两个新上下文的复跑结论。 |

在项目 Conda 环境依次执行三个评估脚本即可查看结果，已有冻结产物时会校验并复用已记录的轨迹。
