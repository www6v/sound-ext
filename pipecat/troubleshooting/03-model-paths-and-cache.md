# 03 · 让模型全部落到指定目录

## 现象

明明设置了缓存目录，模型还是下到 `~/.cache/modelscope` 或 `~/.cache/huggingface`，
把系统盘撑大。

## 原因

**ModelScope / HuggingFace / torch 是在 `import` 阶段读取缓存目录环境变量的**，
不是用到时才读。如果你的代码长这样：

```python
import funasr                      # ← 这里就把缓存路径定下来了
os.environ["MODELSCOPE_CACHE"] = "/home/wangwei/wei/models/modelscope"
```

那环境变量设得太晚，完全不生效。

## 正确做法

`deploy/voice_assistant.py` 里把这些都放在**所有相关 import 之前**：

```python
BASE_DIR = Path(__file__).resolve().parent

# 1) 先加载配置
load_dotenv(BASE_DIR / "local.config")

# 2) 再定缓存目录
MODEL_DIR = Path(os.environ.get("PIPECAT_MODEL_DIR", "/home/wangwei/wei/models")).expanduser()
PIPER_DIR = MODEL_DIR / "piper"
PIPER_DIR.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("MODELSCOPE_CACHE", str(MODEL_DIR / "modelscope"))
os.environ.setdefault("HF_HOME", str(MODEL_DIR / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(MODEL_DIR / "torch"))

# 3) 最后才 import（这些 import 依赖上面的变量）
from pipecat.audio.vad.silero import SileroVADAnalyzer
...
```

用 `setdefault` 而不是直接赋值，这样外部显式设置的环境变量仍然优先。

Piper 不走环境变量，走服务参数：

```python
PiperTTSService(
    download_dir=PIPER_DIR,          # ← 语音模型落在这里
    settings=PiperTTSService.Settings(voice=settings.piper_voice, ...),
)
```

## 配置项

`deploy/local.config`：

```ini
PIPECAT_MODEL_DIR=/home/wangwei/wei/models
FUNASR_MODEL=iic/SenseVoiceSmall
PIPER_VOICE=zh_CN-huayan-medium
```

## 验证

```bash
ls -la /home/wangwei/wei/models
# 期望看到（实测大小）：
#   modelscope/models/iic--SenseVoiceSmall/   ~897 MB
#   piper/zh_CN-huayan-medium.onnx(+.json)    ~61 MB
#   huggingface/  torch/                      （VAD 等用到时才会有内容）
```

程序启动时会打印 `模型目录: /home/wangwei/wei/models`，可用来确认配置生效。

## 补充：预下载

`deploy/prefetch_models.py` 用同样的一套环境变量，把 STT 和 TTS 模型提前拉下来，
避免第一次对话时才下载（首次启动会看起来"卡住"）。