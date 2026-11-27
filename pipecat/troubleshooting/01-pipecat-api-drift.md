# 01 · 旧版脚本 API 与 pipecat 1.17.0 的差异

## 现象

`deploy/` 下原有的启动脚本（以及早期的 `web/server*.py`）是对着**旧版 pipecat** 写的，
在 pipecat 1.17.0 上跑会直接失败：构造参数被当成未知 kwargs、字段不存在、
或者服务类已经改名/删掉。

典型报错：

```
TypeError: __init__() got an unexpected keyword argument 'sample_rate'
ImportError: cannot import name 'QwenLLMService'
AttributeError: 'dict' object has no attribute 'model_dump'
```

## 差异对照（旧 → 1.17.0 正确写法）

| 旧写法 | 1.17.0 正确写法 | 后果 |
|--------|-----------------|------|
| `FunASRSTTService(model=..., language=...)` | `FunASRSTTService(settings=FunASRSTTService.Settings(model=..., language=...))` | 参数不再走扁平 kwargs，必须进 `Settings` |
| `LocalAudioTransportParams(sample_rate=16000)` | `LocalAudioTransportParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000)` | 没有 `sample_rate` 这个字段，输入输出要分开设 |
| `QwenLLMService(base_url=..., api_key=...)` | `AnthropicLLMService(...)` + `AsyncAnthropic(base_url=...)` | 本方案给的是 **Anthropic 兼容**端点，不是 OpenAI 兼容 |
| `enable_metrics=False` | 保留，另在 `PipelineParams` 里给 `audio_in/out_sample_rate` | 采样率要显式对齐，否则重采样链出错 |
| `thinking={"type": "disabled"}` | `AnthropicLLMService.ThinkingConfig(type="disabled")` | 传 dict 会崩：`'dict' object has no attribute 'model_dump'` |
| 手动捕 `KeyboardInterrupt` + 塞 `EndFrame` | 交给 `WorkerRunner()`（自带 SIGINT 处理） | 旧写法在 worker 已结束后再入队会报错 |

## 现在的做法

`deploy/voice_assistant.py` 里收敛成几个可复用函数，两个入口共用，避免两份实现漂移：

```
load_settings()        -> Settings          # 唯一配置来源（读 local.config）
build_stt(settings)    -> FunASR STT
build_tts(settings)    -> Piper TTS
build_llm(settings)    -> Anthropic LLM
build_pipeline(transport, settings) -> (Pipeline, LLMContext)
build_worker(pipeline, observers)   -> PipelineWorker
start_greeting(worker, context)     -> 开场问候
```

- `deploy/voice_assistant.py` —— 本机声卡（`LocalAudioTransport`）
- `deploy/web_bot.py` —— 浏览器麦克风（`SmallWebRTCTransport`）

两者只有 transport 不同，其余完全复用。

## 关于"不修改 pipecat-main"

`pipecat-main/` 是只读的源码快照，本次**没有改动任何文件**
（`find pipecat-main -newer pipecat-main/pyproject.toml -type f` 返回空）。
运行用的是 PyPI 上同版本（1.17.0）的包，所有适配都写在 `deploy/` 里。

## 验证

```bash
bash deploy/run.sh --e2e     # 7/7 PASS
```

详见 `deploy/VERIFICATION.md`。