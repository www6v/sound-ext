# 02 · 百炼 Token Plan 端点、模型 ID 与 thinking

## 端点信息

| 项 | 值 |
|----|-----|
| Base URL | `https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic` |
| 协议 | **Anthropic 兼容**（不是 OpenAI 兼容） |
| Key 形态 | `sk-sp-` 开头，必须与上面这个地址配套 |

Key 校验本身是好的：错误 key 会返回 `401 InvalidApiKey`。

## 坑 1：模型 ID 不是 `claude-*`

这是最容易踩的一个。填 `claude-sonnet-4-5` / `claude-opus-4-5` 这类"看起来最合理"的
Claude 模型名，会被网关直接拒绝：

```
400 InvalidParameter: Model not exist.
```

**这个端点要填阿里自己的模型 ID**，实测可用：

| 模型 ID | 说明 |
|---------|------|
| `qwen3.8-flash` | 快，语音场景推荐（本方案默认） |
| `qwen3.8-max` | 更强，更慢 |
| `qwen3.6-flash` | 可用 |
| `qwen4-max` | 可用 |
| `auto` | 可用，由网关挑 |

## 坑 2：thinking 必须关掉

这些模型**默认返回 `thinking` 块**（且 `signature` 为空）。语音助手是要把回复朗读出来的，
不关掉会有两个问题：

1. 思考内容混进要 TTS 的文本里；
2. 回传带空 `signature` 的 thinking 块（实测网关不报错，但没必要）。

正确写法（`deploy/voice_assistant.py` 里已处理）：

```python
AnthropicLLMService(
    api_key=settings.llm_api_key,
    base_url=settings.llm_base_url,      # 由 AsyncAnthropic(base_url=...) 承载
    model=settings.llm_model,
    thinking=AnthropicLLMService.ThinkingConfig(type="disabled"),
)
```

## 坑 3：thinking 传 dict 会崩

```python
thinking={"type": "disabled"}   # ✗ AttributeError: 'dict' object has no attribute 'model_dump'
```

必须用它自己的模型类 `ThinkingConfig`，SDK 内部会对它调 `model_dump()`。

## 配置在哪

全部在 `deploy/local.config`：

```ini
LLM_API_KEY=sk-sp-...
LLM_BASE_URL=https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic
LLM_MODEL=qwen3.8-flash
LLM_MAX_TOKENS=400
```

`LLM_MAX_TOKENS=400` 对语音回答足够，开太大只会让首字节更慢。

## 快速自检

```bash
cd sound-ext/pipecat/deploy
.venv/bin/python - <<'PY'
import os
from dotenv import load_dotenv
load_dotenv("local.config")
import anthropic
c = anthropic.Anthropic(api_key=os.environ["LLM_API_KEY"], base_url=os.environ["LLM_BASE_URL"])
r = c.messages.create(model=os.environ["LLM_MODEL"], max_tokens=32,
                      messages=[{"role": "user", "content": "用一句话打招呼"}],
                      thinking={"type": "disabled"})   # 原始 SDK 收 dict；pipecat 的 AnthropicLLMService 不收
print(r.content)
PY
```

返回中文短句即正常；报 `Model not exist` 就是模型 ID 用错了。