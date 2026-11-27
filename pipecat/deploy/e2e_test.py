#!/usr/bin/env python3
"""
端到端验证（headless，无需麦克风/扬声器）

  参考文本 --Piper--> input_16k.wav
                            |
                   [WavFileSource]  每 20ms 送一帧 16kHz PCM（模拟麦克风实时输入）
                            v
                   FunASR STT (SenseVoice, 本地 CPU)
                            v
                   LLM (百炼 Token Plan, Anthropic 兼容, 云端)
                            v
                   Piper TTS (本地 CPU)
                            v
                   [RecordingSink] -> reply.wav

校验项:
  1. VAD 能从音频里切出语音段
  2. STT 转录结果与参考文本相近
  3. LLM 返回非空回复
  4. TTS 产出非静音音频，且时长合理

说明: 转录文本用 BaseObserver 采集，因为 LLMContextAggregator 会消费掉
TranscriptionFrame（下游看不到它）。

用法:
  python e2e_test.py
  python e2e_test.py --text "把空调调到二十六度" --timeout 240
"""

import argparse
import asyncio
import difflib
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
from loguru import logger

import voice_assistant as va
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    OutputAudioRawFrame,
    StartFrame,
    TextFrame,
    TranscriptionFrame,
    TTSStoppedFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.workers.runner import WorkerRunner

OUTPUT_DIR = Path(__file__).resolve().parent / "e2e_output"
SAMPLE_RATE = 16000
CHUNK_MS = 20
CHUNK_BYTES = int(SAMPLE_RATE * CHUNK_MS / 1000) * 2  # 16-bit mono


# ---------------------------------------------------------------------------
# 1. 用 Piper 合成"用户说的话"，作为输入音频（有参考文本，便于校验 STT）
# ---------------------------------------------------------------------------
def synthesize_input(text: str) -> Path:
    """Piper 合成 16kHz 单声道 wav。"""
    from piper import PiperVoice

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    raw_path = OUTPUT_DIR / "input_raw.wav"
    out_path = OUTPUT_DIR / "input_16k.wav"

    settings = va.load_settings()
    model_path = va.PIPER_DIR / f"{settings.piper_voice}.onnx"
    if not model_path.exists():
        raise FileNotFoundError(f"找不到 Piper 语音模型: {model_path}")

    logger.info(f"[1/4] Piper 合成输入音频: {text!r}")
    voice = PiperVoice.load(model_path)
    pcm = bytearray()
    sample_rate = 22050
    for chunk in voice.synthesize(text):
        pcm.extend(chunk.audio_int16_bytes)
        sample_rate = chunk.sample_rate

    with wave.open(str(raw_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))

    # 统一重采样到 16kHz（SenseVoice 的采样率）
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_path),
         "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(out_path)],
        check=True,
    )
    logger.info(f"      -> {out_path} ({sample_rate}Hz -> {SAMPLE_RATE}Hz)")
    return out_path


# ---------------------------------------------------------------------------
# 2. 模拟麦克风的输入源
# ---------------------------------------------------------------------------
class WavFileSource(FrameProcessor):
    """按 20ms 实时节奏推送 InputAudioRawFrame，播完后持续送静音。"""

    def __init__(self, wav_path: Path, stop_event: asyncio.Event):
        super().__init__()
        self._wav_path = wav_path
        self._stop_event = stop_event
        self._task: asyncio.Task | None = None
        self.sent_secs = 0.0
        self.speech_done_at: float | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)

        if isinstance(frame, StartFrame) and self._task is None:
            self._task = asyncio.create_task(self._feed())
        elif isinstance(frame, (EndFrame, CancelFrame)):
            self._cancel()

    def _cancel(self):
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    async def cleanup(self):
        self._cancel()
        await super().cleanup()

    async def _push(self, chunk: bytes):
        await self.push_frame(
            InputAudioRawFrame(audio=chunk, sample_rate=SAMPLE_RATE, num_channels=1)
        )

    async def _feed(self):
        with wave.open(str(self._wav_path), "rb") as wf:
            pcm = wf.readframes(wf.getnframes())
        silence = b"\x00" * CHUNK_BYTES

        try:
            for offset in range(0, len(pcm), CHUNK_BYTES):
                if self._stop_event.is_set():
                    return
                chunk = pcm[offset : offset + CHUNK_BYTES]
                if len(chunk) < CHUNK_BYTES:
                    chunk += b"\x00" * (CHUNK_BYTES - len(chunk))
                await self._push(chunk)
                self.sent_secs += CHUNK_MS / 1000
                await asyncio.sleep(CHUNK_MS / 1000)

            # 说完后继续送静音，等 VAD 判停 + LLM 回复 + TTS 合成
            self.speech_done_at = time.monotonic()
            logger.info(f"      音频已送完 ({self.sent_secs:.1f}s)，继续送静音等待回复")
            while not self._stop_event.is_set():
                await self._push(silence)
                await asyncio.sleep(CHUNK_MS / 1000)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - 收尾阶段不掩盖真实错误
            logger.warning(f"音频推送结束: {e}")


