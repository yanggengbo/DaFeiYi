"""开发辅助：验证 AI 声线后端与播放链路。

用一个本地假 GPT-SoVITS / OpenAI 兼容服务返回静音 WAV，跑通
「声线包 → 后台合成 → MCI 播放 → finished」的完整流程；加 ``--edge``
时再验证一次真实的微软在线语音（需要联网）。

用法：
    python scripts/test_voice_backends.py
    python scripts/test_voice_backends.py --edge
"""
from __future__ import annotations

import argparse
import io
import sys
import tempfile
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtWidgets  # noqa: E402

from app.config import Config  # noqa: E402
from app.core import voice_synth  # noqa: E402
from app.core.voice_packs import VoicePackStore  # noqa: E402
from app.voice import TtsController  # noqa: E402


def _wav_bytes(seconds: float = 0.3) -> bytes:
    buffer = io.BytesIO()
    rate = 8000
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buffer.getvalue()


class _FakeTtsHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002 - 标准库签名
        pass

    def _reply(self, status: int, payload: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802 - 标准库接口
        path = self.path.split("?", 1)[0]
        if path in ("/set_gpt_weights", "/set_sovits_weights"):
            self._reply(200, b"ok", "text/plain")
            return
        if path == "/tts":
            self._reply(200, _wav_bytes(), "audio/wav")
            return
        self._reply(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802 - 标准库接口
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if path == "/audio/speech":
            self._reply(200, _wav_bytes(), "audio/wav")
            return
        self._reply(404, b"not found", "text/plain")


def _start_server() -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTtsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, f"http://127.0.0.1:{port}"


def _wait_for(predicate, timeout_ms: int = 20000) -> bool:
    loop = QtCore.QEventLoop()
    poll = QtCore.QTimer()
    poll.setInterval(20)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    poll.start()
    QtCore.QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    poll.stop()
    return bool(predicate())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--edge", action="store_true", help="额外测试微软在线语音（联网）")
    args = parser.parse_args()

    app = QtWidgets.QApplication(sys.argv[:1])
    tmp = Path(tempfile.mkdtemp(prefix="dafeiyi_voice_backend_"))
    server, endpoint = _start_server()
    ref_audio = tmp / "refer.wav"
    ref_audio.write_bytes(_wav_bytes(0.2))

    config = Config(path=tmp / "config.json")
    store = VoicePackStore(tmp / "voices")
    controller = TtsController(config, pack_store=store)
    results: dict[str, bool] = {}
    events: list[tuple] = []
    controller.started.connect(lambda *payload: events.append(("started", *payload[1:])))
    controller.finished.connect(lambda: events.append(("finished",)))
    controller.failed.connect(lambda message: events.append(("failed", message)))

    def run_speak(provider: str, timeout_ms: int = 20000) -> bool:
        events.clear()
        config.set("tts.provider", provider)
        controller.refresh_voices()
        ok = controller.speak("你好，这是声线测试。", "zh-CN", kind="test")
        finished = _wait_for(
            lambda: any(event[0] in ("finished", "failed") for event in events),
            timeout_ms,
        )
        failed = any(event[0] == "failed" for event in events)
        return bool(ok and finished and not failed)

    try:
        gpt_pack = store.install(
            {
                "name": "假曼波音",
                "type": "gptsovits",
                "endpoint": endpoint,
                "ref_audio": str(ref_audio),
                "ref_text": "你好",
                "langs": ["zh"],
            }
        )
        results["gptsovits_pack_installed"] = store.get(gpt_pack.id) is not None
        results["gptsovits_flow"] = run_speak(gpt_pack.id)
        results["gptsovits_summary"] = "假曼波音" in controller.default_summary("zh-CN")

        http_pack = store.install(
            {
                "name": "假 HTTP 声线",
                "type": "http",
                "url": f"{endpoint}/tts",
                "method": "GET",
                "query": {"text": "{text}"},
                "format": "wav",
            }
        )
        results["http_flow"] = run_speak(http_pack.id)

        openai_pack = store.install(
            {
                "name": "假 OpenAI 声线",
                "type": "openai",
                "base_url": endpoint,
                "voice": "alloy",
                "format": "wav",
            }
        )
        results["openai_flow"] = run_speak(openai_pack.id)

        if args.edge:
            if voice_synth.edge_available():
                results["edge_flow"] = run_speak("edge", timeout_ms=30000)
            else:
                results["edge_flow"] = False
    finally:
        controller.shutdown()
        server.shutdown()
        server.server_close()

    for name, ok in results.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    if any(event[0] == "failed" for event in events):
        print(f"[INFO] 最后一次失败信息：{events[-1]}")
    success = all(results.values())
    print("VOICE_BACKEND_TEST_PASS" if success else "VOICE_BACKEND_TEST_FAIL")
    app.quit()
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
