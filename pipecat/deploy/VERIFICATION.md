# 端到端验证报告

> 环境: 本机 (CPU-only, 20 核, 31GB 内存, 有可用麦克风)
> 日期: 2026-11-27
> 结论: **可以跑起来，端到端通过** ✅

---

## 1. 结论先行

| 项目 | 结果 |
|------|------|
| 这个 example 能否在本机 CPU 跑起来 | ✅ 能 |
| STT (FunASR SenseVoice, 本地 CPU) | ✅ 转录准确（示例 1 相似度 1.00） |
| LLM (阿里 Token Plan, Anthropic 兼容端点) | ✅ 连通，中文回复正常 |
| TTS (Piper, 本地 CPU) | ✅ 产出可听的 24kHz 语音 |
| 端到端首字节延迟 | 1.1 ~ 1.5s |
| 单轮总耗时（含送 3 秒音频） | 4.5 ~ 4.9s |
| 真实麦克风对话（本机声卡） | ✅ 麦克风可用（声学回环已验证，见 §6） |
| Web 模式（浏览器麦克风） | ✅ 真实麦克风全链路通过，STT 相似度 1.00（见 §7） |

---

## 2. 本机环境

| 项 | 值 |
|----|-----|
| OS / Python | Linux, Python 3.12.14 (uv 管理), 3.12.3 系统 |
| CPU | 20 核，无 GPU (`torch.cuda.is_available() == False`) |
| pypecat | 1.17.0（与 `pipecat-main/` 快照版本一致，直接用 PyPI 安装，未改动仓库源码） |
| torch | 2.15.0+cpu（从 PyTorch CPU 源安装，避免拉 CUDA 轮子） |
| funasr | 1.4.29 |
| piper-tts | 1.x（`piper` 包） |
| anthropic SDK | 随 `pipecat-ai[anthropic]` 安装 |

---

## 3. 脚本改造（结论）

原 `deploy/` 下的脚本是对着**旧版 pipecat API** 写的，已全部按 1.17.0 改写；
现在 `deploy/` 里只保留改好的版本，早期的 `web/`、`ssh/` 方案已删除。

逐条 API 差异对照（旧写法 → 正确写法）见：
**[../troubleshooting/01-pipecat-api-drift.md](../troubleshooting/01-pipecat-api-drift.md)**

当前结构：

```
sound-ext/pipecat/
├── deploy/                     # 只有最终可用的代码 + 配置 + 使用说明
│   ├── voice_assistant.py          # 本机声卡版主程序 + build_stt/build_tts/build_llm（唯一配置来源）
│   ├── voice_assistant_verbose.py  # 薄封装：DEBUG 日志
│   ├── web_bot.py                  # Web 版：SmallWebRTCTransport，浏览器当麦克风
│   ├── verify_web_mic.py           # Web 版真实麦克风自动验证
│   ├── e2e_test.py                 # headless 端到端验证（WAV 进 -> WAV 出）
│   ├── prefetch_models.py          # 预下载模型到 PIPECAT_MODEL_DIR
│   ├── local.config(.example)      # 配置 / 模板
│   ├── install.sh / run.sh         # 安装 / 启动
│   └── README / QUICKSTART / VERIFICATION
└── troubleshooting/            # 碰到的问题与方案（原因分析都在这里）
```

**`pipecat-main/` 未做任何修改**（只读引用，安装的是同版本 PyPI 包）。

---

## 4. LLM 端点（结论）

- 端点是 **Anthropic 兼容**的 `https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic`，
  key 前缀 `sk-sp-`，两者必须配套。
- 模型 ID 要用**阿里自己的**（本次用 `qwen3.8-flash`）；填 `claude-*` 会返回
  `400 InvalidParameter: Model not exist.`
- `thinking` 必须关闭（`ThinkingConfig(type="disabled")`），否则思考内容会被 TTS 念出来。

可用模型清单、thinking 的写法与自检命令见：
**[../troubleshooting/02-llm-endpoint-and-models.md](../troubleshooting/02-llm-endpoint-and-models.md)**

---

## 5. 端到端验证结果

验证方式：`e2e_test.py` 用 Piper 合成一段已知文本作为"用户说话"，
以 20ms/帧、实时节奏注入管道（等价于麦克风输入），走完
`VAD → FunASR → LLM → Piper`，再把 TTS 输出录成 wav 并校验。

### 用例 1：闲聊

