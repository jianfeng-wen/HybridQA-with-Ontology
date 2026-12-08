# 表文直接金额链接

本轮给一类可从原文核验的**收入金额陈述**建立直接链接。只有表格的金额观测已经存在，指标、行类别、期间、币种与原文金额都能核对，才建立可供文本取证使用的链接。

- **指标与范围。** 原文必须给出收入金额。成本、占比、增长额和带特定限定的段落不进入这项规则。分部金额需匹配原表的行名，已有显式范围或子集限定的观测无需用新规则改写。
- **期间。** 核对年度、可用的财年结束日，以及季度。正文分部句在明确使用 year-on-year 且没有另写年份时，可引用同一报表开头写明年度和报表范围的段落；记录该依据。
- **金额。** 先换算成基础单位，再比较原文金额。需要舍入的，按段落里实际显示的小数位和数量级计算。例如 101,355 million 在 billion 的一位小数精度下成为 101.4 billion。
- **原文证据。** 链接包含真正写出金额的连续引文。可确定原文描述的是其他期间或金额而表格度量是占比时，移除该金额说明链接。其他一般正文、脚注或子集链接按原规则保留。

## 验证结果

| 用例 | 验收 |
| --- | --- |
| 2019 在线广告，r8c1 与 p3 | 直接证据，精确一致，RMB68,377 million |
| 2019 金融科技及企业服务，r7c1 与 p2 | 直接证据，舍入一致，RMB101.4 billion |
| 2019 总收入，r10c1 与 p0 | 直接证据，补上含金额日期的原句，RMB377.3 billion |
| 2018 重述在线广告占比，r8c4 与 p3 | 删除关联到 2019 营收增长及金额的链接 |
| 亚太、北美和 FNF 脚注 | 保留原子集规则 |
| 新季报 2019 年第四季度总收入 | RMB105,767 million 对齐 RMB105.8 billion。第三季度链接删除 |
| 新报表收入成本与收入变化额 | 保留原链接用途，无新直接收入金额链接 |

旧表验收 8/8，新表验收 4/4。额外使用 3 张此前未在项目中处理的表，其中 1 张季度收入表来自 TAT-QA 训练划分，2 张是测试划分中的反例。9 张表共有 161 条观测保留原金额、单位及维度绑定，新增或替换 5 条直接金额证据，移除 10 条可核验的期间或度量错连。这个定向验证没有评估其他财务指标和其他写法。

## 文件和字段

| 文件 | 用途 |
| --- | --- |
| `src/fibo_hybridqa/candidate/amount_links.py`、`amount_link_runtime.py` | 验证收入直接金额并接入候选入口。 |
| `scripts/prepare_amount_links.py`、`scripts/evaluate_amount_links.py` | 选择新增原表、构图并回放链接核验。 |
| `tests/test_amount_links.py` | 检查精确及舍入金额，并拒绝错误期段、币种、子集或数值。 |
| `outputs/amount_links/graphs/*.json` | 在 `text_links.amount_alignment` 保存 `match`、表格金额 `table_value`、正文金额 `reported_text_value`、`rounding_quantum`、币种、年度、季度、年度结束日和 `period_context`。 |
| `outputs/amount_links/report.json` | 汇总新增、替换、移除链接，以及新旧表验收数。 |
| `outputs/amount_links/link_checks.jsonl` | `before` 和 `after` 记录原链接与候选链接，`usable_direct_amount` 表示文本取证函数能取到包含金额的原句。 |
| `outputs/amount_links/construction_audit.jsonl` | 每张表的链接变动及其原文证据。 |
| `outputs/amount_links/sources.jsonl`、`source_profile.json`、`interpretation/` | 新表原文、输入清单和模型结构解释。 |

候选入口可以用 `python -m fibo_hybridqa.candidate.amount_link_runtime` 调用，参数与之前一致。

