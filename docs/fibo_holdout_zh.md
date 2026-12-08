# 冻结 v8 图谱的 FIBO 检索对照

这次复用构图留出评估的九份候选版图谱，使用这九张表的全部 39 道 TAT-QA 表格及表文原题。纯文本题不在此次观测检索试点范围内。先审核映射和锁定图谱，再运行问答，最后读取答案与证据坐标评分。两组使用相同的 Top-8、规划器、算子和文本取证入口。FIBO 组只增加已有排序器的本体加分项。若两组提供给 Agent 的候选子图完全相同，共用一次推理结果，避免重复调用引起的随机差异。空图会直接报告构图缺失。

## 映射审核

对图中实际绑定到观测的 49 个指标或类别维度，按本地 FIBO 索引的词面相似度各召回至多三个候选。重点审核九个维度，批准五项参考，四项不采用，其余 40 项保留为未审核候选。批准项包括授予日公允价值对应的公允价值、调整后 EBITDA 对基础 EBITDA 的参考、债券及复合金融工具行的工具参考和股息分配。参考记录保留用途，不声明等价关系。拒绝项包括金额形式的利息收入对应利率，以及经营毛利率对应贷款定价利差。

## 结果

| 指标 | 本地标签与原文 | 增加 FIBO 加分 |
| --- | ---: | ---: |
| 完整图谱含全部标注单元格 | 26/36 | 26/36 |
| Top-8 含全部标注单元格 | 23/36 | 23/36 |
| 作答轨迹引证全部标注单元格 | 20/36 | 20/36 |
| 命中至少一处标注段落 | 2/4 | 2/4 |
| 严格答案匹配 | 17/39 | 17/39 |

39 题里 19 题来自具有审核参考的表。完整排序回放确认，39 题均未产生额外 FIBO 加分，连 Top-8 之外也没有。比如股息变化题沿用表里的 dividends，排序器对原有标签或原文已覆盖的词不会重复加分。Metrocentre 审核了债券和复合金融工具，入选原题则询问收入、净负债和亏损。两组共有 10 题缺标注表格证据，另有 3 题的标注单元格已在完整图谱中、但未完整进入 Top-8。结果反映这批原题与这批审核映射的组合。

## 文件和字段

| 文件 | 用途和字段 |
| --- | --- |
| `scripts/evaluate_fibo_holdout.py` | 生成映射审核及输入清单、调用已有排序器和问答入口、离线评分。 |
| `outputs/fibo_holdout/manifest.json` | `graph_sha256`、`ontology_sha256`、`mapping_sha256`、`planner_prompt_sha256` 固定图谱、本体索引、映射及提示词，`top_k` 是候选上限，`cases` 保存原题和题型。 |
| `outputs/fibo_holdout/mapping_review.json` | `dimension_id`、`label`、`evidence` 定位本地维度，`candidates` 保存词面候选，`status` 区分批准、无批准参考和未审核，`reference` 保存生效的 IRI、标签、定义与用途。 |
| `outputs/fibo_holdout/traces.jsonl` | `arm` 表示实验组，`ranking` 保存候选、本地与原文分数、`fibo_boost` 和命中词，`plan`、`execution`、`citations` 保存规划、执行和引证。 `shared_inference` 表示同题复用同一候选子图的推理。 |
| `outputs/fibo_holdout/scored.jsonl` | `gold_cells`、`gold_paragraphs` 是数据集标注坐标，`reference_ranks` 是命中单元格的名次，`correct` 是归一化后的严格答案匹配，`diagnosis` 记录最先识别出的缺口。 |
| `outputs/fibo_holdout/report.json` | `arms` 汇总两组结果，`mapping_status` 统计映射审核，`changes` 统计加分与排序变化，`pairs` 保存逐题对照。 `boost_anywhere` 检查完整排序，`boost_in_top_k` 只检查前八。 |

在项目根目录、现有 Conda 环境里，运行 `python scripts/evaluate_fibo_holdout.py score` 可用已保存轨迹重现排序检查和评分。用 `run` 会重新执行问答并保存新轨迹。
