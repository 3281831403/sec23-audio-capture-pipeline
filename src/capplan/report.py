"""Run summary.

The summary is the only thing most operators look at, so it stays small and
flat: the exact contract keys pinned by the public tests, counters plus the
busiest codecs.  It is fully deterministic (no wall clock, no set iteration
order leaking into output), so replaying the same batch produces byte-for-byte
identical summaries and ``render(build(state))`` round-trips through JSON.

``top_codecs`` is a list of ``[codec, count]`` pairs, busiest first
(count descending, codec name ascending as the tie break), at most three.
"""

from __future__ import annotations

import json

SCHEMA = "1"
TOP_CODEC_LIMIT = 3


def build(state):
    """Collect the counters for a run."""
    stats = state["stats"]

    per_kind = {}
    for record in state["records"]:
        name = record["codec"]
        per_kind[name] = per_kind.get(name, 0) + 1

    busiest = sorted(per_kind.items(), key=lambda item: (-item[1], item[0]))
    top_codecs = [[name, count] for name, count in busiest[:TOP_CODEC_LIMIT]]

    sessions = int(stats.get("accepted", 0))
    rejected = int(stats.get("rejected", 0))
    cache = state.get("cache")
    return {
        "sessions": sessions,
        "rejected": rejected,
        "reject_reasons": dict(stats.get("reject_reasons", {})),
        "total": sessions + rejected,
        "placements": int(state["index"].get("placements", 0)),
        "plans": int(stats.get("plans", 0)),
        "candidates": int(stats.get("candidates", 0)),
        "cache_hits": int(getattr(cache, "hits", 0)),
        "cache_misses": int(getattr(cache, "misses", 0)),
        "top_codecs": top_codecs,
        "schema": SCHEMA,
    }


def render(report):
    """Render a summary as canonical JSON text."""
    return json.dumps(report, indent=1, ensure_ascii=False)
