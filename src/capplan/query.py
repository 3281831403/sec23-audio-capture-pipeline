"""Quota validation and assembly.

A request is ``{"preset": str, "min_score": int, "limit": int}`` with exactly
those three keys.  Validation is strict: unknown presets, non-integer or
boolean numbers, out-of-range floors/limits and extra keys are rejected with
a stable reason code before any work (or accounting) happens.

Assembly walks the preset's posting list, which :mod:`capplan.index` already
ordered by the answer key ``(-score, session)`` and filtered through the
preset gates.  Because the order is the answer order, the walk stops at the
limit or at the first row below the score floor; it never sorts a whole table
and never scans sessions the preset cannot carry.

One meter unit is charged per posting entry examined on a cold assembly; a
cache hit performs no measured work.
"""

from __future__ import annotations

from . import Meter
from . import index as index_mod

SCORE_MAX = 1000
LIMIT_MAX = 50
MIN_SCORE_MIN = 0
LIMIT_MIN = 1

_FIELDS = ("preset", "min_score", "limit")

#: Human/machine readable restatement of the ordering contract.  The exact
#: same rule is implemented by :func:`capplan.index.build` and
#: :func:`run`, so the explanation can always be复述 (restated) against the
#: delivered list.
ORDER_RULE = (
    "先按档位硬门槛过滤（声道数 >= 档位 ch 且采样率 >= 档位 khz）；"
    "得分 score = 100 + 900 * min(场次码率, 档位码率) // 档位码率，并截断到 0..1000；"
    "名单按 score 从高到低排列，得分相同按场次名 session 升序；"
    "再丢弃 score < min_score 的条目，最后取前 limit 条。"
)


def validate(spec):
    """Return ``(ok, reason)`` for a request."""
    if not isinstance(spec, dict):
        return False, "bad_spec"
    if set(spec.keys()) != set(_FIELDS):
        return False, "bad_keys"

    name = spec["preset"]
    if not isinstance(name, str) or name not in index_mod.PRESET_BY_NAME:
        return False, "bad_preset"

    floor = spec["min_score"]
    if isinstance(floor, bool) or not isinstance(floor, int):
        return False, "bad_score"
    if not (MIN_SCORE_MIN <= floor <= SCORE_MAX):
        return False, "bad_score"

    limit = spec["limit"]
    if isinstance(limit, bool) or not isinstance(limit, int):
        return False, "bad_limit"
    if not (LIMIT_MIN <= limit <= LIMIT_MAX):
        return False, "bad_limit"

    return True, ""


def ordering_basis(spec):
    """Describe why a request's list is ordered the way it is.

    Returns a plain dict (JSON friendly) with the gates, the score formula,
    the sort keys and a Chinese ``statement`` that can be handed to the
    recording engineer together with the list.  Invalid requests return
    ``{"ok": False, "reason": ...}``.  This function is pure: it never runs
    a query and never touches the meter or cache.
    """
    ok, reason = validate(spec)
    if not ok:
        return {"ok": False, "reason": reason}
    lvl = index_mod.PRESET_BY_NAME[spec["preset"]]
    return {
        "ok": True,
        "preset": lvl["name"],
        "gates": {"min_channels": lvl["ch"], "min_khz": lvl["khz"]},
        "preset_kbps": lvl["kbps"],
        "score_formula": (
            "100 + 900 * min(kbps, preset_kbps) // preset_kbps "
            "clamped to [0, 1000]"
        ),
        "sort": [
            {"key": "score", "direction": "desc"},
            {"key": "session", "direction": "asc"},
        ],
        "min_score": spec["min_score"],
        "limit": spec["limit"],
        "statement": ORDER_RULE,
    }


def _hit(record, name, score):
    return {
        "id": record["session"],
        "preset": name,
        "score": int(score),
        "kbps": int(record["kbps"]),
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for a valid request.

    Returns the ordered hit list.  Invalid specs yield an empty list; the
    wiring layer validates before calling and turns a rejection into its
    ``ok: False`` envelope.
    """
    meter = meter if meter is not None else Meter()
    ok, _reason = validate(spec)
    if not ok:
        return []

    name = spec["preset"]
    limit = spec["limit"]
    floor = spec["min_score"]
    lvl = index_mod.PRESET_BY_NAME[name]
    records = index["records"]
    posting = index["postings"][name]

    cached = cache.get(spec)
    if cached is not None:
        return cached

    hits = []
    for pid in posting:
        meter.charge(1)  # one posting entry touched
        record = records[pid]
        score = index_mod.score_of(record, lvl)
        if score < floor:
            # Posting is sorted by (-score, session): every later row is no
            # heavier than this one, so the floor prefix ends here.
            break
        hits.append(_hit(record, name, score))
        if len(hits) >= limit:
            break

    cache.put(spec, hits)
    return hits
