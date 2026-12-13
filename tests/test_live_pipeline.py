from __future__ import annotations

from pathlib import Path

from app.core.translate import ChainManager, EngineBase
from app.live import FileSink, LiveTranslatePipeline, NullTextSource


class _EchoEngine(EngineBase):
    id = "echo"
    display_name = "Echo"

    def translate(self, text: str, src: str, dst: str) -> str:
        return f"译:{text}"


def test_pipeline_segments_and_sink(tmp_path: Path) -> None:
    sink_path = tmp_path / "live.jsonl"
    pipeline = LiveTranslatePipeline(
        NullTextSource(["Hello world. This is", " a live translation test!"]),
        ChainManager([_EchoEngine()]),
        [FileSink(sink_path)],
        src="en",
        dst="zh-CN",
    )
    stats = pipeline.run()
    assert stats["segments"] == 2
    assert stats["errors"] == 0
    assert len(pipeline.segments) == 2
    assert pipeline.segments[0].translated == "译:Hello world."
    lines = sink_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 4  # 开始状态 + 2 句 + 结束状态
    assert "status" in lines[0]
    assert "status" in lines[-1]
    assert "source" in lines[1]


def test_pipeline_collects_engine_errors() -> None:
    class Failing(EngineBase):
        id = "bad"
        display_name = "Bad"

        def translate(self, text, src, dst):
            from app.core.translate import EngineError

            raise EngineError("boom")

    pipeline = LiveTranslatePipeline(
        NullTextSource(["Hello world."]), ChainManager([Failing()]), src="en", dst="zh-CN"
    )
    stats = pipeline.run()
    assert stats["segments"] == 0
    assert stats["errors"] == 1
    assert pipeline.errors
