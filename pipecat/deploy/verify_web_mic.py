#!/usr/bin/env python3
"""
Web 版语音助手的「真实麦克风」端到端验证

做法：起一个真实的 Chromium（用系统麦克风，只自动授权不伪造设备），
打开 web_bot.py 提供的 /client/ 页面，点 Connect 建立 WebRTC，
然后通过扬声器播放一段已知语音 —— 让**真实麦克风**把它拾取进去，
最后从页面事件里取 userTranscript，与预期文本比对。

    ┌────────┐  paplay   ┌──────────┐  声学  ┌──────────┐
    │ 参考wav │ ────────► │  扬声器   │ ─────► │  麦克风   │
    └────────┘           └──────────┘        └────┬─────┘
                                                   │ WebRTC
                                          ┌────────▼────────┐
                                          │ web_bot.py 管道 │
                                          │ FunASR→LLM→Piper│
                                          └────────┬────────┘
                                                   │ botOutput 事件
                                             userTranscript 校验

前置：先启动服务
    bash run.sh --web          # 或 python web_bot.py -t webrtc --host 0.0.0.0

用法：
    python verify_web_mic.py
    python verify_web_mic.py --url http://localhost:7860/client/ --wav e2e_output/input_16k.wav
    python verify_web_mic.py --text "帮我把空调调到二十六度" --wav my.wav
"""

import argparse
import asyncio
import difflib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

import websockets

BASE_DIR = Path(__file__).resolve().parent

# 页面里的事件日志（每个事件渲染成一个按钮，文本形如 "17:35:33.871userTranscript{...}"）
_JS_EVENTS = """
(() => {
  const evts = [...document.querySelectorAll('button')]
    .map(b => (b.textContent || '').trim())
    .filter(t => /^\\d\\d:\\d\\d:\\d\\d\\.\\d+/.test(t));
  return JSON.stringify(evts);
})()
"""

# 等待页面就绪 → 点击 Connect → 确认连通（失败则重试）
_JS_DISCONNECT = """
(() => {
  const d = [...document.querySelectorAll('button')]
    .find(b => /^disconnect$/i.test((b.textContent || '').trim()));
  if (d) { d.click(); return 'disconnected'; }
  return 'none';
})()
"""

_JS_BOT_SPEAKING = """
(() => {
  const evts = [...document.querySelectorAll('button')].map(b => (b.textContent || '').trim())
    .filter(t => /^\\d\\d:\\d\\d:\\d\\d\\.\\d+/.test(t));
  const last = evts[evts.length - 1] || '';
  return JSON.stringify({
    last,
    initialized: evts.some(e => /transportStateChanged"initialized"/.test(e)),
    connected: evts.some(e => /botReady|transportStateChanged"ready"/.test(e)),
  });
})()
"""

# 应用刚加载时 Connect 按钮就已在 DOM 里，但此时 transport 尚未 initialized，
# 点了不生效。所以只在 initialized 之后才返回可点。
_JS_CLICK_CONNECT = """
(() => {
  const evts = [...document.querySelectorAll('button')].map(b => (b.textContent || '').trim())
    .filter(t => /^\\d\\d:\\d\\d:\\d\\d\\.\\d+/.test(t));
  const initialized = evts.some(e => /transportStateChanged"initialized"/.test(e));
  const btns = [...document.querySelectorAll('button')];
  const d = btns.find(b => /^disconnect$/i.test((b.textContent || '').trim()));
  if (d) return 'already-connected';
  if (!initialized) return 'waiting-transport';
  const c = btns.find(b => /^connect$/i.test((b.textContent || '').trim()));
  if (c && !c.disabled) { c.click(); return 'clicked'; }
  return 'waiting';
})()
"""


