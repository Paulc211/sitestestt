"""M6: social memory. Consolidation, recall across nights, rationing, forgetting everywhere, the API."""

from __future__ import annotations

import itertools
import json
import time

import pytest
from fastapi.testclient import TestClient

from engine.director.director import Stimulus
from engine.memory.recall import last_night_phrase
from engine.personas.banter import Context
from engine.personas.model import PERSONAS_DIR, load_cast
from tests.conftest import BASE, auth_headers, patch_config, recv_until, ws_connect
from tests.sim import Sim


def _memory_msgs(sim: Sim) -> list[dict]:
    return [m for m in sim.messages if m.get("memory")]


# -- consolidation ------------------------------------------------------------------
async def test_first_night_writes_social_memory_not_random_facts(config_path):
    sim = Sim(config_path, seed=7, activity="medium")
    await sim.start()
    await sim.play()
    assert not _memory_msgs(sim), "a first night has nothing to remember yet"
    res = await sim.end()
    mem = res["memory"]
    con = sim.engine.store.connect()
    rows = [dict(r) for r in con.execute("SELECT * FROM memories")]
    kinds = {r["kind"] for r in rows}
    assert {"lore", "promise", "joke", "stat"} <= kinds
    lore = {r["text"] for r in rows if r["kind"] == "lore"}
    # Episodes the room lived through, phrased so a line can quote them.
    assert any("tunnel death" in t for t in lore) and any("chase" in t for t in lore)
    assert any("mission finally passing" in t for t in lore) and any("comeback" in t for t in lore)
    assert any(t.endswith("story") for t in lore)  # what he told chat
    # Who was there is recorded with the episode.
    who = [json.loads(r["participants"]) for r in rows if r["kind"] == "lore" and r["topic"] == "comeback"]
    assert who and who[0], "lore remembers which personas reacted"
    promises = {r["text"] for r in rows if r["kind"] == "promise"}
    assert "finish the Lester mission and not crash" in promises
    kept = {r["text"]: json.loads(r["data"])["kept"] for r in rows if r["kind"] == "promise"}
    assert kept["finish the Lester mission and not crash"] is False  # he crashed
    jokes = {r["topic"]: r["count"] for r in rows if r["kind"] == "joke"}
    assert jokes["one_more"] >= 2 and jokes["the_plan"] >= 2 and jokes["pole"] >= 1
    stats = {r["topic"]: r["count"] for r in rows if r["kind"] == "stat"}
    assert stats["crashes"] == 4 and stats["deaths"] == 1 and stats["wins"] == 1
    # Relationships: seeds from the voice bibles plus history from the night.
    rels = [dict(r) for r in con.execute("SELECT * FROM relationships")]
    you = {r["a"]: r for r in rels if r["b"] == "streamer"}
    assert set(you) == {p.id for p in sim.engine.cast} and all(r["shared_nights"] == 1 for r in you.values())
    assert you["nessa_og"]["dynamic"] == "protective" and you["ghost_of_tony"]["dynamic"] == "teases"
    assert any(r["b"] != "streamer" and r["interactions"] > 0 for r in rels), "personas addressed each other"
    # The model pass is a mock, priced and ledgered, and it wrote nothing.
    assert mem["model_pass"]["ran"] and mem["model_pass"]["mock"] and mem["model_pass"]["usd"] > 0
    assert all(r["source"] == "local" for r in rows)
    ledger = con.execute("SELECT role, provider, status FROM spend_ledger WHERE role='memory'").fetchall()
    assert len(ledger) == 1 and ledger[0]["provider"] == "mock" and ledger[0]["status"] == "settled"
    assert con.execute("SELECT consolidated_at FROM sessions").fetchone()[0]
    sim.close()


async def test_consolidation_is_idempotent(config_path):
    sim = Sim(config_path, seed=7)
    await sim.start()
    await sim.play()
    sid = sim.engine.sessions.current_id
    await sim.end()
    con = sim.engine.store.connect()
    before = sorted(
        (r["kind"], r["text"], r["count"]) for r in con.execute("SELECT kind, text, count FROM memories")
    )
    rel_before = sorted(
        tuple(r) for r in con.execute("SELECT a, b, interactions, shared_nights FROM relationships")
    )
    await sim.engine.consolidate(sid)
    after = sorted(
        (r["kind"], r["text"], r["count"]) for r in con.execute("SELECT kind, text, count FROM memories")
    )
    rel_after = sorted(
        tuple(r) for r in con.execute("SELECT a, b, interactions, shared_nights FROM relationships")
    )
    assert before == after and rel_before == rel_after
    sim.close()


