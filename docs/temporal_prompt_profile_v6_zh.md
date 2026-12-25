# v6 共享时间表达提示规范

当前新批次已经改用[系统预定义时间基础模块](temporal_foundation_v6_zh.md)，共享提示升级为 v2。下文保留早期“模型起草时间结构”的实现与第 2 题复测记录，不能将历史成绩当作固定基础模块的验证结果。

## 本次范围

将统一时间表达直接放进正式提示词，覆盖需求分析、Schema 起草、构图、函数生成和整批修复。公共片段为 `prompts/temporal_profile_v6.md`，由 `temporal_profile_v6.py` 统一加载；各阶段另有短指令说明职责。没有添加球场名称、年份、题目答案映射或人工实例事实。

当前是提示规范、模型生成的时间结构和结构审计；不是完整 OWL-Time 导入、固定系统本体注册或通用时间推理引擎。Schema 的类及属性仍由模型根据本批语料起草，并经过既有证据和逻辑检查。时间位置/区间语义参考 OWL-Time，规范值和修饰分离参考 TIMEX 风格。

## 时间表达

当语料有时间限定时，提示模型使用通用 TemporalPosition、TemporalInterval，以及承载限定关系的记录。命名可以用 NameUsage，任职、成员关系和观测采用相同模式。构图仅能使用当前 S 的真实类和属性；缺少表达能力时报告 Schema 缺口。

新批次取消旧别名定义的兼容要求：不保留或新建 `nameAliasValidFrom/nameAliasValidTo`，名称时间改由 NameUsage 的区间及起止 TemporalPosition 表达。此变更不改写历史实验产物，也不自动迁移旧冻结内核。

| semantic_role | 数据类型及内容 |
| --- | --- |
| temporal_raw_text | string，原文时间短语 |
| temporal_normalized_value | string，规范的年、年月、年月日或 ISO datetime |
| temporal_precision | string，year/month/day/datetime |
| temporal_modifier | string，NONE/START/MID/END/APPROX/BEFORE/AFTER |
| temporal_status | string，限定关系记录的 current_at_source/historical_at_source/future_at_source/unknown |

property ID 由 S 声明，semantic_role 按规范标注，以便审计。未解析的时间保留原文和证据，不填写没有依据的规范值或边界。精确日期仍可用原有 date 类型。

规范明确要求：保留月级和模糊时间；不补成某月1日或月底；不把 currently 解释成机器今天；没有结束时间不等于当前有效；表题赛季不自动限定全部关联正文事实。赞助名等名称类别与当前/历史状态分开。时间必须绑定到它实际限定的事实/关系记录，不能仅抽成无关联日期节点。

函数从实际 G 中读取状态和时间；不能仅凭“赞助名”类别筛出当前名称。需要跨精度比较而现有算子不能表达时，返回限定记录或明确不支持，不能假装存在隐藏时间算子。此次不新增日期排序、区间包含或模糊边界推理操作。

## 结构审计与证据

合图后保存 `temporal_profile_audit.json`，检查已声明 temporal 角色的规范值、日历合法性、精度、修饰及状态枚举。错误阻止图质量准入。审计不修改 G，不生成日期；例如内部用月中任意合法日检查月份范围时，不会将该日写成事实。

审计的 `semantics_verified=false`、`source_coverage_verified=false` 明确说明：格式通过不代表语义或抽取完整。具体原文是否漏抽、时间绑定是否正确，仍需来源检查和后续评审。

开发中发现 Schema 引文把原文语法自动改写。现在校验失败时显示原证据单元，提示选择短的逐字片段并保留原文拼写和语法；没有自动修补或重新归属引用，原文校验仍严格执行。

另一次 Schema 起草把字符串状态属性用于 `all_values_from`，且没有类填充项。提示规范现在说明：字符串枚举保留在数据属性定义中；当前支持的 `some_values_from/all_values_from` 只用于对象属性和已声明的类。校验仍拒绝错误约束，反馈增加约束 ID、属性 ID、属性种类及填充类，便于模型定位。

## 复现

```powershell
python scripts/run_hybridqa_function_v6.py --stage train --indices 2 --batch-size 1 --repair-budget 1 --output outputs/temporal_question2_new
```

第2题的完整表格及全部关联正文组成一批，从空 S/F 重新生成 R/S/G/F。单题批次用于核查这一问题，不替代三题批次或跨领域实验。模型角色配置使用 `.env` 和 `.env.judge`，参考答案仅在问答后评分及 Judge 阶段使用。

当前验证目录为本机 `outputs/temporal_question2_20261220_retry2`。开发中断、原文引文失败及对象约束失败目录不作为通过结果；历史三题批次及旧图不变。完整结果以此目录产物和后续记录为准。

## 第2题实测

初轮 `batches/001/attempts/000` 从空内核生成 14 类、21 个对象属性和 11 个数据属性；合图有 118 个实体、114 条对象关系和 74 条属性事实。名称使用记录保留了两个候选：

| 名称 | 来源相对状态 | 时间限定 |
| --- | --- | --- |
| Skansi Arena | current_at_source | 原文 currently；没有补日期 |
| Blue Water Arena | historical_at_source | 起点 2013-08，month/NONE；终点 2015-03，month/START，原文 early March 2015 |

两条名称使用记录均连接到同一球场；历史记录另连区间及起止时间位置。结构审计通过，共检查 6 组时间原文/规范值/精度/修饰以及 3 条状态事实。逐项检查确认了上述名称与日期链；这不等于全图语义或覆盖已认证。

Agent 一次调用 `resolve_club_home_ground_better_known_name(team_name)`，内部 11 步：定位球队、经主场关系到球场、遍历名称记录、筛名称类别及 `current_at_source`、投影名称并检查唯一值。返回 **Skansi Arena，EM=1、F1=1**。函数没有写入该球队或答案常量。

初轮整个内核仍被 `graph_quality` 拒绝：容量和人口观测的时间区间路径为空，另有未连接的名称/年份信息。当前路径检查会检查这些已声明路径，不能将某题答对解释为完整建图通过；也不应为过门禁补造无来源时间。

预设一次整批修复时，模型三次将原文 `an sponsorship deal` 改为 `a sponsorship deal`，证据逐字校验均拒绝，进程以错误退出。**没有生成最终 summary，没有冻结或晋升内核**。本次有效结论是：首轮问答及名称时间链成功；完整训练失败。Schema 初稿使用的原文反馈改进没有覆盖修复阶段的底层证据报错，这是剩余缺口。

后续应分别处理：有明确时间的观测漏连；无明确时间的可选关系与必需路径的区分；修复阶段的逐字引用反馈。不能通过删除历史名称、放宽证据真实性或凭空补时间使门禁通过。此次单题结果也不能说明跨题函数泛化已经成立。

代码验证：711 项测试及 P0 回归通过。新增模块、批次脚本及相关模块 lint 通过；兼容主入口原有 31 项 lint 告警保持不变，本次无新增。提交审查排除 `.env`、数据集、输出、历史本机交接文件和 PDF。
