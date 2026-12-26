# 项目结构（v6 当前版本）

面向接手的人：说明现在哪些目录/模块/脚本是"当前有效"的，它们怎么串起来，产物放在哪，哪些是历史演进留下的。

> 历史说明见 [implementation_history.md](implementation_history.md)；维护规则见 [repository_maintenance_zh.md](repository_maintenance_zh.md)。本页只描述当前 v6 的结构。

## 领域内核

通用时间接口由 `temporal_foundation_v6.py` 预定义，负责可信模块定义、Schema 接入检查和图中时间连接校验；`temporal_profile_v6.py` 提供共享提示及时间值格式检查。新批次加载固定模块，领域模型生成可限定时间的业务记录子类。见[实现与小样例](temporal_foundation_v6_zh.md)。

`schema_compatibility_v6.py` 检查端点和继承层次修订能否继续接受旧类型；`temporal_function_contract_v6.py` 从任务提取时间条件，核对函数数据流及执行回执。见[兼容性与执行检查](schema_temporal_execution_v6_zh.md)。

`segmented_graph_v6.py` 的正式入口按每题完整语料一次构图，`graph_build_review_v6.py` 检查原始端点类型和实例图，反馈具体错误并在最多三次生成内修正，同时维护本地通用经验库；`model_client_v4.py` 保留流式重复检测。旧分段工具仅用于历史回归。见[构图验收与经验复用](segmented_temporal_review_v6_zh.md)。

[足球领域诊断与更新规则](domain_kernel_v6_zh.md) 说明 v6 的新流程。包内 `domain_kernel_v6.py` 管理抽样、签名保护和 S/F 联合更新，`domain_graph_v6.py` 检查列角色、引用、表文连接和 SHACL 约束，`domain_probes_v6.py` 从图内取值测试函数。离线入口为 `scripts/audit_domain_kernel_v6.py`。

足球领域按行抽取和证据复核见 `football_paths_v6.py`。使用 `scripts/replay_football_paths_v6.py` 在固定历史训练图的副本上检查主场、效力和赞助关系及相应函数调用。

## 一、目录职责

| 目录 | 职责 | 是否入库 |
|---|---|---|
| `src/fibo_hybridqa/` | 核心库：Schema 补丁、构图、Agent、审计、评测 | 是 |
| `src/fibo_hybridqa/_vendor/oak/` | 项目内置的算子实现（不依赖外部 Oak 仓库） | 是 |
| `scripts/` | 入口脚本：数据准备、训练、冻结、测试、审计、报告 | 是 |
| `prompts/` | 提示词，按流程分组（当前组为 `function_pipeline_hybridqa_v6/`） | 是 |
| `tests/` | 单元测试 + 依赖本地数据的集成测试 | 是 |
| `docs/` | 说明、实验记录、汇报材料（索引见 [README.md](README.md)） | 是 |
| `configs/` | 配置；数据路径需按机器修改 | 是 |
| `data/` | 原始数据（只读，不入库） | 否 |
| `outputs/` | 训练/测试产物与缓存（本地保留） | 否 |
| `work/` | 临时脚本与本地笔记（本地保留） | 否 |

## 二、四条链路

### 1. 数据准备（一次性）

```
原始 HybridQA + WikiTables-WithLinks
  → scripts/prepare_hybridqa_football_v1.py
  → outputs/hybridqa_football_35_15_v1/prepared/
       ├─ selection_manifest.json   固定划分、配额、页级不交叉、原始文件哈希
       ├─ train/{sources,questions,gold}.jsonl
       └─ test/{sources,questions,gold}.jsonl
```

读取入口：`scripts/experiment_data_hybridqa_v1.py`（`load_inputs`、`role_environment`、`model_roles`）。

### 2. 训练（按批次更新）

主入口默认使用批次控制器，批大小由 `--batch-size` 指定，默认 7。每批只起草一份 R、一次 Schema 提案，基于合图联合生成 F。旧两级需求与逐题训练通过 `--legacy-sequential` 保留，不能与新分数混用。详见[批次流程](batch_pipeline_v6_zh.md)。

```
对每批训练语料：
  联合需求 → Schema 补丁 → OWL 校验 → 分块抽取并合图 → 全图函数库 → 批内试运行 → 批次 Judge → 修复
  采纳后的 Schema/函数库传给下一批
```

| 环节 | 模块/脚本 |
|---|---|
| 训练主循环 | `scripts/run_hybridqa_function_v6.py` CLI 路由到 `scripts/run_batch_hybridqa_v6.py` |
| 批次需求与 Schema | `batch_requirements_v6.py` |
| 补丁与校验 | `sequential_schema_v4.py`（`patch_schema`）、`schema_policy_v6.py` |
| 构图 | `source_units_hybridqa_v6.py` 分块抽取，`batch_graph_v6.py` 合图 |
| 批次 Judge/修复 | `scripts/run_batch_hybridqa_v6.py` |
| 入口 | `scripts/run_schema_generalization_v6.py`（训练 + 冻结评测一步完成） |