async def test_budget_zero_still_saves_memories_locally(config_path):
    patch_config(config_path, {"budget": {"monthly_usd": 0}})
    sim = Sim(config_path, seed=7)
    await sim.start()
    await sim.play(until=200)
    res = await sim.end()
    assert res["memory"]["model_pass"]["ran"] is False and "budget" in res["memory"]["model_pass"]["reason"]
    n = sim.engine.store.connect().execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    assert n > 0
    sim.close()


# -- recall across nights -----------------------------------------------------------------
async def test_second_night_brings_up_the_first_once_in_a_while(config_path):
    """The M6 exit criterion: run the scenario twice and hear a callback to yesterday."""
    sim1 = Sim(config_path, seed=7, activity="medium")
    await sim1.start()
    await sim1.play()
    await sim1.end()
    sim1.close()
    sim2 = Sim(config_path, seed=11, activity="medium")
    await sim2.start()
    assert sim2.engine.sessions.night() == 2
    await sim2.play()
    recalled = _memory_msgs(sim2)
    assert recalled, "night two never referred to night one"
    cfg = sim2.engine.config_mgr.config.memory
    assert len(recalled) <= cfg.max_references_per_session
    ts = sorted(m["stream_ts"] for m in recalled)
    assert all(b - a >= cfg.min_gap_s - 1e-6 for a, b in itertools.pairwise(ts)), (
        "memory references too close"
    )
    kinds = {m["memory"]["kind"] for m in recalled}
    assert kinds <= {"lore", "promise", "joke", "stance_clash"}
    for m in recalled:
        assert "{" not in m["text"] and m["memory"]["night"] == 1 and m["kind"] == "memory"
        assert m["trigger"] in ("lore", "promise", "joke")
    # The persona who says it is one who cares about that kind of thing.
    cast = sim2.engine.cast
    assert all(cast.get(m["persona_id"]).interest(m["trigger"]) >= 0.4 for m in recalled)
    # Usage is recorded so the same memory is not worn out.
    used = (
        sim2.engine.store.connect().execute("SELECT COUNT(*) FROM memories WHERE times_used>0").fetchone()[0]
    )
    assert used == len({m["memory"]["id"] for m in recalled})
    # Night two's own events were not recalled as memories of night two (they are not consolidated yet).
    assert all(m["memory"]["night"] < 2 for m in recalled)
    await sim2.end()
    # Repeated episodes deepen one memory instead of duplicating it.
    con = sim2.engine.store.connect()
    dup = con.execute(
        "SELECT text, COUNT(*) AS n FROM memories WHERE kind='lore' GROUP BY text HAVING n>1"
    ).fetchall()
    assert not dup, [dict(r) for r in dup]
    assert con.execute("SELECT count FROM memories WHERE kind='lore' AND topic='comeback'").fetchone()[0] == 2
    assert con.execute("SELECT count FROM memories WHERE kind='stat' AND topic='crashes'").fetchone()[0] == 8
    you = con.execute(
        "SELECT shared_nights FROM relationships WHERE a='dee_dee' AND b='streamer'"
    ).fetchone()[0]
    assert you == 2
    sim2.close()


async def test_opening_greets_with_history_from_the_second_night(config_path):
    sim1 = Sim(config_path, seed=3)
    await sim1.start()
    await sim1.emit({"type": "speech", "text": "yo what's good chat, we're live"})
    first = [m for m in sim1.messages if m["kind"] == "opening"]
    assert first and all(m["trigger"] == "greeting" for m in first)
    await sim1.step_to(30)
    await sim1.emit({"type": "scene", "kind": "crash"})
    await sim1.end()
    sim1.close()
    sim2 = Sim(config_path, seed=3)
    await sim2.start()
    ctx = sim2.engine.recall.opening_context(Context(), sim2.engine.cast.get(first[0]["persona_id"]))
    assert ctx.nights == 2 and ctx.total_crashes == 1  # history is available to the greeting lines
    await sim2.emit({"type": "speech", "text": "yo what's good chat, we're live again"})
    opening = [m for m in sim2.messages if m["kind"] == "opening"]
    assert opening and all(m["trigger"] == "greeting" and "{" not in m["text"] for m in opening)
    sim2.close()


async def test_first_words_that_are_a_crash_get_a_reaction_not_a_greeting(config_path):
    sim = Sim(config_path, seed=3)
    await sim.start()
    await sim.emit({"type": "speech", "text": "I crashed into the wall"})
    assert sim.messages and all(m["trigger"] == "crash" for m in sim.messages)
    sim.close()


