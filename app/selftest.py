"""非 GUI 自检：配置、语言注册表、OCR 模型、引擎链、句段切分、直播字幕、电子宠物、朗读。"""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6 import QtCore, QtGui

from . import APP_DISPLAY_NAME, __version__, langs, reader, voice
from .config import Config
from .core import ocr as ocr_module
from .core import tts
from .core import voice_packs, voice_synth
from .core.translate import ChainManager, EngineBase, _split_for_limit, build_engine_chain
from .live import FileSink, LiveTranslatePipeline, NullTextSource, SentenceSegmenter
from .pet import behavior, pack


class _EchoEngine(EngineBase):
    id = "echo"
    display_name = "Echo（自检）"

    def translate(self, text: str, src: str, dst: str) -> str:
        return f"【译】{text}"


def _check_config() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="snaptrans_selftest_"))
    cfg = Config(path=tmp / "config.json")
    cfg.dst_lang = "zh-CN"
    cfg.set("engines.mymemory.email", "test@example.com")
    cfg.save()
    loaded = Config.load(tmp / "config.json")
    assert loaded.dst_lang == "zh-CN", "配置目标语言未持久化"
    assert loaded.engine_settings("mymemory").get("email") == "test@example.com", "引擎参数未持久化"
    assert loaded.hotkey("screenshot") == "Ctrl+Alt+S", "默认热键错误"


def _check_langs() -> None:
    errors = langs.registry_errors()
    assert not errors, "; ".join(errors)
    for code in ("en", "zh-CN"):
        assert langs.engine_code("mymemory", code), f"MyMemory 缺少 {code} 语言码"


def _check_ocr_models() -> None:
    ok, problems = ocr_module.model_status()
    assert ok, "; ".join(problems)


def _check_engine_chain() -> None:
    cfg = Config()
    chain = build_engine_chain(cfg)
    assert chain.engines, "默认配置应启用 MyMemory"
    for engine in chain.engines:
        assert langs.engine_code(engine.id, "en"), f"{engine.id} 缺少 en"
        assert langs.engine_code(engine.id, "zh-CN"), f"{engine.id} 缺少 zh-CN"
    chunks = _split_for_limit("a" * 600, 480)
    assert chunks and all(len(c.encode("utf-8")) <= 480 for c in chunks), "长文本切分失败"


def _check_segmenter() -> None:
    segmenter = SentenceSegmenter(max_len=120)
    result = segmenter.feed("Hello world. This is a test!")
    assert result == ["Hello world.", "This is a test!"], f"切分结果异常：{result}"
    result = segmenter.feed(" Mr. Smith went home. He said hello.")
    assert result == ["Mr. Smith went home.", "He said hello."], f"缩写处理异常：{result}"
    assert segmenter.flush() == []


def _check_live_pipeline() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="snaptrans_live_"))
    sink_path = tmp / "live.jsonl"
    pipeline = LiveTranslatePipeline(
        NullTextSource(["Hello world. This", " is a live test!"]),
        ChainManager([_EchoEngine()]),
        [FileSink(sink_path)],
        src="en",
        dst="zh-CN",
    )
    stats = pipeline.run()
    assert stats["segments"] == 2, f"直播管道句数异常：{stats}"
    assert sink_path.exists() and sink_path.read_text(encoding="utf-8").strip(), "直播管道未写出结果"


def _check_pet_pack() -> None:
    loaded = pack.load_pack(pack.builtin_pack_root(), builtin=True)
    assert loaded.id == pack.BUILTIN_PACK_ID, f"内置宠物 id 异常：{loaded.id}"
    for clip_name in ("idle", "idle_side", "idle_back", "happy", "drag", "sleep", "speak", "turn"):
        assert loaded.has_clip(clip_name), f"内置形象缺少动画片段 {clip_name}"
        clip = loaded.clip(clip_name)
        for frame in clip.frames:
            assert frame.path.is_file(), f"缺少精灵图：{frame.path}"
    assert loaded.line("pat"), "内置形象缺少摸头台词"


def _check_pet_behavior() -> None:
    now = [0.0]
    machine = behavior.PetBehavior(clock=lambda: now[0], idle_sleep_seconds=20.0)
    assert machine.update() == behavior.IDLE
    now[0] = 21.0
    assert machine.update() == behavior.SLEEP, "待机后应进入睡眠"
    assert machine.pat() == "wake", "睡觉时摸头应醒来"
    assert machine.update() == behavior.WAKE
    now[0] += 2.0
    assert machine.update() == behavior.IDLE
    assert machine.pat() == "pat", "醒着摸头应开心"
    machine.update()
    now[0] += 5.0
    assert machine.update() == behavior.IDLE
    machine.drag_begin()
    assert machine.update() == behavior.DRAG
    machine.drag_end()
    machine.update()
    now[0] += 5.0
    machine.update()
    machine.speak(2.0)
    assert machine.update() == behavior.SPEAK
    now[0] += 3.0
    assert machine.update() == behavior.IDLE


