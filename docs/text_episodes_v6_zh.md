# 固定 Schema 的文本经历与限定信息

后续泛化调整已移除提示词中的固定人物、足球角色示例和具体 Schema 谓词。实验脚本通过 --pages 外部文件选择材料，不再内置四个页面。下面记录的是调整前的历史实验，新提示词尚未进行 API 留出对照，不能复用其结果证明效果。当前规划结构仍限定人物与组织关系，并非任意领域事件模型。

本轮严格沿用 outputs/schema_joint_20261219_v6/7-10-16-35/design.json 中的 S，不增加类、属性或约束。使用 .env 主模型 API，仅处理文本漏抽、跨句人物和时间角色绑定。真实材料仍为 Horace James、Mahmoud El Khatib、David McCreery、Robert Alberts 四段训练正文。

## 新流程

先产生经历规划，每段经历包含人物姓名的原文、组织、关系词、指代先行词、时间片段及对应 Schema 类型和谓词。合法 ID 限制在给定 S 中。姓名必须来自明确的名字片段，不能直接用 He/She。人物和发生关系的句子允许不同。若误把完整人名定位到代词句，只在列出的先行词中存在唯一逐字匹配时还原地址。

组织不明确时允许 null，并保留角色或状态缺口。例如“former Dutch footballer and current manager”不能把 Dutch 或 current manager 当作球队。缺少角色类型或时间字段时，不借用其他角色的属性。

随后用规划引导原逐句抽取。每个可表示的经历必须有独立关联实例，并连接规划的人物、组织。规划已确定并有字符串时间属性的时间必须在同一关联实例上出现。原有逐句处理记录、图类型和引文校验继续执行。新模块允许输出未知信息的缺口，未更改 S。

这些校验只能防止计划在抽取时被遗漏或换位。规划本身仍可能错误解读人物、角色和时间，不能将“通过规划校验”等同于语义正确。

```powershell
python scripts/study_text_extraction_v6.py --design outputs/schema_joint_20261219_v6/7-10-16-35/design.json --pages outputs/text_control_20261219_v1/manifest.json --guided --output outputs/episodes_new
python scripts/study_text_extraction_v6.py --design outputs/schema_joint_20261219_v6/7-10-16-35/design.json --pages outputs/text_control_20261219_v1/manifest.json --output outputs/text_control_new
```

每次新建输出目录。guided 与 baseline 不能同时启用。episodes.json 保存计划和调用摘要，result.json 保存候选图和逐句记录。两者不包含标准答案。默认正式 Build 尚未切换到此研究流程，也不自动融合其他实例图。

## 对照判读

本轮重新运行相同输入的原逐句抽取作为同期对照，它已能得到 Horace 的 2018 年和 David 的四处效力时间。因此不能用上轮未得到 2018 年的输出宣称本轮提升。

合成反例包含两名人物和五句话。Ada 在 2001 年为 Alpha 效力，队友 Bea 于 2003 年加入 Beta。下一句 She later managed Gamma in 2010 应解析为 Bea。Ada 于 2005 年回到 Alpha，最后一句否定 Ada 为 Delta 效力。S 没有教练时间属性，因此 2010 应保存在缺口或规划中，不能塞给球员经历。

所有合成值与人工检查只用于机制测试，不作为真实问答分数。预选正文已用于多轮开发，尚无留出验证。

## 最终运行与实际变化

同期对照位于本机 outputs/text_control_20261219_v1，最终经历引导位于 outputs/text_episodes_20261219_v3，人物反例位于 outputs/text_actor_stress_20261219_v4。反例目录保存原始 source.json、两种抽取的图、逐句记录、检查结果及从 scripts 目录经标准输入执行的复现脚本。早期试跑失败记录保留，不混算结果。

| 人工检查项 | 同期逐句抽取 | 经历引导 |
| --- | --- | --- |
| Horace 的 Nadi 效力时间 | 2018 | 2018 Inter-District Championship |
| Waitakere 的相对时间 Before this | 留在缺口 | 留在规划与缺口 |
| David 的效力时间值数 | 4 | 5 |
| David 的球员与教练角色 | 正确分开 | 正确分开 |
| Robert 未指明球队的职业状态 | 不建球队关联 | 规划显式组织留空，不建球队关联 |
| 两人物反例的 She | 逐句记录误解为 Ada，未抽取执教关系 | 明确先行词为 Bea，抽取 Bea 管理 Gamma |
| 反例中的 2010 | 记录缺口 | 保留规划及缺口，没有转挂给球员经历 |
| 被否定的 Delta 效力关系 | 未断言 | 未断言 |

David 的新时间值为 in 1979、In 1981、the 1981 and 1982 summer seasons、the 1981-82 winter indoor league、In 1982，全部来自原文，未推算结束日期。Tulsa 的加入年份和夏季赛季被规划成两条经历，可能是同一次效力的两种描述，因此时间值和关联实例增加不能当作正确事实数增加。两种流程也仍用 Tulsa 与 Tulsa Roughnecks 两种原文名称，别名对齐尚未处理。

第 7 题的两种时间字符串都来自原文，不能简单认为更长的字符串更准确。它们表达赛事期间的效力上下文，不能自动用作精确入队日期。相对时间保留在元数据中，未强行转成绝对时间。这些是当前机制的边界。

实际改动是拆分规划和抽取、限制 Schema 标识、校验角色端点、检查已规划时间不丢失，并允许组织未知和时间不可表示时保留缺口。未修改固定 S，未接入正式默认 Build。出生日期等超出本轮字符串/关系抽取范围的问题也未处理。

新增测试验证了角色关系与字面量不能混用、未知组织可弃权、人物先行词地址恢复、计划时间遗漏被拒绝，以及错人物和错类型不能通过。模型先行词判断本身仍会出错，不能只凭校验通过认定语义正确。
