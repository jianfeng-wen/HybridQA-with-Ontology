# 图谱金额与段落证据复核

候选版只复核已返回货币金额的单格查找。要求有可定位的表格证据和词项相关的段落。显式要求读取表格和计算算子沿用此前路径。模型提出替换时，必须同时指出原表中体现不同口径的标签，以及段落里明确支持请求金额的一段连续原文。程序复核引文和金额的位置、数量级、显式年份与币种。原句按 respectively 对应多个金额和年份时，按出现顺序核对选中的金额。

模型负责判断语义口径。程序验证证据可追溯，并阻止只引用数值格、找不到原句、遗漏金额倍率、年份错配及明确币种冲突等情形。替换证据不足时继续使用旧答案，并保留复核原因供排查。

## 验证

| 样本 | 原路径严格匹配 | 候选严格匹配 |
| --- | ---: | ---: |
| 已知图谱数值与文本标注不一致 | 0/3 | 2/3 |
| 已知正确表格查找 | 5/5 | 5/5 |
| 新开发集纯文本 | 6/10 | 6/10 |
| 新开发集查表 | 4/6 | 4/6 |
| 新开发集表格计算 | 4/4 | 4/4 |

新开发集 20 题来自 10 份未参与此前修复的表格与段落，种子 108。8 份通过构图解释，2 份因引文或链接校验失败。新纯文本题未触发本轮的金额复核，因此主要提供回归检查。两组复用同一次图谱规划和之前的段落回退，避免把不同模型规划造成的差异混入复核结果。

- 2019 年和 2018 年两道折旧题原本查到累计折旧与摊销，候选版按原文年月顺序取到相应年度折旧费用 `$2.5 million` 和 `$2.6 million`。
- 受限投资题保留 6,671,000 的全体未实现损失。标准答案 6,400,000 来自亏损超过 12 个月的六项资产，问题没有给出这个限制，因此人工核对将此处记为口径差异。严格评分仍按原标注。
- 另核对两个旧摘录例子，其中 `13.0 years` 和带该值的完整句子支持同一答案。此类边界差异单独标记，原严格分数仍按原规则计算。

可以从原表使用新入口复跑折旧例子：

```powershell
python -m fibo_hybridqa.candidate.review_runtime --release outputs/frozen_runtime/release.json --source outputs/answer_review/live_source.json --question "What was the depreciation amount in 2019?"
```

## 新文件字段

| 文件 | 用途 |
| --- | --- |
| `src/fibo_hybridqa/candidate/lookup_review.py`、`review_runtime.py` | 实现查表金额复核以及从原表调用的候选入口。 |
| `scripts/prepare_answer_review.py`、`scripts/evaluate_answer_review.py` | 抽样、准备构图解释并执行新旧路径对照。 |
| `tests/test_lookup_review.py` | 验证原文和精度、按顺序对应年份、表格直读和算子跳过条件。 |
| `outputs/answer_review/report.json` | `known_text`、`known_table` 和 `fresh` 汇总各批次，`review` 记录保留、跳过与替换次数。 |
| `outputs/answer_review/replay.jsonl` | `baseline`、`candidate` 保存两个结果；`lookup_review.decision` 保存复核判定；`selected` 记录采用的原文位置；`graph_attempt` 保留被替换的图谱答案。 |
| `outputs/answer_review/evidence_review.json` | 针对已知例子的原表核对。`classification` 区分口径错误、标注范围差异和摘录边界；坐标指向原表和原段落。 |
| `outputs/answer_review/live_source.json`、`live_source_smoke.json` | 真实原表输入和端到端回执，可核查复核路由与答案。 |
| `outputs/answer_review/dev_sample.json`、`sources.jsonl`、`source_profile.json`、`interpretation/` | 固定的新样本、原表文本、选择清单及图谱前的结构解释。 |

