#!/bin/bash
# ============================================
# FunASR + 百炼(Token Plan) + Piper 语音助手 —— 安装脚本
#
# 特点:
#   * CPU-only 环境：从 PyTorch CPU 源装 torch，避免拉取 CUDA 轮子（省 ~2GB）
#   * 所有模型下载到 PIPECAT_MODEL_DIR（默认 /home/wangwei/wei/models）
#   * pyaudio 依赖 PortAudio：没有 root 时会下载 deb 包解压到 .sysdeps/ 并本地编译
# ============================================

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

echo "=================================================="
echo "  Pipecat 语音助手安装 (CPU)"
echo "  STT: FunASR SenseVoice / TTS: Piper / LLM: 百炼 Token Plan"
echo "=================================================="
echo ""

# ---------- 1. 检查 Python ----------
echo "[1/7] 检查 Python 版本..."
PY_VERSION=$(python3 --version 2>&1 | awk '{print $2}')
PY_MAJOR=$(echo "$PY_VERSION" | cut -d. -f1)
PY_MINOR=$(echo "$PY_VERSION" | cut -d. -f2)
echo "      Python $PY_VERSION"
if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 11 ]; }; then
    echo "      错误: 需要 Python 3.11+"
    exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
    echo "      错误: 未找到 uv（https://docs.astral.sh/uv/）"
    exit 1
fi
echo "      ✓ OK"
echo ""

# ---------- 2. 虚拟环境 ----------
echo "[2/7] 创建虚拟环境 .venv ..."
if [ -d ".venv" ]; then
    echo "      已存在，跳过"
else
    uv venv .venv --python 3.12
fi
VENV_PY="$HERE/.venv/bin/python"
echo "      ✓ OK"
echo ""

# ---------- 3. PyTorch (CPU) ----------
echo "[3/7] 安装 PyTorch (CPU 版) ..."
# 先装 CPU 版 torch，后面的 funasr 依赖就复用它，不会去拉 nvidia-* 轮子
uv pip install --python "$VENV_PY" torch torchaudio \
    --index-url https://download.pytorch.org/whl/cpu
echo "      ✓ OK"
echo ""

# ---------- 4. pipecat + 各组件的 extras ----------
echo "[4/7] 安装 pipecat 及依赖 (funasr / piper / anthropic / webrtc / runner) ..."
# webrtc  -> SmallWebRTCTransport（web_bot.py 用，带 aiortc）
# runner  -> pipcat dev runner + 预构建网页客户端（/client/），依赖 fastapi/uvicorn
uv pip install --python "$VENV_PY" \
    "pipecat-ai[funasr,piper,anthropic,webrtc,runner]" \
    python-dotenv loguru
echo "      ✓ OK"
echo ""

# ---------- 5. pyaudio (LocalAudioTransport 需要) ----------
echo "[5/7] 安装 pyaudio ..."
if uv pip install --python "$VENV_PY" pyaudio >/dev/null 2>&1; then
    echo "      ✓ 直接安装成功"
else
    echo "      系统缺少 portaudio 开发库，改用无 root 的本地编译方案 ..."
    mkdir -p .sysdeps
    (
        cd .sysdeps
        if [ ! -d root/usr/include ]; then
            apt-get download libportaudio2 portaudio19-dev >/dev/null 2>&1 || {
                echo "      ✗ 无法下载 portaudio 包，请手动安装 portaudio19-dev"; exit 1; }
            for deb in ./*.deb; do dpkg-deb -x "$deb" "$PWD/root"; done
        fi
        PA_ROOT="$PWD/root"
        PA_LIB="$PA_ROOT/usr/lib/x86_64-linux-gnu"
        PY_INC=$("$VENV_PY" -c "import sysconfig;print(sysconfig.get_paths()['include'])")
        SITE=$("$VENV_PY" -c "import site;print(site.getsitepackages()[0])")

        if [ ! -f "$SITE/pyaudio/_portaudio.cpython-312-x86_64-linux-gnu.so" ]; then
            rm -rf /tmp/pyaudio-src && mkdir -p /tmp/pyaudio-src
            curl -sL -o /tmp/pyaudio-src/pa.tar.gz \
                "https://files.pythonhosted.org/packages/source/P/PyAudio/PyAudio-0.2.14.tar.gz"
            tar xzf /tmp/pyaudio-src/pa.tar.gz -C /tmp/pyaudio-src

            mkdir -p "$SITE/pyaudio"
            cp /tmp/pyaudio-src/PyAudio-0.2.14/src/pyaudio/__init__.py "$SITE/pyaudio/"
            # 关键: 用 -Wl,-rpath 把 portaudio 路径烘进 .so，运行时不需要 LD_LIBRARY_PATH
            cc -O2 -fPIC -shared \
                -I"$PA_ROOT/usr/include" -I"$PY_INC" \
                /tmp/pyaudio-src/PyAudio-0.2.14/src/pyaudio/*.c \
                -L"$PA_LIB" -lportaudio \
                -Wl,-rpath,"$PA_LIB" \
                -o "$SITE/pyaudio/_portaudio.cpython-312-x86_64-linux-gnu.so"
        fi
    )
    if "$VENV_PY" -c "import pyaudio" 2>/dev/null; then
        echo "      ✓ 本地编译安装成功 (.sysdeps/)"
    else
        echo "      ✗ pyaudio 安装失败（麦克风/扬声器路径不可用，headless 测试仍可运行）"
    fi
fi
echo ""

# ---------- 6. 配置文件 ----------
echo "[6/7] 准备配置文件 ..."
if [ ! -f "local.config" ]; then
    cp local.config.example local.config
    echo "      已生成 local.config，请填入 LLM_API_KEY"
else
    echo "      local.config 已存在，跳过"
fi
echo ""

# ---------- 7. 预下载模型 ----------
echo "[7/7] 预下载模型到 PIPECAT_MODEL_DIR ..."
"$VENV_PY" prefetch_models.py
echo ""

echo "=================================================="
echo "  安装完成"
echo "=================================================="
echo ""
echo "下一步:"
echo "  1. 编辑 local.config 填入 LLM_API_KEY"
echo "  2. 端到端验证: bash run.sh --e2e"
echo "  3. 真实麦克风对话: bash run.sh"
echo ""