# 问题排查记录

把 `deploy/` 这套语音助手在本机落地时踩到的坑整理在这里。
`deploy/` 目录只保留**最终可用**的代码和配置，排查过程与原因分析都放这里。

> 环境：Ubuntu / CPU-only（20 核，无 GPU）/ Python 3.12.14 (uv) / pipecat 1.17.0
> 日期：2026-11-27

---

## 按现象快速定位

| 你看到的现象 | 去看 |
|--------------|------|
| `FunASRSTTService() got an unexpected keyword argument`、`sample_rate` 无效、`QwenLLMService` 找不到 | [01-pipecat-api-drift.md](01-pipecat-api-drift.md) |
| `400 InvalidParameter: Model not exist` | [02-llm-endpoint-and-models.md](02-llm-endpoint-and-models.md) |
| `'dict' object has no attribute 'model_dump'` | [02-llm-endpoint-and-models.md](02-llm-endpoint-and-models.md) |
| 回复里夹着"思考过程"、念出不该念的东西 | [02-llm-endpoint-and-models.md](02-llm-endpoint-and-models.md) |
| 模型下到 `~/.cache` 而不是 `/home/wangwei/wei/models` | [03-model-paths-and-cache.md](03-model-paths-and-cache.md) |
| `No module named 'pyaudio'` / `PortAudio library not found` | [04-pyaudio-without-root.md](04-pyaudio-without-root.md) |
| 录音是满幅噪声、以为机器没有麦克风 | [05-microphone-false-alarm.md](05-microphone-false-alarm.md) |
| 浏览器 Connect 点了没反应 / STT 是乱码 / 没有回复 | [06-web-webrtc-and-mic.md](06-web-webrtc-and-mic.md) |
| 启动脚本读不到 key（`.env` 被安全策略拦） | [07-config-file-naming.md](07-config-file-naming.md) |

---

## 文档清单

| 文档 | 内容 |
|------|------|
| [01-pipecat-api-drift.md](01-pipecat-api-drift.md) | 旧版脚本 API 与 pipecat 1.17.0 的差异对照（含正确写法） |
| [02-llm-endpoint-and-models.md](02-llm-endpoint-and-models.md) | 百炼 Token Plan（Anthropic 兼容）端点、模型 ID、thinking 必须关闭 |
| [03-model-paths-and-cache.md](03-model-paths-and-cache.md) | 让所有模型都落到 `/home/wangwei/wei/models` 的环境变量与 import 顺序 |
| [04-pyaudio-without-root.md](04-pyaudio-without-root.md) | 无 root、无 portaudio 开发库、无真 gcc 时怎么装 pyaudio |
| [05-microphone-false-alarm.md](05-microphone-false-alarm.md) | "以为没麦克风"的误判全过程，以及正确的判断方法 |
| [06-web-webrtc-and-mic.md](06-web-webrtc-and-mic.md) | Web 模式（浏览器麦克风）的 4 个坑与验证信号 |
| [07-config-file-naming.md](07-config-file-naming.md) | 为什么配置叫 `local.config` 而不是 `.env` |

---

## 一句话结论

1. **API 对不上**：`deploy/` 原有脚本是对着旧版 pipecat 写的，全部按 1.17.0 改写（`deploy/` 里现在只剩改好的版本）。
2. **模型 ID 不是 claude**：Token Plan 端点要填阿里的模型（`qwen3.8-flash` 等），并且必须关掉 thinking。
3. **麦克风是好的**：`arecord -D plughw:0,0` 直开 ALSA 会录到满幅低频漂移，容易误判成"没有麦克风"。
4. **Web 模式最省事**：浏览器 `getUserMedia()` 就是真实麦克风，配合 `deploy/verify_web_mic.py` 可一键自动验证。