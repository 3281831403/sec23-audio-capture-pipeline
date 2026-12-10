"""End to end wiring.

``build`` turns a batch of raw lines into the state every later call works
against; ``plan`` answers one target request; ``explain`` states why an
answer is ordered the way it is; ``summarize`` and ``text`` expose the run
summary.

The intake is fed one line at a time so a very large batch never has to be
materialised twice, which keeps peak memory flat when the collector replays a
busy hour.  Rejected lines never enter the records or the index, and an
invalid request is answered with ``ok = False`` without touching the meter,
the cache or the summary counters.
"""

from __future__ import annotations

from . import Meter
from . import cache as cache_mod
from . import index as index_mod
from . import ingest as ingest_mod
from . import query as query_mod
from . import report as report_mod

DEFAULT_CAPACITY = 8

ORDER_RULE = (
    "eligible sessions only (ch >= preset ch and khz >= preset khz); "
    "score = 100 + 900 * min(kbps, preset kbps) // preset kbps, capped at "
    "1000; sort by descending score then ascending session name; entries "
    "below min_score are dropped; at most limit entries are returned"
)


def build(lines, capacity=DEFAULT_CAPACITY, meter=None):
    """Build the state for a batch of raw lines."""
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    total = 0
    for line in lines:
        total += 1
        kept, dropped = ingest_mod.parse_lines([line], meter=meter)
        records.extend(kept)
        for code, count in dropped.items():
            reasons[code] = reasons.get(code, 0) + count
    for position, record in enumerate(records):
        record["id"] = position
    index_obj = index_mod.build(records, meter=meter)
    return {
        "capacity": capacity,
        "records": records,
        "index": index_obj,
        "cache": cache_mod.Cache(capacity),
        "meter": Meter(),
        "stats": {
            "accepted": len(records),
            "rejected": total - len(records),
            "reject_reasons": reasons,
            "plans": 0,
            "candidates": 0,
        },
    }


def plan(state, spec):
    """Answer one request; ``{"ok": bool, "hits": [...]}``."""
    ok, _reason = query_mod.validate(spec)
    if not ok:
        return {"ok": False, "hits": []}
    hits = query_mod.run(state["index"], state["cache"], spec, meter=state["meter"])
    state["stats"]["plans"] += 1
    state["stats"]["candidates"] += len(hits)
    return {"ok": True, "hits": hits}


def explain(state, spec):
    """Restate the ordering rule and justify each hit of one request."""
    ok, reason = query_mod.validate(spec)
    if not ok:
        return {"ok": False, "reason": reason, "rule": ORDER_RULE, "hits": []}
    lvl = index_mod.PRESET_BY_NAME[spec["preset"]]
    hits = plan(state, spec)["hits"]
    return {
        "ok": True,
        "reason": "",
        "rule": ORDER_RULE,
        "preset": {
            "name": lvl["name"],
            "ch": lvl["ch"],
            "khz": lvl["khz"],
            "kbps": lvl["kbps"],
        },
        "hits": [
            {
                "id": hit["id"],
                "score": hit["score"],
                "why": (
                    "score %d from kbps %d against preset %s; rank by "
                    "(-score, session) after the ch/khz floor"
                    % (hit["score"], hit["kbps"], lvl["name"])
                ),
            }
            for hit in hits
        ],
    }


def summarize(state):
    """Return the run summary for a state."""
    return report_mod.build(state)


def text(state):
    """Return the rendered run summary for a state."""
    return report_mod.render(report_mod.build(state))