def find_chrome(explicit: str | None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("PI_CHROME")
    if env and Path(env).exists():
        return env
    for pat in (
        str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux64/chrome"),
        str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux/chrome"),
    ):
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        p = shutil.which(name)
        if p:
            return p
    raise SystemExit("找不到 Chromium，请用 --chrome 指定，或先 `bash install.sh`")


# ---------------------------------------------------------------------------
# CDP 小工具
# ---------------------------------------------------------------------------
class Page:
    def __init__(self, ws):
        self._ws = ws
        self._id = 0

    async def call(self, method: str, params: dict | None = None):
        self._id += 1
        mid = self._id
        await self._ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(await self._ws.recv())
            if msg.get("id") == mid:
                return msg

    async def js(self, expr: str):
        r = await self.call(
            "Runtime.evaluate",
            {"expression": expr, "awaitPromise": True, "returnByValue": True},
        )
        res = r.get("result", {})
        if "exceptionDetails" in res:
            raise RuntimeError(f"页面 JS 出错: {res['exceptionDetails'].get('text')}")
        return res.get("result", {}).get("value")


def _http_json(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def launch_chrome(chrome: str, url: str, port: int, profile: str) -> subprocess.Popen:
    shutil.rmtree(profile, ignore_errors=True)
    log = open(f"/tmp/pipecat-verify-chrome-{port}.log", "w")
    args = [
        chrome,
        "--no-sandbox",  # Ubuntu 23.10+ 默认禁用 user namespace，缺了会 FATAL
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        # 关键：只“自动点允许”，不使用 --use-fake-device-for-media-stream，
        # 这样才能走真实麦克风。
        "--use-fake-ui-for-media-stream",
        "--autoplay-policy=no-user-gesture-required",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-dev-shm-usage",
        url,
    ]
    return subprocess.Popen(args, stdout=log, stderr=log)


async def wait_for_page(port: int, timeout: float = 40.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            targets = _http_json(f"http://localhost:{port}/json")
        except Exception:
            await asyncio.sleep(1)
            continue
        pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        if pages:
            return pages[0]["webSocketDebuggerUrl"]
        await asyncio.sleep(1)
    raise TimeoutError("Chromium 调试端口没起来")


def with_lead_silence(wav: Path, seconds: float = 1.2) -> Path:
    """在参考音频前面补一段静音。

    不补的话经常丢第一个字（“今天天气不错” → “天气不错”）：WebRTC 刚就绪时
    采集链路和 AGC 还没稳定。补一段静音可让管道先把采集跑起来。
    """
    out = Path("/tmp") / "pipecat-verify-lead.wav"
    with wave.open(str(wav), "rb") as r:
        params = r.getparams()
        data = r.readframes(r.getnframes())
    frame_bytes = params.nchannels * params.sampwidth
    silence = b"\x00" * (int(params.framerate * seconds) * frame_bytes)
    with wave.open(str(out), "wb") as w:
        w.setparams(params)
        w.writeframes(silence + data)
    return out


def play_audio(wav: Path):
    for cmd, args in (
        ("paplay", [str(wav)]),
        ("pw-play", [str(wav)]),
        ("aplay", ["-q", str(wav)]),
        ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet", str(wav)]),
    ):
        if shutil.which(cmd):
            return subprocess.Popen([cmd, *args])
    raise SystemExit("找不到播放工具（paplay/pw-play/aplay/ffplay）")

def ensure_input_volume() -> None:
    """把默认输入源拉满到 100%。

    WebRTC 的 AGC 每跑一次就会把设备增益压低一档（实测 1.00 → 0.76 → 0.59 …）。
    低于约 0.8 后信噪比就不够了：VAD 反应迟纯、STT 开始出乱码（比如把
    “今天天气不错” 转成 “我马去做通”）。所以每次验证前都强制拉满，不靠阈值判断。
    """
    if not shutil.which("wpctl"):
        return
    try:
        out = subprocess.run(
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return

    m = re.search(r"Volume:\s*([\d.]+)", out)
    if not m:
        return
    vol = float(m.group(1))
    muted = "MUTED" in out
    if muted or vol < 0.99:
        subprocess.run(
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"], check=False
        )
        subprocess.run(
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SOURCE@", "1.0"], check=False
        )
        state = "已静音" if muted else f"为 {vol:.2f}"
        print(f"      麦克风音量{state}，已拉满到 100%（WebRTC AGC 会压低设备增益）")


def parse_transcripts(events: list[str]) -> list[str]:
    out = []
    for e in events:
        if "userTranscript" not in e:
            continue
        m = re.search(r"userTranscript(\{.*)", e)
        if not m:
            continue
        try:
            payload = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        text = (payload.get("text") or "").strip()
        if text:
            out.append(text)
    return out


def parse_bot_outputs(events: list[str]) -> list[str]:
    out = []
    for e in events:
        m = re.search(r"botOutput\(([^)]*)\):\s*(.+)$", e)
        if m and "spoken: new" in m.group(1):
            out.append(m.group(2).strip())
    return out


def parse_replies_after_last_transcript(events: list[str]) -> list[str]:
    """只取最后一条 userTranscript 之后产生的 botOutput。

    否则容易把开场问候当成“对测试语音的回复”。
    """
    idx = -1
    for i, e in enumerate(events):
        if "userTranscript" in e:
            idx = i
    return parse_bot_outputs(events[idx:]) if idx >= 0 else []


def _norm(t: str) -> str:
    # 去掉标点、空白、emoji（SenseVoice 会给非语音段落加 🎼 之类前缀），只留文字/数字
    return re.sub(r"[^\w\u4e00-\u9fff]", "", t)


async def run(args) -> int:
    base = args.url.rstrip("/")
    wav = Path(args.wav)
    if not wav.is_absolute():
        wav = BASE_DIR / wav
    if not wav.exists():
        print(f"找不到参考音频: {wav}（先跑一次 bash run.sh --e2e 生成）")
        return 2

    chrome = find_chrome(args.chrome)
    print(f"Chromium : {chrome}")
    print(f"页面     : {base}/")
    print(f"参考音频 : {wav}")

    proc = launch_chrome(chrome, f"{base}/", args.port, args.profile)
    try:
        ws_url = await wait_for_page(args.port)
        async with websockets.connect(ws_url, max_size=None) as ws:
            page = Page(ws)
            await page.call("Runtime.enable")

            # 1) 等页面就绪 → 点击 Connect
            print("\n[1/5] 等待页面就绪并连接 ...")
            ready = False
            for attempt in range(1, 4):
                clicked = "waiting"
                deadline = time.time() + 40
                while time.time() < deadline:
                    clicked = await page.js(_JS_CLICK_CONNECT)
                    if clicked in ("clicked", "already-connected"):
                        break
                    await asyncio.sleep(0.5)

                if clicked not in ("clicked", "already-connected"):
                    print(f"      第{attempt}次：页面未就绪（{clicked}）")
                    continue
                print(f"      第{attempt}次：{clicked}")

                # 2) 等 WebRTC 真正连上（看到 botReady / transport ready）
                deadline = time.time() + args.connect_timeout
                while time.time() < deadline:
                    state = json.loads(await page.js(_JS_BOT_SPEAKING))
                    if state.get("connected"):
                        ready = True
                        break
                    await asyncio.sleep(1)
                if ready:
                    break
                print(f"      第{attempt}次：{args.connect_timeout:.0f}s 内未连通，重试")
                await page.js(_JS_DISCONNECT)
                await asyncio.sleep(2)

            if not ready:
                print("      WebRTC 未连通（检查 web_bot.py 是否在运行、端口是否正确）")
                return 1
            print("[2/5] WebRTC 已连通")

            # 3) 等机器人说完开场白：连续两次检查都“已停止”才算真空闲
            #    （只查一次会卡在两句之间的停顿上，导致测试语音和开场白重叠）
            print("[3/5] 等待机器人空闲 ...")
            quiet = False
            deadline = time.time() + 60
            while time.time() < deadline:
                state = json.loads(await page.js(_JS_BOT_SPEAKING))
                if re.search(r"botStoppedSpeaking|userStoppedSpeaking", state.get("last", "")):
                    await asyncio.sleep(1.5)
                    again = json.loads(await page.js(_JS_BOT_SPEAKING))
                    if re.search(r"botStoppedSpeaking|userStoppedSpeaking", again.get("last", "")):
                        quiet = True
                        break
                await asyncio.sleep(1)
            print("      机器人已空闲" if quiet else "      未能确认空闲，直接继续")

            # 4) 放音 -> 真实麦克风拾取；拿不到有效转录就重试
            print(f"[4/5] 播放参考音频（扬声器 -> 麦克风），最多等 {args.timeout}s ...")
            playable = with_lead_silence(wav)
            transcripts: list[str] = []
            events: list[str] = []
            for attempt in range(1, 4):
                ensure_input_volume()
                # 采集链路刚建立时不稳，稍等一下再放音
                await asyncio.sleep(1.0)
                baseline = len(json.loads(await page.js(_JS_EVENTS)))
                player = play_audio(playable)

                deadline = time.time() + args.timeout
                while time.time() < deadline:
                    await asyncio.sleep(1.5)
                    events = json.loads(await page.js(_JS_EVENTS))[baseline:]
                    transcripts = parse_transcripts(events)
                    if transcripts and len(_norm(transcripts[-1])) >= 2:
                        break
                try:
                    player.terminate()
                except ProcessLookupError:
                    pass  # 已经自己播完了

                if transcripts and len(_norm(transcripts[-1])) >= 2:
                    break
                print(f"      第{attempt}次没拿到有效转录（{transcripts[-1] if transcripts else '(空)'!r}），重试")

            # 5) 等 LLM 回复 + TTS 回到浏览器（只认转录之后的回复）
            bot_outputs: list[str] = parse_replies_after_last_transcript(events)
            if not bot_outputs and transcripts and len(_norm(transcripts[-1])) >= 2:
                print("[5/5] 已转写，等待 LLM/TTS 回复 ...")
                reply_deadline = time.time() + args.reply_timeout
                while time.time() < reply_deadline:
                    await asyncio.sleep(1.5)
                    # 必须重新取事件：回复是在这一步之后才产生的
                    events = json.loads(await page.js(_JS_EVENTS))[baseline:]
                    bot_outputs = parse_replies_after_last_transcript(events)
                    if bot_outputs:
                        break
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    # ---------------- 判定 ----------------
    got = transcripts[-1] if transcripts else ""
    expected = args.text or ""
    sim = difflib.SequenceMatcher(None, _norm(expected), _norm(got)).ratio() if expected else None

    print("\n" + "=" * 66)
    print("Web 麦克风验证结果")
    print("=" * 66)
    print(f"参考文本（播放的内容） : {expected or '(未指定)'}")
    print(f"麦克风 -> STT 转录    : {got or '(空)'}")
    print(f"机器人回复（首个分句） : {bot_outputs[0] if bot_outputs else '(无)'}")
    if sim is not None:
        print(f"转录相似度            : {sim:.2f}")
    print("-" * 66)

    ok_stt = bool(got) and (sim is None or sim >= 0.5)
    ok_bot = bool(bot_outputs)
    print(f"  [{'PASS' if ok_stt else 'FAIL'}] 真实麦克风 -> WebRTC -> STT 得到文本")
    print(f"  [{'PASS' if ok_bot else 'FAIL'}] LLM -> TTS -> WebRTC 回到浏览器")
    ok = ok_stt and ok_bot
    print("=" * 66)
    print("结论:", "Web 麦克风端到端通过 ✅" if ok else "失败 ❌")
    return 0 if ok else 1


def main() -> int:
    p = argparse.ArgumentParser(description="Web 版语音助手真实麦克风端到端验证")
    p.add_argument("--url", default="http://localhost:7860/client/")
    p.add_argument("--wav", default="e2e_output/input_16k.wav", help="通过扬声器播放的参考音频")
    p.add_argument("--text", default="今天天气不错，我们出去走走吧。", help="参考音频对应的文本")
    p.add_argument("--chrome", default=None)
    p.add_argument("--port", type=int, default=9223, help="Chrome 调试端口")
    p.add_argument("--profile", default="/tmp/pipecat-verify-profile")
    p.add_argument("--timeout", type=float, default=45.0, help="等待转录的最长秒数")
    p.add_argument("--reply-timeout", type=float, default=40.0, help="等待 LLM+TTS 回复的最长秒数")
    p.add_argument("--connect-timeout", type=float, default=40.0, help="等待 WebRTC 连通的秒数")
    args = p.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())