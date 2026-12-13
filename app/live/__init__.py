"""直播字幕/听译：系统音频 → VAD → 本地 ASR → 翻译 → 置顶字幕。

模块划分：

- :mod:`app.live.audio`    WASAPI 回环/麦克风采集、降混、流式重采样
- :mod:`app.live.vad`      Silero VAD v6 流式切句
- :mod:`app.live.asr`      faster-whisper 本地识别、幻觉/重复过滤
- :mod:`app.live.models`   模型规格、断点续传下载与校验
- :mod:`app.live.translator` 直播专用提示词 + 现有引擎链
- :mod:`app.live.controller` 线程编排、状态、字幕更新
- :mod:`app.live.subtitle_window` 点击穿透的置顶字幕窗

离线管道（``pipeline``/``sources``/``sinks``）仍保留，供 ``--flow-test``、
``--selftest`` 和单元测试使用。
"""
from .asr import (
    AsrError,
    AsrResult,
    FasterWhisperAsr,
    LiveTextFilter,
    clean_asr_text,
    whisper_language,
)
from .audio import (
    AudioBackendError,
    AudioCaptureError,
    AudioTestResult,
    CaptureDevice,
    StreamResampler,
    SystemAudioCapture,
    list_capture_devices,
    read_audio_file,
    test_capture,
)
from .models import (
    DEFAULT_ENDPOINT,
    DEFAULT_MODEL_ID,
    MODEL_IDS,
    MODEL_SPECS,
    DownloadCancelled,
    ModelError,
    ModelSpec,
    download_model,
    is_installed,
    model_dir,
    model_spec,
    model_status,
)
from .pipeline import LiveSegment, LiveTranslatePipeline
from .segmenter import SentenceSegmenter
from .sinks import FileSink, Sink, SubtitleOverlaySink
from .sources import NullTextSource, TextSource, WasapiLoopbackSource
from .translator import (
    LIVE_PROMPT,
    LiveTranslateError,
    LiveTranslator,
    build_live_chain,
    live_prompt,
)
from .vad import (
    SAMPLE_RATE,
    SileroVadSession,
    SpeechSegment,
    VadError,
    VadSegmenter,
    default_vad_model_path,
)

__all__ = [
    "AsrError",
    "AsrResult",
    "AudioBackendError",
    "AudioCaptureError",
    "AudioTestResult",
    "CaptureDevice",
    "DEFAULT_ENDPOINT",
    "DEFAULT_MODEL_ID",
    "DownloadCancelled",
    "FasterWhisperAsr",
    "FileSink",
    "LIVE_PROMPT",
    "LiveSegment",
    "LiveTextFilter",
    "LiveTranslateError",
    "LiveTranslatePipeline",
    "LiveTranslator",
    "MODEL_IDS",
    "MODEL_SPECS",
    "ModelError",
    "ModelSpec",
    "NullTextSource",
    "SAMPLE_RATE",
    "SentenceSegmenter",
    "SileroVadSession",
    "Sink",
    "SpeechSegment",
    "StreamResampler",
    "SubtitleOverlaySink",
    "SystemAudioCapture",
    "TextSource",
    "VadError",
    "VadSegmenter",
    "WasapiLoopbackSource",
    "build_live_chain",
    "clean_asr_text",
    "default_vad_model_path",
    "download_model",
    "is_installed",
    "list_capture_devices",
    "live_prompt",
    "model_dir",
    "model_spec",
    "model_status",
    "read_audio_file",
    "test_capture",
    "whisper_language",
]
