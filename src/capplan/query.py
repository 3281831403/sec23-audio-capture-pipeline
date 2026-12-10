"""Quota validation and assembly.

A request is valid only when it is exactly a mapping of the three documented
keys: a known preset name, an integer ``min_score`` inside the score range and
an integer ``limit`` from 1 to :data:`LIMIT_MAX`.  Booleans are rejected even
though they are technically ints, and any extra or missing key fails the
request.  Invalid requests cost nothing and write nothing.

Assembly walks the preset's posting list, which is already stored in the
ground-truth order (descending score, then session name).  It stops as soon
as ``limit`` entries have been collected, drops entries under the score floor
and returns the remainder, so the floor can only remove entries and never
reorder them.  One unit is charged per posting entry examined; a cache hit is
free, which keeps a repeated request a constant-cost lookup.
"""

from __future__ import annotations

from . import Meter
from . import index as index_mod

SCORE_MAX = 1000
LIMIT_MAX = 50

_FIELDS = frozenset(("preset", "min_score", "limit"))


def validate(spec):
    """Return ``(ok, reason)`` for a request."""
    if not isinstance(spec, dict):
        return False, "bad_spec"
    if set(spec) != _FIELDS:
        return False, "bad_keys"
    if not isinstance(spec["preset"], str) or spec["preset"] not in index_mod.PRESET_BY_NAME:
        return False, "bad_preset"
    floor = spec["min_score"]
    if isinstance(floor, bool) or not isinstance(floor, int):
        return False, "bad_floor"
    if not (0 <= floor <= SCORE_MAX):
        return False, "bad_floor"
    limit = spec["limit"]
    if isinstance(limit, bool) or not isinstance(limit, int):
        return False, "bad_limit"
    if not (1 <= limit <= LIMIT_MAX):
        return False, "bad_limit"
    return True, ""


def _hit(record, name, score):
    return {
        "id": record["session"],
        "preset": name,
        "score": score,
        "kbps": record["kbps"],
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for a request; an invalid request yields no hits."""
    meter = meter if meter is not None else Meter()
    ok, _reason = validate(spec)
    if not ok:
        return []

    name = spec["preset"]
    limit = spec["limit"]
    floor = spec["min_score"]
    lvl = index_mod.PRESET_BY_NAME[name]

    cached = cache.get(spec)
    if cached is not None:
        return [dict(hit) for hit in cached]

    records = index["records"]
    hits = []
    for record_id in index["postings"][name]:
        meter.charge(1)
        record = records[record_id]
        score = index_mod.score_of(record, lvl)
        if score < floor:
            continue
        hits.append(_hit(record, name, score))
        if len(hits) >= limit:
            break
    cache.put(spec, hits)
    return [dict(hit) for hit in hits]
