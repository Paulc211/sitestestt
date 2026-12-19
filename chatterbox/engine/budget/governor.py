"""Cost governor: maps remaining budget to an activity tier.

Tiers (from docs/03 Part A4): rich > default > lean > lowcost > silent. In `silent` the
gateway is not asked at all; the audience runs on local banter only. M3's Director reads
the tier to decide how often and with which role to call.
"""

from __future__ import annotations

TIERS = ("rich", "default", "lean", "lowcost", "silent")


def tier_for(remaining_month_frac: float, remaining_session_frac: float, governor: str = "auto") -> str:
    if governor == "manual":
        return "default"
    f = min(remaining_month_frac, remaining_session_frac)
    if f <= 0.0:
        return "silent"
    if f < 0.10:
        return "lowcost"
    if f < 0.30:
        return "lean"
    return "default"


def paid_calls_allowed(tier: str) -> bool:
    return tier != "silent"