# ---------------------------------------------------------------------------
# 3. 采集输出的 sink（音频 + 机器人说完信号）
# ---------------------------------------------------------------------------
class RecordingSink(FrameProcessor):
    """采集 TTS 输出的音频，并在机器说完一轮时触发收尾。

    说明: 真实部署里 BotStoppedSpeakingFrame 由输出 transport 产生；headless 管道
    没有 transport，所以这里改用 TTSService 自己推的 TTSStoppedFrame。
    """

    def __init__(self, stop_event: asyncio.Event):
        super().__init__()
        self._stop_event = stop_event
        self.audio = bytearray()
        self.audio_sample_rate = 24000
        self.bot_spoke = False
        self.first_audio_at: float | None = None
        self.last_audio_at: float | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, OutputAudioRawFrame):
            now = time.monotonic()
            if self.first_audio_at is None and frame.audio:
                self.first_audio_at = now
            if frame.audio:
                self.last_audio_at = now
            self.audio.extend(frame.audio)
            self.audio_sample_rate = frame.sample_rate
        elif isinstance(frame, (BotStoppedSpeakingFrame, TTSStoppedFrame)):
            if self.audio:
                self.bot_spoke = True
                logger.info(f"      [TTS] 机器人播报结束 ({type(frame).__name__})")
                self._stop_event.set()

        await self.push_frame(frame, direction)

    def write_wav(self, path: Path) -> float:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.audio_sample_rate)
            wf.writeframes(bytes(self.audio))
        samples = np.frombuffer(bytes(self.audio), dtype=np.int16)
        return len(samples) / float(self.audio_sample_rate)


# ---------------------------------------------------------------------------
# 4. 观察者：捕获会被聚合器消费掉的帧（转录）以及文本/VAD 事件
# ---------------------------------------------------------------------------
class E2EObserver(BaseObserver):
    def __init__(self):
        # 只观察首次推送，否则同一帧会被每个处理器重复上报
        super().__init__(observe_every_push=False)
        self.transcripts: list[str] = []
        self.llm_text: list[str] = []
        self.vad_started = 0
        self.vad_stopped = 0
        self.tts_first_at: float | None = None

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame

        if isinstance(frame, TranscriptionFrame):
            self.transcripts.append(frame.text)
            logger.info(f"      [STT] {frame.text!r}")
        elif isinstance(frame, TextFrame):
            self.llm_text.append(frame.text)
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self.vad_started += 1
            logger.info("      [VAD] 用户开始说话")
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self.vad_stopped += 1
            logger.info("      [VAD] 用户说话结束")
        elif isinstance(frame, OutputAudioRawFrame) and self.tts_first_at is None:
            self.tts_first_at = time.monotonic()
            logger.info("      [TTS] 收到第一帧合成音频")


# ---------------------------------------------------------------------------
# 5. 主流程
# ---------------------------------------------------------------------------
def _normalize(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?;；:：\"'“”‘’（）()]", "", text)


def _similarity(reference: str, hypothesis: str) -> float:
    return difflib.SequenceMatcher(
        None, _normalize(reference), _normalize(hypothesis)
    ).ratio()


def _context_texts(context: LLMContext) -> tuple[str, str]:
    """从 LLMContext 里取用户/助手最后一轮文本。"""
    user_text = ""
    bot_text = ""
    for msg in context.get_messages():
        # LLMContextMessage 是 dict | LLMSpecificMessage 联合类型，非 dict 的跳过
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append(str(part.get("text", "")))
                elif isinstance(part, str):
                    parts.append(part)
            content = " ".join(parts)
        if not isinstance(content, str):
            continue
        if role in ("user", "developer"):
            user_text = content
        elif role == "assistant":
            bot_text = content
    return user_text, bot_text


