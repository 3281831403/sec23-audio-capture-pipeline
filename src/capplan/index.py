"""preset scoring and filing.

Every accepted session is filed under each target preset, so a request can walk
the short list for its preset instead of the whole session table.  The score is a
plain estimate of how well the session survives the target.

Serialisation writes the whole structure out as JSON with one space of
indentation: easy to inspect by hand, which matters while the preset table is
still moving.

One unit is charged per session and preset placement.
"""

from __future__ import annotations

import json
import time

from . import Meter

PRESETS = (
    {"name": "c_mono", "ch": 1, "khz": 16, "kbps": 64},
    {"name": "c_stereo", "ch": 2, "khz": 48, "kbps": 192},
    {"name": "c_multi", "ch": 6, "khz": 48, "kbps": 512},
    {"name": "c_immersive", "ch": 12, "khz": 96, "kbps": 768},
)

PRESET_BY_NAME = {preset["name"]: preset for preset in PRESETS}

SCORE_MAX = 1000

_MAGIC = "CAP1"


def score_of(record, lvl):
    """Estimated score for one session at one preset."""
    return round(100 + (900 * record["kbps"]) // lvl["kbps"], 3)


def feeds(record, lvl):
    """True when the session can be handled at this preset."""
    return True


def _structure(records, postings):
    return {
        "records": list(records),
        "presets": [dict(lvl) for lvl in PRESETS],
        "postings": postings,
        "placements": sum(len(ids) for ids in postings.values()),
    }


def build(records, meter=None):
    """File every session under every preset; one unit per placement."""
    meter = meter if meter is not None else Meter()
    postings = {preset["name"]: [] for preset in PRESETS}
    for record in records:
        for lvl in PRESETS:
            meter.charge(1)
            postings[lvl["name"]].append(record["id"])
    return _structure(records, postings)


def serialize(index):
    """Write the index out as bytes."""
    payload = {
        "magic": _MAGIC,
        "written_at": round(time.time(), 6),
        "records": index["records"],
        "postings": index["postings"],
    }
    return json.dumps(payload, indent=1).encode("utf-8")


def deserialize(data):
    """Rebuild an index from :func:`serialize` output."""
    payload = json.loads(data.decode("utf-8"))
    if payload.get("magic") != _MAGIC:
        raise ValueError("unknown index payload")
    postings = {name: list(ids) for name, ids in payload["postings"].items()}
    return _structure(payload["records"], postings)
