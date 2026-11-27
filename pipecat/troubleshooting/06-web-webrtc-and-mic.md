# 06 · Web 模式（浏览器麦克风）的坑

Web 模式的思路：浏览器 `getUserMedia()` 拿真实麦克风 → WebRTC 送到服务端 →
服务端跑和声卡版**完全同一条**管道（FunASR → VAD → LLM → Piper）。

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

跑法：

```bash
bash run.sh --web                  # 默认 0.0.0.0:7860
bash run.sh --web --port 8080      # 换端口
# 浏览器打开 http://localhost:7860/client/ ，点 Connect
```

服务端用的是 pipecat 自带 dev runner，预构建页面挂在 `/client/`，
WebSocket 路由是 `/ws-client`，WebRTC 信令走 `POST /api/offer`。

---

## 坑 1：Chromium 一启动就崩

```
FATAL:content/browser/zygote_host/zygote_host_impl_linux.cc:128] No usable sandbox!
```

Ubuntu 23.10+ 默认用 AppArmor 禁掉了非特权 user namespace，Chromium 的沙箱起不来，
直接 core dump。加 `--no-sandbox` 即可（本地验证场景可接受）。

## 坑 2：点了 Connect 没反应，服务端也没有会话

这个最隐蔽：**按钮点得下去，但不报错、也不连接**。

原因是页面刚加载时 Connect 按钮**已经在 DOM 里**了，但此时 transport 状态还是
`initialized` 之前的阶段，点击事件被忽略。必须等它就绪再点。

正确的等待信号（页面事件面板里能看到，事件按时间戳渲染成一条条记录）：

```
transportStateChanged"initialized"      ← 等到这个
```

然后再点 Connect，之后才会出现：

```
transportStateChanged"ready"  →  botReady  →  botStartedSpeaking
```

`deploy/verify_web_mic.py` 里就是这么做的：轮询等 `initialized` → 点击，
40 秒内没连上就断开重连（最多 3 次）。

## 坑 3：STT 转出来是乱码

实测：机器人开场白还在播放时放测试语音，转出来是"不是见到你。"这种残片。
原因是**两路声音重叠**，浏览器的回声消除（AEC）把麦克风里的机器人声音压制掉了，
剩下的残片自然识别不出来。

解法：**等机器人把话说完再放音**。判断信号：

```
botStoppedSpeaking / userStoppedSpeaking     ← 最后一个事件是它，说明空闲
```

## 坑 4：拿不到机器人回复

脚本拿到 `userTranscript` 就退出，但 LLM + TTS 还没出结果（实测还要 2~5 秒），
于是"回复为空"被误判成失败。

解法：`userTranscript` 之后继续等 `botOutput` 事件：

```
botOutput(sentence, #1234, spoken: new): 听起来是个很棒的提议。
```

> 实现上还有个坑：等待循环里**必须重新取页面事件**。如果只在开头取一次快照，
> 循环里一直扫旧快照，就永远看不到新产生的 `botOutput`，表现为“偶发 FAIL：
> 转录正常但回复为空”。（这个 bug 实际出现过，已修）

---

## 坑 5：麦克风音量被 AGC 逐次压低（最阴的一个）

**现象**：跑几次验证之后，STT 开始输出空文本或乱码（例如把
“今天天气不错” 转成 “我马去做通”、“换一张”），而声学回环、服务端日志看上去都正常。

**原因**：WebRTC/Chromium 的 AGC 会调整**输入设备本身**的音量。实测每跑一次降一档：

```
1.00 → 0.76 → 0.65 → 0.59 → 0.47 → 0.41 …
```

低于 0.8 以后信噪比就不够了：VAD 反应迟纯、STT 开始胡编。

**验证方法**（看设备音量，而不是看程序音量）：

```bash
wpctl get-volume @DEFAULT_AUDIO_SOURCE@     # 低于 0.8 就要注意
```

**解法**：每次验证/对话前把输入源拉满（不是“低于阈值才修”，因为 0.76 已经不够了）：

```bash
wpctl set-mute   @DEFAULT_AUDIO_SOURCE@ 0
wpctl set-volume @DEFAULT_AUDIO_SOURCE@ 1.0
```

`deploy/verify_web_mic.py` 里的 `ensure_input_volume()` 就是做这件事的：
只要音量不是 1.00 就强制拉满，并打印一行提示。

同理，扬声器被静音时回环测试必然“没反应”，先确认：

```bash
wpctl get-volume @DEFAULT_AUDIO_SINK@
```

---

## 坑 6：开头的字被吃掉

