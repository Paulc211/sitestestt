import pytest
from pydantic import ValidationError

from engine.settings.config import ROLE_NAMES, ConfigManager, load_config


def test_shipped_config_loads_with_expected_defaults(config_path):
    cfg = load_config(config_path)
    assert cfg.budget.monthly_usd == 25.0
    assert cfg.budget.session_usd == 2.0
    assert cfg.budget.allow_unverified_pricing is False
    assert set(cfg.roles) >= set(ROLE_NAMES)
    assert all(r.provider == "mock" for r in cfg.roles.values()), "Phase 1 must ship with mock providers only"
    assert cfg.app.host == "127.0.0.1"


def test_invalid_update_is_rejected_and_nothing_changes(config_path):
    mgr = ConfigManager(config_path)
    before = mgr.config.model_dump()
    with pytest.raises(ValidationError):
        mgr.update({"budget": {"monthly_usd": -5}})
    with pytest.raises(ValidationError):
        mgr.update({"director": {"activity": "insane"}})
    with pytest.raises(ValidationError):
        mgr.update({"app": {"host": "0.0.0.0"}})  # must stay on loopback
    assert mgr.config.model_dump() == before


def test_missing_role_is_rejected(config_path):
    mgr = ConfigManager(config_path)
    roles = mgr.config.model_dump(mode="json")["roles"]
    del roles["vision"]
    with pytest.raises(ValidationError):
        mgr.update({"roles": None})  # type: ignore[arg-type]


def test_update_persists_and_notifies(config_path):
    mgr = ConfigManager(config_path)
    seen = []
    mgr.on_change(
        lambda old, new, patch: seen.append((old.budget.monthly_usd, new.budget.monthly_usd, patch))
    )
    mgr.update({"budget": {"monthly_usd": 10}})
    assert seen == [(25.0, 10.0, {"budget": {"monthly_usd": 10}})]
    # A fresh manager reads the persisted value back.
    assert ConfigManager(config_path).config.budget.monthly_usd == 10.0
    # Unrelated sections survived the deep merge.
    assert mgr.config.director.roast_level == 60


def test_reload_picks_up_hand_edits(config_path):
    mgr = ConfigManager(config_path)
    text = config_path.read_text(encoding="utf-8").replace("roast_level: 60", "roast_level: 90")
    config_path.write_text(text, encoding="utf-8")
    mgr.reload()
    assert mgr.config.director.roast_level == 90


def test_shipped_config_is_never_written_to(tmp_path, monkeypatch):
    """A live engine must edit the per-user copy in the data dir, not the file in the install/repo."""
    from engine.paths import DEFAULT_CONFIG
    from engine.settings.config import ConfigManager

    monkeypatch.setenv("CHATTERBOX_DATA_DIR", str(tmp_path / "data"))
    before = DEFAULT_CONFIG.read_bytes()
    cm = ConfigManager(DEFAULT_CONFIG)
    assert cm.path == tmp_path / "data" / "config.yaml" and cm.path.exists()
    cm.update({"budget": {"session_usd": 0}})
    assert DEFAULT_CONFIG.read_bytes() == before
    assert ConfigManager(DEFAULT_CONFIG).config.budget.session_usd == 0  # the user copy persisted
