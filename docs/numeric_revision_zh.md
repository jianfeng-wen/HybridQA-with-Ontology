# 数值算子与币种回归

本轮重跑上一轮的同一批 TAT-QA 验证集 20 道题。沿用两组共享的文本辅助表格解释以及原有的严格评分。新版复用已成功的表格解释缓存，并重新请求之前失败的财报。历史结果仍在 outputs/frozen_dev，新版结果在 outputs/frozen_dev_numeric_revision。该批题用于工程回归，后续泛化评估应另取样本。

## 算子和证据

| 操作 | 输入和含义 |
|---|---|
| ratio | 两个选择器依次指向分子、分母。两项须为同期间、同主体、同口径及兼容单位；分母不可为零。 |
| share | 前面的选择器选出组成项，最后一个选择器选总额。需要图谱导出中存在已经核对的分组关系，且所有分子观测属于该总额。 |
| mean | 两个或更多显式观测。同指标、类别、主体、单位和口径，且每个期间只取一次。 |

比例与占比的标准化输出是小数比例。平均值采用原单位。金额计算读取 Decimal 数值。已知比例显示检查把无尺度参考的比例保留两位小数，这个结果单独保存。债务到期和资产合计的分组关系依赖识别出的原表标题与合计一致性。债务表的破折号保留原样；可用分档金额已与总额核对，因此可使用明确的 1–3 年和 3–5 年金额计算占比。

币种只保留有对应证据的代码。没有具体币种证据的单位标签会移除未经证实的币种名称，原始货币符号、证据和倍率继续保存。此次恢复的航运财报明确写着 USD ‘000，同时把每日 TCE 另列为例外。千位 USD 只用于有证据的相关金额，每日 TCE 保留 $ 原值、倍率 1 和未知币种。

## 文件及字段

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/table_partitions.py | 识别到期分档与资产分项布局，核对合计和组成项，生成带原文证据的关系。 |
| src/fibo_hybridqa/table_interpretation.py | 对证据不足的币种标签做归一化，保留受支持的数值观测，并在观测 JSON 中输出分组关系。 |
| src/fibo_hybridqa/qa_operators.py | 新增 ratio、share、mean 和参数、单位、范围检查。 |
| src/fibo_hybridqa/query_planner.py | 将经过核对的分组结构加入模型目录，指导选择新算子。 |
| scripts/regress_frozen.py | 复用冻结样本，运行新版本，对照旧轨迹，并执行此前缺少算子的五道题的人工绑定。 |
| tests/test_numeric_operations.py | 检查零分母、跨期比例、含正确分组的占比、无分组或反序占比、显式期间平均值。 |
| outputs/frozen_dev_numeric_revision/comparison.json | 两组逐题的版本变化。 |
| outputs/frozen_dev_numeric_revision/manual_numeric_checks.json | 五道题的人工选择器验证。 |
| outputs/frozen_dev_numeric_revision/evaluation.json、table_traces.jsonl、table_text_traces.jsonl | 新版本运行结果，字段同 frozen_dev_zh.md。 |

graphs 子目录下 observations.json 和 issues.json 的 partitions 数组包含 id（关系编号）、kind（debt_maturity 债务到期或 asset_subtotals 资产分项）、whole（总额观测 IRI）、members（组成观测 IRI 数组）、evidence（带 source_id 和 quote 的原表依据）。该字段用于运算层验证。轨迹 execution.steps 中的 partition 是实际使用的关系，formula 和 values 是算式与操作数。

comparison.json 的 groups 按两组汇总。both 为两版均匹配，gained 为仅新版匹配，lost 为仅旧版匹配，neither 为均未匹配。strict_score 为原规则分数，score_with_ratio_display 为另外计入两位小数显示核对后的分数。items 包含 question_id、question、arm，两版的 answer、failure 和 match，以及 gold_answer、gold_scale、ratio_display_match。manual_numeric_checks.json 的 items 含 question_id、question、reference_cells、evidence_match、strict_match、ratio_display_match、execution。

原冻结清单的日期划分、数据指纹及题目保持一致。新清单补充 baseline_sample_sha256 与 revision_runner_sha256，分别固定旧清单与新版回归脚本，更新 code_sha256 为本版代码指纹。

## 结果

| 范围 | 旧版严格匹配 | 新版严格匹配 | 新版另计比例显示 |
|---|---:|---:|---:|
| 表格组 | 9/20 | 11/20 | 14/20 |
| 表格＋文本组 | 9/20 | 10/20 | 13/20 |

原先缺算子的 5 道题用人工指定操作数均可计算，2 道严格匹配，另外 3 道按两位小数显示匹配。模型在表格组解出了全部 5 道，表格＋文本组解出了 4 道，州许可证平均值题被判为有歧义。原构图失败的航运财报恢复 23 条观测；相关两道说明题都能执行，但选到了错误的说明段落。自动问答结果包含模型规划差异，本轮无法单独估计每个代码改动的贡献。

在项目根目录运行。

```powershell
python scripts/regress_frozen.py
python -m pytest -q
```

