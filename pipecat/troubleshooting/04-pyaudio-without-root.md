# 04 · 无 root 装 pyaudio

## 背景

本机同时满足这三个限制，所以 `pip install pyaudio` 走不通：

| 限制 | 具体情况 |
|------|----------|
| 没有 root | 不能 `apt install portaudio19-dev` |
| 没有系统 portaudio 开发库 | 找不到 `portaudio.h`，也找不到 `libportaudio.so` |
| 没有真正的 gcc | `/usr/bin/gcc` 是个包装，最终落到 zig cc |

（只有用**本机声卡**那条路才需要 pyaudio。`web_bot.py` 走 WebRTC，不需要 pyaudio。）

## 失败过的两条路

**1) 直接装 wheel / 源码包**

```
fatal error: portaudio.h: No such file or directory
```

系统没有头文件，编译必挂。

**2) 用 uv 的构建隔离来编译 pyaudio**

`uv pip install pyaudio --no-binary pyaudio` 会把编译交给 zig cc，而 zig cc 不接受
pyaudio 构建脚本里用的 `--exclude-libs` 链接参数，直接失败。

## 可用的做法

思路：**把 deb 包下载下来自己解压**，得到头文件和 `.so`，然后手工编译一个最小的扩展模块。
不需要 root，也不需要装系统包。

```bash
cd sound-ext/pipecat/deploy
mkdir -p .sysdeps && cd .sysdeps

# 1) 下载（不需要 root）
apt-get download libportaudio2 portaudio19-dev

# 2) 就地解压，不改系统
for deb in ./*.deb; do dpkg-deb -x "$deb" "$PWD/root"; done

# 3) 手工编译，并把库路径用 rpath 烘进 .so
PA_ROOT="$PWD/root"
PA_LIB="$PA_ROOT/usr/lib/x86_64-linux-gnu"

cc -O2 -fPIC -shared \
   -I"$PA_ROOT/usr/include" \
   -L"$PA_LIB" -lportaudio \
   -Wl,-rpath,"$PA_LIB" \
   -o <site-packages>/pyaudio/_portaudio.cpython-312-x86_64-linux-gnu.so \
   <pyaudio 源码>/src/_portaudio.c
```

关键点：

- `-Wl,-rpath,...` 把库路径写进 `.so`，**运行时不需要设置 `LD_LIBRARY_PATH`**；
- 输出的文件名要和 CPython 期望的扩展名一致（`_portaudio.cpython-312-x86_64-linux-gnu.so`）；
- 放在 `site-packages/pyaudio/` 目录下，Python 才会把它当成 `pyaudio._portaudio`。

这套步骤已经固化进 **`deploy/install.sh` 第 5 步**（会先尝试正常安装，失败才走本地编译），
正常执行 `bash install.sh` 即可，不用手敲。

## 验证

```bash
cd sound-ext/pipecat/deploy
.venv/bin/python -c "import pyaudio; print('pyaudio OK', pyaudio.__version__)"

# 列出设备
.venv/bin/python -c "
import pyaudio
pa = pyaudio.PyAudio()
for i in range(pa.get_device_count()):
    d = pa.get_device_info_by_index(i)
    print(i, d['name'], 'in:', d['maxInputChannels'], 'out:', d['maxOutputChannels'])
"
```

能打印出版本和设备列表，就说明 `.sysdeps` 里那套 rpath 生效了。

## 常见后续问题

装好 pyaudio 只是"能打开设备"，不代表"能采到真实声音"。
如果录音是满幅噪声，先看 [05-microphone-false-alarm.md](05-microphone-false-alarm.md)。