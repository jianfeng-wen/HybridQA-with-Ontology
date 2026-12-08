# 财务负数解析与维度证据覆盖修订

## 构图修复

表格金额解析现在支持币种符号在括号外的记法，例如 `$ (50.5)`、`£(50.5)` 和 `€ (50.5)`。括号表示负值。构图仍按已核验的单位和倍率归一化。旧图没有确认币种的记录仍保留空币种。

回放独立难例的六份已保存解释，EBITDA 表恢复三个净亏损单元格 `r2c1`、`r2c2`、`r2c5`。目标 `r2c2` 从 `unsupported_number` 恢复为标准金额 `-50500000.0`，另有原先语境中缺报告主体的警告。六表已有观测逐条比较一致。

## 覆盖率修复

完整图谱覆盖使用数值观测坐标与源引文有效的结构维度证据，包括指标、类别、期间、范围和主体。单位线索不替代金额观测。Top-8 维度覆盖要求维度绑定到实际召回的观测。已保存引用与答案按原规则评分，避免把可用维度证据当成已引用证据。

同一批旧轨迹复算后，36 道带表格标注的题里，完整图谱覆盖 26 → 33，Top-8 证据覆盖 23 → 30。两组均如此。39 道题的严格答案匹配仍为 17 道，两组原始排序与回答没有重跑。旧观测坐标口径的结果仍可用 `score-legacy` 复算。正常 `score` 将新版写入 `outputs/fibo_holdout/dimension_scoring/`。

## 文件和字段

| 文件 | 用途和字段 |
| --- | --- |
| `src/fibo_hybridqa/table_interpretation.py` | 修复币种符号在括号外的金额解析。 |
| `src/fibo_hybridqa/evidence_coverage.py` | 核对结构维度坐标、原文引文和候选绑定。 |
| `scripts/evaluate_fibo_holdout.py` | 将结构维度纳入标准覆盖率，同时保留观测坐标口径。 |
| `outputs/fibo_holdout/dimension_scoring/scored.jsonl` | `dimension_evidence_in_graph` 与 `dimension_evidence_in_candidates` 列出由维度补足的标注位置。 `observation_only_coverage`、`observation_only_recall` 保留旧口径，`full_graph_coverage`、`all_reference_recalled` 使用新口径。 |
| `outputs/fibo_holdout/dimension_scoring/report.json` | `coverage_policy` 说明新口径，`arms` 保存两组结果，`pairs` 保存逐题结果。 |
| `scripts/replay_parser_coverage_revision.py`、`outputs/parser_coverage_revision/report.json` | 回放冻结解释并校验目标值。 `target` 保存原始错误、修复后观测与剩余校验信息，`construction_replay` 记录逐表新增、移除与已有观测变化，`coverage_replay` 保存旧轨迹两种口径的对照。 |
| `outputs/parser_coverage_revision/ebitda_graph.json` | 使用修复版重建的整张 EBITDA 观测图。 |
| `outputs/parser_coverage_revision/release.json`、`legacy_table_interpretation.py` | 修复版的发布清单及经旧发布清单哈希核验的历史解析器。修复版应显式使用新清单。需要重建旧冻结发布时，在隔离副本中恢复历史解析器并使用旧清单。已有旧报告可直接读取。 |

使用项目现有 Conda 环境依次运行 `python scripts/evaluate_fibo_holdout.py score` 和 `python scripts/replay_parser_coverage_revision.py` 可复现修订结果。