**现象**：转写结果偶发丢掉开头一两个字：

```
参考：今天天气不错，我们出去走走吧。
转写：天气不错，我们出去走走吧。      （相似度 0.92）
转写：不错，我们出去走走吧。          （相似度 0.82）
```

**原因**：不是 VAD 的问题（同一条管道用 `e2e_test.py` 注入 WAV 时相似度是 1.00），
而是浏览器端音频处理（AEC/降噪/AGC）在流刚开始时要“适应”一下，开头那段会被削弱。

**缓解**：

- 参考音频前面补一段静音（`with_lead_silence()`，默认 1.2s）；
- 音量先拉满、等 1s 再放音；
- 拿不到有效转录（去标点后少于 2 个字）就自动重试，最多 3 次。

实测前置静音加到 2.5s **并不能**消除这个现象，所以保持 1.2s，靠重试兜底。
相似度 0.8+ 已能确认“麦克风 → STT”链路正常。

---

## 零碎但很坑的点

| 问题 | 说明 / 解法 |
|------|-------------|
| 用了假麦克风 | **不要**加 `--use-fake-device-for-media-stream`；只用 `--use-fake-ui-for-media-stream`（仅自动授权，设备仍是真实麦克风） |
| `pkill -f chrome-xxx` 把自己杀了 | `pkill -f` 会匹配到自身命令行，退出码 143。改用 `pgrep -f '[c]hrome-xxx'` 取 PID 再 kill |
| 端口 8080 起不来 | 本机 8080 被别的进程占用，测试换 7871 之类 |
| `POST /api/offer` 返回 422 | 这是**路由存在**的正常表现（缺请求体），不是错误 |
| `Media stream error while reading the audio; clearing track` | 浏览器那边断开/切了设备时的正常告警，配合 `on_client_disconnected` 处理即可 |
| 判断"是否连上"看什么 | 看事件 `transportStateChanged"ready"` / `botReady` / `botStartedSpeaking`；**不要**看页面上有没有 "Disconnect" 字样（页面上有 "Not connected to agent" 这类文案，容易误判） |

---

## 自动验证（可重复）

`deploy/verify_web_mic.py` 把"真实麦克风"这条路做成了可重复的一键验证：

1. 起一个真实 Chromium（独立 profile + 调试端口 9223，`--no-sandbox` + 自动授权）；
2. 开 `http://localhost:7860/client/`，等 `initialized` 后点 Connect；
3. 等机器人空闲（`botStoppedSpeaking`）；
4. 用 `paplay` 播一段已知语音，让**真实麦克风**从空气中拾取；
5. 从页面事件里取 `userTranscript` 与预期文本比对，再确认有 `botOutput` 回复。

```bash
bash run.sh --web &           # 先起服务
bash run.sh --verify-web      # 再验证
```

实测输出：

```
参考文本（播放的内容） : 今天天气不错，我们出去走走吧。
麦克风 -> STT 转录    : 今天天气不错，我们出去走走吧。
机器人回复（首个分句） : 听起来是个很棒的提议。
转录相似度            : 1.00

  [PASS] 真实麦克风 -> WebRTC -> STT 得到文本
  [PASS] LLM -> TTS -> WebRTC 回到浏览器
结论: Web 麦克风端到端通过 ✅
```

服务端日志同时会打印：

```
Web 会话开始 | LLM=qwen3.8-flash STT=iic/SenseVoiceSmall TTS=zh_CN-huayan-medium
浏览器已连接，发送开场问候
[麦克风 -> STT] 今天天气不错，我们出去走走吧。
```

## 手工排查用的 CDP 片段

想看页面内部状态时，用调试端口连上去执行 JS（事件日志每条都是 `<button>`，
文本形如 `17:35:33.871userTranscript{"text":"..."}`）：

```bash
chrome --no-sandbox --remote-debugging-port=9222 \
       --user-data-dir=/tmp/x --use-fake-ui-for-media-stream \
       --autoplay-policy=no-user-gesture-required \
       http://localhost:7860/client/

curl -s localhost:9222/json | grep webSocketDebuggerUrl
# 然后用 websockets 发 Runtime.evaluate，读 document 里的 button 文本即可
```

## 早期脚本去哪了

`deploy/web/`（旧的 FastAPI + HTTPS + 隧道客户端）和 `deploy/ssh/` 是早期对着旧版
pipecat API 写的方案，已被 `deploy/web_bot.py` 取代，**已删除**。
如果需要在旧记录里找，可参考 01 篇的 API 对照表重新适配。