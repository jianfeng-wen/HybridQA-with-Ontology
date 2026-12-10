# 标准答案辅助诊断、Schema驱动构图与冻结留出评估

本版本按用户要求改变训练策略，属于OaK的参考答案辅助诊断变体，不宣称与论文Judge接口完全一致。历史实验产物不改写。

## 训练边界

训练Judge新增training_reference，结合实际答案、官方分数及执行轨迹区分多答、漏答、别名、答案跨度、约束遗漏及标注/语料疑点。参考答案不是原始事实证据，不允许用其补实体、关系或函数常量。

task_assessment分别记录schema_expressivity、build_fidelity、function_constraint_use：Schema能否表达事实及其参与者、时间/范围限定；Build是否依Schema覆盖来源、正确关联身份并保留冲突；函数是否使用全部问题约束。图的construction_quality保留规模、引用来源数量、隔离事实及绑定异常；这些计数不是语义完整率，不把“JSON合法/有引用”当作建图成功。

Repair的正式输出只含schema_patch、function_patch、requirement_coverage。graph_feedback已从严格输出模型删除，不是改成空列表或隐藏字段。Schema足够但Build漏抽时应报告通用构图问题，而不是生成某题的实例补丁。标准答案不直接交给Repair；它可能通过Judge诊断了解答案差异，但所有修改仍受原文证据、类型及函数契约校验。

Build及单位识别请求只包含原始source、当前schema及来源单位绑定，不传问题、标准答案、上一版图或定向事实反馈。原先Build内的“带旧图按缺失项补齐”循环也已移除；模型格式/类型验证仍有有界重试，不能按标准答案修图。函数修复后也从源材料重新构图，旧图仅用于显式测试ID的身份迁移核验，不送给Build或复用为评估图。

## 冻结泛化验证

新增scripts/run_schema_generalization_v6.py统一入口：预先声明训练题与留出题，API调用之前检查题目索引及来源Wikipedia页隔离；执行新策略训练；冻结最终S/F；用留出题的原始语料重新构图作答。

scripts/evaluate_schema_generalization_v6.py也可单独评估已经完成的新策略训练。检查累计继承的训练题，拒绝同题及同来源页留出样本；记录S/F哈希、训练清单、实现协议及评估入口哈希，运行前后检查冻结状态。作答worker不接收gold，禁用Judge及Repair，参考答案仅由父进程评分。每题图从零生成，没有训练实例图导入。

“留出”只保证未参与该次训练/修复，不能声称公共基准或此前已经评估过的dev15全球未见。要求真正新来源时，应先准备并固定新的数据划分；不能事后根据分数换题。

```powershell
python scripts/run_schema_generalization_v6.py --output outputs/schema_generalization_new --train-indices <训练题号> --holdout-indices <留出题号> --repair-budget 3
```

两个题集均由调用者预先指定，同一来源页的多题也被视为重叠。输出train与holdout分开，holdout内保存schema_frozen.json、functions_frozen.json、每题新图/答案及独立EM/F1。不重新计入训练分数，不以训练题补洞成绩冒充泛化。

## 核验

检查覆盖：训练Judge确实收到参考答案、参考答案不是source evidence；严格Repair拒绝graph_feedback；Build请求键不含旧图/问题/gold/定向反馈；纯函数修复也重构图；留出题与语料隔离；冻结worker无gold、训练S/F不变及断点结果汇总。新入口尚未启动付费训练或生成新的泛化成绩，效果需由后续新实验验证。
