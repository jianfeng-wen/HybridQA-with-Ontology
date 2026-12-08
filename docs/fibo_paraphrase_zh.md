# FIBO 原词与自然改写检索对照

使用上一轮固定的 v8 图谱、审核映射和排序器。选了 4 张表、8 对问句，其中 5 对的目标有已审核映射，3 对的目标无映射。同表控制题仍使用该表的全部审核映射，可以观察其他条目是否干扰证据排序。原词问句中 5 个来自 TAT-QA 原题，3 个按照表中用语自拟。每对复用同一组表格证据坐标。改写由已知映射内容的工程评审编写，样本属于定向诊断。

每个问句独立跑本地标签加原文证据、以及在此基础上加 FIBO 两种排序。每次保留完整排序，比较正确单元格的名次、是否全部进入 Top-3 或 Top-8，以及其他观测是否获得加分。本轮只运行检索，无模型调用和问答评分。

| 问句 | 本地 Top-8 → 加 FIBO | 本地 Top-3 → 加 FIBO | 正确证据名次提升 |
| --- | --- | --- | ---: |
| 原词 8 题 | 8/8 → 8/8 | 8/8 → 8/8 | 0 |
| 改写 8 题 | 8/8 → 8/8 | 7/8 → 7/8 | 1 |

改写版将 Adjusted EBITDA 展开为包含 earnings、interest、taxes、depreciation、amortization 的表达。FIBO 标签给两条目标观测各加 0.9 分，2019 年的 `r4c1` 从第 3 位升到第 2 位，2018 年的 `r4c2` 保持第 1 位。两条均已在本地 Top-3。其余改写均未触发加分。没有观察到正确观测名次回退或非目标观测获得加分。

同表控制题将 operating income 改为 profit from operations 后，两条标注证据分别排第 6 位和第 2 位，两组一致。结果体现当前机制能为符合本体标签的缩写展开提供帮助。样本中本地 Top-8 已全部命中，测不出 Top-8 覆盖上的提升空间。

## 新增文件

| 文件 | 用途和字段 |
| --- | --- |
| `configs/fibo_paraphrase_cases.json` | 配对配置。 `original_id` 引用数据集原题，自拟题直接写入 `literal`。 `paraphrase` 是改写，`gold_cells` 是共用证据，`mapped_dimension` 是已审核目标维度，空值表示控制题。 |
| `scripts/evaluate_fibo_paraphrases.py` | 校验既有图谱和映射指纹，核对原题证据坐标，执行和汇总四种问句与分组组合。 |
| `outputs/fibo_paraphrase/manifest.json` | `cases_sha256`、`graph_sha256`、`mapping_sha256` 固定输入，`pairs` 保存解析后的原词问句和改写。 |
| `outputs/fibo_paraphrase/rankings.jsonl` | 每行是一条问句在一个实验组的完整排序。 `form` 区分原词和改写，`arm` 区分本地和 FIBO，`ranks` 是标注坐标的名次。 `ranking` 保留每条候选的本地分、原文分、本体分和命中词。 |
| `outputs/fibo_paraphrase/report.json` | `summary` 包含总体、映射目标和控制题三组统计。 `pairs` 保留逐对结果，`rank_delta` 为本地名次减 FIBO 名次，正数表示提升。 `boosted_gold`、`boosted_other` 分别列出加分的目标和其他候选。 |

在项目根目录的既有 Conda 环境运行 `python scripts/evaluate_fibo_paraphrases.py` 可离线复现。
