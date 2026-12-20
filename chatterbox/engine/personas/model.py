"""Persona data model and loader.

A persona is a YAML file (voice bible) plus a line bank. Both are data: users can edit or add
personas without touching code. The loader validates everything so a typo fails at startup
with a readable message instead of producing a silent, broken chatter.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from engine.paths import PROJECT_ROOT

PERSONAS_DIR = PROJECT_ROOT / "config" / "personas"

# Every trigger a line or a persona interest may use. The Director (M4) maps events onto these.
TRIGGERS = (
    "greeting",  # stream start / hello
    "speech",  # the streamer said something ordinary
    "question",  # the streamer asked chat something
    "crash",  # vehicle hit something
    "death",  # wasted / busted
    "win",  # clean move, mission passed, escape
    "fail",  # minor fumble, missed jump, stalled
    "cop",  # wanted level / police
    "driving",  # cruising, car talk
    "menu",  # in menus, loading, idle in UI
    "silence",  # nobody has said anything for a while
    "hype",  # loud moment, excitement
    "roast",  # direct jab at the streamer (heat-gated)
    "spanish",  # the streamer spoke Spanish
    "story",  # the streamer is telling a story
    "callback",  # refers to something said earlier ({said})
    "bit",  # lines used inside scripted bits
    # M6 memory: lines that only become eligible when the room remembers something
    "lore",  # a past episode, as a noun phrase ({lore}, {last_night})
    "promise",  # something the streamer said he would do ({promise})
    "joke",  # a running joke motif with its all-time count ({joke}, {count})
    "stance",  # the persona's own opinion on a topic ({stance}); clashes address {other}
)

# Slots a line may contain. The BanterEngine fills them from live context.
SLOTS = (
    "name",
    "car",
    "place",
    "crashes",
    "said",
    "game",
    "minutes",
    "other",
    # M6 memory slots
    "nights",  # nights this persona has attended (>= 2 when filled)
    "last_night",  # "last stream" / "two streams ago" / "a few streams back"
    "lore",
    "promise",
    "joke",
    "count",
    "stance",
    "total_crashes",
)
_SLOT_RE = re.compile(r"\{([a-z_]+)\}")
Lang = Literal["en", "es", "mix"]


class Voice(BaseModel):
    vocabulary: str
    sentence_length: Literal["very short", "short", "medium", "long"] = "short"
    punctuation: str = "lowercase, little punctuation"
    emoji_budget: int = Field(0, ge=0, le=3, description="max emoji per message")
    language_mix: int = Field(0, ge=0, le=100, description="0 = English only, 100 = Spanish only")
    caps: Literal["never", "rare", "for emphasis", "often"] = "rare"


class Relationship(BaseModel):
    to: str  # persona id or "streamer"
    kind: Literal["ally", "rival", "teases", "respects", "ignores", "crush", "protective", "regular"]
    note: str


class Opinion(BaseModel):
    """A stance this persona holds for good. Two personas with opposite sides on a topic disagree
    the same way every night; consolidation counts the rounds."""

    topic: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")  # elegy | cops | skill | tunnel | ...
    side: Literal["for", "against"]
    stance: str = Field(min_length=6, max_length=140)  # what they say, in their voice


class Motif(BaseModel):
    """A running-joke motif: counted from what the streamer says, quoted by the `joke` lines."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")
    label: str = Field(min_length=3, max_length=60)  # "the pole"
    trigger: str = "crash"  # which reaction this joke rides on
    keywords: list[str] = Field(min_length=1)

    @field_validator("trigger")
    @classmethod
    def _known_trigger(cls, v: str) -> str:
        if v not in TRIGGERS:
            raise ValueError(f"unknown trigger {v!r}")
        return v


class Line(BaseModel):
    text: str
    trigger: str
    lang: Lang = "en"
    heat: int = Field(0, ge=0, le=100, description="roast intensity; shown only if <= roast_level")
    slots: tuple[str, ...] = ()

    @field_validator("trigger")
    @classmethod
    def _known_trigger(cls, v: str) -> str:
        if v not in TRIGGERS:
            raise ValueError(f"unknown trigger {v!r}; known: {', '.join(TRIGGERS)}")
        return v


