import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    """A private copy of the shipped config and a private data dir per test."""
    monkeypatch.setenv("CHATTERBOX_DATA_DIR", str(tmp_path / "data"))
    dst = tmp_path / "config.yaml"
    shutil.copy(ROOT / "config" / "config.yaml", dst)
    return dst


@pytest.fixture
def app(config_path):
    from engine.app import create_app

    return create_app(config_path)