### 3. 冻结

```
train/schema_final.json + functions_final.json
  → holdout/schema_frozen.json + functions_frozen.json + manifest.json（含摘要与协议哈希）
```

入口：`scripts/freeze_hybridqa_v6.py`；独立评测：`scripts/run_hybridqa_frozen_v6.py`。

### 4. 测试（每题独立）

```
补 Schema（可选）→ 构图 → 审计（可选）→ Agent 作答 → 评分
```

| 入口 | 用途 |
|---|---|
| `scripts/run_event_overlay_v6.py` | 官方逐题扩展流程（无列清单） |
| `scripts/run_overlay_ledger_v6.py` | 同一流程 + 列清单/字面值清单 + 构图后审计 + 一次回补 |
| `scripts/run_test_arms_v6.py` | 七臂矩阵；`--ledger` 让扩展臂走清单流程，`--holdout` 指向另一个冻结内核 |
| `scripts/report_test_arms_v6.py` | 由产物生成中文报告 `report_zh.md` |

## 三、当前核心模块（src/fibo_hybridqa）

| 分组 | 模块 |
|---|---|
| 需求与补丁 | `requirements_v6`、`schema_policy_v6`、`schema_coverage_gate_v6`、`column_ledger_v6`、`column_ledger_patch_v6`、`schema_invariants_v6` |
| 构图 | `source_units_hybridqa_v6`、`graph_policy_v6`、`graph_identity_v6`、`graph_quality_v6`、`event_scope_v6`、`relation_scope_v6` |
| Agent 与工具 | `paper_function_agent_v6`、`oak_runtime_v6`、`function_calls_v6`、`program_contract_v6`、`neighborhood_v6` |
| 审计与诊断 | `extraction_coverage_v6`、`source_fact_audit_v6`、`ontology_evaluation_v6`、`function_failure_diagnosis_v6` |
| 评测与报告 | `metric_scope_v6`、`coverage_policy_v6`、`output_policy_v6`、`review_packet_v6` |
| 通用基础 | `sequential_schema_v4`（模型调用、摘要、缓存、补丁基础设施） |

## 四、产物目录约定

```
outputs/<实验名>/
├─ manifest.json          划分、题号、内核摘要、提示词/runner 摘要、协议说明
├─ summary.json           逐题结果 + 汇总（EM/F1/弃答/成本）
├─ costs.json             分阶段调用与 token 统计
├─ plan.json              运行计划（部分脚本）
├─ report_zh.md           中文报告（report_test_arms_v6 生成）
├─ train/                 训练产物（questions/NNN/ 下含 schema/functions/graph/diagnosis）
├─ holdout/               冻结内核与冻结评测结果
├─ inputs/<条件>/NNN/     构图输入（schema.json、graph.json、build.json、ledger.json、coverage.json）
└─ answers/<臂>/NNN/      作答轨迹（trace.json、result.json）
```

约定：

- **一次实验一个目录**，不覆盖历史；
- 目录名带日期与序号，例如 `arms7_ledger15_20261212_v2`；
- 失败也留痕：`build_error_<题号>.json`、`error.json`、`attempts.json`。

## 五、协议与可复现

| 记录 | 位置 |
|---|---|
| 划分与原始哈希 | `prepared/selection_manifest.json` |
| 内核摘要 | `holdout/manifest.json`（`schema_sha256`、`functions_sha256`） |
| 提示词与 runner 摘要 | 各实验 `manifest.json`（`prompt_sha256`、`runner_sha256`、`protocol`） |
| 结构说明与字段 | `docs/build_contract_v6_zh.md`、`docs/current_pipeline_zh.md`、`docs/named_axioms_v6_zh.md` |

## 六、历史代码怎么区分

- v6 仍调用部分早期模块。例如数据准备使用 `prepare_hybridqa_football_v1.py`，训练协议还记录 `sequential_schema_v4.py` 等文件的摘要。应按入口调用和协议依赖判断用途。
- 测试期新增的清单相关模块只有 `column_ledger_v6`、`column_ledger_patch_v6`、`schema_invariants_v6`、`extraction_coverage_v6` 这几个，其余 v6 模块在训练和测试中都在用；
- 已移除部分早期 TAT-QA、FIBO 和旧版流水线实现。用 `python -m fibo_hybridqa` 查看当前入口，用 `python -m pytest tests -q` 验证当前测试，避免收集 outputs 下的历史副本。

## 七、本地-only 内容

`outputs/`、`work/`、`data/`、`.env*`、`CURRENT_HANDOFF.md` 均不入库；接手时先按 [README](../README.md) 配置环境与密钥，再看 `docs/` 下的实验记录。
