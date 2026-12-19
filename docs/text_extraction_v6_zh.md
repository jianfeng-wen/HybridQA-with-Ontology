# 文本逐句抽取与覆盖检查

## 实验范围

固定 outputs/schema_joint_20261219_v6 的 Schema，在训练题 7、10、35 中预选 Horace James、Mahmoud El Khatib、David McCreery、Robert Alberts 四个页面。主模型使用 .env 中的 API。入口读取训练问题文件用于定位源材料，不把问题或标准答案传给抽取模型。模型输入为 Schema、页面正文、双向关联的表格主体名称。

同一源文件保留原表和选中的正文，调用已有 Build 作对照。新抽取逐页独立运行。因此本轮同时改变了上下文组织和任务分解，不是只针对逐句提示的一项因果实验。结果属于预选开发样例，不能代表全领域质量。

```powershell
python scripts/study_text_extraction_v6.py --design outputs/schema_joint_20261219_v6/7-10-16-35/design.json --pages outputs/text_control_20261219_v1/manifest.json --output outputs/text_new
python scripts/study_text_extraction_v6.py --design outputs/schema_joint_20261219_v6/7-10-16-35/design.json --pages outputs/text_control_20261219_v1/manifest.json --baseline --output outputs/text_baseline_new
```

## 处理步骤

1. 核对页面与表格主体的双向链接。保留原始地址，将句子和主体引文映射为短编号。分句使用英文标点及后继大写字母，复杂缩写仍可能切分不当。
2. 在固定 Schema 下产生实体和声明。数据值和引文必须逐字取自对应句子，指代可结合页面主体和前后句。标点前空格仅在唯一匹配时还原成原文。
3. 当前仅抽取对象关系及字符串属性，数值、日期和布尔属性保留为待处理信息。已有字符串时间属性可以保存年份或赛季原文。不能把所有年份一律当成无法表达的日期。
4. 每句必须有且只有一个处理记录，标为 mapped、partial、ambiguous、schema_gap 或 irrelevant。mapped 和 partial 必须存在事实。存在声明的缺口时不能标为 mapped。检查记录齐全不代表语义完整。
5. 调用项目已有图类型和原文证据校验。按页面及来源作用域生成独立实体 ID，不自动与其他页面或表格实例合并。

实验额外约定：标签为 association 的实例表示一次人物、组织和时间范围的观察。如果同一实例通过同一谓词连接多个不同组织，要求拆分。这是当前抽取格式的约定，未向 S 添加全局基数约束。共享事件确实需要多方时，后续应增加明确的角色设计。

## 最终对照

新流程保存在本机 outputs/text_ledger_20261219_v3，旧 Build 对照为 outputs/text_build_20261219_v1。此前新流程 v1、v2 用于标点和时间处理开发，不与 v3 混算。四个页面共 17 句，均产生逐句记录。没有句子被标为完整 mapped，12 句标为 partial，4 句为 schema_gap，1 句为 irrelevant。

| 正文 | 旧 Build 的正文关系/数据事实 | 新流程的关系/数据事实 |
| --- | ---: | ---: |
| Horace James | 4 / 5 | 4 / 2 |
| Mahmoud El Khatib | 0 / 2 | 0 / 3 |
| David McCreery 与 Robert Alberts | 0 / 3 | 22 / 8 |

旧 Build 事实按引文地址是否属于正文筛选，新图同时可能有来自主体单元格的实体证据。计数反映序列化事实数量，未消除语义重复，也不衡量准确率。原 Build 同时抽取整表，所以不比较总实体和总事实数。

人工检查得到以下结果。

- 两者均得到 Jamaican、Bibo、Northern Irish、Dutch。新流程额外明确生成人名属性，但仍未为所有实体填充其名称属性。
- 旧 Build 声称 Schema 没有职业经历谓词，并未抽取人物的职业关系。实际 Schema 已含 PlayerClubAssociation 和 TeamCoachRole，属于模型未利用现有表达能力。
- 新流程将 David 的球员经历与执教经历分开。Tulsa 夏季和冬季各有一条关联记录，并保留 1979、1981 and 1982 summer seasons、1981-82 winter indoor league、1982 四个时间原文。
- 对 Carlisle United 和 Hartlepool 的执教使用 TeamCoachRole，未当作球员经历。两段活动缺少进一步时间关联，因为 Schema 的教练角色没有可用时间字段。
- Horace James 的 2018 年赛事上下文仍被遗漏。已有的球员效力时间字符串本可表达其中的时间部分。这是抽取缺口，不能简单接受模型的 Schema 缺口判断。
- 文本中的出生日期、转会费、位置、奖项和 Al Ahly 主席身份等，部分超出固定 Schema，部分超出本轮仅字符串/关系的能力边界。不可据此断言 Schema 应当添加全部概念。

抽取输出是经过结构和引文校验的候选图，语义正确性尚未逐条人工标注。未接入默认 Build，也未自动融合进历史实体图。后续应优先补齐已有属性的漏抽，并对跨句时间、角色和身份进行独立复核，再考虑数值单位、合并与正式入口接入。
