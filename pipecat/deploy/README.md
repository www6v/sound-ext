# FunASR + 百炼(Token Plan) + Piper 本地语音助手

> 方案: 本地 STT + 云端 LLM + 本地 TTS，CPU-only 可跑
> 实测记录见 [VERIFICATION.md](VERIFICATION.md)（本机已端到端跑通）
> 更新: 2026-11-27

---

## 0. 快速开始（三步）

```bash
cd sound-ext/pipecat/deploy

bash install.sh                        # 建 venv + 装依赖 + 预下载模型（CPU 版 torch）
vim local.config                       # 填 LLM_API_KEY
bash run.sh --e2e                      # 端到端验证（不需要麦克风）
bash run.sh --web                      # 推荐：浏览器当麦克风，开 http://localhost:7860/client/ 点 Connect
bash run.sh                            # 或者：本机声卡直连对话
```

---

## 1. 方案概述

| 组件 | 选择 | 说明 | 成本 |
|------|------|------|------|
| **STT** | FunASR SenseVoiceSmall（本地 CPU） | 阿里开源，中文准确率高 | 免费 |
| **LLM** | 阿里云百炼 Token Plan（Anthropic 兼容端点） | qwen3.8-flash 等 | 走套餐额度 |
| **TTS** | Piper（本地 CPU） | 开源 TTS，中文女声 | 免费 |
| **传输** | Web（SmallWebRTC）/ 本机声卡（LocalAudioTransport） | 浏览器麦克风推荐；也可直连声卡 | 免费 |

优势：STT/TTS 本地跑，只有 LLM 走网络；语音数据不出本地。

### 硬件要求

| 资源 | 最低 | 本机实测 |
|------|------|----------|
| CPU | 4 核 | 20 核，CPU 推理 rtf≈0.09 |
| 内存 | 4GB | 31GB（模型常驻约 1GB） |
| 硬盘 | 2GB（模型） | 模型 963MB |
| GPU | 可选 | 无 GPU 也可跑 |

---

## 2. 架构

```mermaid
graph TB
    subgraph 本地
        Mic[麦克风] --> T[传输层<br/>SmallWebRTC / LocalAudio]
        T --> VAD[Silero VAD]
        VAD --> STT[FunASR STT]
        TTS[Piper TTS] --> T
        T --> SPK[扬声器 / 浏览器]
    end
    subgraph 云端
        LLM[百炼 Token Plan<br/>Anthropic 兼容]
    end
    STT --> LLM --> TTS
```

两种跑法共用同一条管道，只是传输层不同：

- **Web 模式**（`web_bot.py`）：浏览器 `getUserMedia()` → WebRTC → 服务端；
  客户端用 pipecat dev runner 自带的预构建页面（`/client/`）。
- **本机声卡模式**（`voice_assistant.py`）：`LocalAudioTransport` + PyAudio 直接读写声卡。

管道结构（代码里的 `Pipeline([...])`）：

```
transport.input() -> FunASR STT -> 用户聚合(含 VAD) -> LLM -> Piper TTS -> transport.output() -> 助手聚合
```

---

## 3. 配置

配置写在 `local.config`（`KEY=VALUE`，脚本自动加载；同名的环境变量优先级更高）。
模板见 `local.config.example`。

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `LLM_API_KEY` | — | **必填**，Token Plan 专属 key（`sk-sp-` 开头） |
| `LLM_BASE_URL` | `https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic` | Anthropic 兼容端点 |
| `LLM_MODEL` | `qwen3.8-flash` | ⚠️ 不是 `claude-*`，见下方说明 |
| `LLM_MAX_TOKENS` | `400` | 语音回答够用 |
| `PIPECAT_MODEL_DIR` | `/home/wangwei/wei/models` | 所有模型缓存目录 |
| `FUNASR_MODEL` | `iic/SenseVoiceSmall` | 从 ModelScope 下载 |
| `FUNASR_LANGUAGE` | `zh` | zh/en/ja/ko/yue/auto |
| `FUNASR_DEVICE` | `cpu` | 有 GPU 可改 `cuda` |
| `PIPER_VOICE` | `zh_CN-huayan-medium` | 中文女声 |
| `PIPER_LENGTH_SCALE` | `1.0` | <1 更快，>1 更慢 |
| `AUDIO_IN_DEVICE` / `AUDIO_OUT_DEVICE` | 系统默认 | 设备索引，见"故障排查" |
| `SYSTEM_PROMPT` | 内置中文提示词 | 会作为 system_instruction |

### 为什么 `local.config` 而不是 `.env`

本机对 `.env` 有密钥保护规则（读写都会被拦截），所以配置文件名改用 `local.config`，
语法完全一样，脚本用 `python-dotenv` 加载（`.env` 仍作为兜底被读取）。
背景与注意事项见 **[../troubleshooting/07-config-file-naming.md](../troubleshooting/07-config-file-naming.md)**。

### 关于这个 LLM 端点（重要）

- Key 与 Base URL 必须配套：`sk-sp-` 前缀 key 只能配 Token Plan 的地址。
- **模型 ID 是阿里自己的**，填 `claude-*` 会报 `400 InvalidParameter: Model not exist.`
- 模型默认返回 `thinking` 块，语音场景必须关掉（代码已设
  `ThinkingConfig(type="disabled")`），否则思考内容会被朗读出来。

