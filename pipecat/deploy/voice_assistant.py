#!/usr/bin/env python3
"""
FunASR + 百炼(Token Plan, Anthropic 兼容) + Piper 本地语音助手

链路: 麦克风 -> Silero VAD -> FunASR STT(本地 CPU) -> LLM(云端) -> Piper TTS(本地 CPU) -> 扬声器

本文件是 sound-ext/pipecat/deploy 的启动脚本，已按 pipecat 1.17.0 的 API 修正
（旧写法 FunASRSTTService(model=..., language=...)、LocalAudioTransportParams(sample_rate=...)
在当前版本会直接 TypeError）。组件构建函数 build_stt/build_tts/build_llm 也被
e2e_test.py 复用，避免两套配置漂移。

运行: python voice_assistant.py
"""

import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# 先加载配置再导入 pipecat：FunASR/ModelScope 在 import 阶段就会读取缓存目录环境变量
load_dotenv(BASE_DIR / "local.config")
load_dotenv()

# ---------------------------------------------------------------------------
# 模型缓存目录（所有模型都放这里）
# ---------------------------------------------------------------------------
MODEL_DIR = Path(os.environ.get("PIPECAT_MODEL_DIR", "/home/wangwei/wei/models")).expanduser()
PIPER_DIR = MODEL_DIR / "piper"
PIPER_DIR.mkdir(parents=True, exist_ok=True)
(MODEL_DIR / "modelscope").mkdir(parents=True, exist_ok=True)

