"""Preset scoring, posting lists and a compact on-disk form.

Every accepted session is filed under each preset whose channel and sample
rate floors it meets.  A posting list is sorted by descending score and then
by session name, which is the exact ground-truth order, so a request walks
the head of its list and stops after ``limit`` entries instead of scanning
the whole table.

Scores cap the session bitrate at the preset bitrate, mirroring the
documented estimate ``100 + 900 * min(kbps, preset_kbps) // preset_kbps``.

The payload is a compact deterministic binary form: a seven byte header,
then each record as a length prefixed session name and a seven byte bit
packed body.  Postings are rebuilt from the records on load, so they cost no
bytes on disk and a round trip reproduces the original bytes exactly.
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
_HEADER = struct.Struct(">4sBH")  # magic, version, record count (<= 65535)

# Bit widths inside the packed 52-bit body:
#   codec 2 | ch 6 | khz 9 | kbps 12 | ms 23
_CODEC_ID = {"opus": 0, "flac": 1, "aac": 2, "pcm": 3}
_ID_CODEC = ("opus", "flac", "aac", "pcm")


def score_of(record, lvl):
    """Ground-truth score for one session at one preset."""
    value = 100 + (900 * min(record["kbps"], lvl["kbps"])) // lvl["kbps"]
    if value < 0:
        return 0
    if value > SCORE_MAX:
        return SCORE_MAX
    return value


def feeds(record, lvl):
    """True when the session clears the preset's channel and sample floor."""
    return record["ch"] >= lvl["ch"] and record["khz"] >= lvl["khz"]


def _postings_for(records):
    postings = {}
    for lvl in PRESETS:
        entries = []
        for record in records:
            if feeds(record, lvl):
                entries.append((score_of(record, lvl), record["session"], record["id"]))
        entries.sort(key=lambda entry: (-entry[0], entry[1]))
        postings[lvl["name"]] = [entry[2] for entry in entries]
    return postings


def _structure(records, postings):
    return {
        "records": list(records),
        "presets": [dict(lvl) for lvl in PRESETS],
        "postings": postings,
        "placements": sum(len(ids) for ids in postings.values()),
    }


def build(records, meter=None):
    """File every eligible session under every preset.

    Posting work is part of filing and is not charged separately: the intake
    stage already charged one unit per accepted session, so the meter is only
    handed through to keep the build observable.
    """
    meter = meter if meter is not None else Meter()
    postings = {preset["name"]: [] for preset in PRESETS}
    for record in records:
        for lvl in PRESETS:
            if feeds(record, lvl):
                postings[lvl["name"]].append(record["id"])
    for name, ids in postings.items():
        ids.sort(key=lambda rid: (-score_of(records[rid], PRESET_BY_NAME[name]),
                                  records[rid]["session"]))
    return _structure(records, postings)


def _pack_body(record):
    codec = _CODEC_ID[record["codec"]]
    packed = (
        (codec << 50)
        | (record["ch"] << 44)
        | (record["khz"] << 35)
        | (record["kbps"] << 23)
        | record["ms"]
    )
    return packed.to_bytes(7, "big")


def _unpack_body(data):
    packed = int.from_bytes(data, "big")
    ms = packed & ((1 << 23) - 1)
    kbps = (packed >> 23) & ((1 << 12) - 1)
    khz = (packed >> 35) & ((1 << 9) - 1)
    ch = (packed >> 44) & ((1 << 6) - 1)
    codec = _ID_CODEC[(packed >> 50) & 0x3]
    return codec, ch, khz, kbps, ms


def serialize(index):
    """Write the index out as deterministic compact bytes."""
    records = index["records"]
    if len(records) > 0xFFFF:
        raise ValueError("index holds more than 65535 records")
    chunks = [_HEADER.pack(_MAGIC, _VERSION, len(records))]
    append = chunks.append
    for record in records:
        name = record["session"].encode("utf-8")
        if len(name) > 255:
            raise ValueError("session name longer than 255 bytes")
        append(bytes((len(name),)))
        append(name)
        append(_pack_body(record))
    return b"".join(chunks)


def deserialize(data):
    """Rebuild an index from :func:`serialize` output."""
    if len(data) < _HEADER.size:
        raise ValueError("short index payload")
    magic, version, count = _HEADER.unpack_from(data, 0)
    if magic != _MAGIC:
        raise ValueError("unknown index payload")
    if version != _VERSION:
        raise ValueError("unsupported index version")
    records = []
    offset = _HEADER.size
    for position in range(count):
        name_len = data[offset]
        offset += 1
        session = data[offset:offset + name_len].decode("utf-8")
        offset += name_len
        codec, ch, khz, kbps, ms = _unpack_body(data[offset:offset + 7])
        offset += 7
        records.append(
            {
                "id": position,
                "session": session,
                "codec": codec,
                "ch": ch,
                "khz": khz,
                "kbps": kbps,
                "ms": ms,
            }
        )
    if offset != len(data):
        raise ValueError("trailing bytes in index payload")
    return _structure(records, _postings_for(records))
