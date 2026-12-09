"""Public checks for sec23-audio-capture-pipeline.

The batch below is generated deterministically so a failure is reproducible.
Nothing here measures a budget; it pins the contract the counted targets are
built on: what a batch reports about itself, what a hit looks like, how the
score floor narrows a result, that the payload round-trips and that the summary
carries the documented fields.
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capplan import cache, index, pipeline, query  # noqa: E402

DIMS = ((1, 16), (2, 44), (2, 48), (6, 48), (8, 96), (12, 96))
RATES = (64, 96, 192, 320, 512, 768, 1024)
KINDS = ("opus", "flac", "aac", "pcm")
DURATIONS = (30000, 60000, 180000, 600000, 1800000, 7200000)
LEVELS = index.PRESETS
PRESET_BY_NAME = index.PRESET_BY_NAME

_NAME = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS = re.compile(r"[0-9]{1,8}\Z")


def make_lines(seed, n):
    """Deterministic batch of well formed lines."""
    rng = random.Random(seed)
    lines = []
    for position in range(n):
        d1, d2 = rng.choice(DIMS)
        kind = rng.choice(KINDS)
        if rng.random() < 0.15:
            kind = kind.upper()
        lines.append(
            "s%04d|%s|%d|%d|%d|%d"
            % (position + 1, kind, d1, d2, rng.choice(RATES), rng.choice(DURATIONS))
        )
    return lines


def bad_lines():
    """Twenty malformed lines covering the rejection reasons."""
    return [
        "not-a-manifest-line",
        "s0001|opus|2|48|192",
        "s0001|opus|2|48|192|60000|extra",
        "",
        "S0001|opus|2|48|192|60000",
        "0001|opus|2|48|192|60000",
        "s|opus|2|48|192|60000",
        "s0001|vorbis|2|48|192|60000",
        "s0001||2|48|192|60000",
        "s0001|opusx|2|48|192|60000",
        "s0001|opus|0|48|192|60000",
        "s0001|opus|33|48|192|60000",
        "s0001|opus|2|4|192|60000",
        "s0001|opus|2|999|192|60000",
        "s0001|opus|x|48|192|60000",
        "s0001|opus|2|48|4|60000",
        "s0001|opus|2|48|4096|60000",
        "s0001|opus|2|48|192|100",
        "s0001|opus|2|48|192|8000000",
        "s0001|opus|2|48|192|1s",
    ]


def parse_reference(lines):
    """Independent reading of a batch, used as ground truth."""
    records = []
    for line in lines:
        parts = line.strip().split("|")
        if len(parts) != 6:
            continue
        name, kind, d1_text, d2_text, rate_text, ms_text = parts
        if not _NAME.match(name):
            continue
        kind = kind.lower()
        if kind not in KINDS:
            continue
        if not _DIGITS.match(d1_text) or not _DIGITS.match(d2_text):
            continue
        if not _DIGITS.match(rate_text) or not _DIGITS.match(ms_text):
            continue
        d1, d2 = int(d1_text), int(d2_text)
        rate, ms = int(rate_text), int(ms_text)
        if not (1 <= d1 <= 32 and 8 <= d2 <= 384):
            continue
        if not (8 <= rate <= 2048):
            continue
        if not (500 <= ms <= 7200000):
            continue
        records.append(
            {
                "id": len(records),
                "session": name,
                "codec": kind,
                "ch": d1,
                "khz": d2,
                "kbps": rate,
                "ms": ms,
            }
        )
    return records


def reference_score(record, lvl):
    """Ground truth score for one record at one target."""
    value = 100 + (900 * min(record["kbps"], lvl["kbps"])) // lvl["kbps"]
    if value < 0:
        return 0
    if value > 1000:
        return 1000
    return value


def reference_hits(records, spec):
    """Ground truth answer for one request."""
    lvl = PRESET_BY_NAME[spec["preset"]]
    rows = []
    for record in records:
        if record["ch"] < lvl["ch"] or record["khz"] < lvl["khz"]:
            continue
        score = reference_score(record, lvl)
        if score < spec["min_score"]:
            continue
        rows.append((score, record))
    rows.sort(key=lambda pair: (-pair[0], pair[1]["session"]))
    return [
        {
            "id": record["session"],
            "preset": lvl["name"],
            "score": score,
            "kbps": record["kbps"],
        }
        for score, record in rows[: spec["limit"]]
    ]


def test_batch_counts_clean_and_malformed():
    lines = make_lines(11, 40) + bad_lines()
    state = pipeline.build(lines)
    report = pipeline.summarize(state)
    assert report["sessions"] == 40
    assert report["rejected"] == len(bad_lines())
    assert report["total"] == len(lines)
    assert sum(report["reject_reasons"].values()) == len(bad_lines())


def test_request_shape_and_order():
    lines = make_lines(12, 60)
    state = pipeline.build(lines)
    spec = {"preset": LEVELS[0]["name"], "min_score": 0, "limit": 5}
    answer = pipeline.plan(state, spec)
    assert answer["ok"] is True
    hits = answer["hits"]
    assert isinstance(hits, list) and len(hits) == 5
    for hit in hits:
        assert set(hit) == {"id", "preset", "score", "kbps"}
        assert isinstance(hit["id"], str)
        assert hit["preset"] == LEVELS[0]["name"]
        assert isinstance(hit["score"], int) and not isinstance(hit["score"], bool)
        assert isinstance(hit["kbps"], int) and not isinstance(hit["kbps"], bool)
    order = [(-hit["score"], hit["id"]) for hit in hits]
    assert order == sorted(order)


def test_score_floor_narrows_result():
    lines = make_lines(13, 80)
    records = parse_reference(lines)
    state = pipeline.build(lines)
    for spec in (
        {"preset": LEVELS[0]["name"], "min_score": 300, "limit": 4},
        {"preset": LEVELS[-1]["name"], "min_score": 500, "limit": 3},
        {"preset": LEVELS[1]["name"], "min_score": 700, "limit": 6},
    ):
        got = [hit["id"] for hit in pipeline.plan(state, spec)["hits"]]
        want = [hit["id"] for hit in reference_hits(records, spec)]
        assert got == want, spec


def test_serialized_payload_roundtrips():
    lines = make_lines(14, 60) + bad_lines()
    records = parse_reference(lines)
    state = pipeline.build(lines)
    data = index.serialize(state["index"])
    assert isinstance(data, bytes) and data
    restored = index.deserialize(data)
    assert index.serialize(restored) == data
    for spec in (
        {"preset": LEVELS[0]["name"], "min_score": 300, "limit": 4},
        {"preset": LEVELS[-1]["name"], "min_score": 500, "limit": 2},
        {"preset": LEVELS[1]["name"], "min_score": 500, "limit": 6},
    ):
        from_copy = query.run(restored, cache.Cache(8), spec)
        assert [hit["id"] for hit in from_copy] == [
            hit["id"] for hit in reference_hits(records, spec)
        ], spec


def test_summary_schema_and_rendered_text():
    lines = make_lines(15, 50)
    state = pipeline.build(lines)
    assert pipeline.plan(state, {"preset": LEVELS[0]["name"], "min_score": 0, "limit": 3})["ok"] is True
    report = pipeline.summarize(state)
    expected = {
        "sessions",
        "rejected",
        "reject_reasons",
        "total",
        "placements",
        "plans",
        "candidates",
        "cache_hits",
        "cache_misses",
        "top_codecs",
        "schema",
    }
    assert set(report) == expected
    assert report["schema"] == "1"
    assert report["plans"] == 1
    assert report["sessions"] == 50
    rendered = pipeline.text(state)
    parsed = json.loads(rendered)
    assert parsed == report
    assert parsed["top_codecs"]
    for entry in parsed["top_codecs"]:
        assert isinstance(entry, list) and len(entry) == 2
        assert isinstance(entry[0], str) and isinstance(entry[1], int)
