"""[orchestra].mode read/write and my_mode tool."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

OPENMANUS_ROOT = Path(__file__).resolve().parents[1]
ROOT = OPENMANUS_ROOT.parent
for p in (str(ROOT), str(OPENMANUS_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from admin.settings import MainSettings  # noqa: E402
from app.orchestra_mode import normalize_mode, read_mode, write_mode  # noqa: E402
from app.orchestra_settings import _from_mapping  # noqa: E402
from app.prompt.manus import SYSTEM_PROMPT  # noqa: E402
from app.tool.my_mode import MyMode  # noqa: E402


def test_normalize_aliases():
    assert normalize_mode("работа") == "work"
    assert normalize_mode("обучение") == "train"
    assert normalize_mode("nope") == "work"


def test_from_mapping_mode():
    assert MainSettings.from_mapping({"mode": "train"}).mode == "train"
    assert MainSettings.from_mapping({"mode": "обучение"}).mode == "train"
    assert MainSettings.from_mapping({"mode": "xyz"}).mode == "work"
    assert _from_mapping({"mode": "train"}).mode == "train"


def test_read_write_toml(tmp_path: Path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[orchestra]\nmain_url = \"http://127.0.0.1:8000\"\n", encoding="utf-8")
    assert read_mode(cfg) == "work"
    assert write_mode("train", cfg) == "train"
    assert read_mode(cfg) == "train"
    text = cfg.read_text(encoding="utf-8")
    assert 'mode = "train"' in text
    assert write_mode("work", cfg) == "work"
    assert read_mode(cfg) == "work"


def test_write_rejects_junk(tmp_path: Path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[orchestra]\nmode = \"work\"\n", encoding="utf-8")
    try:
        write_mode("foo", cfg)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
    assert read_mode(cfg) == "work"


def test_prompt_includes_mode():
    text = SYSTEM_PROMPT.format(directory="/tmp", mode="train")
    assert "Режим: train" in text
    assert "my_mode" in text


def test_tool_get_set(tmp_path: Path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[orchestra]\nmode = \"work\"\n", encoding="utf-8")
    tool = MyMode(config_path=str(cfg))

    got = asyncio.run(tool.execute(action="get_mode"))
    assert got.error is None
    assert "work" in str(got.output)

    setr = asyncio.run(tool.execute(action="set_mode", mode="обучение"))
    assert setr.error is None
    assert read_mode(cfg) == "train"

    bad = asyncio.run(tool.execute(action="set_mode", mode="nope"))
    assert bad.error
    assert read_mode(cfg) == "train"
