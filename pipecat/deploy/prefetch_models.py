#!/usr/bin/env python3
"""
预下载所有本地模型到 PIPECAT_MODEL_DIR（默认 /home/wangwei/wei/models）

  * Piper 语音  -> $PIPECAT_MODEL_DIR/piper
  * FunASR 模型 -> $PIPECAT_MODEL_DIR/modelscope  (SenseVoiceSmall 约 900MB)

注意: 必须先 import voice_assistant（它负责设置 MODELSCOPE_CACHE 等环境变量），
再 import funasr / piper，否则模型会落到 ~/.cache 里。
"""

import sys

import voice_assistant as va


def main() -> int:
    print(f"模型目录: {va.MODEL_DIR}")

    settings = va.load_settings()

    print(f"[1/2] Piper 语音: {settings.piper_voice}")
    model_path = va.PIPER_DIR / f"{settings.piper_voice}.onnx"
    if model_path.exists():
        print(f"      已存在，跳过: {model_path}")
    else:
        from piper.download_voices import download_voice

        download_voice(settings.piper_voice, va.PIPER_DIR)
        print(f"      完成: {model_path}")

    print(f"[2/2] FunASR 模型: {settings.funasr_model}")
    import os

    cache = os.environ.get("MODELSCOPE_CACHE", "?")
    print(f"      ModelScope 缓存: {cache}")
    from funasr import AutoModel

    # 只是触发下载 + 加载校验，不保留实例
    AutoModel(model=settings.funasr_model, device="cpu", disable_update=True)
    print("      完成")

    print("\n全部模型就绪。")
    return 0


if __name__ == "__main__":
    sys.exit(main())