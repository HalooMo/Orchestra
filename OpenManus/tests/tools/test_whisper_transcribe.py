"""Unit tests for whisper_transcribe (mocked openai-whisper)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.tool import whisper_transcribe as wt  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_model_cache():
    wt._model_cache.clear()
    yield
    wt._model_cache.clear()


@pytest.mark.asyncio
async def test_missing_path():
    tool = wt.WhisperTranscribe()
    result = await tool.execute(path="")
    assert result.error
    assert "path is required" in result.error


@pytest.mark.asyncio
async def test_file_not_found(tmp_path: Path):
    tool = wt.WhisperTranscribe()
    result = await tool.execute(path=str(tmp_path / "nope.ogg"))
    assert result.error
    assert "not found" in result.error.lower()


@pytest.mark.asyncio
async def test_bad_model(tmp_path: Path):
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFF")
    tool = wt.WhisperTranscribe()
    result = await tool.execute(path=str(audio), model="huge")
    assert result.error
    assert "Unknown model" in result.error


@pytest.mark.asyncio
async def test_transcribe_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    audio = tmp_path / "voice.ogg"
    audio.write_bytes(b"fake-ogg")

    class FakeModel:
        def transcribe(self, path, **kwargs):
            assert path == str(audio.resolve())
            assert kwargs.get("language") == "ru"
            return {"text": "  привет мир  ", "language": "ru"}

    def fake_load(name: str):
        assert name == "base"
        return FakeModel()

    monkeypatch.setattr(wt, "_load_model", fake_load)
    tool = wt.WhisperTranscribe()
    result = await tool.execute(path=str(audio), language="ru")
    assert not result.error
    assert "привет мир" in str(result.output)


@pytest.mark.asyncio
async def test_import_error_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    audio = tmp_path / "v.ogg"
    audio.write_bytes(b"x")

    def boom(name: str):
        raise RuntimeError(
            "openai-whisper is not installed. "
            "In env open_manus: pip install openai-whisper"
        )

    monkeypatch.setattr(wt, "_load_model", boom)
    tool = wt.WhisperTranscribe()
    result = await tool.execute(path=str(audio))
    assert result.error
    assert "openai-whisper is not installed" in result.error
