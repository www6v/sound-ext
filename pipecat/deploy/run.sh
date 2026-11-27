#!/bin/bash
# ============================================
# 启动脚本
#
#   bash run.sh           # 真实麦克风/扬声器对话（本机声卡，LocalAudioTransport）
#   bash run.sh --web     # Web 模式：浏览器当麦克风/扬声器，打开 http://localhost:7860/client/
#   bash run.sh --e2e     # headless 端到端验证（WAV 进 -> WAV 出，不需要麦克风）
#   bash run.sh --verify-web  # 自动验证 Web 麦克风链路（需先 bash run.sh --web）
#   bash run.sh --verbose # 详细日志模式
#
# 额外参数会透传给 python 脚本，例如:
#   bash run.sh --e2e --text "把空调调到二十六度"
#   bash run.sh --web --port 8080
#
# 配置由 python-dotenv 在 voice_assistant.py 里加载（local.config），
# 这里不做 shell 解析，避免含空格/特殊字符的值被 shell 拆坏。
# ============================================

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

if [ ! -f ".venv/bin/python" ]; then
    echo "错误: 未找到虚拟环境，请先运行: bash install.sh"
    exit 1
fi

if [ ! -f "local.config" ] && [ -z "${LLM_API_KEY:-}" ]; then
    echo "错误: 既没有 local.config 也没有 LLM_API_KEY"
    echo "请复制模板并填入 key:"
    echo "  cp local.config.example local.config"
    exit 1
fi

MODE="${1:-}"
case "$MODE" in
    --e2e)
        shift
        echo ">>> 端到端验证模式 (headless，无需麦克风)"
        exec .venv/bin/python e2e_test.py "$@"
        ;;
    --web)
        shift
        PORT=7860
        for ((i=1; i<=$#; i++)); do
            if [ "${!i}" = "--port" ]; then
                j=$((i+1)); PORT="${!j}"
            fi
        done
        echo ">>> Web 模式（浏览器提供麦克风）"
        echo "    电脑浏览器打开: http://localhost:${PORT}/client/"
        echo "    手机/其他设备:  http://<本机IP>:${PORT}/client/"
        echo "    然后点页面上的 Connect 按钮说话 (Ctrl+C 退出)"
        echo ""
        exec .venv/bin/python web_bot.py -t webrtc --host 0.0.0.0 "$@"
        ;;
    --verify-web)
        shift
        echo ">>> 自动验证 Web 麦克风链路（会开一个浏览器并播放测试语音）"
        exec .venv/bin/python verify_web_mic.py "$@"
        ;;
    --verbose)
        shift
        echo ">>> 详细日志模式"
        exec .venv/bin/python voice_assistant_verbose.py "$@"
        ;;
    "")
        echo ">>> 麦克风对话模式 (Ctrl+C 退出)"
        exec .venv/bin/python voice_assistant.py
        ;;
    *)
        # 其余参数直接交给主程序
        exec .venv/bin/python voice_assistant.py "$@"
        ;;
esac