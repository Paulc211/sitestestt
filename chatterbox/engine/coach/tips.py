"""What to do differently next stream: rules over the review's findings, each with its evidence.

A tip is only made when the night gives a reason for it, it points at the moment that earned it,
and it never asks for "more messages": the room's job is to be good company, not loud.
"""

from __future__ import annotations

from typing import Any

from engine.coach.review import mmss

NICE_TRIGGER = {
    "story": "a story",
    "question": "a question to chat",
    "spanish": "Spanish",
    "hype": "getting loud",
    "greeting": "the opening",
    "speech": "talking to chat",
    "driving": "narrating the drive",
    "menu": "the menu",
    "crash": "a crash",
    "death": "a death",
    "win": "a win",
    "cop": "the cops",
    "fail": "a near miss",
}


def _ev(t: float | str, text: str) -> dict[str, Any]:
    return {"at": t if isinstance(t, str) else mmss(float(t)), "text": text}


def make_tips(review: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    flat, drivers, natural, chem, card = (
        review["flat"],
        review["drivers"],
        review["natural"],
        review["chemistry"],
        review["scorecard"],
    )
    tips: list[dict[str, Any]] = []

    # 1. You asked and did not wait.
    if flat["talked_over"]:
        t = flat["talked_over"]
        tips.append(
            {
                "kind": "wait",
                "priority": 1,
                "title": "Wait after a question",
                "detail": (
                    f"You asked chat something {len(t)} time{'s' if len(t) != 1 else ''} and kept talking within "
                    f"{min(x['gap_s'] for x in t):.0f} s, before anyone could answer. Ask, then count to ten; "
                    f"the room needs a beat to pick it up."
                ),
                "evidence": [
                    _ev(
                        x["at"],
                        f"\u201c{x['text']}\u201d then \u201c{x['next']}\u201d {x['gap_s']:.0f} s later"
                        + (" (chat had started answering)" if x.get("room_had_started") else ""),
                    )
                    for x in t[:3]
                ],
            }
        )
    # 2. Away longer than you said.
    away = flat.get("away")
    if away and away.get("over_by_s") and away["over_by_s"] >= 60:
        tips.append(
            {
                "kind": "away",
                "priority": 2,
                "title": "Come back when you said you would",
                "detail": (
                    f"You said {away['promised_min']} minute{'s' if away['promised_min'] != 1 else ''} and were gone "
                    f"{away['gone']}. "
                    + (
                        f"The room filled in {away['nudges']} time{'s' if away['nudges'] != 1 else ''} and then sat there. "
                        if away["nudges"]
                        else "The room sat there. "
                    )
                    + "Say a real number, or leave the game running with something to look at."
                ),
                "evidence": [_ev(away["at"], f"\u201c{away['text']}\u201d")],
            }
        )
    # 3. Bids that got nothing.
    missed = flat["missed_bids"]
    if missed:
        by_why = {}
        for m in missed:
            by_why.setdefault(m["why_kind"], []).append(m)
        if "cap" in by_why:
            ms = by_why["cap"]
            tips.append(
                {
                    "kind": "cap",
                    "priority": 3,
                    "title": "Some of your best lines hit a full room",
                    "detail": (
                        f"{len(ms)} thing{'s' if len(ms) != 1 else ''} you said got nothing because the audience was already at its "
                        f"cap. Either raise the activity level or save the story for right after a quiet stretch, when the room has room."
                    ),
                    "evidence": [_ev(m["at"], f"\u201c{m['text']}\u201d") for m in ms[:3]],
                }
            )
        rest = [m for k, v in by_why.items() if k != "cap" for m in v]
        if rest:
            kinds = sorted({NICE_TRIGGER.get(m["trigger"], m["trigger"]) for m in rest})
            tips.append(
                {
                    "kind": "missed",
                    "priority": 4,
                    "title": "Finish the bid before the next corner",
                    "detail": (
                        f"{len(rest)} of your bids ({', '.join(kinds)}) got no reply. "
                        + (
                            "A crash or a chase took the room's attention within seconds. Park the car when you tell a story."
                            if any(m["why_kind"] == "cut_off" for m in rest)
                            else "Nobody bit. Point it at someone: a question about the car is Marcus's, a Spanish aside is Chuy's or Nessa's."
                        )
                    ),
                    "evidence": [_ev(m["at"], f"\u201c{m['text']}\u201d ({m['why']})") for m in rest[:3]],
                }
            )
    # 4. Who carried the night.
    you, game = drivers["you"], drivers["game"]
    bt = drivers.get("by_trigger", {})
    if game["share"] >= 0.55 and you["exchanges"]:
        best_you = max(
            ((k, v) for k, v in bt.items() if k not in ("crash", "death", "win", "cop", "driving", "menu")),
            key=lambda kv: kv[1]["avg_score"],
            default=None,
        )
        detail = (
            f"The game made {int(game['share'] * 100)}% of the room's lines (crashes, chases, the mission)."
        )
        if best_you and best_you[1]["avg_score"] >= game["avg_score"] * 0.8:
            detail += (
                f" When you did the talking, {NICE_TRIGGER.get(best_you[0], best_you[0])} scored {best_you[1]['avg_score']:.2f} against "
                f"{game['avg_score']:.2f} for the game. Narrate between events; you do not need a crash to have a room."
            )
        else:
            detail += " Your talking stretches scored lower than the game's moments. Try one story or one real question per quiet stretch and see what the room does with it."
        tips.append(
            {
                "kind": "driver",
                "priority": 5,
                "title": "Do not wait for the game to make the room",
                "detail": detail,
                "evidence": [],
            }
        )
    elif you["share"] >= 0.5:
        tips.append(
            {
                "kind": "driver",
                "priority": 6,
                "title": "You carried it; keep the game in the picture",
                "detail": f"{int(you['share'] * 100)}% of the room came from things you said. That is the hard part done. The game's moments are free energy: call them before they happen (\u201cwatch this corner\u201d) so the room is already looking.",
                "evidence": [],
            }
        )
    # 5. What worked above average: do it again.
    avg = card["avg_score"]
    for trig in ("story", "spanish", "question"):
        v = bt.get(trig)
        if v and v["exchanges"] >= 2 and v["avg_score"] >= max(0.3, avg * 1.15):
            if trig == "spanish" and natural["spanish_said"]:
                detail = f"You spoke Spanish {natural['spanish_said']} time{'s' if natural['spanish_said'] != 1 else ''} and got answered in Spanish {natural['spanish_answered']} of them. Those exchanges scored {v['avg_score']:.2f} against {avg:.2f} for the night. More of that."
            elif trig == "story":
                detail = f"Your stor{'ies' if v['exchanges'] != 1 else 'y'} scored {v['avg_score']:.2f} against {avg:.2f} for the night. Tell one more next stream, and tell it when the car is parked."
            else:
                detail = f"Your questions to chat scored {v['avg_score']:.2f} against {avg:.2f} for the night. Ask one per stretch, not three in a row, and wait for the answer."
            tips.append(
                {
                    "kind": f"more_{trig}",
                    "priority": 7,
                    "title": f"{NICE_TRIGGER[trig].capitalize()} works for you",
                    "detail": detail,
                    "evidence": [],
                }
            )
    # 6. Repetition.
    for run in flat["repetition"]:
        if run["voices"][-1] < max(run["voices"]):  # the room thinned out by the end of the run
            tips.append(
                {
                    "kind": "repetition",
                    "priority": 8,
                    "title": f"After the second {NICE_TRIGGER.get(run['trigger'], run['trigger']).removeprefix('a ')}, change something",
                    "detail": (
                        f"{run['count']} in a row between {run['from']} and {run['to']}: at most {max(run['voices'])} voice{'s' if max(run['voices']) != 1 else ''}, "
                        f"the last got {run['voices'][-1]}. The room runs out of things to say about the same thing. Swap cars, change the plan, or make the streak the bit yourself."
                    ),
                    "evidence": [
                        _ev(run["from"], f"{run['count']}x {run['trigger']}, voices {run['voices']}")
                    ],
                }
            )
            break
    # 7. Promises.
    broken = [m for m in review.get("remembers", []) if m["kind"] == "promise" and m.get("kept") is False]
    if broken:
        m = broken[0]
        tips.append(
            {
                "kind": "promise",
                "priority": 9,
                "title": "They heard what you promised",
                "detail": f"You said you would {m['text']}. You did not, and it is now in the audience's memory; expect it next stream. Keep it next time or own it as the bit.",
                "evidence": [],
            }
        )
    # 8. Dead air while you were there.
    dead = [d for d in flat["dead_air"] if not d["away"]]
    if len(dead) >= 2 or (dead and dead[0]["seconds"] >= 90):
        tips.append(
            {
                "kind": "dead_air",
                "priority": 10,
                "title": "Fill the quiet",
                "detail": f"{len(dead)} stretch{'es' if len(dead) != 1 else ''} of {min(d['seconds'] for d in dead)} s or more with nothing said and nothing happening. Reading the room back to itself works: tell them what you are doing and why.",
                "evidence": [_ev(d["from"], f"{d['seconds']} s quiet until {d['to']}") for d in dead[:3]],
            }
        )
    # 9. One-liners at you.
    if natural["share"] < 0.25 and natural["stacked_takes"] >= 3:
        best = natural.get("best")
        detail = f"{natural['stacked_takes']} times the room stacked one-liners at you with nobody replying to anybody."
        if best and best.get("summary"):
            detail += f" The stretch that read as a conversation ({best['from']}-{best['to']}): {best['summary']}. Give them more of what started that."
        tips.append(
            {
                "kind": "conversation",
                "priority": 11,
                "title": "Start things they can argue about",
                "detail": detail,
                "evidence": [],
            }
        )
    # 10. Someone never got going.
    quiet = [p for p in chem["personas"] if p["enabled"] and p["share"] < 0.06 and card["messages"] >= 20]
    if quiet:
        p = quiet[0]
        tips.append(
            {
                "kind": "persona",
                "priority": 12,
                "title": f"Give {p['handle']} something",
                "detail": f"{p['handle']} said {p['messages']} line{'s' if p['messages'] != 1 else ''} all night. They light up on {', '.join(NICE_TRIGGER.get(k, k) for k in p['lights_up_on'])}. One of those and they are in the room.",
                "evidence": [],
            }
        )
    tips.sort(key=lambda t: t["priority"])
    return tips[:limit]


def to_markdown(review: dict[str, Any]) -> str:
    c = review["scorecard"]
    d = review["drivers"]
    lines = [
        f"# Review: {review.get('title') or review['session_id']}",
        "",
        f"Night {review.get('night')} · {mmss(review['duration_s'])} · {c['messages']} lines in {c['exchanges']} exchanges",
        "",
        f"**{c['verdict']}**",
        "",
        "## Scorecard",
        "",
        "| | |",
        "|---|---|",
        f"| Entertaining | {c['entertaining']} / 100 |",
        f"| Read as conversation | {c['natural']}% of lines |",
        f"| Driven by | you {int(d['you']['share'] * 100)}% · game {int(d['game']['share'] * 100)}% · audience {int(d['audience']['share'] * 100)}% |",
        f"| Your bids picked up | {c['bids_picked_up']} of {c['bids']} |",
        f"| Questions talked over | {c['questions_talked_over']} |",
        f"| Dead air while you were there | {c['dead_air_stretches']} stretches, {c['dead_air_s']} s |",
        "",
        "## What worked",
        "",
    ]
    for h in review["highlights"]:
        lines.append(f"- **{h['at']}** {h['cause_text']} — score {h['score']:.2f}: {h['why']}")
        for ln in h["lines"]:
            lines.append(f"  - {ln['handle']}{' ↳ ' + ln['to'] if ln.get('to') else ''}: {ln['text']}")
    lines += ["", "## What fell flat", ""]
    f = review["flat"]
    for m in f["missed_bids"]:
        lines.append(f"- **{m['at']}** you said “{m['text']}” and got nothing: {m['why']}")
    for t in f["talked_over"]:
        lines.append(f"- **{t['at']}** you asked “{t['text']}” and kept talking {t['gap_s']:.0f} s later")
    if f.get("away"):
        a = f["away"]
        lines.append(
            f"- **{a['at']}** “{a['text']}”: gone {a['gone']}"
            + (
                f", {a['over_by_s'] // 60} min over what you said"
                if a.get("over_by_s") and a["over_by_s"] >= 60
                else ""
            )
        )
    for u in f["unanswered_nudges"]:
        lines.append(f"- **{u['at']}** the room nudged you (“{u['text']}”) and you did not answer")
    for r in f["repetition"]:
        lines.append(f"- **{r['from']}–{r['to']}** {r['count']}x {r['trigger']}: voices went {r['voices']}")
    for dd in f["dead_air"]:
        lines.append(
            f"- **{dd['from']}–{dd['to']}** {dd['seconds']} s of nothing"
            + (" (you were away)" if dd["away"] else "")
        )
    if f["count"] == 0 and not f["dead_air"]:
        lines.append("- nothing fell flat tonight")
    n = review["natural"]
    lines += [
        "",
        "## When it felt like a conversation",
        "",
        f"{n['share'] * 100:.0f}% of lines were part of an exchange where someone replied to someone or you answered the room. The room asked you {n['asked_you']} things; you answered {n['you_answered']}.",
    ]
    if n.get("best"):
        label = "Best stretch" if n["best"]["conversational"] else "Liveliest stretch (nothing threaded)"
        lines.append(f"- {label} **{n['best']['from']}–{n['best']['to']}**: {n['best']['summary']}")
    if n.get("worst"):
        lines.append(
            f"- Flattest stretch **{n['worst']['from']}–{n['worst']['to']}**: {n['worst']['summary']}"
        )
    ch = review["chemistry"]
    lines += ["", "## Who worked together", ""]
    for p in ch["pairs"][:4]:
        lines.append(
            f"- {p['a_handle']} and {p['b_handle']}: {p['replies']} replies, {p['together']} shared exchanges"
            + (f", argued about {', '.join(p['topics'])}" if p["topics"] else "")
            + f" (score {p['avg_score']:.2f} together)"
        )
    for nc in ch["never_crossed"][:3]:
        lines.append(f"- {nc['a_handle']} and {nc['b_handle']} never crossed paths")
    lines.append("")
    for p in ch["personas"]:
        lines.append(f"- {p['handle']}: {p['messages']} lines ({int(p['share'] * 100)}%), {p['note']}")
    lines += ["", "## Next stream", ""]
    for i, t in enumerate(review.get("tips", []), 1):
        lines.append(f"{i}. **{t['title']}.** {t['detail']}")
        for e in t["evidence"]:
            lines.append(f"   - {e['at']} {e['text']}")
    if review.get("remembers"):
        lines += ["", "## What they will remember", ""]
        for m in review["remembers"]:
            kept = "" if m.get("kept") is None else (" (kept)" if m["kept"] else " (not kept)")
            lines.append(f"- {m['kind']}: {m['text']}{kept}")
    tr = review.get("trend")
    if tr and tr.get("previous"):
        lines += ["", "## Compared with your last streams", ""]
        for k, v in tr["delta"].items():
            lines.append(f"- {k}: {v:+.0f}" if isinstance(v, (int, float)) else f"- {k}: {v}")
    mp = review.get("model_pass") or {}
    lines += [
        "",
        "---",
        f"Analysis: local rules ({review['method']})",
        f"Coaching model pass: {mp.get('note', 'not run')}",
    ]
    return "\n".join(lines) + "\n"