def _check_tts() -> None:
    profile = voice.VoiceProfile.from_config(
        {"provider": " system ", "voice": "  ", "rate": 99, "volume": 999}
    )
    assert profile.provider == "system"
    assert profile.rate == 10, f"语速应被限制在 -10~10：{profile.rate}"
    assert profile.voice == ""
    assert profile.volume == 100, f"音量应被限制在 0~100：{profile.volume}"
    assert voice.SYSTEM_PROVIDER in voice.providers(), "系统声线必须可用"

    infos = [
        tts.VoiceInfo("Microsoft Huihui Desktop", (0x0804,)),
        tts.VoiceInfo("Microsoft Zira Desktop", (0x0409,)),
        tts.VoiceInfo("Microsoft Hanhan Desktop", (0x0404,)),
    ]
    assert tts.choose_voice(infos, "", "zh-CN").name.startswith("Microsoft Huihui")
    assert tts.choose_voice(infos, "", "en").name.startswith("Microsoft Zira")
    assert tts.choose_voice(infos, "", "zh-TW").name.startswith("Microsoft Hanhan")
    assert tts.choose_voice(infos, "Zira", "zh-CN").name.startswith("Microsoft Zira")
    assert tts.choose_voice(infos, "missing-voice", "zh-CN").name.startswith("Microsoft Huihui")
    assert tts.choose_voice(infos, "", "ja") is None

    assert tts.prepare_text("<b>你好</b>\r\n\r\n世界") == "你好\n\n世界"
    seconds = tts.estimate_seconds("你好，世界。Hello world.")
    assert 1.0 <= seconds <= 5.0, f"朗读时长估算异常：{seconds}"
    assert tts.estimate_seconds("") == 0.0
    assert voice.should_auto_read(Config(), "短译文") is False
    assert voice.should_auto_read(Config(), "长" * (voice.AUTO_READ_LIMIT + 1)) is False


def _check_voice_packs() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="dafeiyi_voice_selftest_"))
    ref = tmp / "refs" / "refer.wav"
    ref.parent.mkdir(parents=True)
    ref.write_bytes(b"RIFF0000WAVE")
    store = voice_packs.VoicePackStore(tmp / "voices")
    pack = store.install(
        {
            "name": "自检声线",
            "type": "gptsovits",
            "ref_audio": str(ref),
            "langs": ["zh"],
        }
    )
    assert pack.id, "声线包 id 为空"
    assert store.get(pack.id) is not None, "声线包写入后无法读取"
    spec = pack.spec()
    assert Path(spec["ref_audio"]).is_file(), "声线包参考音频路径未正确解析"
    assert pack.supports("zh-CN") and not pack.supports("en"), "声线包语言匹配异常"
    entries = voice.provider_entries(store)
    kinds = {entry[2] for entry in entries}
    assert {"system", "edge", "pack"} <= kinds, f"声线来源列表异常：{entries}"
    auto = voice_synth.auto_edge_voice("zh-CN")
    assert auto is not None and auto.name == "zh-CN-YunyangNeural", "在线广播音默认音色异常"
    assert voice_synth.edge_voice_supports("zh-CN-YunyangNeural", "zh-CN")
    assert not voice_synth.edge_voice_supports("zh-CN-YunyangNeural", "en")


