# v6系统修复：依赖、协议与验收

## 范围与开源依据

本次针对前次随机五题暴露的通用边界，不写入题号、标准答案、国家别名或年份常量到运行时规则。

| 方案 | 实际用途 |
|---|---|
| [python-dateutil](https://github.com/dateutil/dateutil) | 解析完整英文月份日期及ISO日期；不猜不完整或歧义数字日期 |
| [pycountry](https://github.com/pycountry/pycountry) | ISO国家代码/名称等价，用于明确国家类型的实体匹配；不进行模糊国家猜测 |
| [quantulum3](https://github.com/nielstron/quantulum3) | 从原文数量跨度提取数值、倍率及单位；核对数值后绑定事实单位；查询数字按原文倍率转换一次 |
| [Tenacity](https://github.com/jd/tenacity) | 有上限的指数退避，网络故障与输出验证使用独立预算 |
| [python-json-pointer](https://github.com/stefankoegl/python-json-pointer) | 按RFC6901校验审核中的真实产物路径 |
| [Pydantic AI输出验证](https://github.com/pydantic/pydantic-ai/blob/main/docs/output.md) | 参考保留被拒结构并附具体错误的重试模式；项目继续使用现有Pydantic与流式客户端 |
| [NVIDIA Auto Ontology](https://github.com/NVIDIA/auto-ontology/blob/main/docs/architecture.md) | 借鉴字段实际取值探测与确定性执行反馈；未引入其数据库/服务栈 |
| [W3C多元关系模式](https://www.w3.org/TR/swbp-n-aryRelations/) | 用事件/关联节点表示参与者、对象和时间，避免共享类别节点丢失年份归属 |

依赖通过包管理器安装，未复制第三方源码。版本已写入pyproject.toml和requirements-lock.txt。

## 实现变化

1. grounding_v6统一日期、国家代码和原文数量解析。数量事实保留原报表数值，单位与倍率独立存储；裸$保留为$，不假定具体国家货币。不凭数值相同解除未知单位。
2. 候选生成覆盖filter_categorical、lookup_entities.property_filters和按类型限定的name_query；日期字段也适用。保留完整候选大小上限、声明enum交集、原文证据与歧义拒绝策略。
3. program_contract_v6在模型响应校验时检查实体集合、记录、ID列表与标量输出的边界，具体指出应补哪种真实算子；不默默把ID当实体或选取第一项。
4. 空列表是合法执行观察；FunctionTest.expectation明确executes/empty/nonempty。负例不会因空结果误判为类型错误；Agent不得将空观察提交为有证据的最终答案。查询派生的作答函数会补实际arguments=null测试。
5. 重试把previous_invalid_response与validation_feedback一起返回模型。网络重试使用Tenacity，与三次输出验证分开；本机配置每次请求最多6次传输尝试，退避1/2/4/8/16秒，默认配置仍可设为3。SDK额外重试关闭。
6. Judge仅接收Schema、Graph、Functions、trajectory和官方evaluation，另附合同元数据；原始source、training_reference及需求全文不送Judge。证据引文在本地以原始材料逐字校验。execution_refs使用引用键及JSON Pointer索引，不重复发送整图/测试/步骤；已入库与候选定义去重。动态Pydantic输出协议将引用限制为实际存在的地址。Judge中的未知算子标记为不可执行建议，Repair产出的实际函数仍须严格通过DSL检查。
7. relation_scope_v6检测共享节点上多参与者、多时间值且被答案路径投影的归属冲突。Judge必须把这种路径诊断为阻塞，不能只建议flatten。新提示要求从Schema阶段表示关系事件，身份包含参与者与时间/范围。
8. 修复可配置1至5次，默认仍1；每次额外修复保存到repairs/NNN，以真实采纳状态和最新诊断驱动下一次。新验证采用最多3次，不覆盖较早尝试，不按gold/EM决定函数入库。
9. 应用级LLM_HTTP_PROXY可指定本机HTTP代理，未改系统代理。实际验证期间出现过TLS EOF，显式代理也不能保证消除外部故障；超限仍报传输失败，不把它计为QA错误。
10. Schema未变且没有构图修复要求时，保留已采纳的G和单位上下文；需要重构时将前一版G送入修复。防止后续仅修函数的一轮覆盖已补齐的正文事实。
11. 重构后的显式测试ID，仅在类型、规范化标签、原始证据来源均一致且唯一时迁移；歧义时拒绝。迁移记录单独保存，不改写函数体选择器。类型化数字答案列表规范序列化，2015.0输出为2015；字符串原文不变，官方评分器不变。
12. 连续三次无成功执行的Agent动作会停止并保留诊断；成功执行后重置计数。查询实体的原始名称建议经过槽位证据校验后使用解析出的真实ID，不把名称直接当ID执行。

## 验收口径

所有历史题目JSON哈希均保持不变。保存产物回放、局部库验证、从空Schema训练的成绩严格分开。

- 第18题：模型根据类型错误修改历史候选程序，真实query绑定、正负测试和Agent返回England，官方EM/F1=1。
- 第19题：历史Schema/函数不改，正文数量单位重新解析绑定，真实query将收入倍率规范到基准量，Agent返回1257，官方EM/F1=1。
- 第35题：历史Schema/函数/修复后图不改，真实query的国家约束通过类型限定的候选及ISO别名解析，Agent返回Tulsa Roughnecks，官方EM/F1=1。
- 第24题：旧图存在参与者/年份关联缺失，必须从空Schema重新训练构图，不能用标准答案补图。该项从空S/F重新执行完整闭环，初答弃答，经过2次修复返回2015，官方EM/F1=1，最终Judge为no_blocking_fault。2015来自原始澳大利亚段落，不来自gold。

前三项属于已保存产物的实际执行验收，不冒充新的五题训练准确率。最新验收输出目录outputs/systematic_repair_acceptance_v5；第24题最终结论以该目录完整result与review_stop为准。

在同一份第24题保存产物上，Judge基础payload JSON由399998字符降至148398字符，减少62.9%；该测量不含后续增加的动态输出协议，仅用于说明去重效果，不是完整请求token数或耗时的保证。

## 最终检查与限制

154项相关检查通过，pip check通过。第27题原函数在原图上离线重执行，仍返回Petaling Jaya Stadium。第24题最终验收v5复用了v4的模型响应缓存，重新执行本地校验、构图处理、函数、Agent轨迹和官方评分；v4包含本次真实模型修复与复审。没有复制历史成绩，没有运行新一轮完整五题共享训练，因此不能报告新的五题训练准确率或泛化准确率。当前无实验后台进程。

关键模块：grounding_v6.py（通用值解析）、program_contract_v6.py（函数类型检查）、test_bindings_v6.py（测试ID迁移）、relation_scope_v6.py（关系限定值诊断）、review_packet_v6.py与ontology_evaluation_v6.py（审核边界与引用校验）、run_hybridqa_function_v6.py（保留状态、多轮修复及复审）。
