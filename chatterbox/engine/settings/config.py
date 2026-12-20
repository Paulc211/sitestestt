"""Configuration: schema, loading, validation, saving and change notification."""

from __future__ import annotations

import logging
import shutil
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
    # Browser origins allowed to talk to the engine besides its own loopback origin (Vite dev server).
    dev_origins: list[str] = Field(default_factory=list)
    # Refuse any outbound TCP connect that is not loopback and not inside the ProviderGateway.
    network_guard: bool = True
    # Mutating HTTP calls and WebSocket controls need the per-launch token from /api/token.
    require_token: bool = True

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
    # Phase 1: simulated (mock) spend counts against the budget so the gate is exercised for real.
    count_simulated: bool = True
    # Per-call timeout. A call that exceeds it is held as `unknown`, not freed.
    call_timeout_s: float = Field(20.0, gt=0, le=300)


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
    # Reply delays are scaled by this. 1.0 = human-feeling pauses, 0 = instant (tests, fast scenario runs).
    time_scale: float = Field(1.0, ge=0.0, le=10.0)
    # Hard cap on audience messages per stream-minute at each activity level. The Director plans within it.
    pace: dict[Literal["low", "medium", "high"], int] = Field(
        default_factory=lambda: {"low": 4, "medium": 8, "high": 14}
    )
    key_moments: bool = True  # promote deaths, wins, crash streaks and high wanted levels to bigger beats


class CastOverride(BaseModel):
    enabled: bool | None = None
    activity: float | None = Field(None, ge=0.0, le=1.0)


class CastSection(BaseModel):
    overrides: dict[str, CastOverride] = Field(default_factory=dict)


class ProfileSection(BaseModel):
    nickname: str = Field("chief", min_length=1, max_length=24, description="what chat calls the streamer")
    game: str = Field("GTA", min_length=1, max_length=40)


class OBSSection(BaseModel):
    mode: Literal["mock", "websocket"] = "mock"  # websocket is Phase 2; in Phase 1 it falls back to mock
    host: str = "127.0.0.1"
    port: int = Field(4455, ge=1, le=65535)
    # Ask OBS to save the replay buffer when the Director finds a key moment at least this strong.
    auto_clip_key_moments: bool = True
    auto_clip_min_score: float = Field(0.85, ge=0.0, le=1.0)


class OverlaySection(BaseModel):
    style: Literal["cards", "compact"] = "cards"
    show_label: bool = True
    max_messages: int = Field(8, ge=1, le=30)
    message_ttl_s: float = Field(30, ge=3, le=600)  # a message fades out after this long
    font_scale: float = Field(1.0, ge=0.5, le=3.0)
    position: Literal["bottom-left", "bottom-right", "top-left", "top-right"] = "bottom-left"


class SessionSection(BaseModel):
    # Start a live session when the engine starts (if none is left open to recover). Off by default:
    # the streamer presses Start. Tests turn it on.
    auto_start: bool = False


class MemorySection(BaseModel):
    """Cross-night memory (M6). Everything here is local; the one model pass is a mock in Phase 1."""

    enabled: bool = True
    # How often a reaction may carry a memory instead of a plain line, when one fits.
    reference_chance: float = Field(0.35, ge=0.0, le=1.0)
    max_references_per_session: int = Field(10, ge=0, le=100)
    min_gap_s: float = Field(150.0, ge=0.0, le=3600.0)  # stream seconds between memory references
    reuse_gap_s: float = Field(45 * 60, ge=0.0)  # the same memory is not brought up twice within this
    stance_clash_chance: float = Field(0.35, ge=0.0, le=1.0)  # when a topic with opposite stances comes up
    max_clashes_per_session: int = Field(3, ge=0, le=50)
    consolidate_on_end: bool = True
    # Ask the `memory` role to refine the digest after the local pass. Mock in Phase 1: priced, ledgered,
    # returns the digest unchanged. Memories are written by the local pass whether or not this runs.
    model_pass: bool = True


class CoachSection(BaseModel):
    """The post-session review (M7). Local analysis of the night; the coaching model pass is a mock in Phase 1."""

    enabled: bool = True
    review_on_end: bool = True  # build the review when a session ends (after memory consolidation)
    bin_s: int = Field(60, ge=20, le=300)  # timeline resolution in stream seconds
    dead_air_s: float = Field(
        45.0, ge=10.0, le=600.0
    )  # quiet this long with nothing happening counts as dead air
    bid_window_s: float = Field(25.0, ge=5.0, le=120.0)  # how long the room has to pick up something you said
    highlights: int = Field(4, ge=1, le=10)
    tips: int = Field(5, ge=1, le=10)
    # Ask the `coaching` role to write the narrative from the local findings. Mock in Phase 1: priced,
    # ledgered, returns the findings unchanged; nothing from it is shown as coaching.
    model_pass: bool = True


class AppConfig(BaseModel):
    app: AppSection = Field(default_factory=AppSection)
    budget: BudgetSection = Field(default_factory=BudgetSection)
    roles: dict[str, RoleRoute]
    routing: RoutingSection = Field(default_factory=RoutingSection)
    director: DirectorSection = Field(default_factory=DirectorSection)
    cast: CastSection = Field(default_factory=CastSection)
    profile: ProfileSection = Field(default_factory=ProfileSection)
    obs: OBSSection = Field(default_factory=OBSSection)
    overlay: OverlaySection = Field(default_factory=OverlaySection)
    session: SessionSection = Field(default_factory=SessionSection)
    memory: MemorySection = Field(default_factory=MemorySection)
    coach: CoachSection = Field(default_factory=CoachSection)

    @field_validator("roles")
    @classmethod
    def _all_roles_present(cls, v: dict[str, RoleRoute]) -> dict[str, RoleRoute]:
        missing = [r for r in ROLE_NAMES if r not in v]
        if missing:
            raise ValueError(f"roles missing: {', '.join(missing)}")
        return v


def resolve_user_config(path: Path | str = DEFAULT_CONFIG) -> Path:
    """The file the engine actually edits.

    The shipped config is a read-only default (it lives in the install dir, or in the repo when run
    from source). When it is the one requested, copy it to the data dir on first run and use the copy.
    An explicit --config path is used as given.
    """
    from engine.paths import data_dir  # local import: paths has no dependency on this module

    path = Path(path)
    if path.resolve() != DEFAULT_CONFIG.resolve():
        return path
    shipped = load_config(path)
    user = data_dir(shipped.app.data_dir) / "config.yaml"
    if not user.exists():
        shutil.copy(path, user)
    return user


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
        self.path = resolve_user_config(path)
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
        data = self._config.model_dump(mode="json")
        # Cast overrides: keep only what the user actually set, so the file stays readable.
        data["cast"]["overrides"] = {
            pid: {k: v for k, v in o.items() if v is not None} for pid, o in data["cast"]["overrides"].items()
        }
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        tmp = self.path.with_suffix(".yaml.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path)  # atomic on the same filesystem


__all__ = [
    "ROLE_NAMES",
    "AppConfig",
    "ConfigManager",
    "ValidationError",
    "load_config",
    "resolve_user_config",
]