async def run_e2e(reference_text: str, timeout: float) -> int:
    settings = va.load_settings()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    wav_path = synthesize_input(reference_text)

    logger.info(
        f"[2/4] 构建管道 (LLM={settings.llm_model}, STT={settings.funasr_model}, "
        f"TTS={settings.piper_voice})"
    )
    logger.info("      加载 FunASR 模型 (CPU)...")
    stt = va.build_stt(settings)
    logger.info("      加载 Piper 语音...")
    tts = va.build_tts(settings)
    llm = va.build_llm(settings)

    stop_event = asyncio.Event()
    source = WavFileSource(wav_path, stop_event)
    sink = RecordingSink(stop_event)
    observer = E2EObserver()

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [source, stt, user_aggregator, llm, tts, sink, assistant_aggregator]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=SAMPLE_RATE,
            audio_out_sample_rate=24000,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[observer],
    )
    runner = WorkerRunner(handle_sigint=True)
    await runner.add_workers(worker)

    logger.info("[3/4] 运行管道...")
    started = time.monotonic()
    runner_task = asyncio.create_task(runner.run())

    try:
        await asyncio.wait_for(stop_event.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        logger.error(f"超时 {timeout}s 未收到机器人回复")
    finally:
        stop_event.set()
        try:
            await worker.queue_frames([EndFrame()])
        except Exception as e:  # noqa: BLE001
            logger.debug(f"queue EndFrame: {e}")
        try:
            await asyncio.wait_for(runner_task, timeout=30)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            runner_task.cancel()
    elapsed = time.monotonic() - started

    logger.info("[4/4] 校验结果")

    reply_path = OUTPUT_DIR / "reply.wav"
    duration = sink.write_wav(reply_path)
    samples = (
        np.frombuffer(bytes(sink.audio), dtype=np.int16).astype(np.float32) / 32768.0
    )
    rms = float(np.sqrt((samples**2).mean())) if samples.size else 0.0

    ctx_user, ctx_bot = _context_texts(context)
    # context 里的内容是聚合器去重后的权威文本；observer 只用于抓 TranscriptionFrame
    transcript = ctx_user or " ".join(observer.transcripts).strip()
    llm_reply = ctx_bot or "".join(observer.llm_text).strip()
    similarity = _similarity(reference_text, transcript)

    latency = (
        f"{sink.first_audio_at - source.speech_done_at:.2f}s"
        if sink.first_audio_at and source.speech_done_at
        else "n/a"
    )

    checks: list[tuple[str, bool, str]] = [
        (
            "VAD 切分出语音段",
            observer.vad_started > 0 and observer.vad_stopped > 0,
            f"start={observer.vad_started} stop={observer.vad_stopped}",
        ),
        ("STT 有转录结果", bool(transcript), repr(transcript[:40])),
        ("STT 与参考文本相近 (>=0.50)", similarity >= 0.5, f"相似度 {similarity:.2f}"),
        ("LLM 有非空回复", bool(llm_reply), f"{len(llm_reply)} 字"),
        (
            "TTS 产出音频",
            len(sink.audio) > 0,
            f"{duration:.2f}s @ {sink.audio_sample_rate}Hz",
        ),
        ("TTS 音频非静音 (rms>=0.01)", rms >= 0.01, f"rms={rms:.4f}"),
        ("机器人完整说完", sink.bot_spoke, f"bot_spoke={sink.bot_spoke}"),
    ]

    print()
    print("=" * 66)
    print("端到端验证结果")
    print("=" * 66)
    print(f"参考文本 (输入音频内容) : {reference_text}")
    print(f"STT 转录结果           : {transcript}")
    print(f"LLM 回复               : {llm_reply}")
    print(f"TTS 输出               : {reply_path}  ({duration:.2f}s, rms={rms:.4f})")
    print(f"回复首字节延迟         : {latency}")
    print(f"总耗时                 : {elapsed:.1f}s")
    print("-" * 66)
    ok = True
    for name, passed, detail in checks:
        ok = ok and passed
        print(f"  [{'PASS' if passed else 'FAIL'}] {name:<30} {detail}")
    print("=" * 66)
    print("结论:", "端到端通过 ✅" if ok else "存在失败项 ❌")
    print()
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Pipecat 语音助手端到端验证 (headless)")
    parser.add_argument(
        "--text",
        default="今天天气不错，我们出去走走吧。",
        help="参考文本：会用 Piper 合成成输入音频，再送进 STT",
    )
    parser.add_argument("--timeout", type=float, default=180.0, help="等待回复的超时秒数")
    args = parser.parse_args()

    logger.remove()
    logger.add(
        sys.stderr,
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | <level>{message}</level>",
        level="INFO",
    )

    return asyncio.run(run_e2e(args.text, args.timeout))


if __name__ == "__main__":
    raise SystemExit(main())