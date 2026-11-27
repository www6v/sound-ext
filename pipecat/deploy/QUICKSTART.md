# 快速开始

## 3 步跑起来

```bash
cd /home/wangwei/wei/workspacePy/sound/sound-ext/pipecat/deploy

# 1. 安装（CPU 版 torch / pyaudio / 预下载模型到 /home/wangwei/wei/models）
bash install.sh

# 2. 填 key（Token Plan 的 sk-sp- key + Anthropic 兼容端点）
vim local.config          # 只需改 LLM_API_KEY

# 3. 验证
bash run.sh --e2e         # headless 端到端验证：不需要麦克风
bash run.sh --web         # 推荐：浏览器当麦克风，开 http://localhost:7860/client/ 点 Connect
bash run.sh               # 或者：本机声卡直连对话
```

---

## 三种运行模式

| 命令 | 用途 | 需要麦克风 |
|------|------|-----------|
| `bash run.sh --e2e` | 端到端验证：Piper 合成语音 → 注入管道 → 校验 | 不需要 |
| `bash run.sh --web` | **推荐**：浏览器提供麦克风/扬声器（WebRTC） | 需要 |
| `bash run.sh` | 本机声卡直连对话 | 需要 |
| `bash run.sh --verify-web` | 自动验证 Web 麦克风链路（先跑 `--web`） | 需要 |
| `bash run.sh --verbose` | 对话 + DEBUG 日志 | 需要 |

`--web` 默认监听 `0.0.0.0:7860`。用浏览器打开
`http://localhost:7860/client/`（其它设备用 `http://<本机IP>:7860/client/`），
点 **Connect**、允许麦克风，然后直接说话。

`--verify-web` 会自动开一个 Chromium、点 Connect、用扬声器放一段已知语音让
**真实麦克风**拾取，再比对转录文本，输出 PASS/FAIL（实测转录相似度 1.00）。

`--e2e` 校验 7 项：VAD 切段、转录非空、转录相似度、LLM 回复非空、
TTS 有音频、音频非静音、机器人说完。产物在 `e2e_output/`
（`input_16k.wav` = 模拟用户说话，`reply.wav` = 机器人回复）。

---

## 配置要点

```ini
LLM_API_KEY=sk-sp-...                                          # 必填
LLM_BASE_URL=https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic
LLM_MODEL=qwen3.8-flash                                        # 不是 claude-*
PIPECAT_MODEL_DIR=/home/wangwei/wei/models                     # 模型都放这
PIPER_VOICE=zh_CN-huayan-medium
FUNASR_MODEL=iic/SenseVoiceSmall
```

- 模型 ID 必须是阿里自己的（`qwen3.8-flash` / `qwen3.8-max` / `auto`），
  填 `claude-*` 会报 `Model not exist`。
- 详细说明见 [README.md](README.md)，实测记录见 [VERIFICATION.md](VERIFICATION.md)。

---

## 常见问题

**模型下载慢 / 想确认模型位置**

```bash
ls -la /home/wangwei/wei/models/{piper,modelscope}
.venv/bin/python prefetch_models.py     # 重新预下载
```

**没有声音 / 采不到麦克风**

```bash
.venv/bin/python -c "import pyaudio;pa=pyaudio.PyAudio();[print(i,pa.get_device_info_by_index(i)['name']) for i in range(pa.get_device_count())]"
```

在 `local.config` 里设置 `AUDIO_IN_DEVICE` / `AUDIO_OUT_DEVICE`。
若还是不行，优先用 `bash run.sh --web`（浏览器麦克风）绕开声卡直连问题。
注意别用 `arecord -D plughw:0,0` 判断麦克风是否可用：声道/路由不对时会录到
满幅低频漂移，看着像噪声，但麦克风其实是好的。
详见 [../troubleshooting/05-microphone-false-alarm.md](../troubleshooting/05-microphone-false-alarm.md)。

**`pyaudio` 装不上**

`bash install.sh` 已在第 5 步处理：无 root 时会下载 PortAudio deb 包解压到
`.sysdeps/` 并本地编译，`.so` 里烘了 rpath，运行时不需要 `LD_LIBRARY_PATH`。
本地编译的具体命令见 [../troubleshooting/04-pyaudio-without-root.md](../troubleshooting/04-pyaudio-without-root.md)。
（走 `--web` 不需要 pyaudio。）

**换语音**

```ini
PIPER_VOICE=zh_CN-huayan-x_low     # 更快
PIPER_VOICE=en_US-ryan-high        # 英文男声
```
默认下载目录就是 `PIPECAT_MODEL_DIR/piper`。