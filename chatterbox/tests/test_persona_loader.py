"""The six shipped personas load, validate, and meet the M3 exit criteria."""

import shutil

import pytest

from engine.personas.model import PERSONAS_DIR, PersonaError, blacklisted, load_cast, parse_line


def test_six_personas_load_with_full_banks():
    cast = load_cast(PERSONAS_DIR)
    assert len(cast) == 6
    assert set(cast.personas) == {
        "ghost_of_tony",
        "dee_dee",
        "chuy_505",
        "gta_nerd_marcus",
        "quiet_ray",
        "nessa_og",
    }
    for p in cast:
        assert len(p.bank) >= 150, f"{p.id} bank has {len(p.bank)} lines"
        assert len(p.examples) >= 8
        assert len(p.bank_summary()) >= 14, f"{p.id} covers too few triggers"
        assert p.identity and p.voice.vocabulary
    assert len({p.color for p in cast}) == 6 and len({p.handle.lower() for p in cast}) == 6


def test_spanglish_present_for_chuy_and_nessa_and_absent_elsewhere():
    cast = load_cast(PERSONAS_DIR)
    for pid, minimum in (("chuy_505", 0.6), ("nessa_og", 0.25)):
        p = cast.get(pid)
        lc = p.language_counts()
        share = (lc["es"] + lc["mix"]) / len(p.bank)
        assert share >= minimum, f"{pid}: only {share:.0%} Spanish/Spanglish"
        assert p.voice.language_mix > 0
    for pid in ("ghost_of_tony", "gta_nerd_marcus", "quiet_ray"):
        assert load_cast(PERSONAS_DIR).get(pid).voice.language_mix == 0


def test_roast_lines_carry_heat_and_bits_reference_real_personas():
    cast = load_cast(PERSONAS_DIR)
    for p in cast:
        heats = [ln.heat for ln in p.lines_for("roast")]
        assert heats and all(h > 0 for h in heats), f"{p.id}: roast lines must declare heat"
    assert len(cast.bits) >= 3
    for b in cast.bits:
        assert b.participants <= set(cast.personas)


def test_line_prefix_parsing():
    ln = parse_line("heat=70: mix: compa you drive like my {name}", "roast")
    assert ln.heat == 70 and ln.lang == "mix" and ln.slots == ("name",) and ln.text.startswith("compa")
    with pytest.raises(PersonaError, match="unknown slot"):
        parse_line("hello {nope}", "speech")


def test_blacklist_is_whole_word():
    assert blacklisted("You brought hope.", ["bro"]) is None
    assert blacklisted("ok bro", ["bro"]) == "bro"
    assert blacklisted("really?", ["?"]) == "?"


@pytest.mark.parametrize(
    "mutation, message",
    [
        (("banks/ghost_of_tony.yaml", "  crash:\n", "  explode:\n"), "unknown trigger"),
        (
            ("banks/ghost_of_tony.yaml", '"the car did nothing wrong"', '"the {rocket} did nothing wrong"'),
            "unknown slot",
        ),
        (("banks/ghost_of_tony.yaml", '"sure"\n', '"sure"\n    - "sure"\n'), "duplicate line"),
        (("banks/ghost_of_tony.yaml", '"sure"\n', '"sure lol"\n'), "blacklisted"),
        (("ghost_of_tony.yaml", "to: dee_dee", "to: nobody"), "unknown persona"),
        (("ghost_of_tony.yaml", 'color: "#ff6b4a"', "color: orange"), "ghost_of_tony.yaml"),
        (("bits.yaml", "persona: quiet_ray", "persona: ghost_writer"), "unknown persona"),
    ],
)
def test_invalid_persona_data_is_rejected_with_a_readable_error(tmp_path, mutation, message):
    d = tmp_path / "personas"
    shutil.copytree(PERSONAS_DIR, d)
    rel, old, new = mutation
    f = d / rel
    text = f.read_text(encoding="utf-8")
    assert old in text
    f.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(Exception, match=message):
        load_cast(d)


def test_overrides_mute_and_adjust_activity_without_touching_the_bible():
    cast = load_cast(PERSONAS_DIR)
    cast.apply_overrides(
        {"ghost_of_tony": {"enabled": False, "activity": 0.1}, "unknown": {"enabled": False}}
    )
    assert not cast.get("ghost_of_tony").enabled and cast.get("ghost_of_tony").activity == 0.1
    assert len(cast.enabled()) == 5
    assert load_cast(PERSONAS_DIR).get("ghost_of_tony").enabled  # the files are unchanged
