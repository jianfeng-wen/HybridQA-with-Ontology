# 冻结版统一问答试点

本轮进入第 9 阶段的工程试点。统一入口 answer-frozen 接受一份观测图谱和一句问题，也可接受一份已经整理成 source JSON 的原始表格和段落。输入 source JSON 时，先按冻结规则解释和构图，再回答问题。使用者无需指定函数。普通取数、差额、增长、加总及文本摘录仍由基础算子执行；同期间明细占总额的 share 计划调用已注册的 category_share_same_period，执行期间、成员归属及分母检查。已有原文支持的跨期限债务分档 share 继续使用原占比算子。

经审核的 FIBO 参考绑定到特定观测图指纹，只在财报及观测文件完全匹配时启用。新财报使用自身已有的概念和证据。新增财报的占比示例基于原表核对的明细归属，保存在独立图谱副本。来源与图谱指纹、期段、单位和各整列明细与总额均经过校验。仅提供一个未经核对的新原表时，成员归属依赖固定规则给出的关系；缺少关联会阻断占比。原始 source JSON 的演示选普通查询，确认从构图到问答入口。两份新财报用于占比的 2017 年关系没有在本次核对范围内，测试用它检查证据不足时的拒答。

## 文件

| 文件 | 用途 |
|---|---|
| src/fibo_hybridqa/frozen_runtime.py | 载入冻结配置、校验文件、根据模型计划选择注册函数或原算子；支持原表入口。 |
| src/fibo_hybridqa/__main__.py | 新增 answer-frozen 子命令和 --release 参数。 |
| configs/frozen_runtime_partitions.json | 两份新财报的经核对分组输入，指定图谱、原表、哈希和明细范围。 |
| configs/frozen_runtime_cases.json | 分开记录问法、预期路由、操作和证据，模型只接收问句及图谱目录。 |
| scripts/evaluate_frozen_runtime.py | 准备并固定发布清单，逐题检查路由、算子、参数、答案和证据。 |
| scripts/diagnose_frozen_runtime.py | 从冻结轨迹导出下版诊断队列。 |
| tests/test_frozen_runtime.py | 核对文件或模型配置漂移时入口停止。 |
| outputs/frozen_runtime/fresh | 3 份新财报源材料、解释和图谱，沿用前期格式。 |
| outputs/frozen_runtime/{geographic,markets}_graph.json | 加入经过核对的 partitions 的试验副本。 |
| outputs/frozen_runtime/release.json | 冻结清单。 |
| outputs/frozen_runtime/traces.jsonl、evaluation.json | 11 道题的原始轨迹及评估汇总。 |
| outputs/frozen_runtime/judge_queue.json | 预期拒答或错误进入下版复核的原因和目标阶段。 |
| outputs/frozen_runtime/source_cli_smoke.json | 从表格和段落输入通过命令行构图并回答的实际轨迹。 |

## 字段

- release 中 format_version 是清单结构版本，version 为发布名，model 为模型名，model_configuration_sha256 固定非密钥模型配置，top_k 是检索上限。resources 指向任务 Schema、函数注册表、本体与映射索引及评估题。graphs 指向本轮各样本图谱。files 保存仓库相对路径和内容哈希，prompts 保存主要构图、规划和文本提示的指纹。其余执行说明及临时追加提示由代码文件指纹覆盖。
- 分组配置中 graph 和 interpretation 为源图和解释文件，graph_sha256、source_sha256 固定输入。columns、detail_rows、whole_row 定位金额列、明细行和总额行。试验图内 partitions 字段按之前的函数试点定义。
- 题目配置中 id、table、question 定位题目和原图，route、operation、cells 是预期路径、算子及操作数。fraction 是按原表核对的分子分母，value 是标准化值，paragraph、text 用于原文校验，failure 为预期拒答，fibo_applied 表明是否预期启用已审核索引。
- 输出轨迹中 release_id 指清单内容指纹，used_fibo_index 表明是否发现同图的审核索引，candidate_cells 记录裁剪后的候选；不剪裁时为 null。plan 为模型方案，execution.route 为 registered_function 或 native_operator，其他执行细节按对应函数或基础算子的架构保存，failure 为执行或计划失败原因。原表入口额外输出 construction，记录解释状态、观测数量和构图问题。
- 评估轨迹还记录 case_id、table、reference、selected_cells。route_match、operation_match、argument_match、answer_match、evidence_match 分别比对执行路径、计划算子、取到的参考单元格、值或拒答码、原文证据。accepted 要求这些条件及明确的 FIBO 启用检查都符合。evaluation 的 cases、fresh_cases、counts、unmatched 记录题数、新题数、各计数和未通过用例。
- judge_queue 中 status 为 next_version_review。每项 case_id、failure、classification、target_stage、suggestion、selected_cells 记录事件、预期拒答或意外错误、可改环节、建议和实际取到的位置。该文件不触发修改。

## 本轮结果与复现

3 份 TAT-QA dev 新财报共 8 道自拟核查题，另加 3 道旧控制题。11 项执行路径、算子、操作数、答案或拒答、原文证据均符合预期。两道同期间占比由注册函数执行，缺少成员关系和未知倍率分别按预期拒答。控制组保留了跨期债务分档和带已核对 FIBO 参考的普通差额。原表命令另复现了墨西哥 2018 年销售额，实时生成 15 条观测。小样本结果用于工程验证。

```powershell
python scripts/evaluate_frozen_runtime.py run
python scripts/diagnose_frozen_runtime.py
python -m fibo_hybridqa answer-frozen --release outputs/frozen_runtime/release.json --observations outputs/frozen_runtime/geographic_graph.json --query "What proportion of the 2019 total sales came from Mexico and Germany combined?"
python -m pytest -q
```

创建首次清单用 python scripts/evaluate_frozen_runtime.py freeze。已有版本的文件变更会被阻断；更新应另建版本。原表入口将 --observations 替换为 --sources source.json，JSON 内容为一个含 context_id、table 和 paragraphs 的源上下文。需要固定当前图谱时可继续用 --observations。API 供应商模型版本及推理输出可能变化，清单校验的是本地配置和产物版本。

