# 当前流程与历史版本

当前 v6 采用 [领域内核联合更新](domain_kernel_v6_zh.md)。新增函数要求有证据的非空正例，旧调用随候选内核回放。下方旧版本说明仅供追溯。

2026-12-07接口配置已切换OpenCode Go：主模型`deepseek-v4.1-flash`，Judge为`qwen3.8-flash`，不回退旧API。配置及单题检查见[OpenCode Go说明](D:/研究生/知识图谱/code/FiboHybridQA/docs/opencode_go_provider_zh.md)。

最新入口为run_hybridqa_function_v6.py，由run_hybridqa_pipeline.py调用。v6修复文本单位目录、灵活需求映射和程序生成图编号，仍按执行验收F、不使用Data Cube。详见robust_graph_and_coverage_v6_zh.md。下列v5/v4说明保留为历史设计记录。

函数 grounding 现支持 specialization、adaptation 和 pipeline 三种编排模式，并允许 `entity_records`/`records` 在上游函数与下游特化算子之间传递。模式观察是非阻塞软审计，不改变函数准入。详见 `docs/function_grounding_patterns_v6_zh.md`。

最新更新：默认入口scripts/run_hybridqa_pipeline.py已转到run_hybridqa_function_v5.py。函数按执行验收进入F，不再要求独立回答整题或EM=1；辅助函数可用，Agent之后再Eval/Judge。详见同目录oak_execution_catalog_v5_zh.md。下面的v4记录保留为无Cube策略的历史说明；当前v5继续沿用这些TBox策略。

根据2026-12-05用户决定，后续默认入口为scripts/run_hybridqa_pipeline.py，实际转到run_hybridqa_function_v4.py。它使用独立v4契约与提示词，不读取qb.ttl，不生成qb:Observation、组件声明或Cube结构。历史v3源码和产物仍保留作记录。

保留需求分析R、样例仅供TBox建模、属性语义复用与equivalentProperty、增强约束、实例约束诊断，以及S/G/F支撑Agent的流程。模型按证据决定是否需要一般的观测类，不强制所有数值都采用观测模式。数值单位、币种、倍率和证据继续保存在事实unit中。

新入口：

```powershell
& D:/conda_envs/envs/fibo-hybridqa/python.exe scripts/run_hybridqa_pipeline.py --stage train
```

默认新输出目录outputs/hybridqa_football_tbox_v4_no_cube；本次没有启动训练或重写已有Schema。

新文件用途：schema_policy_v4.py是无Cube的TBox契约与去重检查；requirements_v4.py将该契约接入需求起草/修复；owl_export_v4_policy.py导出普通OWL/RDF；graph_policy_v4.py保留等价事实推导及约束诊断；source_units_hybridqa_v4.py使用v4提示词；prompts/function_pipeline_hybridqa_v4保存各阶段提示词；tests/test_no_cube_pipeline.py检查无词表依赖、无Cube输出、约束和等价属性仍可用。

字段变化：新Schema不包含qb_class、qb_role。原有semantic_role、equivalent_properties、constraints、requirements及需求覆盖字段保持此前含义。实验manifest和inference_protocol中的data_cube_enabled=false明确记录本次关闭；不再保存local_qb或其摘要。旧v3含Cube的Schema不会被静默当成v4 Schema加载，应通过新建模流程生成。

本次47项相关检查通过，包含本机HermiT检查。新增测试将qb.ttl读取设为报错后，仍能完成新契约校验、OWL/RDF导出和协议生成。没有进行新API建模或完整35/15实验。
