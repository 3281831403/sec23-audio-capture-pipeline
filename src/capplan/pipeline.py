"""End to end wiring.

``build`` turns a batch of raw lines into the state every later call works
against; ``plan`` answers one target request; ``explain`` restates the
ordering basis for a request without touching state; ``summarize`` and
``text`` expose the run summary.

The intake is fed one line at a time so a very large batch never has to be
materialised twice, which keeps peak memory flat when the collector replays a
busy hour.

A rejected request (bad shape or value) returns ``{"ok": False, "reason":
...}`` and never increments plan/candidate counters, never charges the meter
and never touches the cache or the persisted index, so a rejected probe
cannot move the summary or the payload bytes.
"""

from __future__ import annotations

from . import Meter
from . import cache as cache_mod
from . import index as index_mod
from . import ingest as ingest_mod
from . import query as query_mod
from . import report as report_mod

DEFAULT_CAPACITY = 8


def build(lines, capacity=DEFAULT_CAPACITY, meter=None):
    """Build the state for a batch of raw lines."""
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        kept, dropped = ingest_mod.parse_lines([line], meter=meter)
        records.extend(kept)
        for code, count in dropped.items():
            reasons[code] = reasons.get(code, 0) + count

    for position, record in enumerate(records):
        record["id"] = position

    index_obj = index_mod.build(records, meter=meter)
    rejected = sum(reasons.values())
    return {
        "capacity": capacity,
        "records": records,
        "index": index_obj,
        "cache": cache_mod.Cache(capacity),
        "meter": Meter(),
        "stats": {
            "accepted": len(records),
            "rejected": rejected,
            "reject_reasons": reasons,
            "plans": 0,
            "candidates": 0,
        },
    }


def plan(state, spec):
    """Answer one request.

    Returns ``{"ok": True, "hits": [...]}`` for a valid request and
    ``{"ok": False, "reason": code}`` for a rejected one.  Rejected requests
    leave every counter and structure untouched.
    """
    ok, reason = query_mod.validate(spec)
    if not ok:
        return {"ok": False, "reason": reason}

    hits = query_mod.run(
        state["index"], state["cache"], spec, meter=state["meter"]
    )
    state["stats"]["plans"] += 1
    state["stats"]["candidates"] += len(hits)
    return {"ok": True, "hits": hits}


def explain(state, spec):
    """Restate why a request's list is ordered as it is.

    Pure with respect to ``state``: it only reads the preset table and the
    request, so calling it before or after a plan cannot change counters, the
    meter, the cache or the serialised bytes.
    """
    basis = query_mod.ordering_basis(spec)
    if basis.get("ok"):
        basis["placements"] = int(state["index"].get("placements", 0))
        basis["sessions"] = len(state["records"])
    return basis


def summarize(state):
    """Return the run summary for a state."""
    return report_mod.build(state)


def text(state):
    """Return the rendered run summary for a state."""
    return report_mod.render(report_mod.build(state))
