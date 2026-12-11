# 第二轮 Build 硬化结果

## 修复范围

1. `datatype=date` 的原文日期使用 dateutil 转 ISO。
2. 证据仅允许修复标点相邻空白，并回写为原文中真实存在的逐字子串。
3. 关联参与者缺失时，如果 covered association path 仍至少有一个完整实例，则降级为 warning；
   路径完全不可用仍保持 critical。

## Q24

旧响应零模型重放：

```text
日期规范化：7
证据空白无损修复：4
剩余 quarantine：1（COMP_ASIANCUP 缺失）
critical：0
warning：1
路径探针：1/1
```

缺失的 `COMP_ASIANCUP` 仍被保留为 warning，没有被伪造为实体。

## 控制题

控制题：1、3、14、23、34。全部保持：

```text
critical = 0
路径探针通过
没有新增 quarantine
```

## 12 题全量零模型重放

使用同一批已保存 Build 响应重新执行硬化后处理：

```text
Build 完成：12/12
保留 item：2226
quarantine：1
隔离率：0.045%
critical：0/12
路径探针：9/9
关联实例：156/157 完整
```

唯一 quarantine 是 Q24 的缺失 TournamentEdition 引用，已按 warning 处理。建图 critical
门禁已在本批次清零。

产物：

- `outputs/build_hardening_q24_replay_20261212_v1`
- `outputs/build_hardening_controls_20261212_v1`
- `outputs/build_generalization_12_hardened_20261212_v1`
