# Oak 对齐 v7

v7 是可选启用、可回退的实现。v6 的 `BUILD_MODE=single` 和
`FUNCTION_REGISTRY_MODE=v6` 仍可复现旧行为。

## 分块构图

```dotenv
BUILD_MODE=chunked
BUILD_CHUNK_ROWS=3
BUILD_CHUNK_MAX_CHARS=8000
BUILD_PASSAGE_MAX_CHARS=6000
BUILD_CHUNK_OVERLAP=256
```

一次 source 只生成一次全局 unit catalog。表格按 header+数据行分块，元数据和
linked passage 分别分块；长 passage 在句界附近切分并保留 overlap。每个块独立
调用 Build，随后按实体 ID 和事实 ID 做确定性合并。

`graph.json` 中新增：

- `chunking`：块 ID、窗口、字符数、请求键和 source coverage；
- `merge_ledger`：实体/事实来自哪些块，以及未静默覆盖的冲突；
- `chunk_audit`：逐行的 entity/fact/issue/unmapped 状态，逐段引用状态，
  chunk-local evidence 边界和 merge provenance 检查。

`chunk_audit.coverage_complete=false` 表示有行或段落既未被引用，也没有明确
记录 issue。这不会被包装成语义完整。

确定性 merge 还处理三类跨 chunk 问题：

- 同 class、同规范标签、同 wiki URI 的实体合并，并同步重写事实主语/宾语；
- 实体标签与 Schema 单字段 string primary key 对齐时，物化 source-backed
  主键 data fact；
- 声明了 country 类数据属性时，仅从与实体相关且唯一出现国家的原文中物化
  country fact。

实体候选生成和合并决策在 `entity_resolution_v7.py` 中独立完成。只有同
class 且同 wiki URI、或同 class 且同 Schema primary key 的候选会自动合并；
词面相似、别名重叠、缩写和共享关系邻居只输出 `unknown` 候选，不直接改变图。
`entity_pair_verifier_v7.py` 会按预算对 unknown 候选做 pairwise LLM 验证，
强标识符和冲突规则不会调用模型。
详见 `docs/entity_resolution_v7_zh.md`。

v7 chunk validator 会显式拒绝 object property 被写成 data fact，或 data
property 被写成 object fact，并把应使用的目标 class/relation 反馈给模型重试。

## 函数目录

默认 `FUNCTION_REGISTRY_MODE=current_graph`。每个新 Gt 都会用已有可重绑定测试
重执行整个保留目录：

- 不可执行函数仍保留为历史定义，不从目录删除；
- Agent 只收到当前图执行成功的子集；
- 每次执行保存定义哈希、参数重绑定记录、结果摘要和当前图哈希；
- 该检查不使用 gold、EM 或 F1。

最终 `function_registry_final.json` 只接受与最终函数定义哈希完全一致的最近一次
成功执行凭据。

每轮训练会保留初轮和最终候选轮的全部通过绑定测试，而不是只保存最后一轮。
旧产物可用 `scripts/backfill_function_probes_v7.py` 从不可变
`function_tests.json` 与配对 graph 回填测试凭据。

## 冻结门禁

`freeze_gate_v7.py` 分开输出：

- `diagnostic_ready`：训练完成，可做错误分析；
- `formal_freeze_ready`：还要求静态合同、当前图执行凭据、无 blocking
  executor、chunk merge 审计、HermiT、round audit 和训练自身
  `freeze_ready=true` 全部通过。

冻结执行器只接受 `formal_freeze_ready=true`。诊断完整性不再被当作正式冻结。

## 零模型预检

```powershell
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts\probe_chunked_build_v7.py
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts\probe_function_registry_v7.py
```

第一条验证 35+15 的 cell/passage 覆盖与块大小；第二条在已保存训练图上重执行
函数目录，不调用模型，也不使用 gold。

固定 S/F 的诊断试跑入口：

```powershell
D:\conda_envs\envs\fibo-hybridqa\python.exe scripts\run_chunked_build_pilot_v7.py
```
