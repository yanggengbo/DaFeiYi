"""生成直播字幕测试音频：edge-tts 日语 → 16k 单声道 WAV。

用法：.venv\\Scripts\\python.exe scripts\\make_live_sample.py
输出：tests/assets/live_ja.mp3 / tests/assets/live_ja.wav / live_ja.txt
需要联网（微软在线语音）与 faster-whisper 依赖里的 av。
"""
from __future__ import annotations

import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.live.audio import read_audio_file  # noqa: E402

TEXT = (
    "こんにちは、今日もライブ配信を見てくれてありがとうございます。"
    "このゲーム、本当に面白いですね。"
)


def main() -> int:
    assets = ROOT / "tests" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    mp3 = assets / "live_ja.mp3"
    wav = assets / "live_ja.wav"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "edge_tts",
            "--voice",
            "ja-JP-NanamiNeural",
            "--text",
            TEXT,
            "--write-media",
            str(mp3),
        ],
        check=True,
    )
    samples, rate = read_audio_file(mp3)
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(
            (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
        )
    (assets / "live_ja.txt").write_text(TEXT + "\n", encoding="utf-8")
    print(f"SAMPLE_MP3={mp3}")
    print(f"SAMPLE_WAV={wav} ({len(samples) / rate:.2f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
