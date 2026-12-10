"""Strict intake for raw manifest lines.

A line is filed only when it matches the manifest contract exactly: six
pipe separated segments, a lower case ``s...`` session name, one of the four
known codecs and four short digit strings inside their documented ranges.
Anything else is rejected with a stable reason code and never reaches the
index, so a malformed line cannot move the accepted counters or the payload.

One unit is charged per line examined, independent of whether it is kept.
"""

from __future__ import annotations

import re

from . import Meter

KINDS = ("opus", "flac", "aac", "pcm")
_KIND_SET = frozenset(KINDS)

# Mirrors the manifest contract: name starts with a lower case letter and is
# 2..16 characters long; numbers are 1..8 plain digits (no sign, no spaces).
_NAME = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS = re.compile(r"[0-9]{1,8}\Z")

CH_MIN, CH_MAX = 1, 32
KHZ_MIN, KHZ_MAX = 8, 384
KBPS_MIN, KBPS_MAX = 8, 2048
MS_MIN, MS_MAX = 500, 7_200_000


def clean_kind(kind):
    """Normalise a codec spelling for display."""
    return kind.lower()


def _bump(reasons, code):
    reasons[code] = reasons.get(code, 0) + 1


def parse_lines(lines, meter=None):
    """Split raw lines into records.

    Returns ``(records, reasons)``.  ``reasons`` maps a short code to the
    number of lines dropped for it; records receive ids in acceptance order
    starting at 0.  A line that fails any contract check is dropped whole and
    charged exactly one unit, the same as a kept one.
    """
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        meter.charge(1)
        parts = line.strip().split("|")
        if len(parts) != 6:
            _bump(reasons, "bad_fields")
            continue
        name, kind, d1_text, d2_text, rate_text, ms_text = parts
        if not _NAME.match(name):
            _bump(reasons, "bad_name")
            continue
        kind = clean_kind(kind)
        if kind not in _KIND_SET:
            _bump(reasons, "bad_codec")
            continue
        if not (
            _DIGITS.match(d1_text)
            and _DIGITS.match(d2_text)
            and _DIGITS.match(rate_text)
            and _DIGITS.match(ms_text)
        ):
            _bump(reasons, "bad_number")
            continue
        ch, khz = int(d1_text), int(d2_text)
        kbps, ms = int(rate_text), int(ms_text)
        if not (CH_MIN <= ch <= CH_MAX and KHZ_MIN <= khz <= KHZ_MAX):
            _bump(reasons, "bad_range")
            continue
        if not (KBPS_MIN <= kbps <= KBPS_MAX and MS_MIN <= ms <= MS_MAX):
            _bump(reasons, "bad_range")
            continue
        records.append(
            {
                "id": len(records),
                "session": name,
                "codec": kind,
                "ch": ch,
                "khz": khz,
                "kbps": kbps,
                "ms": ms,
            }
        )
    return records, reasons
