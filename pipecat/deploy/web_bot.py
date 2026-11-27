#!/usr/bin/env python3
"""
Web 版语音助手（浏览器麦克风）

浏览器通过 WebRTC 提供麦克风，服务器端跑同样的
FunASR -> LLM -> Piper 管道。通过 pipecat 自带的 dev runner 提供
预构建网页客户端：

    python web_bot.py --host 0.0.0.0 --port 7860
    浏览器打开 http://<本机IP>:7860/client/

与 voice_assistant.py 的差别只有 transport：
    LocalAudioTransport（本机声卡）  ->  SmallWebRTCTransport（浏览器）

组件的构建、管道结构、VAD 配置全部复用 voice_assistant.py，避免两份实现漂移。
"""

import sys

from loguru import logger

import voice_assistant as va
from pipecat.frames.frames import TextFrame, TranscriptionFrame
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner


class TranscriptLogger(BaseObserver):
    """把服务端看到/说出的文本打到日志里，方便验证麦克风链路。"""

    def __init__(self):
        super().__init__(observe_every_push=False)

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if isinstance(frame, TranscriptionFrame):
            logger.info(f"[麦克风 -> STT] {frame.text}")
        elif isinstance(frame, TextFrame) and frame.text.strip():
            logger.debug(f"[LLM -> TTS] {frame.text}")


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments) -> None:
    settings = va.load_settings()

    logger.info(
        f"Web 会话开始 | LLM={settings.llm_model} STT={settings.funasr_model} "
        f"TTS={settings.piper_voice}"
    )

    pipeline, context = va.build_pipeline(transport, settings)
    worker = va.build_worker(pipeline, observers=[TranscriptLogger()])

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("浏览器已连接，发送开场问候")
        await va.start_greeting(worker, context)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("浏览器已断开")
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments) -> None:
    """Dev runner 的入口：每个 WebRTC 连接起一条管道。"""
    # webrtc_connection 只存在于 SmallWebRTCRunnerArguments 上，这里做类型收窄
    if not isinstance(runner_args, SmallWebRTCRunnerArguments):
        raise TypeError(
            f"web_bot 只支持 webrtc 传输，实际收到 {type(runner_args).__name__}"
        )
    webrtc_connection: SmallWebRTCConnection = runner_args.webrtc_connection

    transport = SmallWebRTCTransport(
        webrtc_connection=webrtc_connection,
        params=TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
        ),
    )

    await run_bot(transport, runner_args)


if __name__ == "__main__":
    # pipecat 自带 dev runner：起 FastAPI/uvicorn，挂载预构建客户端到 /client/
    from pipecat.runner.run import main

    logger.remove()
    logger.add(
        sys.stderr,
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <level>{message}</level>",
        level="INFO",
    )
    main()