"""Configuration: schema, loading, validation, saving and change notification."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from engine.paths import DEFAULT_CONFIG

log = logging.getLogger(__name__)

ROLE_NAMES = ("chat.default", "chat.keymoment", "vision", "memory", "coaching", "stt")


class AppSection(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(8711, ge=1024, le=65535)
    data_dir: str | None = None

    @field_validator("host")
    @classmethod
    def _local_only(cls, v: str) -> str:
        # The engine serves transcripts and screenshots; it must never bind to a public interface by default.
        if v not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("app.host must be a loopback address (127.0.0.1, localhost or ::1)")
        return v


class BudgetSection(BaseModel):
    monthly_usd: float = Field(25.0, ge=0)
    session_usd: float = Field(2.0, ge=0)
    soft_threshold: float = Field(0.8, gt=0, le=1)
    reset_day: int = Field(1, ge=1, le=28)
    governor: Literal["auto", "manual"] = "auto"
    allow_unverified_pricing: bool = False


class RoleRoute(BaseModel):
    provider: str
    model: str
    options: dict[str, Any] = Field(default_factory=dict)


class RoutingSection(BaseModel):
    keymoment_share: float = Field(0.2, ge=0, le=1)


class DirectorSection(BaseModel):
    activity: Literal["low", "medium", "high"] = "medium"
    language_mix: int = Field(40, ge=0, le=100)
    roast_level: int = Field(60, ge=0, le=100)
    silence_nudge_minutes: float = Field(4, ge=0.5, le=60)


class OBSSection(BaseModel):
    mode: Literal["mock", "websocket"] = "mock"
    host: str = "127.0.0.1"
    port: int = Field(4455, ge=1, le=65535)


class OverlaySection(BaseModel):
    style: Literal["cards", "compact"] = "cards"
    show_label: bool = True


class AppConfig(BaseModel):
    app: AppSection = Field(default_factory=AppSection)
    budget: BudgetSection = Field(default_factory=BudgetSection)
    roles: dict[str, RoleRoute]
    routing: RoutingSection = Field(default_factory=RoutingSection)
    director: DirectorSection = Field(default_factory=DirectorSection)
    obs: OBSSection = Field(default_factory=OBSSection)
    overlay: OverlaySection = Field(default_factory=OverlaySection)

    @field_validator("roles")
    @classmethod
    def _all_roles_present(cls, v: dict[str, RoleRoute]) -> dict[str, RoleRoute]:
        missing = [r for r in ROLE_NAMES if r not in v]
        if missing:
            raise ValueError(f"roles missing: {', '.join(missing)}")
        return v


def load_config(path: Path | str = DEFAULT_CONFIG) -> AppConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return AppConfig.model_validate(raw)


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


ChangeListener = Callable[[AppConfig, AppConfig, dict[str, Any]], None]


class ConfigManager:
    """Holds the live config; validates every change; notifies listeners; persists to YAML."""

    def __init__(self, path: Path | str = DEFAULT_CONFIG) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._config = load_config(self.path)
        self._listeners: list[ChangeListener] = []

    @property
    def config(self) -> AppConfig:
        return self._config

    def on_change(self, listener: ChangeListener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def update(self, patch: dict[str, Any], persist: bool = True) -> AppConfig:
        """Apply a partial update. Raises pydantic.ValidationError; nothing changes on failure."""
        with self._lock:
            merged = _deep_merge(self._config.model_dump(mode="json"), patch)
            new = AppConfig.model_validate(merged)  # may raise ValidationError
            old, self._config = self._config, new
            if persist:
                self.save()
        for listener in list(self._listeners):
            try:
                listener(old, new, patch)
            except Exception:
                log.exception("config listener failed")
        return new

    def reload(self) -> AppConfig:
        with self._lock:
            new = load_config(self.path)
            old, self._config = self._config, new
        for listener in list(self._listeners):
            listener(old, new, {"_reload": True})
        return new

    def save(self) -> None:
        text = yaml.safe_dump(self._config.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
        tmp = self.path.with_suffix(".yaml.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path)  # atomic on the same filesystem


__all__ = ["ROLE_NAMES", "AppConfig", "ConfigManager", "ValidationError", "load_config"]