def _check_reader() -> None:
    def image(seed: int, size: int = 64) -> QtGui.QImage:
        raw = bytes(
            (x * 7 + y * 13 + seed * 31) % 256
            for y in range(size)
            for x in range(size)
        )
        return QtGui.QImage(
            raw, size, size, size, QtGui.QImage.Format.Format_Grayscale8
        ).copy()

    first = reader.frame_signature(image(1))
    assert len(first) == reader.SAMPLE_SIZE * reader.SAMPLE_SIZE, (
        f"画面指纹尺寸异常：{len(first)}"
    )
    assert reader.frame_difference(first, reader.frame_signature(image(1))) == 0.0
    assert reader.frame_difference(first, reader.frame_signature(image(2))) > 0.1
    assert reader.texts_similar("Hello world", " hello   world ") is True
    assert not reader.texts_similar("Hello world", "完全不同的另一页内容")
    config = Config()
    assert config.get("reader.auto_scroll", None) is True
    assert config.get("reader.newest_on_top", None) is False
    assert config.get("reader.show_frame", None) is True
    config.set("reader.interval_ms", 10)
    config.set("reader.settle_ms", 99999)
    config.set("reader.sensitivity", "crazy")
    config.set("reader.keep_entries", 0)
    config.set("reader.region", [0, 0, 400, 300])
    settings = reader.ReaderSettings.from_config(config)
    assert settings.interval_ms == 300, f"检测间隔未限幅：{settings.interval_ms}"
    assert settings.settle_ms == 2000
    assert settings.sensitivity == "medium"
    assert settings.keep_entries == 5
    assert settings.region is not None and settings.region.width() == 400

    # 可视化捕获框：几何/命中/缩放逻辑
    region = QtCore.QRect(100, 200, 400, 300)
    outer = reader.frame_outer_rect(region)
    assert outer.width() == region.width() + reader.FRAME_PAD * 2, "捕获框外框尺寸异常"
    assert outer.height() == region.height() + reader.FRAME_PAD * 2
    assert reader.frame_hit_test(region, region.center()) == reader.HIT_NONE, (
        "捕获区内部必须透明穿透"
    )
    ring_point = QtCore.QPoint(region.center().x(), outer.top() + 14)
    assert reader.frame_hit_test(region, ring_point) == reader.HIT_MOVE, "边框环应可拖动"
    corner_point = QtCore.QPoint(outer.left() + 3, outer.top() + 3)
    assert reader.frame_hit_test(region, corner_point) == (
        reader.HIT_LEFT | reader.HIT_TOP
    ), "左上角应可缩放"
    desktop = QtCore.QRect(0, 0, 1920, 1080)
    moved = reader.move_region(region, QtCore.QPoint(10, 20), desktop)
    assert moved.topLeft() == QtCore.QPoint(110, 220), f"移动捕获区异常：{moved}"
    resized = reader.resize_region(region, reader.HIT_RIGHT, QtCore.QPoint(30, 0), desktop)
    assert resized.width() == 430, f"缩放捕获区异常：{resized}"


def _check_live_audio() -> None:
    import numpy as np

    from .live.audio import StreamResampler, downmix_mono, level_percent
    from .live.vad import FRAME_SAMPLES, VadSegmenter, default_vad_model_path

    resampler = StreamResampler(48000, 16000)
    source = np.sin(np.arange(48000, dtype=np.float32) / 20.0).astype(np.float32)
    out = np.concatenate(
        [resampler.process(source[i : i + 1024]) for i in range(0, source.size, 1024)]
    )
    assert abs(out.size - 16000) <= 2, f"重采样长度异常：{out.size}"
    stereo = np.array([[1000, 3000], [-2000, 2000]], dtype=np.int16)
    mono = downmix_mono(stereo, 2)
    assert abs(float(mono[0]) - 2000 / 32768.0) < 1e-6, "立体声降混异常"
    assert level_percent(0.0) == 0 and level_percent(0.5) > 70

    probabilities = iter([0.0] * 5 + [0.9] * 20 + [0.0] * 30)
    segmenter = VadSegmenter(
        lambda _frame: next(probabilities, 0.0),
        min_speech_ms=250,
        min_silence_ms=500,
        pre_roll_ms=200,
    )
    audio = np.zeros(55 * FRAME_SAMPLES, dtype=np.float32)
    segments = segmenter.feed(audio) + segmenter.flush()
    assert segments, "VAD 未切出语音段"
    assert segments[0].duration > 0.5, f"VAD 段过短：{segments[0].duration}"
    assert default_vad_model_path().is_file(), "缺少 Silero VAD 模型"


def _check_live_models() -> None:
    from .live.models import MODEL_SPECS, is_installed, model_dir, model_status

    small = MODEL_SPECS["small"]
    assert small.repo == "Systran/faster-whisper-small", "默认模型仓库异常"
    assert "model.bin" in small.files and small.size_bytes > 400_000_000
    status = model_status(small, "")
    assert {"installed", "dir", "missing", "size"} <= set(status), "模型状态字段异常"
    assert isinstance(is_installed(model_dir(small), small), bool)


def run_selftest(verbose: bool = True) -> int:
    checks = [
        ("配置读写", _check_config),
        ("语言注册表", _check_langs),
        ("OCR 模型文件", _check_ocr_models),
        ("翻译引擎链", _check_engine_chain),
        ("句子切分", _check_segmenter),
        ("直播翻译管道", _check_live_pipeline),
        ("直播音频采集/重采样", _check_live_audio),
        ("直播识别模型规格", _check_live_models),
        ("电子宠物形象包", _check_pet_pack),
        ("电子宠物行为", _check_pet_behavior),
        ("朗读声线", _check_tts),
        ("AI 声线包", _check_voice_packs),
        ("阅读模式", _check_reader),
    ]
    failures: list[str] = []
    if verbose:
        print(f"{APP_DISPLAY_NAME} v{__version__} 自检")
        print("-" * 52)
    for name, fn in checks:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 自检需要展示全部问题
            failures.append(f"{name}: {exc}")
            if verbose:
                print(f"[FAIL] {name}: {exc}")
        else:
            if verbose:
                print(f"[ OK ] {name}")
    if verbose:
        print("-" * 52)
        print("全部通过" if not failures else f"{len(failures)} 项失败")
    return 0 if not failures else 1