async def test_stance_clash_is_threaded_consistent_and_counted(config_path):
    sim = Sim(config_path, seed=5)
    sim.engine.config_mgr.update({"memory": {"stance_clash_chance": 1.0}}, persist=False)
    await sim.start()
    await sim.emit({"type": "speech", "text": "ok we're live, loading in"})
    await sim.step_to(60)
    await sim.emit({"type": "speech", "text": "grabbing the Elegy, this thing is clean"})
    clash = [m for m in sim.messages if m["kind"] == "stance"]
    assert len(clash) == 2, [m["text"] for m in sim.messages]
    a, b = clash
    assert (
        b["reply_to"] == a["id"]
        and b["addressed_to"] == a["persona_id"]
        and a["topic"] == b["topic"] == "elegy"
    )
    cast = sim.engine.cast
    sides = {cast.get(m["persona_id"]).opinion("elegy").side for m in clash}
    assert sides == {"for", "against"}
    for m in clash:  # each says their own stance, in their own words
        assert cast.get(m["persona_id"]).opinion("elegy").stance in m["text"]
    # Once per topic per night.
    await sim.step_to(400)
    await sim.emit({"type": "speech", "text": "the Elegy again, still clean"})
    assert len([m for m in sim.messages if m["kind"] == "stance"]) == 2
    await sim.end()
    row = (
        sim.engine.store.connect()
        .execute("SELECT text, count, participants FROM memories WHERE kind='stance_clash'")
        .fetchone()
    )
    assert row["text"] == "the Elegy debate" and row["count"] == 1
    assert set(json.loads(row["participants"])) == {a["persona_id"], b["persona_id"]}
    sim.close()


async def test_memory_disabled_means_no_references(config_path):
    sim1 = Sim(config_path, seed=7)
    await sim1.start()
    await sim1.play(until=300)
    await sim1.end()
    sim1.close()
    sim2 = Sim(config_path, seed=11)
    sim2.engine.config_mgr.update({"memory": {"enabled": False}}, persist=False)
    await sim2.start()
    await sim2.play(until=300)
    assert not _memory_msgs(sim2)
    sim2.close()


# -- forgetting ---------------------------------------------------------------------------
async def test_forget_removes_everywhere_even_from_a_planned_line(config_path):
    sim1 = Sim(config_path, seed=7)
    await sim1.start()
    await sim1.play()
    await sim1.end()
    sim1.close()
    sim2 = Sim(config_path, seed=11)
    await sim2.start()
    recall = sim2.engine.recall
    promise = next(m for m in recall.candidates("greeting") if m.kind == "promise")
    # Plan a beat that carries the memory, then forget it before it is performed.
    d = sim2.engine.chat.director
    beat = d.plan_opening(Stimulus("speech", "speech", "we're live"))
    assert beat and any(st.memory and st.memory.id == promise.id for st in beat.steps)
    assert recall.forget(promise.id)
    await sim2.engine.chat.perform(beat, "we're live")
    assert not any(m.get("memory") for m in sim2.messages), "a forgotten memory was spoken"
    assert promise.id not in {m.id for m in recall.candidates("greeting")}
    assert recall.list(kind="promise") == [] or all(m.id != promise.id for m in recall.list(kind="promise"))
    assert any(m.id == promise.id for m in recall.list(kind="promise", include_forgotten=True))
    # The slot it had reserved was given back.
    assert recall.references == 0
    # Restore brings it back; hard delete removes the row.
    assert recall.restore(promise.id) and recall.get(promise.id).forgotten is False
    assert recall.forget(promise.id, hard=True) and recall.get(promise.id) is None
    # Consolidating the same night again does not resurrect what was forgotten softly.
    lore = recall.list(kind="lore")[0]
    recall.forget(lore.id)
    await sim2.engine.consolidate(_first_session(sim2))
    assert recall.get(lore.id).forgotten is True
    sim2.close()


def _first_session(sim: Sim) -> str:
    return (
        sim.engine.store.connect()
        .execute("SELECT id FROM sessions ORDER BY started_at LIMIT 1")
        .fetchone()[0]
    )


def test_last_night_phrase():
    assert last_night_phrase(1, 2) == "last stream"
    assert last_night_phrase(1, 3) == "two streams ago"
    assert last_night_phrase(1, 5) == "a few streams back"
    assert last_night_phrase(1, 9) == "way back"
    assert last_night_phrase(None, 4) == "a while back"


# -- data ------------------------------------------------------------------------------
def test_every_persona_has_memory_lines_and_opinions_validate():
    cast = load_cast(PERSONAS_DIR)
    for p in cast:
        b = p.bank_summary()
        for trig in ("lore", "promise", "joke", "stance"):
            assert b.get(trig, 0) >= 4, f"{p.id} has too few {trig} lines"
        assert all("{stance}" in ln.text for ln in p.lines_for("stance"))
        assert any("{nights}" in ln.text for ln in p.lines_for("greeting"))
        assert any("{total_crashes}" in ln.text for ln in p.lines_for("crash"))
    assert len(cast.motifs) >= 6 and cast.motif("pole") is not None
    assert cast.stance_pairs("elegy") and cast.stance_pairs("cops")
    assert all(len(cast.stance_pairs(t)) >= 1 for t in cast.topics()), "every topic needs two sides"


