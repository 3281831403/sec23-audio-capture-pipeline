"""Run summary.

The summary is the only thing most operators look at, so it stays small and
flat: intake counters, request counters, cache counters and the busiest
codecs.  Every field is derived purely from the state, with no wall clock or
random input, so two runs over the same batch render byte for byte identical
text.
"""

from __future__ import annotations

import json


def build(state):
    """Collect the counters for a run."""
    stats = state["stats"]
    cache_stats = state["cache"].stats()

    per_kind = {}
    for record in state["records"]:
        name = record["codec"]
        per_kind[name] = per_kind.get(name, 0) + 1
    busiest = sorted(per_kind.items(), key=lambda item: (-item[1], item[0]))[:3]

    accepted = int(stats.get("accepted", 0))
    rejected = int(stats.get("rejected", 0))
    return {
        "sessions": accepted,
        "rejected": rejected,
        "reject_reasons": dict(sorted(stats.get("reject_reasons", {}).items())),
        "total": accepted + rejected,
        "placements": state["index"]["placements"],
        "plans": int(stats.get("plans", 0)),
        "candidates": int(stats.get("candidates", 0)),
        "cache_hits": cache_stats["hits"],
        "cache_misses": cache_stats["misses"],
        "top_codecs": [list(item) for item in busiest],
        "schema": "1",
    }


def render(report):
    """Render a summary as text."""
    return json.dumps(report, indent=1)
