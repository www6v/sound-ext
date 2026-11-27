# 05 · "以为没有麦克风"的误判

> 这是本次最容易误导人的一个问题：**麦克风一直是好的**，是判断方法错了。

## 现象

用 ALSA 直接开设备录音，取一秒数据看统计量：

```
min = -32768   max = 32767   不同取值 7517 个
```

看起来是"满幅随机噪声"，而且频谱主峰落在 **8 ~ 39 Hz**（正常语音应该在几百 Hz 以上）。
于是得出了"这台机器没有真实麦克风输入"的结论。**这个结论是错的。**

## 真正的原因

问题出在**打开设备的方式**，不在麦克风：

```bash
arecord -D plughw:0,0 ...      # ✗ 直开 ALSA hw 设备
```

直接用 `plughw:0,0` 打开时，声道映射和路由不经过 PipeWire 的 session 管理，
采到的是错误的输入路径（近乎直流漂移 + 量化噪声），所以表现为满幅低频信号。

本机音频是 **PipeWire 1.0.5** 在管，正确路径是走 PipeWire 的默认源：

```bash
parecord --file-format=wav /tmp/t.wav     # ✓ 走 PipeWire 默认源
```

## 正确的判断方法

### 方法 A：声学回环（最有力）

一边录、一边放一段已知语音，看录音里的能量是否跟着语音走：

```bash
# 终端 1：录 9 秒
timeout -s INT 9 parecord --file-format=wav /tmp/loop.wav

# 终端 2：录的同时播放一段语音
paplay e2e_output/reply.wav
```

对录音做高通（滤掉低频漂移）后，按 0.5s 窗口算 RMS：

| 时段 | RMS |
|------|-----|
| 播放前（底噪） | 0.06 ~ 0.11 |
| 播放中 | **0.28 ~ 0.41**，且跟随语音包络起伏 |

能量随播放内容起伏 ⇒ 麦克风正常，扬声器 → 空气 → 麦克风通路有效。

> 做这个测试前先确认扬声器**没被静音**。本机初始状态输出是 MUTED，
> 静音时回环必然"没反应"：
> ```bash
> wpctl set-mute @DEFAULT_AUDIO_SINK@ 0
> wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.65
> ```

### 方法 B：浏览器 getUserMedia

用 `deploy/run.sh --web` 起服务，浏览器打开 `/client/` 点 Connect 说话——
浏览器拿的就是系统真实麦克风，能转出文字就说明麦克风没问题（见 06 篇）。

### 方法 C：看设备是否存在

```bash
pactl list short sources        # 有 alsa_input... 就是有输入源
wpctl status                    # 看 Sources 列表和静音状态
```

## 本机音频硬件（备查）

| 项 | 值 |
|----|-----|
| 声卡 | `HDA Intel PCH` / `ALC269VC Analog`（唯一声卡，in 2 / out 2） |
| 音频服务 | PipeWire 1.0.5 |
| 输入源 | `alsa_input.pci-0000_00_1f.3.analog-stereo`（唯一） |
| 输出 | `alsa_output.pci-0000_00_1f.3.analog-stereo` |

一个额外干扰项：`lsusb` 里能看到 `HD WebCam (Sunplus 1bcf:2ced)`，
但它是**纯视频设备，没有音频接口**，不是麦克风来源，不用去它身上找原因。

`pactl` 里 source 显示 `SUSPENDED` 也不用紧张——那是空闲挂起，有程序打开就会恢复。

## 教训

> 录音异常时，先怀疑"我是不是用错方式打开的"，再怀疑硬件。

具体到这次：

1. 不要用 `arecord -D plughw:x,y` 判断麦克风好坏；
2. 判断依据要用**声学回环**（放音 + 同时录音，看能量是否跟随），而不是静态统计量
   （"满幅 / 取值个数多"既可能是噪声，也可能是路由错误）；
3. 频谱是最快的鉴别手段：主峰在 10~40Hz 这种极低频，基本就是漂移，不是人声。

详见 `deploy/VERIFICATION.md` §6 的实测数据。