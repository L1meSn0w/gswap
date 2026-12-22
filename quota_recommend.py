"""Two-phase quota rule: which account to use next.

- blocked: weekly quota used up, or the 5h window is below 10% and not resetting within 30 minutes.
- expiring: weekly quota resets within 24h and at least 3% is left; use it before it is lost.
- high: at least 30% left. Earliest reset first; accounts resetting within 12h of each other are
  drained evenly, and the current one is kept until another leads by 10 points.
- low: last stretch, ranked by remaining percent per day until reset. The current account is kept
  unless another resets sooner or its pace is more than 10% higher.
"""
from __future__ import annotations

import time

FIVE_H_MIN_REMAINING = 10.0
FIVE_H_SOON_SECONDS = 1800
EXPIRING_MIN_REMAINING = 3.0
HIGH_PCT = 30.0
HIGH_TIE_SWITCH_DIFF = 10.0
HIGH_RESET_TIE_DAYS = 0.5
SWITCH_MARGIN = 1.10
STAGES = ("expiring", "high", "low", "blocked")


def stage_of(level: float, days: float, usable: bool = True) -> str:
    if not usable:
        return "blocked"
    if days < 1 and level >= EXPIRING_MIN_REMAINING:
        return "expiring"
    return "high" if level >= HIGH_PCT else "low"


def _order(c: dict) -> tuple:
    stage = STAGES.index(c["stage"])
    if c["stage"] in ("expiring", "high"):
        return stage, c["days"], -c["level"], c["id"]
    return stage, -c["rate"], c["days"], c["id"]


def rank(cands: list[dict], incumbent: str | None = None) -> list[dict]:
    """Order candidates (id/stage/days/level/rate), keeping the incumbent when the lead is small."""
    ordered = sorted(cands, key=_order)
    high = [c for c in ordered if c["stage"] == "high"]
    if high:
        first = min(c["days"] for c in high)
        tied = [c for c in high if c["days"] - first <= HIGH_RESET_TIE_DAYS + 1e-9]
        rest = [c for c in high if c["days"] - first > HIGH_RESET_TIE_DAYS + 1e-9]
        tied.sort(key=lambda c: (-c["level"], c["days"], c["id"]))
        keep = next((c for c in tied if c["id"] == incumbent), None)
        if keep and tied[0]["level"] - keep["level"] < HIGH_TIE_SWITCH_DIFF:
            tied.remove(keep)
            tied.insert(0, keep)
        start = ordered.index(high[0])
        ordered[start:start + len(high)] = tied + rest

    keep = next((c for c in ordered if c["id"] == incumbent), None)
    if keep and keep["stage"] in ("expiring", "low"):
        lead = next(c for c in ordered if c["stage"] == keep["stage"])
        if keep["stage"] == "low":
            hold = lead["rate"] <= keep["rate"] * SWITCH_MARGIN
        else:
            hold = lead["level"] - keep["level"] < HIGH_TIE_SWITCH_DIFF
        if lead is not keep and lead["days"] >= keep["days"] and hold:
            ordered.remove(keep)
            ordered.insert(ordered.index(lead), keep)
    return ordered


def score(account: dict, now: float | None = None) -> dict | None:
    """Score one account from its weekly (604800s) and 5h (18000s) windows; None without quota data."""
    now = now or time.time()
    windows = {w.get("seconds"): w for w in account.get("windows") or []}

    def remaining(w: dict | None) -> float | None:
        return None if not w or w.get("used_percent") is None else max(0.0, 100.0 - float(w["used_percent"]))

    def until(w: dict | None) -> float | None:
        reset = (w or {}).get("reset_at")
        return reset - now if reset and reset > now else None

    weekly, five = windows.get(604800), windows.get(18000)
    week_rem, five_rem = remaining(weekly), remaining(five)
    if week_rem is None and five_rem is None:
        return None
    five_s, week_s = until(five), until(weekly)
    usable = (five_rem is None or five_rem >= FIVE_H_MIN_REMAINING
              or (five_s is not None and five_s <= FIVE_H_SOON_SECONDS))
    if week_rem is not None and week_rem <= 0:
        usable = False
    days = max((week_s if week_s is not None else 7 * 86400) / 86400, 1 / 24)
    level = week_rem if week_rem is not None else five_rem
    return {"usable": usable, "stage": stage_of(level, days, usable), "rate": round(level / days, 1),
            "week_remaining": week_rem, "five_h_remaining": five_rem, "days_to_reset": round(days, 1)}


def recommend(accounts: list[dict], now: float | None = None, minimum: int = 2) -> dict | None:
    """Best account, or None when fewer than `minimum` are comparable or all are blocked."""
    cands = []
    for idx, account in enumerate(accounts):
        sc = score(account, now)
        if sc:
            cands.append({"id": f"#{idx}", "account": account, "stage": sc["stage"], "days": sc["days_to_reset"],
                          "level": sc["week_remaining"] or 0, "rate": sc["rate"]})
    if len(cands) < minimum:
        return None
    active = next((c["id"] for c in cands if c["account"].get("active")), None)
    top = rank(cands, active)[0]
    return None if top["stage"] == "blocked" else top["account"]
