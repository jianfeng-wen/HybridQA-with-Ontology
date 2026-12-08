# ReAct 训练评估与 Judge 闭环

这次固定 TAT-QA 的 10 道训练题及 8 道 test_gold 留出原题。样本按表格 ID 查重，留出表还与训练、开发及此前已记录的测试表做完全相同内容排除。训练每表选一道组件题和一道普通题，留出按相同方式选题。这是面向组件能力的定向评估。问答、构图只读取原始表文和问题。训练答案在轨迹生成后用于 Eval 和 Judge，留出答案只在发布冻结后的评分中读取。

流程依次执行 v12 建图与 ReAct、Eval、训练 Judge、结构化修复提案、同题复测、已有回归、发布冻结、留出评估。训练 Judge 在四道题上把标准组件答案唯一匹配到原表行名，并用原始工具输出证实缺少纯标签组件列表。第五道组件题有答案标注，但行名的直接匹配不唯一或未命中。普通训练题也没有官方证据映射，证据评分为 null。留出题使用官方 mappings。

本轮采用规则 Judge，组件工具由工程实现。Judge 核对可复现的原表证据后才提出加入该工具的建议。放行检查要求至少两道训练失败题在试用版中答对且有证据、原已答对的训练题没有退步、八道已有回归全部通过。通过后才保存 v13 发布清单并启动留出运行。这套门槛只用于本轮定向试验。

## 修复

新增 `list_components`，从图谱附带的、源证据支持的组件关系读取名称。组由同一张表中连续的明细行和明确的总额或调节终点构成。程序需要至少一列完整年度数字的精确加总，检查其他完整年度列，并拒绝存在多个可行明细边界的情况。缺值不会被视为零。ReAct 只能调用与问句中聚合名称或章节锚点匹配的组，返回原行名和支持它们的原文位置。没有可核验的组时仍使用旧路径。

## 结果

| 指标 | v12 | v13 |
| --- | ---: | ---: |
| 10 道训练题严格答案匹配 | 5/10 | 10/10 |
| 训练组件题 | 0/5 | 5/5 |
| 4 道可定位行名的训练题答对且引齐证据 | 0/4 | 4/4 |
| 8 道留出题严格答案匹配 | 3/8 | 7/8 |
| 留出组件题 | 0/4 | 4/4 |
| 留出题答对且引齐官方标注证据 | 2/8 | 6/8 |

两组在留出普通题均为 3/4。八道 v12 回归覆盖期间、取数、阈值计数和补检，试用版全部正确且引证齐全。严格答案匹配沿用项目此前的数值及文本归一化评分。

## 文件和字段

| 文件 | 用途与字段 |
| --- | --- |
| `configs/react_judge_round.json` | 预先固定训练及留出表 `uid` 与原题顺序 `orders`。 |
| `src/fibo_hybridqa/candidate/component_groups.py`、`component_react_runtime.py` | 生成有证据的组件关系并提供 v13 运行入口。 `anchors` 是标题或总额名，`members` 是组件行名，`reconciliation` 是加总核查证据。 |
| `scripts/run_react_judge_round.py` | 一次运行统一执行训练、诊断、试用、冻结和留出评分。 |
| `outputs/react_judge_round/manifest.json` | 数据批次及 `dataset_sha256`、`sources_digest`、`question_digest` 指纹。 |
| `train/`、`holdout/` | 各自保存去标注的输入、表解释、图谱和每组的轨迹及评分。 `evidence_policy` 区分官方坐标、训练行名匹配与未提供证据。 `*_execution.json` 固定实际图谱、发布和轨迹指纹。 |
| `diagnoses.json` | `stage`、`code` 记录故障归因，`source_witnesses`、`tool_failures` 保存源证据和工具失败。 |
| `proposal.json`、`decision.json`、`regression.jsonl` | `replays` 给出支持增加工具的训练反例及核验。 `accepted` 是是否放行，`repaired_with_evidence`、`regressed_training` 和 `failed_regression_controls` 记录修复及回归检查。 |
| `release.json`、`report.json` | 冻结版本的 `files` 锁定代码和运行资源，`training_round` 绑定训练提案和决策。报告保存 `training`、`holdout` 两组结果。 |

在现有 Conda 环境运行 `python scripts/run_react_judge_round.py run`。当前轮复用哈希校验后的已有轨迹，再生成评分和决策。初次运行阶段若没有缓存，会调用模型。
