"""The per-user state directory (``$XDG_STATE_HOME/agent-sandbox``), shared by every module that keeps host state
(mask sources, Portal secrets, the Host Browser profile). Never inside a Workspace (SPEC §4, ADR-0005)."""
from __future__ import annotations

import os
from pathlib import Path


def state_dir(*parts: str) -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base, "agent-sandbox", *parts)