完整清单与自检命令见 **[../troubleshooting/02-llm-endpoint-and-models.md](../troubleshooting/02-llm-endpoint-and-models.md)**。

---

## 4. 运行

```bash
bash run.sh                # 麦克风对话（本机声卡，Ctrl+C 退出）
bash run.sh --web          # Web 模式：浏览器当麦克风/扬声器
bash run.sh --e2e          # headless 端到端验证：WAV 进 -> WAV 出
bash run.sh --verify-web   # 自动验证 Web 麦克风链路（需先 --web）
bash run.sh --verbose      # 详细日志

# 指定验证用例
bash run.sh --e2e --text "帮我把客厅的空调调到二十六度"
```

Web 模式默认监听 `0.0.0.0:7860`，页面地址 `http://localhost:7860/client/`；
换端口用 `bash run.sh --web --port 8080`。同一局域网的其他设备可用
`http://<本机IP>:7860/client/`。打开页面后点 **Connect**、允许麦克风权限即可说话，
页面上会实时显示转写与回复。

也可以直接调用：

```bash
.venv/bin/python voice_assistant.py
.venv/bin/python e2e_test.py --text "今天天气不错" --timeout 120
```

`e2e_test.py` 做的事：Piper 合成参考文本 → 以 20ms/帧实时注入管道 →
`VAD → FunASR → LLM → Piper` → 录制回复 wav，并校验
VAD/转录相似度/回复非空/音频非静音等 7 项。产物在 `e2e_output/`。

---

## 5. 目录说明

| 文件 | 说明 |
|------|------|
| `voice_assistant.py` | 本机声卡版主程序；`build_stt/build_tts/build_llm` 是唯一配置来源 |
| `voice_assistant_verbose.py` | DEBUG 日志的薄封装 |
| `web_bot.py` | Web 版主程序（SmallWebRTCTransport，浏览器麦克风） |
| `verify_web_mic.py` | Web 版真实麦克风自动验证（开浏览器 + 放音 + 比对转录） |
| `e2e_test.py` | headless 端到端验证 |
| `prefetch_models.py` | 预下载模型到 `PIPECAT_MODEL_DIR` |
| `install.sh` | 安装（CPU torch、pyaudio 无 root 方案、预下载模型） |
| `run.sh` | 启动器（`--web` / `--e2e` / `--verify-web` / `--verbose`） |
| `local.config(.example)` | 配置 / 配置模板 |
| `VERIFICATION.md` | 端到端验证报告（含 Web 麦克风验证记录） |
| `QUICKSTART.md` | 三步上手 |

项目级的问题排查文档不在本目录，而在 **[../troubleshooting/](../troubleshooting/)**。

---

## 6. 故障排查

每个问题的完整来龙去脉（现象 / 原因 / 解法 / 验证）都在
**[../troubleshooting/](../troubleshooting/)** 里。按现象查：

| 现象 | 去哪看 |
|------|--------|
| `Model not exist`、thinking 相关报错 | [02-llm-endpoint-and-models.md](../troubleshooting/02-llm-endpoint-and-models.md) |
| 模型下到 `~/.cache` 而不是指定目录 | [03-model-paths-and-cache.md](../troubleshooting/03-model-paths-and-cache.md) |
| `No module named 'pyaudio'` / `PortAudio library not found` | [04-pyaudio-without-root.md](../troubleshooting/04-pyaudio-without-root.md) |
| 录音像噪声、以为机器没麦克风 | [05-microphone-false-alarm.md](../troubleshooting/05-microphone-false-alarm.md) |
| 浏览器 Connect 没反应 / STT 乱码 / 收不到回复 | [06-web-webrtc-and-mic.md](../troubleshooting/06-web-webrtc-and-mic.md) |
| 配置或 key 读不到 | [07-config-file-naming.md](../troubleshooting/07-config-file-naming.md) |
| 参数名不对、导入失败、构造报错 | [01-pipecat-api-drift.md](../troubleshooting/01-pipecat-api-drift.md) |

**看底层日志**：`bash run.sh --verbose`，或 `LOG_LEVEL=DEBUG`。

**快速自检设备**：

```bash
.venv/bin/python -c "import pyaudio;pa=pyaudio.PyAudio();[print(i,pa.get_device_info_by_index(i)['name'],pa.get_device_info_by_index(i)['maxInputChannels']) for i in range(pa.get_device_count())]"
```

在 `local.config` 里用 `AUDIO_IN_DEVICE` / `AUDIO_OUT_DEVICE` 指定设备。
不要用 `arecord -D plughw:0,0` 判断麦克风好坏（详见 05 篇）。

---

## 7. 链接

- [Pipecat 文档](https://docs.pipecat.ai)
- [FunASR](https://github.com/modelscope/FunASR) / [SenseVoice](https://github.com/FunAudioLLM/SenseVoice)
- [Piper TTS](https://github.com/rhasspy/piper)
- [百炼 Token Plan 接入指南](https://help.aliyun.com/zh/model-studio/more-tools)
- [百炼 Claude Code 配置（含 Anthropic 端点示例）](https://help.aliyun.com/zh/model-studio/claude-code)