```
参考文本 : 今天天气不错，我们出去走走吧。
STT 转录 : 今天天气不错，我们出去走走吧。          (相似度 1.00)
LLM 回复 : 听起来是个很棒的主意。 趁着天气好，出去散散步确实能让人心情愉悦。 您打算去哪里走走呢？
TTS 输出 : reply.wav 7.98s @ 24000Hz, rms=0.1777
首字节延迟: 1.14s       总耗时: 4.9s
7/7 项校验全部 PASS ✅
```

### 用例 2：指令

```
参考文本 : 帮我把客厅的空调调到二十六度
STT 转录 : 帮我把客厅的空调调到26度。             (相似度 0.81, 数字归一化差异)
LLM 回复 : 好的，正在为您将客厅空调调整到二十六度。
TTS 输出 : reply.wav 3.88s @ 24000Hz, rms=0.1157
首字节延迟: 1.49s       总耗时: 4.5s
7/7 项校验全部 PASS ✅
```

### 闭环校验：TTS 音频真的能听懂

把 `e2e_output/reply.wav` 重新送进 FunASR：

```
REPLY_AUDIO_TEXT: 听起来是个很棒的主意，趁着天气好出去散散步，确实能让人心情愉悦。您打算去哪里走走呢？
```

与用例 1 的 LLM 回复文本一致 ⇒ **合成语音是可理解的正常中文语音**，不是噪音。

### CPU 性能

FunASR 日志：`forward: 0.319s, rtf: 0.086`（3 秒音频约 0.32s 识别完），CPU 完全够用。

---

## 6. 本机音频设备（麦克风确实可用）

> 早期结论写的是“本机无可用麦克风”，那是**误判**，已纠正。

硬件：声卡 `HDA Intel PCH: ALC269VC Analog`（in 2 / out 2），PipeWire 1.0.5 管理。
`lsusb` 里的 HD WebCam（1bcf:2ced）只有视频接口，不是音源。

**误判原因**：当时直接用 ALSA（`arecord -D plughw:0,0`）打开设备，声道/路由不对，
录到的是满幅低频漂移（频谱主峰 8~39Hz），看起来像“噪声”。走 PipeWire 的默认源就正常。

**声学回环测试（决定性证据）**：一边 `parecord` 录音，一边 `paplay` 播放
`e2e_output/reply.wav`，高通后按 0.5s 窗口算 RMS：

| 时段 | RMS |
|------|-----|
| 播放前（底噪） | 0.06 ~ 0.11 |
| 播放中 | 0.28 ~ 0.41（跟随语音包络起伏） |

⇒ 麦克风正常，扬声器 → 空气 → 麦克风通路有效。

结论：两条路都可以用。

- `bash run.sh` —— 本机声卡直连（`LocalAudioTransport` + PyAudio）
- `bash run.sh --web` —— 浏览器麦克风（推荐，验证据此完成，见 §7）

（本机没有 `portaudio` 开发库也没有 root，`install.sh` 用下载 deb + 手工编译的方式解决了，
细节见 **[../troubleshooting/04-pyaudio-without-root.md](../troubleshooting/04-pyaudio-without-root.md)**。）

---

## 7. Web 模式 + 真实麦克风验证（关键证据）

### 7.1 为什么用 Web 模式

浏览器 `getUserMedia()` 直接拿到真实麦克风，音频经 WebRTC 送到服务端，
服务端跑的是**和本机声卡版完全相同的管道**（FunASR → VAD → LLM → Piper）：

```
浏览器（麦克风 getUserMedia）
      │  WebRTC (Opus 48k)          ▲ TTS 音频回到网页播放
      ▼                             │
  SmallWebRTCTransport ──────────────────────┐
      ▼                                       │
  Silero VAD → FunASR SenseVoice (CPU)        │
      ▼                                       │
  Anthropic 兼容端点 (qwen3.8-flash)          │
      ▼                                       │
  Piper 中文 TTS (CPU) ───────────────────────┘
```

### 7.2 启动与使用

```bash
bash run.sh --web                    # 默认 http://localhost:7860/client/
bash run.sh --web --port 8080        # 换端口
```

然后用**自己电脑的浏览器**（或手机，走局域网 `http://192.168.3.7:7860/client/`）
打开页面，点 **Connect**，允许麦克风权限，直接说话即可。页面上会实时显示
对话转写，并能听到机器人回复。

### 7.3 自动验证（可重复）

`verify_web_mic.py` 把“真实麦克风”这条路做成了可重复的一键验证：
启动一个真实 Chromium（**不用** fake 设备，只用 `--use-fake-ui-for-media-stream`
自动授权），点 Connect，然后用 `paplay` 放一段已知语音，让**真实麦克风**
从空气中拾取，最后从页面事件里取 `userTranscript` 与预期文本比对。

