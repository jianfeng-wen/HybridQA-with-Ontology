# 当前模型接口：OpenCode Go

当前主流程通过`.env`读取Go的DeepSeek，Judge通过`.env.judge`读取Go的Qwen。旧配置只保留在本机`data/private`备份中，不作自动回退。密钥不写入本文或实验报告。

| 配置 | 主模型 `.env` | Judge `.env.judge` |
|---|---|---|
| `OPENAI_MODEL` | `deepseek-v4.1-flash` | `qwen3.8-flash` |
| `OPENAI_BASE_URL` | `https://opencode.ai/inference/go/openai/v1` | `https://opencode.ai/inference/go/anthropic/v1` |
| `LLM_PROTOCOL` | `openai` | `anthropic` |
| `LLM_MAX_TOKENS` | 16000 | 6000 |
| `LLM_THINKING` | `disabled` | `disabled` |
| `LLM_REQUEST_TIMEOUT_SECONDS` | 300 | 300 |

配置字段：`OPENAI_API_KEY`是本机密钥；`LLM_MAX_TOKENS`限制每次输出长度，提取槽位时程序会使用较小预算；`LLM_REQUEST_TIMEOUT_SECONDS`是Go请求的等待上限，不代表请求必定需要这么久。

`model_client_v4.py`给Go请求发送真实的`FiboHybridQA/1.0`标识，每个客户端分配稳定的会话ID。OpenAI协议下也发送关闭thinking的配置。Go的SDK内层重试关闭，连接失败由pipeline统一重试，避免重试层数叠加。其他供应商的原有传输行为保持。

旧实验输出不覆盖。切换模型或传输实现后，应另建输出目录；旧冻结实验的版本检查可能拒绝用当前代码直接续跑，这是防止混用版本。

## 单题训练测试

输出目录：`outputs/opencode_go_single_train_v1`。

运行原HybridQA足球训练集第2题，从空S/F开始，执行需求分析、起草、逻辑检查、构图、函数组合和执行验证、Agent、评分、Qwen诊断及一次联合修复。该题已经用于开发，本次是接口与流程验证，不是独立泛化实验。

首轮问答正确后，修复阶段出现三次传输错误，包含APIConnectionError和APITimeoutError。失败记录保留在`diagnostics/before_transport_timeout_fix`；延长Go等待上限并取消SDK内层重试后，用已有缓存恢复，提示词和算法未调整。最终结果见测试目录的`report_zh.md`。
