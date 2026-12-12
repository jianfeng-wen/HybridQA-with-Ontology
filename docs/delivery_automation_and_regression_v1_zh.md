# 能力落地：自动排错、默认拆分与 P0 回归门禁

## 自动排错辅助

新增 `function_failure_diagnosis_v6`。函数执行失败时输出：

- 失败段：`records_helper`、`downstream` 或普通 `pipeline`；
- 失败 `function_id` 和 `step_id`；
- 具体算子；
- 错误类型和错误消息；
- 已完成 trace；
- 函数搜索空间与已检查步骤数；
- 针对该段的下一步检查建议。

Agent 执行失败事件现在包含 `failure_diagnosis`，无需再从整条 trace 人工定位。

命令行入口：

```powershell
python scripts/diagnose_function_failure_v1.py `
  --schema path/to/schema.json `
  --graph path/to/graph.json `
  --functions path/to/functions.json `
  --entry-id function_id `
  --arguments '{"parameter":"value"}'
```

如果已知 helper/downstream：

```powershell
python scripts/diagnose_function_failure_v1.py `
  --schema path/to/schema.json `
  --graph path/to/graph.json `
  --functions path/to/functions.json `
  --entry-id records_helper `
  --helper-id records_helper `
  --downstream-id downstream `
  --arguments '{"parameter":"value"}'
```

工具会先执行 helper；helper 失败时直接定位 records 段，helper 成功后才执行 downstream。

## 默认自动拆分入库

`run_hybridqa_function_v6` 在函数通过首次执行测试和目录准入后，自动调用
`auto_decomposition_catalog_v6`：

1. 只处理至少 4 步的长函数；
2. 使用已通过的测试参数搜索 records 边界；
3. 生成 helper 与 downstream；
4. 重新执行两段测试并检查函数级等价；
5. helper/downstream 都准入时才替换原函数；
6. 任何一步不通过则保留原 pipeline。

每次结果写入 `auto_decomposition.json`，其中记录：

- `decomposed` 或 `retained_pipeline`；
- 拆分边界、helper/downstream ID；
- 原函数步数、拆分后最大步数；
- grounding pattern；
- 保留原因或准入错误。

流程不使用 Gold、参考答案或 EM/F1。

## Agent 已有结果复用

Agent 对已成功执行的 `(function_id, arguments)` 建立签名索引。再次提交完全相同的成功调用
会被 `REUSE_EXISTING_RESULT` 拒绝，并返回已有 result ID。Prompt 同步要求先检查已有
results，通过 `$result` 绑定 records，而不是重复查询相同实体集合。

## P0 v3 回归门禁

完整本地门禁：

```powershell
python scripts/run_p0_regression_gate_v1.py
```

检查：

- Build A/B snapshot ID 和 graph 文件绑定；
- 18 题 A/B critical 0、路径 10/10；
- quarantine 不超过冻结上限；
- Agent 受控 11 题指标；
- 57 个故障注入比较的工程收益下限；
- Q3 歧义 smoke 两臂仍拒答；
- Q3/Q13 档案和统计口径。

`--contract-only` 可在没有本地 `outputs/` 的环境验证冻结契约和全部单元测试。

本地仓库通过 `.githooks/pre-commit` 在每次提交前运行完整 `tests/` 和 full P0 gate。
`core.hooksPath` 指向 `.githooks`。当前 GitHub OAuth App 没有 `workflow` scope，因此
没有提交远端 Actions 文件；远端 CI 接入需由有 workflow 权限的凭据完成。

## 当前边界

- 自动拆分只做一层 records 边界，不进行递归拆分；
- 故障定位是程序化算子定位，不宣称等同人工调试秒数；
- 跨题共享图谱与开发模式成本代理见 `docs/shared_domain_reuse_23_zh.md`；
- Compose 主流程没有改动，仍不进入两阶段生成。
