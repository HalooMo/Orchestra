"""[orchestra].daemon_max_steps hard cap is 25."""

from __future__ import annotations

import sys
from pathlib import Path

OPENMANUS_ROOT = Path(__file__).resolve().parents[1]
ROOT = OPENMANUS_ROOT.parent
for p in (str(ROOT), str(OPENMANUS_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from admin.settings import MainSettings  # noqa: E402
from app.orchestra_settings import _from_mapping  # noqa: E402


def test_hard_cap_25_admin():
    s = MainSettings.from_mapping({"daemon_max_steps": 25})
    assert s.daemon_max_steps == 25
    s2 = MainSettings.from_mapping({"daemon_max_steps": 99})
    assert s2.daemon_max_steps == 25


def test_hard_cap_25_openmanus():
    s = _from_mapping({"daemon_max_steps": 25})
    assert s.daemon_max_steps == 25
    s2 = _from_mapping({"daemon_max_steps": 40})
    assert s2.daemon_max_steps == 25
