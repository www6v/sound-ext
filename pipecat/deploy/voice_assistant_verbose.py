#!/usr/bin/env python3
"""
详细日志版语音助手（调试用）

真正的实现都在 voice_assistant.py 里，这里只调整日志级别和指标开关，
避免两份代码各自演化导致配置漂移（旧版本这里是一份重复实现，且用的是
已经失效的 pipecat API）。

运行: python voice_assistant_verbose.py
"""

import asyncio
import os
import sys

# 必须在 import voice_assistant（它会读环境变量）之前设置
os.environ.setdefault("LOG_LEVEL", "DEBUG")

from loguru import logger  # noqa: E402

import voice_assistant as va  # noqa: E402


async def mains_verbose() -> int:
    """打开 DEBUG 日志再走正常流程。"""
    logger.info("详细日志模式已启用 (LOG_LEVEL=DEBUG)")
    return await va.main()


if __name__ == "__main__":
    logger.remove()
    logger.add(
        sys.stderr,
        format=(
            "<green>{time:HH:mm:ss.SSS}</green> | <level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
            "<level>{message}</level>"
        ),
        level=os.environ.get("LOG_LEVEL", "DEBUG"),
    )
    try:
        sys.exit(asyncio.run(mains_verbose()))
    except KeyboardInterrupt:
        sys.exit(0)