# 冻结 v13 的独立 TAT-QA 评估

用固定种子 137 从 test_gold 选择 50 道数据集原题、36 个表格上下文。排除了训练和开发集的 ID 或完全相同的表内容，并查重 181 个此前实验上下文。每个表只属于一个题型组，最多入选两道题。表格查找、表格计算、组件相关、纯文本和表文混合五组各 10 题。分层样本不能估计整个 test_gold 的总体准确率，发行人也未做独立性核验。

三个实验组使用同一模型，每题最多四次工具调用和六次模型决策。两条图谱路径共用 36 份已验证表格解释生成的观测图，其中 34 个图有观测。原始组初始可见整个表格，通过工具打开或搜索正文，并可调用通用小数计算器。图谱组从 Top-8 观测出发，最终答案采用工具结果。两类路径的表示、工具和答案生成约束有差异。

首轮原始组出现重复的无效工具动作和引文格式失败。根据轨迹调整原始组交互协议，给出 JSON 动作示例，让模型选择证据坐标并由程序复制原文。原始组在同题、同预算上复测。v12 和冻结 v13 的轨迹逐条复用。首轮和复测都保留，复测为主要比较，属于同题协议敏感性复核。

## 结果

| 答案严格匹配 | v12 | v13 | 原始表文 ReAct（复测） |
| --- | ---: | ---: | ---: |
| 组件相关题 | 0/10 | 0/10 | 7/10 |
| 表格查找 | 3/10 | 4/10 | 7/10 |
| 表格计算 | 5/10 | 5/10 | 1/10 |
| 纯文本 | 0/10 | 0/10 | 6/10 |
| 表文混合 | 5/10 | 5/10 | 6/10 |
| 总计 | 13/50 | 14/50 | 27/50 |
| 答对且引齐标注证据 | 13/50 | 13/50 | 20/50 |
| 无答案 | 26/50 | 26/50 | 0/50 |
| 其中显式弃答 | 15/50 | 19/50 | 0/50 |

原始组首轮答对 14/50，答对且引齐证据 8/50，复测分别为 27/50、20/50。v13 相对 v12 多答对的仅有一题表格查找，该题引证未覆盖全部标注坐标。组件相关组的事后核对找到 7 道直接列举、2 道年份列举、1 道带数值条件的组件列举。10 道都没有与问句匹配的、可验证的组件组，组件工具没有触发。该路径此前的窄场景收益未迁移到本批题。

v13 的 36 道答案错误或无答案中，12 道归于 Agent 控制或弃答，10 道返回值未匹配，8 道缺标注图谱证据，3 道候选视图缺证据，3 道工具失败。另有 1 道答案正确但证据不齐。分流先检查可用证据再看最后工具故障，属于基于轨迹和标注的工程归因。存在替代引证时，仍使用原始固定坐标统计。图谱组完整命中正文标注的有 2/11，修订原始组为 9/11。正文入图、检索和精确片段定位是接下来可在训练集复现的优先缺口。

答案采用项目的严格匹配口径，沿用原有数值和列表归一化。证据校验要求引用可以在原文对应坐标核实，并计算是否覆盖全部标注位置。

## 新增文件和复跑

| 文件 | 用途与字段 |
| --- | --- |
| `scripts/prepare_v13_independent.py` | 固定样本，保存去标注的原始表文和问句，并生成两条图谱路径共用的观测图。 |
| `scripts/raw_source_react.py`、`scripts/raw_source_react_v2.py` | 原始表文基线的首轮和复测协议。第二版由程序按已观察坐标复制原文证据。 |
| `scripts/evaluate_v13_independent.py` | 三组预测、保留旧图谱轨迹的原始组复测、严格评分及阶段归因。 |
| `outputs/v13_independent/manifest.json`、`prediction_manifest.json` | `questions_by_stratum` 是分层计划，`sources_digest`、`questions_digest`、`graphs_sha256`、`release_ids` 锁定输入与版本。 |
| `outputs/v13_independent/predictions.jsonl`、`raw_protocol_revision/predictions.jsonl` | 首轮和复测的完整轨迹。 `trajectory.events` 保存动作与观察，`transport_retries` 保存请求异常重试。 |
| `raw_protocol_revision/report.json` | `arms` 汇总三组，`paired` 保存仅一组答对的题号，`component_audit` 保存组件细分以及 `groups_matched` 是否有可调用组件组。 |
| `raw_protocol_revision/failure_queue.jsonl` | `failure_stage` 是归因，`graph_missing_gold`、`working_view_missing_gold` 区分图谱与候选缺项，`tool_failures` 保存原始工具报错。 |

准备运行可执行 `python scripts/prepare_v13_independent.py`。首轮执行 `python scripts/evaluate_v13_independent.py run`，原始协议复测执行 `python scripts/evaluate_v13_independent.py raw-revision`。使用 `score-revised` 可从保存的轨迹离线复算主要结果。