class Persona(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,31}$")
    handle: str = Field(min_length=3, max_length=25)
    name: str
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    archetype: str
    identity: str = Field(min_length=80)
    voice: Voice
    interests: dict[str, float] = Field(description="trigger -> weight 0..1; missing = 0.1")
    relationships: list[Relationship] = Field(default_factory=list)
    opinions: list[Opinion] = Field(default_factory=list)
    activity: float = Field(0.5, ge=0.0, le=1.0, description="how often this persona speaks")
    threshold: float = Field(0.3, ge=0.0, le=1.0, description="minimum salience to react; lurkers are high")
    examples: list[str] = Field(min_length=8, max_length=14)
    catchphrases: list[str] = Field(default_factory=list)
    blacklist: list[str] = Field(default_factory=list, description="phrases this persona never says")
    bank: list[Line] = Field(default_factory=list)
    enabled: bool = True

    @field_validator("interests")
    @classmethod
    def _interest_triggers(cls, v: dict[str, float]) -> dict[str, float]:
        bad = [t for t in v if t not in TRIGGERS]
        if bad:
            raise ValueError(f"unknown interest trigger(s): {bad}")
        if any(not 0 <= w <= 1 for w in v.values()):
            raise ValueError("interest weights must be within 0..1")
        return v

    def interest(self, trigger: str) -> float:
        return self.interests.get(trigger, 0.1)

    def opinion(self, topic: str) -> Opinion | None:
        return next((o for o in self.opinions if o.topic == topic), None)

    def relationship(self, other: str) -> Relationship | None:
        return next((r for r in self.relationships if r.to == other), None)

    def lines_for(self, trigger: str) -> list[Line]:
        return [ln for ln in self.bank if ln.trigger == trigger]

    def bank_summary(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for ln in self.bank:
            out[ln.trigger] = out.get(ln.trigger, 0) + 1
        return dict(sorted(out.items()))

    def language_counts(self) -> dict[str, int]:
        out = {"en": 0, "es": 0, "mix": 0}
        for ln in self.bank:
            out[ln.lang] += 1
        return out

    def public(self) -> dict:
        d = self.model_dump(exclude={"bank"})
        d["bank_size"] = len(self.bank)
        d["bank_by_trigger"] = self.bank_summary()
        d["languages"] = self.language_counts()
        return d


class BitStep(BaseModel):
    persona: str
    text: str
    delay_s: float = Field(2.0, ge=0.2, le=30)


class Bit(BaseModel):
    id: str
    trigger: str = "silence"
    cooldown_min: float = Field(120, ge=1)
    steps: list[BitStep] = Field(min_length=2, max_length=6)

    @model_validator(mode="after")
    def _participants(self) -> Bit:
        if len({s.persona for s in self.steps}) < 2:
            raise ValueError(f"bit {self.id!r} needs at least two personas")
        return self

    @property
    def participants(self) -> set[str]:
        return {s.persona for s in self.steps}


class PersonaError(ValueError):
    pass


# -- parsing -------------------------------------------------------------


def parse_line(raw: str, trigger: str) -> Line:
    """'es: no mames' -> Spanish; 'mix: ...' -> Spanglish; 'heat=70: ...' -> roast intensity. Prefixes may combine."""
    text, lang, heat = raw.strip(), "en", 0
    while True:
        m = re.match(r"^(es|mix|heat=\d{1,3}):\s*", text)
        if not m:
            break
        tag = m.group(1)
        if tag in ("es", "mix"):
            lang = tag  # type: ignore[assignment]
        else:
            heat = int(tag.split("=")[1])
        text = text[m.end() :]
    slots = tuple(_SLOT_RE.findall(text))
    unknown = [s for s in slots if s not in SLOTS]
    if unknown:
        raise PersonaError(f"line {raw!r} uses unknown slot(s) {unknown}; known: {SLOTS}")
    if not text:
        raise PersonaError(f"empty line under trigger {trigger!r}")
    return Line(text=text, trigger=trigger, lang=lang, heat=heat, slots=slots)  # type: ignore[arg-type]


def load_bank(path: Path) -> list[Line]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    lines: list[Line] = []
    for trigger, items in (raw.get("lines") or {}).items():
        if trigger not in TRIGGERS:
            raise PersonaError(f"{path.name}: unknown trigger {trigger!r}")
        for item in items or []:
            lines.append(parse_line(str(item), trigger))
    seen: set[str] = set()
    for ln in lines:
        key = ln.text.lower()
        if key in seen:
            raise PersonaError(f"{path.name}: duplicate line {ln.text!r}")
        seen.add(key)
    return lines


def load_persona(path: Path, banks_dir: Path | None = None) -> Persona:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    banks_dir = banks_dir or path.parent / "banks"
    bank_file = banks_dir / f"{raw.get('id', path.stem)}.yaml"
    try:
        p = Persona.model_validate(raw)
    except Exception as e:
        raise PersonaError(f"{path.name}: {e}") from e
    if bank_file.exists():
        p.bank = load_bank(bank_file)
    for ln in p.bank:
        hit = blacklisted(ln.text, p.blacklist)
        if hit:
            raise PersonaError(f"{path.name}: bank line {ln.text!r} contains blacklisted phrase {hit!r}")
    return p


def blacklisted(text: str, phrases: list[str]) -> str | None:
    """Whole-word match for word phrases ('bro' must not match 'brought'); plain substring for punctuation."""
    low = text.lower()
    for ph in phrases:
        p = ph.lower()
        if re.fullmatch(r"[a-z0-9' ]+", p):
            if re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", low):
                return ph
        elif p in low:
            return ph
    return None


class Cast:
    def __init__(self, personas: list[Persona], bits: list[Bit], motifs: list[Motif] | None = None) -> None:
        self.personas: dict[str, Persona] = {p.id: p for p in personas}
        self.bits = bits
        self.motifs: list[Motif] = motifs or []
        if len({m.id for m in self.motifs}) != len(self.motifs):
            raise PersonaError("duplicate motif ids")
        ids = set(self.personas)
        for p in personas:
            for r in p.relationships:
                if r.to != "streamer" and r.to not in ids:
                    raise PersonaError(f"{p.id}: relationship to unknown persona {r.to!r}")
        for b in bits:
            missing = b.participants - ids
            if missing:
                raise PersonaError(f"bit {b.id}: unknown persona(s) {sorted(missing)}")
        handles = [p.handle.lower() for p in personas]
        if len(handles) != len(set(handles)):
            raise PersonaError("duplicate persona handles")

    def __iter__(self):
        return iter(self.personas.values())

    def __len__(self) -> int:
        return len(self.personas)

    def get(self, pid: str) -> Persona:
        return self.personas[pid]

    def enabled(self) -> list[Persona]:
        return [p for p in self.personas.values() if p.enabled]

    def motif(self, motif_id: str) -> Motif | None:
        return next((m for m in self.motifs if m.id == motif_id), None)

    def stance_pairs(self, topic: str) -> list[tuple[Persona, Persona]]:
        """Enabled personas who hold opposite sides on a topic: (for, against) pairs."""
        pro = [p for p in self.enabled() if (o := p.opinion(topic)) and o.side == "for"]
        con = [p for p in self.enabled() if (o := p.opinion(topic)) and o.side == "against"]
        return [(a, b) for a in pro for b in con]

    def topics(self) -> set[str]:
        return {o.topic for p in self.personas.values() for o in p.opinions}

    def apply_overrides(self, overrides: dict[str, dict]) -> None:
        """Per-user tweaks from config.yaml: {persona_id: {enabled: bool, activity: float}}."""
        for pid, o in (overrides or {}).items():
            p = self.personas.get(pid)
            if p is None:
                continue
            if "enabled" in o:
                p.enabled = bool(o["enabled"])
            if "activity" in o and o["activity"] is not None:
                p.activity = max(0.0, min(1.0, float(o["activity"])))


def load_cast(directory: Path | str = PERSONAS_DIR) -> Cast:
    directory = Path(directory)
    personas = [
        load_persona(f)
        for f in sorted(directory.glob("*.yaml"))
        if f.name not in ("bits.yaml", "motifs.yaml")
    ]
    if not personas:
        raise PersonaError(f"no personas found in {directory}")
    bits_file = directory / "bits.yaml"
    bits: list[Bit] = []
    if bits_file.exists():
        raw = yaml.safe_load(bits_file.read_text(encoding="utf-8")) or {}
        bits = [Bit.model_validate(b) for b in raw.get("bits") or []]
    motifs_file = directory / "motifs.yaml"
    motifs: list[Motif] = []
    if motifs_file.exists():
        raw = yaml.safe_load(motifs_file.read_text(encoding="utf-8")) or {}
        motifs = [Motif.model_validate(m) for m in raw.get("motifs") or []]
    return Cast(personas, bits, motifs)
