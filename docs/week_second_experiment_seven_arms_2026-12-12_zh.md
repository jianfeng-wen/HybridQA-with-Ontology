# 本周第 2 次实验（2026-12-12）：七臂测试期矩阵

## 1. 要回答的问题

测试期只有两个可变量：(a) Schema 是否按题做问题引导扩展并重建图；(b) 工具面是「冻结函数库」「函数库 + 算子程序」还是「仅算子程序」。再加一个没有任何 Schema/图/工具、直接把问题与语料交给模型的臂作为地板。

## 2. 设置

| 臂 | Schema | 工具 |
|---|---|---|
| `ext_both` | 按题扩展 + 重建图 | 冻结函数库 + 算子程序 |
| `ext_functions` | 按题扩展 + 重建图 | 仅冻结函数库 |
| `ext_operators` | 按题扩展 + 重建图 | 仅算子程序（隐藏函数库） |
| `frozen_both` | 冻结 base | 冻结函数库 + 算子程序 |
| `frozen_functions` | 冻结 base | 仅冻结函数库 |
| `frozen_operators` | 冻结 base | 仅算子程序 |
| `direct` | 无 | 无（整张表 + 全部正文） |

- 冻结内核：`schema 21299ae5…`、`functions 5fd1d1c2…`，来自 `outputs/schema_generalization_full35_test15_seed20261210_v1/holdout`。
- **内核漂移审计**：训练发生在 12-10/11；之后 12-12 有 14 个协议文件与 build/agent/compose/repair 提示词改动。当前运行时在训练期留下的 57 条回归探针上 **57/57 原值复现、0 差异、0 报错**（`work/verify_training_kernel.py`）。因此本轮只声明「同一冻结内核 + 当前测试期提示词」，**不声明训练协议一致**。
- 两种 Schema 条件都用当前 build 提示词重建；**补丁为空时扩展臂复用冻结臂的图**，避免同一输入被随机重建两次；邻域规划全开，每题 8 轮，3 并发。
- 直接回答臂与其余臂使用同一评分器，不给任何工具，真实答案只在评分端。

## 3. 主表（15 题）

| 臂 | EM | 答对 | F1 | 弃答 | 有答但错 | 轮次 | 请求 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `direct` | **60.00%** | **9/15** | **76.78%** | 1 | 5 | 15 | 15 |
| `ext_both` | 26.67% | 4/15 | 43.44% | 6 | 5 | 75 | 76 |
| `ext_operators` | 26.67% | 4/15 | 43.44% | 6 | 5 | 81 | 81 |
| `ext_functions` | 0.00% | 0/15 | 5.33% | 14 | 1 | 25 | 34 |
| `frozen_both` | 6.67% | 1/15 | 13.67% | 12 | 2 | 88 | 89 |
| `frozen_operators` | 13.33% | 2/15 | 23.83% | 10 | 3 | 89 | 89 |
| `frozen_functions` | 0.00% | 0/15 | 0.00% | 15 | 0 | 21 | 26 |

配对结论：Schema 扩展 +3（函数+算子）、+2（仅算子）、0（仅函数）；算子程序相对仅函数库 +4（扩展）、+1（冻结）；冻结函数库在两种 Schema 下都是 0/15。

逐题翻转举例：`ext_both` 相对 `frozen_both` 左胜 [1, 2, 10, 14]、右胜 [15]；`direct` 相对 `ext_both` 左胜 [5, 6, 9, 11, 13, 15]、右胜 [1]。

## 4. 弃答归因（105 个「臂×题」中弃答 64）

| 原因 | 数量 | 占比 | 典型 |
|---|---:|---:|---|
| 图里查不到（反复 lookup/走关系得空） | 34 | 53% | 有算子程序的臂：frozen_both 9、frozen_operators 8、ext_both 5、ext_operators 4 |
| 函数库无匹配 | 24 | 38% | 仅函数库两臂（10、11），平均 1.4 轮即弃答 |
| 契约磨合失败（连续被拒/轮次用尽） | 5 | 8% | ext_operators 2、frozen_operators 2、ext_both 1 |
| 模型判定不可答 | 1 | 1% | `direct` 的 Q7 |

图缺口扫描（扩展条件）：Q5 的 `championshipLeagueSeason`/`championshipClub`/`homeGround`、Q6 的 `teamCaptain`、Q13 的 `ClubWinnersCupTitle`、Q7 的 `nationRecordWinningClub` 全部 0 条；Q11 连实体都没抽到。**Q5、Q6、Q9、Q11、Q13 在 `direct` 臂答对**，说明语料里有答案，是图把关系丢了，不是数据不存在。只有 Q7 连 `direct` 也弃答。

## 5. 成本

主跑 479 次请求、约 2264 万输入 Token、约 89 分钟（3 并发）。Q3 的扩展补丁两次撞满 65536 输出上限，第三次用落盘的最小补丁指令恢复（`inputs/extended/003/recovery.json`），全过程记在 `cost_summary.json`。

## 6. 局限（必须写进引用时的说明）

1. 15 题为固定开发集，1 题 = 6.67 个百分点；只报计数、配对翻转与弃答/答错拆分，不宣称统计显著。
2. `direct` 臂的信息通路更强（整张表 + 全部正文，无动作约束），它不是工具对照，而是端到端方案对照；差距不能单独归因于“结构化不好”。
3. 补丁由模型生成，同一题不同批次可能给出不同扩展；Q3 的恢复属协议外补救，已逐条记录。
4. 内核为旧代码产物，不能声明训练协议一致；若要该主张需用当前代码重训 35 题并整套重跑七臂。

## 7. 复现

```powershell
# 七臂全流程（新目录，可续跑；分阶段 build/answer/direct）
python scripts/run_test_arms_v6.py --output outputs/arms7_test15_20261212_v1 --split test --stage all --workers 3
# 中文报告
python scripts/report_test_arms_v6.py --output outputs/arms7_test15_20261212_v1
# 弃答归因（本地脚本）
python work/abstention_causes.py
```

产物（本地保留，不入库）：`outputs/arms7_test15_20261212_v1/` 下的 `summary.json`、`manifest.json`、`cost_summary.json`、`inputs/{frozen,extended}/<题号>/{patch,schema,graph,build}.json`、`answers/<臂>/<题号>/{trace,result}.json` 与 `report_zh.md`。

## 8. 下一步

优先级：**修图的关系召回**（赛季→冠军、球队→队长、俱乐部→主场、国家记录→俱乐部），不要继续加 Schema 词；重训 35 题放到图召回稳定之后一次做，避免两个变量同时动。
