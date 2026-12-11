# Q13/Q17 建图复测与 Q13 源事实审计

## 实验边界

- 复用旧实验保存的 Schema、Source Units 和最终函数库。
- 只重新执行 Build 和 Agent；不执行 Draft、Compose、Repair 或 Judge。
- Build 输入仍只有原始表文、Schema、来源单位和单位绑定。
- 所有输出写入新目录，不覆盖原三题实验。

## Q13

当前 Build 结果：

```text
41 entities / 42 object facts / 45 data facts
quarantined: 0
binding critical: 0
ClubPayRecord entities: 0
pay facts/relations: 0
player_of_pay_record_club: empty
```

Agent 在新图上继续拒答，EM/F1 均为 0。这个结果与图谱一致，没有重新出现早期“通过自由
club_name 参数猜 Manchester United”的伪作答。

源事实审计：

```text
缺失 required terms：
- average first-team pay
- £10m
- $13.8m
- first sports team

存在的 related terms：
- highest-earning
- revenue
- valuable football brand
```

分类为 `semantic_mismatch`：当前语料有收入、估值和最高收入等相关财务事实，但没有
“平均一线队薪资超过 £10m/$13.8m”的必要事实。因此不能把它判定为数值抽取遗漏，也不能
用 revenue/value 替换平均薪资。

建议下一步是核查原始数据集的历史页面、链接版本或上下文准备流程，确认该事实是否在数据
准备时丢失；在必要事实重新进入当前 source 之前，不应继续为 Q13 特化数值抽取器。

### 原始数据链路核查

继续上溯后确认：

```text
HybridQA/released_data/train.json
- 原始问题存在
- answer=Lionel Messi
- 只有 table_id，不携带链接正文

train.traced.json
- 弱监督节点指向 FC Barcelona
- README 明确说明 traced answer node 是近似标签，不是来源证据

WikiTables-WithLinks/request_tok/UEFA_Champions_League_1.json
- 25 个链接段落
- 必需事实命中 0
- FC Barcelona 段落只有 revenue/value 等相近事实

prepared/train/sources.jsonl
- 25 个链接段落与 request_tok 逐字一致
- missing=0, changed=0, extra=0
```

最终分类为：

```text
corpus_unsupported_in_released_package
```

即原始问题存在，但当前正式发布包的链接正文不支持该事实；我们的页面准备、切片和上下文
组装没有丢失任何已发布链接段落。除非提供历史 Wikipedia 快照或其他证据包，否则 Q13
应标记为当前发布不受支持，停止继续优化数值抽取。

## Q17

第一次使用扩展后的 Build 时，图结构和绑定均通过，但发现名称事实回归：

```text
旧 clubName: Al Shat ( R ), Al Tirsana ( R )
首次新图: Aschat Sports Club, Al Tarsana Sports, Social & Cultural Club
```

原因是链接文章中的完整名称覆盖了表格 `clubName` 原值。Build 契约已收窄为：

> 主键或名称属性来自表格列时，属性事实必须保留选中单元格原值；文章全称只能进入
> entity.label 或单独声明的完整名称属性。

修正后重新 Build：

```text
26 entities / 16 object facts / 38 data facts
quarantined: 0
binding critical: 0
Agent: Al Shat ( R ), Al Tirsana ( R )
EM 0 / F1 0.5
```

没有修改 Q17 函数。名称恢复来自 Build 契约修正。

## 结论

1. Q21 的关联类修复没有引入 Q13/Q17 的 binding 或 quarantine 回归。
2. Q17 的图绑定通过，但暴露出“表格主键 vs 文章全称”的 Build 名称契约歧义，现已修复并复测。
3. Q13 是当前 source 缺少必要事实，不是抽取遗漏。下一阶段应先检查数据准备和来源完整性。
4. Compose/grounding 模式优化继续保持暂停，直到 Build 和 source 可用性稳定。

## 产物

- `outputs/relation_binding_q13_q17_build_20261212_v1`
- `outputs/relation_binding_q17_build_v2_20261212_v1`
- `outputs/q13_source_fact_audit_20261212_v1`
