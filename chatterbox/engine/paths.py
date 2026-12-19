"""Where CHATTERBOX keeps its files. Resolved once, overridable for tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent  # .../chatterbox/engine
PROJECT_ROOT = PACKAGE_ROOT.parent  # .../chatterbox
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "config.yaml"
DEFAULT_PRICING = PROJECT_ROOT / "config" / "pricing.yaml"
UI_DIST = PROJECT_ROOT / "ui" / "dist"


def data_dir(configured: str | None = None) -> Path:
    """Per-user data directory: env override > config value > OS default."""
    env = os.environ.get("CHATTERBOX_DATA_DIR")
    if env:
        p = Path(env)
    elif configured:
        p = Path(configured).expanduser()
    elif sys.platform == "win32":
        p = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "CHATTERBOX"
    else:
        p = Path.home() / ".chatterbox"
    p.mkdir(parents=True, exist_ok=True)
    return p
