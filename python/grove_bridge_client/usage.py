"""Merging `usage` messages: one bridge answers for its own machine, a client with several adds them up."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

Message = Dict[str, Any]

COUNTS = ("input", "output", "cacheRead", "cacheCreate", "responses", "costUsd")

# Each list in a `usage` message, and the fields that name a row in it.
_GROUPS = {
    "byDay": ("day",),
    "byAgent": ("agent",),
    "byModel": ("agent", "model"),
    "byRepo": ("repo",),
    "byWorktree": ("repo", "worktree"),
}


def cache_hit_rate(bucket: Message) -> Optional[float]:
    """The share of a bucket's input that came from the prompt cache; None when it had no input."""
    total = bucket.get("input", 0) + bucket.get("cacheRead", 0) + bucket.get("cacheCreate", 0)
    return bucket.get("cacheRead", 0) / total if total else None


def _add(into: Message, row: Message) -> None:
    for k in COUNTS:
        v = row.get(k, 0)
        into[k] = into.get(k, 0) + (v if isinstance(v, (int, float)) else 0)


def merge_usage(summaries: Iterable[Message]) -> Message:
    """One `usage` message from several machines': counts and costs summed row by row.

    `machines` lists who answered; `limits` stays per machine (`{machine: limits}`) because two machines
    on one plan report the same windows, and adding them would count them twice. A summary with an
    `error` (and none of the numbers) is left out of the sums and listed under `errors`.
    `byAccount` adds up what the machines split by account; a machine that used an agent on one account
    only doesn't split it, so these can add up to less than that agent's row in `byAgent`.
    """
    out: Message = {"t": "usage", "machines": [], "errors": [], "limits": {}, "unpriced": []}
    groups: Dict[str, Dict[tuple, Message]] = {g: {} for g in _GROUPS}
    zero = {k: 0 for k in COUNTS}
    out["today"], out["total"] = dict(zero), dict(zero)
    accounts: Dict[tuple, Message] = {}
    unpriced = set()
    for s in summaries:
        name = str(s.get("machine", ""))
        if "total" not in s:
            out["errors"].append({"machine": name, "error": str(s.get("error", "no answer"))})
            continue
        out["machines"].append(name)
        out["days"] = max(out.get("days", 0), s.get("days", 0))
        if s.get("since") and ("since" not in out or s["since"] < out["since"]):
            out["since"] = s["since"]
        _add(out["today"], s.get("today", {}))
        _add(out["total"], s["total"])
        unpriced.update(s.get("unpriced", []))
        if s.get("limits"):
            out["limits"][name] = s["limits"]
        for row in s.get("byAccount", []):
            k = (row.get("agent", ""), row.get("account", ""))
            into = accounts.setdefault(k, {"agent": k[0], "account": k[1], "name": row.get("name", k[1]), **zero, "today": dict(zero)})
            _add(into, row)
            _add(into["today"], row.get("today", {}))
            # One account's windows are the same from every machine: the latest report of them counts.
            limits = row.get("limits")
            if limits and limits.get("at", 0) >= into.get("limits", {}).get("at", 0):
                into["limits"] = limits
        for g, keys in _GROUPS.items():
            for row in s.get(g, []):
                k = tuple(row.get(f, "") for f in keys)
                into = groups[g].setdefault(k, {**{f: row.get(f, "") for f in keys}, **zero})
                _add(into, row)
    for g in _GROUPS:
        rows: List[Message] = list(groups[g].values())
        if g == "byDay":
            rows.sort(key=lambda r: r["day"])
        else:
            rows.sort(key=lambda r: -(r["input"] + r["output"] + r["cacheRead"] + r["cacheCreate"]))
        out[g] = rows[:50] if g == "byWorktree" else rows
    if accounts:
        out["byAccount"] = sorted(accounts.values(), key=lambda r: (r["agent"], -(r["input"] + r["output"] + r["cacheRead"] + r["cacheCreate"])))
    out["unpriced"] = sorted(unpriced)
    return out
