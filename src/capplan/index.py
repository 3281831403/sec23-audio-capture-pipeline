"""Preset scoring and the compact quota structure.

Every accepted session is filed only under the presets whose hard gates it
satisfies (channel count and sample rate).  Each preset's posting list is
stored in the exact answer order for that preset: score descending, session
name ascending.  A request can therefore walk the short prefix of its preset
list and stop as soon as its limit or score floor is reached, never scanning
the whole session table.

The score is the ground-truth integer estimate::

    score = 100 + 900 * min(kbps, preset_kbps) // preset_kbps
    score = clamp(score, 0, 1000)

Serialization is a small canonical binary container (magic ``CAP1``): record
table (session name + ch + khz + kbps) followed by one id posting list per
preset in :data:`PRESETS` order.  It carries only what a quota answer needs,
so the on-disk structure stays linear in the number of sessions with a tiny
constant header.  Encoding is fully deterministic and
``serialize(deserialize(data)) == data``.

Accounting: one unit is charged per session registered while building the
structure (the per-preset fan-out is internal to that registration).
"""

from __future__ import annotations

import struct

from . import Meter

PRESETS = (
    {"name": "c_mono", "ch": 1, "khz": 16, "kbps": 64},
    {"name": "c_stereo", "ch": 2, "khz": 48, "kbps": 192},
    {"name": "c_multi", "ch": 6, "khz": 48, "kbps": 512},
    {"name": "c_immersive", "ch": 12, "khz": 96, "kbps": 768},
)

PRESET_BY_NAME = {preset["name"]: preset for preset in PRESETS}

SCORE_MAX = 1000

_MAGIC = b"CAP1"
_VERSION = 1
_FIXED_RECORD = struct.Struct("<BHH")  # channels u8, sample kHz u16, kbps u16


def score_of(record, lvl):
    """Ground-truth score (int in ``[0, 1000]``) for one session at a preset."""
    value = 100 + (900 * min(int(record["kbps"]), int(lvl["kbps"]))) // int(
        lvl["kbps"]
    )
    if value < 0:
        return 0
    if value > SCORE_MAX:
        return SCORE_MAX
    return value


def feeds(record, lvl):
    """True when the session clears the preset's channel/sample-rate gates."""
    return int(record["ch"]) >= int(lvl["ch"]) and int(record["khz"]) >= int(
        lvl["khz"]
    )


def _structure(records, postings):
    return {
        "records": list(records),
        "presets": [dict(lvl) for lvl in PRESETS],
        "postings": postings,
        "placements": sum(len(ids) for ids in postings.values()),
    }


def build(records, meter=None):
    """File every session under the presets it feeds, best order first."""
    meter = meter if meter is not None else Meter()
    postings = {preset["name"]: [] for preset in PRESETS}
    for record in records:
        meter.charge(1)
        for lvl in PRESETS:
            if not feeds(record, lvl):
                continue
            score = score_of(record, lvl)
            postings[lvl["name"]].append(
                (-score, record["session"], int(record["id"]))
            )
    ordered = {}
    for name, entries in postings.items():
        entries.sort()  # (-score, session, id) -> answer order
        ordered[name] = [entry[2] for entry in entries]
    return _structure(records, ordered)


# --------------------------------------------------------------------------- #
# Canonical compact binary serialisation
# --------------------------------------------------------------------------- #
def _write_varint(out, value):
    value = int(value)
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)


def _read_varint(data, pos):
    result = 0
    shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def serialize(index):
    """Write the quota structure out as canonical bytes."""
    out = bytearray(_MAGIC)
    out.append(_VERSION)

    records = index["records"]
    _write_varint(out, len(records))
    for record in records:
        name = str(record["session"]).encode("utf-8")
        _write_varint(out, len(name))
        out.extend(name)
        out.extend(
            _FIXED_RECORD.pack(
                int(record["ch"]), int(record["khz"]), int(record["kbps"])
            )
        )

    postings = index["postings"]
    for lvl in PRESETS:
        ids = postings[lvl["name"]]
        _write_varint(out, len(ids))
        for pid in ids:
            _write_varint(out, pid)
    return bytes(out)


def deserialize(data):
    """Rebuild an index from :func:`serialize` output."""
    if not isinstance(data, (bytes, bytearray)) or bytes(data[:4]) != _MAGIC:
        raise ValueError("unknown index payload")
    data = bytes(data)
    pos = len(_MAGIC)
    version = data[pos]
    pos += 1
    if version != _VERSION:
        raise ValueError("unsupported index payload version %d" % version)

    record_count, pos = _read_varint(data, pos)
    records = []
    for record_id in range(record_count):
        name_len, pos = _read_varint(data, pos)
        name = data[pos : pos + name_len].decode("utf-8")
        pos += name_len
        ch, khz, kbps = _FIXED_RECORD.unpack_from(data, pos)
        pos += _FIXED_RECORD.size
        records.append(
            {
                "id": record_id,
                "session": name,
                "codec": "",
                "ch": ch,
                "khz": khz,
                "kbps": kbps,
                "ms": 0,
            }
        )

    postings = {}
    for lvl in PRESETS:
        count, pos = _read_varint(data, pos)
        ids = []
        for _ in range(count):
            pid, pos = _read_varint(data, pos)
            ids.append(pid)
        postings[lvl["name"]] = ids

    if pos != len(data):
        raise ValueError("trailing bytes in index payload")
    return _structure(records, postings)
