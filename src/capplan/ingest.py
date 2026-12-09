"""Intake for raw manifest lines.

A manifest line has exactly six ``|`` separated segments::

    session|codec|channels|sample_khz|bitrate_kbps|duration_ms

The intake is the single gate of the pipeline: every malformed line is
rejected here and counted under a stable reason code, so no invented codec,
out-of-range channel/sample-rate/bitrate/duration or malformed identifier can
reach the quota index.  Accepted records are normalised (codec lower-cased)
and keep the documented shape::

    Record = {"id": int, "session": str, "codec": str, "ch": int,
              "khz": int, "kbps": int, "ms": int}

Accounting: one meter unit is charged for every raw line touched, whether it
is accepted or rejected.  Validation itself is part of touching the line; the
downstream index charges once per registered session.
"""

from __future__ import annotations

import re

from . import Meter

KINDS = ("opus", "flac", "aac", "pcm")
_KIND_SET = frozenset(KINDS)

#: Session identifiers: a lowercase letter followed by 1..15 lowercase
#: letters/digits/underscore/dash.  Matches the deterministic batch generator
#: (``s0001`` ...) without assuming that shape for every caller.
_NAME = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS = re.compile(r"[0-9]{1,8}\Z")

#: Validated ranges, identical to the independent reference reading.
CH_MIN, CH_MAX = 1, 32
KHZ_MIN, KHZ_MAX = 8, 384
KBPS_MIN, KBPS_MAX = 8, 2048
MS_MIN, MS_MAX = 500, 7_200_000

REASON_FIELDS = "bad_fields"
REASON_NAME = "bad_name"
REASON_CODEC = "bad_codec"
REASON_NUMBER = "bad_number"
REASON_RANGE = "bad_range"


def clean_kind(kind):
    """Normalise a codec spelling for storage and display."""
    return kind.strip().lower()


def _bump(reasons, code):
    reasons[code] = reasons.get(code, 0) + 1


def _parse_number(text):
    """Return ``(value, ok)`` for a strictly digit-only field."""
    if not _DIGITS.match(text):
        return 0, False
    return int(text), True


def validate_line(line):
    """Validate one raw line.

    Returns ``(record, reason)`` where ``record`` is the normalised record
    (without a global ``id``) for an accepted line and ``reason`` is the
    rejection code for a bad one; exactly one of the two is ``None``.
    """
    text = line.strip()
    parts = text.split("|")
    if len(parts) != 6:
        return None, REASON_FIELDS

    name, kind_text, ch_text, khz_text, rate_text, ms_text = parts

    if not _NAME.match(name):
        return None, REASON_NAME

    codec = kind_text.lower()
    if codec not in _KIND_SET:
        return None, REASON_CODEC

    ch, ok_ch = _parse_number(ch_text)
    khz, ok_khz = _parse_number(khz_text)
    kbps, ok_rate = _parse_number(rate_text)
    ms, ok_ms = _parse_number(ms_text)
    if not (ok_ch and ok_khz and ok_rate and ok_ms):
        return None, REASON_NUMBER

    if not (CH_MIN <= ch <= CH_MAX):
        return None, REASON_RANGE
    if not (KHZ_MIN <= khz <= KHZ_MAX):
        return None, REASON_RANGE
    if not (KBPS_MIN <= kbps <= KBPS_MAX):
        return None, REASON_RANGE
    if not (MS_MIN <= ms <= MS_MAX):
        return None, REASON_RANGE

    record = {
        "session": name,
        "codec": codec,
        "ch": ch,
        "khz": khz,
        "kbps": kbps,
        "ms": ms,
    }
    return record, None


def parse_lines(lines, meter=None):
    """Split and validate raw lines into records.

    Returns ``(records, reasons)``.  ``reasons`` maps a short code to the
    number of lines dropped for it.  Ids are assigned in acceptance order
    starting at 0; the wiring layer re-assigns global ids after the whole
    batch is collected.
    """
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        meter.charge(1)
        record, reason = validate_line(line)
        if reason is not None:
            _bump(reasons, reason)
            continue
        record["id"] = len(records)
        records.append(record)
    return records, reasons
