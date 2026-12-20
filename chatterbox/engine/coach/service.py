"""Coach: builds, stores and serves the post-session review.

`build()` runs the local analysis (`review.py`), adds the tips, fills in the reaction score of the
session's moments (the M5 placeholder), compares the night with the previous ones, stores the
document, and then makes one call on the `coaching` role through the ProviderGateway with the
findings. In Phase 1 that provider is the mock: priced and ledgered like the real pass, it returns
the findings unchanged and nothing it returns is shown as coaching. If the budget refuses the call
the review is already complete.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

from engine.budget.gate import BudgetExceeded
from engine.coach.review import REVIEW_VERSION, SessionData, analyze, build_exchanges
from engine.coach.tips import make_tips, to_markdown
from engine.memory.store import MemoryStore
from engine.personas.model import Cast
from engine.providers.base import ProviderError, Request
from engine.settings.config import CoachSection

log = logging.getLogger(__name__)

TREND_KEYS = {
    "entertaining": "entertaining",
    "natural": "natural",
    "you_share": "you share %",
    "bids_missed": "bids missed",
    "questions_talked_over": "questions talked over",
    "dead_air_s": "dead air s",
}


class Coach:
    def __init__(
        self,
        store: MemoryStore,
        cast: Cast,
        cfg: Callable[[], CoachSection],
        gateway: Any = None,
        gate: Any = None,
        defaults: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.cast = cast
        self._cfg = cfg
        self.gateway = gateway
        self.gate = gate
        self._defaults = defaults  # today's config, for sessions whose snapshot lacks a section

    @property
    def cfg(self) -> CoachSection:
        return self._cfg()

    # -- build --------------------------------------------------------------------
    def analyze(self, session_id: str) -> dict[str, Any]:
        """The local review, not stored: usable for a live session ("so far")."""
        data = SessionData(self.store, session_id, self._defaults() if self._defaults else None)
        review = analyze(data, self.cast, self.cfg)
        review["tips"] = make_tips(review, int(self.cfg.tips))
        review["trend"] = self.trend(session_id, review)
        return review

    async def build(self, session_id: str, store: bool = True) -> dict[str, Any]:
        review = self.analyze(session_id)
        self._score_moments(session_id)
        review["model_pass"] = (
            await self._model_pass(review)
            if self.cfg.model_pass and self.gateway
            else {
                "ran": False,
                "reason": "disabled",
                "note": "coaching model pass off; local analysis only",
            }
        )
        review["created_at"] = time.time()
        if store:
            self.store.connect().execute(
                "INSERT INTO reviews (session_id, created_at, version, json) VALUES (?,?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET created_at=excluded.created_at, version=excluded.version, json=excluded.json",
                (session_id, review["created_at"], REVIEW_VERSION, json.dumps(review)),
            )
        return review

    def stored(self, session_id: str) -> dict[str, Any] | None:
        row = (
            self.store.connect()
            .execute("SELECT version, json FROM reviews WHERE session_id=?", (session_id,))
            .fetchone()
        )
        if row is None or int(row["version"]) != REVIEW_VERSION:
            return None
        return json.loads(row["json"])

    async def get(self, session_id: str, rebuild: bool = False) -> dict[str, Any]:
        """Stored review if current, else built (and stored when the session has ended)."""
        if not rebuild:
            r = self.stored(session_id)
            if r is not None:
                return r
        row = self.store.connect().execute("SELECT state FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise KeyError(session_id)
        return await self.build(session_id, store=row["state"] == "ended")

    def latest_session(self) -> str | None:
        row = (
            self.store.connect()
            .execute(
                "SELECT id FROM sessions WHERE state='ended' AND ended_reason<>'abandoned' ORDER BY started_at DESC LIMIT 1"
            )
            .fetchone()
        )
        return row["id"] if row else None

    def markdown(self, review: dict[str, Any]) -> str:
        return to_markdown(review)

    # -- moments ------------------------------------------------------------------
    def _score_moments(self, session_id: str) -> int:
        """The reaction score of a moment is the score of the exchange it caused (M5 left a placeholder)."""
        data = SessionData(self.store, session_id, self._defaults() if self._defaults else None)
        ex = build_exchanges(data)
        con = self.store.connect()
        n = 0
        for mo in data.moments:
            t = mo["ts"] - data.t0
            if mo.get("marked_by") == "director":
                cands = [e for e in ex if e.key_moment and 0 <= e.t - t <= 20]
            else:
                cands = [e for e in ex if abs(e.t - t) <= 30]
            if not cands:
                continue
            best = max(cands, key=lambda e: e.score)
            con.execute("UPDATE moments SET reaction_score=? WHERE id=?", (best.score, mo["id"]))
            n += 1
        return n

    # -- trend --------------------------------------------------------------------
    def trend(self, session_id: str, review: dict[str, Any]) -> dict[str, Any]:
        con = self.store.connect()
        rows = con.execute(
            "SELECT r.session_id, r.json, s.started_at, s.title, s.night FROM reviews r JOIN sessions s ON s.id=r.session_id "
            "WHERE r.session_id<>? AND r.version=? AND s.state='ended' ORDER BY s.started_at DESC LIMIT 5",
            (session_id, REVIEW_VERSION),
        ).fetchall()
        previous = []
        for r in rows:
            c = json.loads(r["json"])["scorecard"]
            previous.append(
                {
                    "session_id": r["session_id"],
                    "title": r["title"],
                    "night": r["night"],
                    **{k: c.get(k) for k in TREND_KEYS},
                    "you_share": round(100 * float(c.get("you_share") or 0)),
                }
            )
        card = review["scorecard"]
        now = {k: card.get(k) for k in TREND_KEYS}
        now["you_share"] = round(100 * float(card.get("you_share") or 0))
        delta: dict[str, float] = {}
        if previous:
            for k, label in TREND_KEYS.items():
                vals = [float(p[k] or 0) for p in previous]
                delta[label] = round(float(now[k] or 0) - sum(vals) / len(vals), 1)
        return {"now": now, "previous": previous, "delta": delta, "labels": TREND_KEYS}

    # -- the mock coaching pass -------------------------------------------------------
    async def _model_pass(self, review: dict[str, Any]) -> dict[str, Any]:
        findings = _findings_text(review)
        try:
            resp = await self.gateway.call(
                Request(
                    role="coaching",
                    prompt=findings,
                    system=(
                        "You coach a streamer from a measured review of one night: what worked, what fell flat, "
                        "when it was a conversation, who worked together. Be specific and kind; never ask for more messages."
                    ),
                    max_output_tokens=500,
                    options={"mock_text": findings, "session": review["session_id"]},
                ),
                review["session_id"],
            )
        except BudgetExceeded as e:
            return {
                "ran": False,
                "reason": f"budget: {e.scope}",
                "note": "review complete; coaching model pass skipped",
            }
        except ProviderError as e:
            return {
                "ran": False,
                "reason": f"provider: {type(e).__name__}",
                "note": "review complete; coaching model pass failed",
            }
        usd = self.gateway.pricing.get(resp.model).cost(resp.usage)
        mock = resp.provider in ("mock", "local")
        return {
            "ran": True,
            "provider": resp.provider,
            "model": resp.model,
            "usd": round(usd, 6),
            "mock": mock,
            "note": "mock: findings echoed back, nothing shown from it"
            if mock
            else "model output not applied (Phase 2)",
        }


def _findings_text(review: dict[str, Any]) -> str:
    c = review["scorecard"]
    parts = [
        f"verdict: {c['verdict']}",
        f"entertaining {c['entertaining']}/100, natural {c['natural']}%, bids {c['bids_picked_up']}/{c['bids']}, talked over {c['questions_talked_over']}, dead air {c['dead_air_s']}s",
        "highlights: " + "; ".join(f"{h['at']} {h['cause_text']} ({h['why']})" for h in review["highlights"]),
        "flat: " + "; ".join(f"{m['at']} {m['text']} ({m['why']})" for m in review["flat"]["missed_bids"]),
        "tips: " + "; ".join(t["title"] for t in review.get("tips", [])),
    ]
    return "\n".join(parts)