os.environ.setdefault("MODELSCOPE_CACHE", str(MODEL_DIR / "modelscope"))
os.environ.setdefault("HF_HOME", str(MODEL_DIR / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(MODEL_DIR / "torch"))

# ---------------------------------------------------------------------------
# 以下 import 依赖上面的环境变量，必须放在后面
# ---------------------------------------------------------------------------
from anthropic import AsyncAnthropic  # noqa: E402
from loguru import logger  # noqa: E402

from pipecat.audio.vad.silero import SileroVADAnalyzer  # noqa: E402
from pipecat.frames.frames import LLMRunFrame  # noqa: E402
from pipecat.pipeline.pipeline import Pipeline  # noqa: E402
from pipecat.pipeline.worker import (  # noqa: E402
    PipelineParams,
    PipelineWorker,
    ProcessorUnusablePolicy,
)
from pipecat.processors.aggregators.llm_context import (  # noqa: E402
    LLMContext,
    LLMContextMessage,
)
from pipecat.processors.aggregators.llm_response_universal import (  # noqa: E402
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.anthropic.llm import AnthropicLLMService  # noqa: E402
from pipecat.services.funasr.stt import FunASRSTTService  # noqa: E402
from pipecat.services.piper.tts import PiperTTSService  # noqa: E402
from pipecat.transports.base_transport import BaseTransport  # noqa: E402
from pipecat.workers.runner import WorkerRunner  # noqa: E402

# 注意: pipecat.transports.local.audio 依赖 pyaudio，只在 main() 内部导入，
# 这样 headless 验证和 web 模式不会因为 pyaudio 缺失而 import 失败。

DEFAULT_SYSTEM_PROMPT = (
    "你是一个友好的中文语音助手。请用简洁、自然的中文回答用户问题。"
    "回答时避免使用emoji、特殊符号或列表格式，因为你的回答会被朗读出来。"
)


@dataclass
class VoiceAssistantSettings:
    """运行配置，全部来自环境变量 / local.config。"""

    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_max_tokens: int
    funasr_model: str
    funasr_language: str
    funasr_device: str
    piper_voice: str
    piper_length_scale: float
    system_prompt: str
    audio_in_device: int | None = None
    audio_out_device: int | None = None


def _optional_int(value: str | None) -> int | None:
    """空字符串/None 表示使用默认设备。"""
    if value is None or not value.strip():
        return None
    try:
        return int(value)
    except ValueError:
        logger.warning(f"忽略非法的设备索引: {value!r}")
        return None


def _env_number[T: (int, float)](
    name: str, default: T, cast: type[T]
) -> T:
    """读环境变量里的数字，非法值回退到默认值。"""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return cast(raw)
    except ValueError:
        logger.warning(f"{name}={raw!r} 不是合法数字，使用默认值 {default}")
        return default


def load_settings() -> VoiceAssistantSettings:
    api_key = os.environ.get("LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("缺少 LLM_API_KEY（请写在 local.config 或环境变量里）")

    return VoiceAssistantSettings(
        llm_api_key=api_key,
        llm_base_url=os.environ.get(
            "LLM_BASE_URL",
            "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic",
        ),
        # 注意：Token Plan 端点的模型 ID 是阿里自己的，不是 claude-*
        llm_model=os.environ.get("LLM_MODEL", "qwen3.8-flash"),
        llm_max_tokens=_env_number("LLM_MAX_TOKENS", 400, int),
        funasr_model=os.environ.get("FUNASR_MODEL", "iic/SenseVoiceSmall"),
        funasr_language=os.environ.get("FUNASR_LANGUAGE", "zh"),
        funasr_device=os.environ.get("FUNASR_DEVICE", "cpu"),
        piper_voice=os.environ.get("PIPER_VOICE", "zh_CN-huayan-medium"),
        piper_length_scale=_env_number("PIPER_LENGTH_SCALE", 1.0, float),
        system_prompt=os.environ.get("SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT),
        audio_in_device=_optional_int(os.environ.get("AUDIO_IN_DEVICE")),
        audio_out_device=_optional_int(os.environ.get("AUDIO_OUT_DEVICE")),
    )


# ---------------------------------------------------------------------------
# 组件构建（voice_assistant.py 与 e2e_test.py 共用）
# ---------------------------------------------------------------------------
def build_stt(settings: VoiceAssistantSettings) -> FunASRSTTService:
    """FunASR SenseVoice，本地 CPU。"""
    return FunASRSTTService(
        device=settings.funasr_device,
        settings=FunASRSTTService.Settings(
            model=settings.funasr_model,
            language=settings.funasr_language,  # type: ignore[arg-type]
        ),
    )


def build_tts(settings: VoiceAssistantSettings) -> PiperTTSService:
    """Piper，本地 CPU；语音模型落在 MODEL_DIR/piper。"""
    return PiperTTSService(
        download_dir=PIPER_DIR,
        settings=PiperTTSService.Settings(
            voice=settings.piper_voice,
            length_scale=settings.piper_length_scale,
        ),
    )


def build_llm(settings: VoiceAssistantSettings) -> AnthropicLLMService:
    """百炼 Token Plan 的 Anthropic 兼容端点。"""
    return AnthropicLLMService(
        api_key=settings.llm_api_key,
        client=AsyncAnthropic(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
        ),
        settings=AnthropicLLMService.Settings(
            model=settings.llm_model,
            system_instruction=settings.system_prompt,
            max_tokens=settings.llm_max_tokens,
            # qwen 系列默认会返回 thinking 块，语音助手只想要可直接朗读的正文。
            # 注意必须传 ThinkingConfig 对象：服务内部会调用 model_dump()，
            # 直接传 dict 会报 "'dict' object has no attribute 'model_dump'"。
            thinking=AnthropicLLMService.ThinkingConfig(type="disabled"),
        ),
    )


def greeting_message() -> LLMContextMessage:
    """开场问候消息。每次新建，避免多个 pipeline 共享同一个 dict 对象。"""
    return {
        "role": "developer",
        "content": "请向用户问好，并询问有什么可以帮助的。",
    }


def build_pipeline(
    transport: BaseTransport,
    settings: VoiceAssistantSettings,
) -> tuple[Pipeline, LLMContext]:
    """组装 STT -> VAD -> LLM -> TTS 管道。

    本地音频（voice_assistant.py）和 WebRTC（web_bot.py）只差一个 transport，
    管道结构完全一致，避免两份实现漂移。
    """
    stt = build_stt(settings)
    tts = build_tts(settings)
    llm = build_llm(settings)

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )
    return pipeline, context


def build_worker(pipeline: Pipeline, observers=None) -> PipelineWorker:
    """统一的 PipelineWorker 配置（VAD/LLM 采样率与 STT 需要的 16k 对齐）。"""
    return PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=16000,  # SenseVoice 需要 16 kHz
            audio_out_sample_rate=24000,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        processor_unusable_policy=ProcessorUnusablePolicy.END,
        observers=observers,
    )


async def start_greeting(worker: PipelineWorker, context: LLMContext) -> None:
    """让助手先开口问好（同时验证 LLM + TTS 通路）。"""
    context.add_message(greeting_message())
    await worker.queue_frames([LLMRunFrame()])


async def main() -> int:
    settings = load_settings()

    logger.info("=" * 62)
    logger.info("FunASR + 百炼(Anthropic) + Piper 语音助手")
    logger.info("=" * 62)
    logger.info(f"模型目录: {MODEL_DIR}")
    logger.info(f"LLM : {settings.llm_model} @ {settings.llm_base_url}")
    logger.info(
        f"STT : {settings.funasr_model} (device={settings.funasr_device}, "
        f"lang={settings.funasr_language})"
    )
    logger.info(f"TTS : {settings.piper_voice} ({PIPER_DIR})")

    from pipecat.transports.local.audio import (
        LocalAudioTransport,
        LocalAudioTransportParams,
    )

    transport = LocalAudioTransport(
        LocalAudioTransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=16000,  # SenseVoice 需要 16 kHz
            audio_out_sample_rate=24000,  # 与 PipelineParams 一致，TTS 会重采样
            audio_in_channels=1,
            audio_out_channels=1,
            input_device_index=settings.audio_in_device,
            output_device_index=settings.audio_out_device,
        )
    )

    logger.info("加载 FunASR / Piper / LLM ...")
    pipeline, context = build_pipeline(transport, settings)
    worker = build_worker(pipeline)

    runner = WorkerRunner()
    await runner.add_workers(worker)

    logger.info("=" * 62)
    logger.info("已启动，请对着麦克风说话；Ctrl+C 退出")
    logger.info("=" * 62)

    await start_greeting(worker, context)

    await runner.run()
    logger.info("语音助手已关闭")
    return 0


if __name__ == "__main__":
    logger.remove()
    logger.add(
        sys.stderr,
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan> - <level>{message}</level>",
        level=os.environ.get("LOG_LEVEL", "INFO"),
    )
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(0)