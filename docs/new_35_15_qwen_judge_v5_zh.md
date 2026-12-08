# 新35训练题／15测试题实验说明

本次暂不进行FIBO候选实验，也不引入FIBO。使用此前修复后的算子、函数组合、Schema/函数修复与Agent执行框架，并将Judge单独换成Qwen。

## 数据与模型

- 训练：原始TAT-QA train中的35题，12个上下文；20道计算、10道单项抽取、3道多项抽取、2道计数。
- 测试：原始TAT-QA test_gold中的15题，6个上下文；9道计算、4道单项抽取、1道多项抽取、1道计数。
- 排除旧35/15及此前四题实验的上下文；新训练、测试的上下文UID和表文内容指纹不重叠。
- 按题型固定随机抽样，seed=20261204，每上下文最多3题，没有根据模型得分筛选题目。
- Judge：qwen3.8-flash，使用用户指定的Anthropic兼容端点；凭证在被忽略的`.env.judge`，不写进实验产物。
- 其他阶段：使用现有`.env`的DeepSeek。
- Judge明确关闭thinking，最多输出6000 tokens、每题最多6条相关诊断；关闭前首轮遇到截断，旧manifest和失败记录保留。

## Agent如何回答

Agent明确看到只读Schema S（类、属性、约束、期间/口径路径等）、F的函数说明和Schema依赖、问题、历史和执行结果，并据此规划回答。

实例图由当前题目对应的完整上下文和S构建。查图、遍历、筛选、聚合及计算在F内部执行；Agent没有直接读原文或临时调用基础算子的备用动作。测试不更改S/F，也不将测试标准答案作为模型输入。

这不是“Agent只依据F”：S也显式进入Agent请求，并且参与实例图构建及函数执行检查。每步保存S/F摘要以核对版本。

## 训练流程

从空S/F开始，每轮一题：Schema起草→OWL检查→当前上下文构图→组合并测试函数→Agent依据S/F回答→官方EM/F1评分→Qwen诊断→至多一次Schema/函数联合修复→独立验收与旧函数回归→采纳或保留候选。

Schema起草使用问题、表头、最多三行样例和正文；构图只使用完整当前语料与Schema，不使用问题或答案。训练答案仅用于评估、诊断及监督验收。

训练结束后，冻结最后的S/F，重新构建35题训练图并回放；然后在新15题测试集上构图回答。在线训练分数和最终版本回放分数分别报告。

训练中发现HermiT不支持xsd:date，新增`owl_export_v5.py`兼容导出：JSON/runtime的date类型及Python日历有效性检查保留；OWL使用ISO日期字符串限制类型，不补造时分秒，也不提供日期先后运算推理。第13题起受影响旧记录存入`diagnostics/before_date_compatibility_fix`后重跑，前12题检查点保留。旧实现摘要存`train/implementation_revisions`。这项工程修复在测试开始前完成，不根据测试结果调参。

## 新文件与字段

| 文件 | 用途与字段 |
| --- | --- |
| `scripts/prepare_new_35_15_v5.py` | 固定新题划分，不调用模型 |
| `scripts/experiment_data_v5.py` | 分离加载问题/语料/标准答案，按角色读取模型配置 |
| `scripts/run_function_experiment_v5.py` | train、replay、infer三个阶段；Judge与主模型独立客户端 |
| `src/fibo_hybridqa/schema_function_agent_v5.py` | 明确输入S和F的Agent，保留旧v4实现 |
| `prompts/function_pipeline_v5/` | 本次起草、构图、单位、函数组合、Agent、Judge、修复提示词 |
| `scripts/finalize_experiment_v5.py` | 汇总最终资源、图谱、Cypher、执行审计与中文结果报告 |
| `tests/test_experiment_v5.py` | 检查数据隔离、答案字段隔离、模型角色、失败处理和Agent显式S/F输入 |

实验根目录：`outputs/new_35_15_qwen_judge_v5`。

- `prepared/train`、`prepared/test`各自含`sources.jsonl`表文语料、`questions.jsonl`问题、`gold.jsonl`独立标准答案。
- 问题的`id/source_uid/context_id/question/order/sequence`分别是程序ID、原始问题ID、上下文ID、问题文本、原题顺序、本实验序号。
- gold的`reference.kind`为original_tatqa，`record`保留原始答案、单位和标注；不传给测试构图或Agent。
- `prepared/selection_manifest.json`记录seed、旧上下文排除表、原始文件摘要、splits划分；selection中的answer_type/answer_from为题型和答案来源，content_sha256为表文指纹，file_hashes锁定准备文件。
- `train/questions/序号`保存每轮`schema_draft/schema_candidate/schema_adopted`、`initial/candidate`执行产物、`diagnosis/diagnosis_model`、`repair_patch/repair_gate`、`graph_adopted`和`result`。
- `diagnosis_model.json`只记录模型名、端点、输出预算和thinking模式，不含密钥。
- `result.initial/final`为修复前后EM/F1；`issue_categories`为问题类型；`runtime_blockers`为执行器缺陷；`committed_functions`为累计采纳函数数；`draft_logic_passed`是起草OWL检查结果。
- `train_replay/questions`为最终S/F重构的训练实例图；`test/questions`为冻结测试实例图。每题仍对应自己的上下文，不把全组语料合并构图。
- Agent事件的`schema_sha256/function_library_sha256`锁定该次回答的S和F；`action/observation`是操作和结果，`answer_from_function/result_id/support`定位最终结果及证据。
- `frozen/schema.json`、`schema.owl`、`functions.json`为最终可查看资源；manifest保存摘要和测试协议。只有实验完成并通过审计后才由整理脚本生成。
- `graphs/train_final.json`、`test_final.json`按题汇总最终Schema下的图；`train_online.json`汇总训练当轮图，可能使用不同Schema版本。
- `cypher/train`与`cypher/test`保存每题及all_graphs.cypher，图ID区分实验、划分和题号；不会自动向Neo4j导入。
- 最终`report_zh.md`列出结果、逐题标准答案/模型答案、全部产物绝对路径及详细字段；`experiment_summary.json`是机器可读汇总。

此前仅启动到第1题、Agent尚未显式看到Schema的尝试保存在`train_before_explicit_schema_input`，不混入本次结果。
