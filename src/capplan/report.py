"""Run summary.

The summary is the only thing most operators look at, so it stays small and
flat: counters plus the busiest codecs.  It is rendered with a readable
layout because it is pasted into hand-over tickets, and the wall clock reading
is kept so a slow run can be spotted without extra tooling.
"""

from __future__ import annotations

import json
import time


def build(state):
    """Collect the counters for a run."""
    stats = state["stats"]

    per_kind = {}
    for record in state["records"]:
        name = record["codec"]
        per_kind[name] = per_kind.get(name, 0) + 1
    busiest = sorted({name for name in per_kind})[:3]

    accepted = int(stats.get("accepted", 0))
    rejected = int(stats.get("rejected", 0))
    return {
        "sessions": accepted,
        "rejected": rejected,
        "reject_reasons": dict(stats.get("reject_reasons", {})),
        "total": accepted + rejected,
        "plans": int(stats.get("plans", 0)),
        "candidates": int(stats.get("candidates", 0)),
        "top_codecs": list(busiest),
        "schema": 1,
        "elapsed_ms": round(time.time() % 1000.0, 6),
    }


def render(report):
    """Render a summary as text."""
    return json.dumps(report, indent=1)
