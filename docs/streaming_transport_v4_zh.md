# 流式传输（2026-12-09）

v6使用的model_client_v4.ModelClient现默认通过SSE接收两种API，complete仍返回完整text/usage/finish_reason三元组，调用端JSON校验、函数准入和评分不变。

- OpenAI协议：stream=true、stream_options.include_usage=true，累积文本delta，要求finish_reason、有效prompt/completion用量和[DONE]。推理delta不混入JSON。
- Anthropic协议：stream=true，按content block累积文本；合并message_start与message_delta的累计usage（不重复相加），要求message_start、stop_reason、最终usage及message_stop；end_turn映射stop。ping/thinking/signature不作为输出JSON。
- SSE按事件帧而非TCP分片处理，支持中文跨字节边界；响应上下文负责关闭连接。HTTP 200内error、缺少结束/用量、帧不完整均抛ModelStreamError（httpx.RemoteProtocolError子类），进入已有有限传输重试，半截文本不会成为有效成功缓存或QA评分结果。
- 正常结束但finish_reason=length/max_tokens仍交给原ModelOutputTruncatedError保护，记录失败且不评分。
- 保留主/Judge预算、Go User-Agent、稳定会话头和thinking参数；未变更全局代理或密钥。旧backend.py保持原样，旧代码入口不因此批量迁移。

离线22项传输/预算/后台兼容测试、38项需求/目录/公理/回放回归通过。真实主/Judge小JSON响应均通过，分别约3.7/3秒；这仅验证短请求的流式协议，长请求稳定性仍由两题试跑观察。

两题流式试跑新目录outputs/prompt_v6_cleanup_smoke_q01_q02_v2_stream，从第1题空S/F开始；不恢复旧非流式pilot或旧35题实验。请求阶段哈希按read_text规范化换行，修复旧日志误标runtime_slots的问题。日志为stdout.log/stderr.log、request_events.jsonl和transport_diagnostics.jsonl；run_state.json为阶段状态。完成后自动生成pilot_results.json/report_zh.md。