```bash
bash run.sh --web &                 # 先起服务
bash run.sh --verify-web            # 再跑验证
```

### 7.4 实测结果

```
[1/5] 等待页面就绪并连接 ...
      第1次：clicked
[2/5] WebRTC 已连通
[3/5] 等待机器人空闲 ...
      机器人已空闲
[4/5] 播放参考音频（扬声器 -> 麦克风）...
      麦克风音量为 0.41，已拉满到 100%（WebRTC AGC 会压低设备增益）

参考文本（播放的内容） : 今天天气不错，我们出去走走吧。
麦克风 -> STT 转录    : 今天天气不错，我们出去走走吧。
机器人回复（首个分句） : 听起来是个好主意，出去走走能让人心情愉悦。
转录相似度            : 1.00

  [PASS] 真实麦克风 -> WebRTC -> STT 得到文本
  [PASS] LLM -> TTS -> WebRTC 回到浏览器
结论: Web 麦克风端到端通过 ✅
```

服务端日志同步输出：

```
Web 会话开始 | LLM=qwen3.8-flash STT=iic/SenseVoiceSmall TTS=zh_CN-huayan-medium
浏览器已连接，发送开场问候
[麦克风 -> STT] 今天天气不错，我们出去走走吧。
```

浏览器侧收到的事件（`/client/` 页面的 Metrics 面板）：

```
botReady → botStartedSpeaking → botOutput(sentence): 你好，很高兴见到你。
userStartedSpeaking → userTranscript: 今天天气不错，我们出去走走吧。
botOutput(sentence): 听起来是个很棒的提议。
```

### 7.5 Web 模式踩坑记录

六个坑（Chromium 沙箱、Connect 点击时机、AEC 导致乱码、等 `botOutput` 时要刷新事件、
AGC 逐次压低麦克风音量、开头字被吃掉）及其排查方法，已整理到：
**[../troubleshooting/06-web-webrtc-and-mic.md](../troubleshooting/06-web-webrtc-and-mic.md)**

### 7.6 与历史脚本的关系

早期对着旧版 pipecat API 写的 `web/`（FastAPI + HTTPS + 隧道）与 `ssh/` 目录
已**删除**，由 `web_bot.py` + 官方 dev runner 的预构建客户端（`/client/`）取代，
传输选 `SmallWebRTC`。`deploy/` 现在只保留最终可用的版本。

---

## 8. 模型清单（全部在 /home/wangwei/wei/models）

| 模型 | 路径 | 大小 |
|------|------|------|
| SenseVoiceSmall | `models/` `modelscope/models/iic--SenseVoiceSmall/` | ~900MB |
| Piper 中文女声 | `piper/zh_CN-huayan-medium.onnx(.json)` | ~63MB |
| Silero VAD | 随 pipecat 包自带，无需下载 | — |

模型缓存目录的环境变量（`MODELSCOPE_CACHE` / `HF_HOME` / `TORCH_HOME` / Piper 的
`download_dir`）以及“必须在 import 之前设置”的原因，见
**[../troubleshooting/03-model-paths-and-cache.md](../troubleshooting/03-model-paths-and-cache.md)**。

---

## 9. 复现步骤

```bash
cd /home/wangwei/wei/workspacePy/sound/sound-ext/pipecat/deploy

bash install.sh                       # 建 venv(CPU torch) + 装依赖 + pyaudio + 预下载模型

# 端到端验证（不需要麦克风）
bash run.sh --e2e
bash run.sh --e2e --text "帮我把客厅的空调调到二十六度"

# Web 模式（浏览器麦克风，推荐）
bash run.sh --web                     # 打开 http://localhost:7860/client/ 点 Connect
bash run.sh --verify-web              # 自动跑真实麦克风验证

# 本机声卡直连
bash run.sh
bash run.sh --verbose                 # 详细日志
```

产出文件：`e2e_output/input_16k.wav`（模拟用户说话）、`e2e_output/reply.wav`（机器人回复）。

---

## 10. 后续可优化

- **首字节延迟 1.1~1.5s** 主要花在 LLM 首 token；`qwen3.8-flash` 已是最快档，
  如需更低可考虑流式更细的分句策略或本地小模型。
- FunASR 目前是“VAD 切段后整段识别”，可用 SenseVoice 的流式/2pass 变体进一步压低延迟。
- Piper 目前按句合成，长回复可加“边生成边合成”的分句流水线。
- Web 模式可加打断（用户插话时及时停 TTS）的回归测试；当前 pipecat 默认已支持。