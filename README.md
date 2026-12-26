# HybridQA with Ontology

从表格和关联文本中学习 Schema、构建实例图谱、组合基础算子生成函数库，并让 Agent 结合 Schema 和函数调用完成问答。

当前主流程是 **HybridQA v6**；安装后可用 `python -m fibo_hybridqa` 查看脚本入口。旧版子命令已移除。已清理的历史入口和文档可从 [Git 历史](docs/README.md#四早期实验与恢复) 查阅。Oak 算子独立复现的实际依赖已复制到本项目，不需要下载、安装或保留旁边的 Oak 项目。

## 当前开发重点

[分阶段提示词设计](docs/prompt_compaction_v6_zh.md)：长提示统一到可审阅文件，按阶段提供时间规则，记录实际单次提示长度与模板指纹。

[批次训练流程](docs/batch_pipeline_v6_zh.md) 已成为 v6 主训练入口的默认模式。使用 `--batch-size 7`，每批起草一份需求规格和 Schema，每题完整语料一次构图并合成整批图，再联合生成函数库。历史逐题模式使用 `--legacy-sequential` 显式启用。

[整批需求分析 Analyze(T, Dt)](docs/batch_requirements_analysis_v6_zh.md) 区分任务需求、语料观察与建模假设，通过来源编号还原原文，给 Schema 明确的建模目标。

[按 Schema 绑定函数参数](docs/schema_arguments_v6_zh.md)：Agent 传正式 Schema ID，执行器按当前 S 校验；原文槽位单独取证，绑定和执行结果进入评审轨迹。

[领域函数组合](docs/domain_function_composition_v6_zh.md)：Composer 封装完整推理模式，编译类型适配并逐函数在 G 上测试，局部修复失败候选，保留有效工具。

[通用时间基础模块](docs/temporal_foundation_v6_zh.md)：系统预定义时间类和接口，模型复用并接入业务记录；Schema 与构图检查时间路径、来源和孤立节点。

[Schema 继承兼容性与函数时间检查](docs/schema_temporal_execution_v6_zh.md)：修订关系端点时保护原有参与类型，函数通过声明、数据流和执行回执落实任务时间条件。

[整题构图与空时间条件复核](docs/segmented_temporal_review_v6_zh.md)：整批共享 S/G，每题完整表文一次抽取，不自动拆段。仅结构执行错误触发最多三次修正；时间证据、身份属性、覆盖和语义质量发现保留为告警，不阻断构图、函数阶段或外层采纳。继续复用本地经验库，主模型输出预算为 150,000 token。

[需求规格、批量建模与表格抽取对照](docs/requirements_study_v6_zh.md) 从领域任务生成需求草案，检查声明的谓词路径，并对比单元格附表头与模型选列。

[从实例学习类主键](docs/key_learning_v6_zh.md) 逐轮检验候选键，在原表检查误合并与误拆分，并用进球纪录验证事件类迁移和函数回放。

[实体拆分与主键迁移](docs/identity_migration_v6_zh.md) 在副本上分配同名球场的属性和关系，验证城市消歧、教练函数与证据撤回。

[最大基数冲突诊断](docs/constraint_diagnosis_v6_zh.md) 在副本上比较错列、实体误合并和上限过强三种解释，回放历史函数并检验证据撤回。

[主体类型、多值关系与表文时间融合实验](docs/evidence_fusion_v6_zh.md) 检查局部类型推断、基数上限调整与带来源的查询，使用可选依赖 `fusion`。

[从函数依赖到表格列映射](docs/slot_binding_v6_zh.md) 使用 Schema 与历史关系证据选列，检查缺失字段下的函数复用和整表查询。

[SPIRES 本地抽取实验](docs/spires_v6_zh.md) 从 v6 Schema 或函数依赖编译 LinkML 模板，在独立环境中调用官方 OntoGPT 和本地 Ollama。候选图经过 v6 校验，实验不改写已采纳内核。

先在足球领域完善 Schema、表文构图和函数组合。见 [领域内核诊断、更新规则与离线复核](docs/domain_kernel_v6_zh.md)。跨主题 150 题暂不用于主流程验证。

## 研究审查与实验勘误

[研究审查、证据核验与配对实验](docs/research_review_v6_zh.md) 记录了 2026-12-14 的复核。旧组会第六节混用了两个内核。与保存图重放匹配的 35 轮中，只有 Q5 从答对变为弃答，未发现当轮函数被最终库删除。新实验必须使用新输出目录。

## 当前流程

每批语料联合起草 R → 一份 Schema S → OWL/HermiT 校验 → 每题完整语料一次构图并按已声明主键合成批次图 G → 基于全图联合组合并测试 F → 批内问题在同一 G、F 上执行 → 整批评分与 Judge 诊断 → 批次修订。S/F 传给下一批。冻结评测也按批次构图，期间不再生成 R 或修改 S/F。

支持类继承、等价类、等价属性、互逆关系、子属性以及部分数量/量词约束。公理推导保留来源；Schema 逻辑一致不等于抽取完整或问答正确。详见 [公理与字段说明](docs/named_axioms_v6_zh.md)。

## 目录

| 目录 | 内容 |
|---|---|
| `src/fibo_hybridqa/` | Schema、构图、执行器、模型客户端和检索模块；测试期的清单与审计模块见结构说明 |
| `src/fibo_hybridqa/_vendor/oak/` | 项目内算子、参数抽取及辅助实现，含来源哈希 |
| `prompts/function_pipeline_hybridqa_v6/` | 训练、构图、诊断与可选的领域需求提示词 |
| `scripts/` | 数据准备、训练、冻结评测、审核和报告入口；版本号保留实验演进 |
| `tests/` | 无模型单元测试，以及依赖本地数据/历史产物的集成测试 |
| `docs/` | 实现说明、实验记录与汇报；索引见 [docs/README.md](docs/README.md)，结构见 [project_structure_v6_zh.md](docs/project_structure_v6_zh.md) |
| `configs/` | 配置；默认数据路径需要按机器修改 |
| `data/`, `outputs/`, `work/` | 本地数据、产物、缓存和临时脚本，默认不上传 |

## 环境与密钥

```powershell
conda env create -f environment.yml
conda activate fibo-hybridqa
python -m pip install --no-deps -e .
Copy-Item .env.example .env
Copy-Item .env.judge.example .env.judge
```

在两个本地文件填写自己的 API Key。`.env` 是主模型，`.env.judge` 是诊断模型。当前配置示例使用 OpenCode Go；不要提交真实配置。离线测试无需填写密钥。Java 17 供 HermiT 使用；`requirements-lock.txt` 和 `conda-explicit.txt` 保留原 Windows 环境快照。

## 先做独立检查

以下检查不需要 Oak 仓库、数据集、历史 outputs 或付费模型 API：

```powershell
python -m pytest tests/test_bundled_operators.py tests/test_named_axioms_v6.py -q
```

其他部分测试依赖历史实验文件，不包含在最小检查范围中。请勿把缺少本地数据导致的错误误认为需要安装 Oak。

## 数据与运行

原始 HybridQA（含 WikiTables-WithLinks）和 TAT-QA 保持只读。通过 `configs/default.yaml` 的 `paths.hybridqa` 和 `paths.tatqa_root` 配置根目录，也可用环境变量 `HYBRIDQA_ROOT` 和 `TATQA_ROOT` 覆盖。本地历史清单保留绝对路径。

- HybridQA 准备：`scripts/prepare_hybridqa_football_v1.py` 读取 HybridQA 根目录。
- 足球样本采用35训练/15测试，准备结果位于 `outputs/hybridqa_football_35_15_v1/prepared/`；不截断原始表格，仅按表格规模筛选。`scripts/experiment_data_hybridqa_v1.py` 读取这个划分和官方评分文件。
- TAT-QA 数据使用根目录下的 `dataset_raw/`。FIBO 仅供历史工具使用。

在数据已准备好、API 配置完成后，可以在新目录做训练：

```powershell
python scripts/run_hybridqa_function_v6.py --stage train --indices 1 2 3 4 5 --output outputs/my_pilot/train
# 完整35题：省略 --indices，仍指定新的 --output。
```

独立冻结及评测入口是 `scripts/freeze_hybridqa_v6.py`、`scripts/run_hybridqa_frozen_v6.py`。执行前先看其 `--help`，并保持训练、冻结回放和测试使用同一代码/提示词版本。不要覆盖历史产物或直接拿旧成绩代表当前版本。历史结果未随本仓库自动上传。

## 复核与版本管理

远程仓库：https://github.com/jianfeng-wen/HybridQA-with-Ontology

重大修改完成后运行相关检查，检查暂存清单，再提交并推送；提交信息写清算法/框架改动。密钥、数据、缓存、私人备份和本地规划日志均忽略。上传范围与内置算子说明见 [仓库维护说明](docs/repository_maintenance_zh.md)。

详细历史实现记录见 [历史 README](docs/implementation_history.md)；其中旧阶段的“尚未实现”描述和本机绝对路径是历史记录，以本 README 和当前 v6 说明为准。