# -- API ---------------------------------------------------------------------------------
def test_memory_api_list_edit_forget_restore_consolidate(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        h = auth_headers(c)
        with ws_connect(c) as ws:
            for text in (
                "ok the plan is simple, finish the Lester mission",
                "crashed into the pole",
                "the pole again",
            ):
                ws.send_json({"type": "say", "text": text})
                recv_until(ws, "chat.message")
        sid = c.get("/api/session").json()["id"]
        ended = c.post("/api/session/end", headers=h).json()
        assert ended["memory"]["promises"] == 1 and ended["memory"]["model_pass"]["mock"] is True
        assert c.get("/api/sessions").json()[0]["consolidated_at"]
        rows = c.get("/api/memory").json()
        assert rows and {r["kind"] for r in rows} >= {"promise", "joke"}
        promise = next(r for r in rows if r["kind"] == "promise")
        assert promise["text"] == "finish the Lester mission"
        assert c.get("/api/memory?kind=joke").json() and all(
            r["kind"] == "joke" for r in c.get("/api/memory?kind=joke").json()
        )
        assert c.get("/api/memory?q=pole").json()[0]["topic"] == "pole"
        s = c.get("/api/memory/summary").json()
        assert s["nights_remembered"] == 1 and s["total"] == len(rows)
        rels = c.get("/api/memory/relationships").json()
        assert any(r["b"] == "streamer" and r["shared_nights"] == 1 for r in rels)
        # writes need the token
        assert c.put(f"/api/memory/{promise['id']}", json={"text": "x"}).status_code in (401, 403)
        assert c.delete(f"/api/memory/{promise['id']}").status_code in (401, 403)
        edited = c.put(
            f"/api/memory/{promise['id']}",
            json={"text": "finish Lester, no crashes", "strength": 0.9},
            headers=h,
        ).json()
        assert edited["text"] == "finish Lester, no crashes" and edited["strength"] == 0.9
        assert c.put(f"/api/memory/{promise['id']}", json={"text": "  "}, headers=h).status_code == 422
        assert c.delete(f"/api/memory/{promise['id']}", headers=h).json()["ok"]
        assert all(r["id"] != promise["id"] for r in c.get("/api/memory").json())
        assert any(
            r["id"] == promise["id"] and r["forgotten"] for r in c.get("/api/memory?forgotten=true").json()
        )
        assert c.post(f"/api/memory/{promise['id']}/restore", headers=h).json()["ok"]
        assert any(r["id"] == promise["id"] for r in c.get("/api/memory").json())
        assert c.delete("/api/memory/999999", headers=h).status_code == 404
        # consolidate endpoint: idempotent unless forced; not for the live session
        assert c.post(f"/api/memory/consolidate/{sid}", headers=h).status_code == 409
        assert c.post(f"/api/memory/consolidate/{sid}?force=true", headers=h).json()["night"] == 1
        assert c.post("/api/memory/consolidate/nope", headers=h).status_code == 404
        c.post("/api/session/start", headers=h)
        live = c.get("/api/session").json()["id"]
        assert c.post(f"/api/memory/consolidate/{live}", headers=h).status_code == 409
        # forget a whole night, then everything
        assert c.post("/api/memory/forget", json={"session": sid}, headers=h).json()["ok"]
        assert c.post("/api/memory/forget", json={}, headers=h).status_code == 422
        assert c.post("/api/memory/forget", json={"all": True, "hard": True}, headers=h).json()["count"] >= 1
        assert c.get("/api/memory?forgotten=true").json() == []
        st = c.get("/api/status").json()
        assert st["memory"]["total"] == 0 and st["session"]["night"] == 2
        types = [e["type"] for e in c.get("/api/events").json()]
        assert "memory.consolidated" in types and "memory.changed" in types


def test_transcript_and_scene_events_are_persisted(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        with ws_connect(c) as ws:
            ws.send_json({"type": "say", "text": "crashed into the wall"})
            recv_until(ws, "chat.message")
        store = c.app.state.engine.store
        row = store.connect().execute("SELECT text, source FROM transcript_segments").fetchone()
        assert row["text"] == "crashed into the wall" and row["source"] == "typed"


@pytest.mark.parametrize("n", [1])
def test_night_ordinal_counts_sessions(config_path, n):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        h = auth_headers(c)
        assert c.get("/api/session").json()["night"] == 1
        c.post("/api/session/end", headers=h)
        c.post("/api/session/start", headers=h)
        assert c.get("/api/session").json()["night"] == 2
        hist = c.get("/api/sessions").json()
        assert [r["night"] for r in hist] == [2, 1]
        time.sleep(0)
