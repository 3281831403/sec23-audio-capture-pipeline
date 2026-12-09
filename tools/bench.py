"""Print the current value of every counted target next to its threshold.

Run from the repository root::

    python tools/bench.py

The batch is generated here, so the numbers move only when the implementation
moves.  Every line is one target: current value, comparison, threshold, verdict.
Pass ``--raw`` to print the measured values as JSON instead.
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capplan import Meter, cache, index, pipeline  # noqa: E402

DIMS = ((1, 16), (2, 44), (2, 48), (6, 48), (8, 96), (12, 96))
RATES = (64, 96, 192, 320, 512, 768, 1024)
KINDS = ("opus", "flac", "aac", "pcm")
DURATIONS = (30000, 60000, 180000, 600000, 1800000, 7200000)
FLOORS = (300, 500, 700, 850)
TIGHT_FLOORS = (0, 100, 200, 300, 400, 500, 600, 700, 800, 900)
LIMITS = (3, 5, 8, 12)

LEVELS = index.PRESETS
PRESET_BY_NAME = index.PRESET_BY_NAME

CORPUS = 200
BAD = 20
PLANS = 36
CAPACITY = 8

SCALE_CORPUS = 2000
SCALE_BAD = 200

ACCEPTED_EXPECT = CORPUS - BAD
SCALE_ACCEPTED_EXPECT = SCALE_CORPUS - SCALE_BAD

ACCEPTED_MIN = 0.98
WARM_RATIO_MAX = 0.05

BUILD_OPS_MAX = 399
BYTES_MAX = 2967
PLAN_OPS_MAX = 531
TIGHT_OPS_MAX = 76
SCALE_BUILD_OPS_MAX = 3990
SCALE_BYTES_MAX = 28891
SCALE_PLAN_OPS_MAX = 530
SCALE_TIGHT_OPS_MAX = 76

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


def make_requests(seed, n, limit=None):
    """Deterministic batch of distinct requests."""
    rng = random.Random(seed)
    floors = FLOORS if limit is None else TIGHT_FLOORS
    requests = []
    seen = set()
    attempts = 0
    while len(requests) < n:
        attempts += 1
        if attempts > 20000:
            raise ValueError("cannot build %d distinct requests" % n)
        spec = {
            "preset": rng.choice([lvl["name"] for lvl in LEVELS]),
            "min_score": rng.choice(floors),
            "limit": limit if limit is not None else rng.choice(LIMITS),
        }
        key = (spec["preset"], spec["min_score"], spec["limit"])
        if key in seen:
            continue
        seen.add(key)
        requests.append(spec)
    return requests


def batch_with_rejects(seed, total, bad):
    """A batch of ``total`` lines that carries ``bad`` malformed lines."""
    good = make_lines(seed, total - bad)
    half = len(good) // 2
    noisy = bad_lines() * (bad // len(bad_lines()))
    return good[:half] + noisy + good[half:]


def f1(got, want):
    got_ids = {hit["id"] for hit in got}
    want_ids = {hit["id"] for hit in want}
    if not want_ids:
        return 1.0 if not got_ids else 0.0
    if not got_ids:
        return 0.0
    common = len(got_ids & want_ids)
    if not common:
        return 0.0
    precision = common / len(got_ids)
    recall = common / len(want_ids)
    return 2 * precision * recall / (precision + recall)


# --------------------------------------------------------------------------- #
# one probe per target
# --------------------------------------------------------------------------- #
def probe_intake(lines):
    meter = Meter()
    pipeline.build(lines, capacity=CAPACITY, meter=meter)
    return meter.ops


def probe_counts(lines):
    report = pipeline.summarize(pipeline.build(lines, capacity=CAPACITY))
    return (report["sessions"], report["rejected"])


def probe_bytes(lines):
    state = pipeline.build(lines, capacity=CAPACITY)
    return len(index.serialize(state["index"]))


def probe_f1(lines):
    reference = parse_reference(lines)
    state = pipeline.build(lines, capacity=CAPACITY)
    scores = []
    for spec in make_requests(101, PLANS):
        got = pipeline.plan(state, spec)["hits"]
        scores.append(f1(got, reference_hits(reference, spec)))
    return round(sum(scores) / len(scores), 4)


def probe_plan_ops(lines, seed, limit=None):
    state = pipeline.build(lines, capacity=CAPACITY)
    for spec in make_requests(seed, PLANS, limit=limit):
        pipeline.plan(state, spec)
    return state["meter"].ops


def probe_warm(lines):
    reference = parse_reference(lines)
    state = pipeline.build(lines, capacity=CAPACITY)
    requests = [
        {
            "preset": LEVELS[position % len(LEVELS)]["name"],
            "min_score": FLOORS[position % len(FLOORS)],
            "limit": 5,
        }
        for position in range(8)
    ]
    before = state["meter"].ops
    first = [pipeline.plan(state, spec)["hits"] for spec in requests]
    first_cost = state["meter"].ops - before
    before = state["meter"].ops
    second = [pipeline.plan(state, spec)["hits"] for spec in requests]
    second_cost = state["meter"].ops - before
    ratio = 1.0 if not first_cost else second_cost / first_cost
    wrong = 0
    for spec, hits in zip(requests, second):
        if f1(hits, reference_hits(reference, spec)) < 1.0:
            wrong += 1
    return round(ratio, 3), wrong


def probe_consistency(lines):
    reference = parse_reference(lines)
    state = pipeline.build(lines, capacity=CAPACITY)
    mismatches = 0
    for spec in make_requests(105, 12):
        want = reference_hits(reference, spec)
        a = pipeline.plan(state, spec)["hits"]
        b = pipeline.plan(state, spec)["hits"]
        if a != b or f1(a, want) < 1.0:
            mismatches += 1
    return mismatches


def probe_capacity(lines):
    reference = parse_reference(lines)
    wrong = 0
    for capacity in (0, 1, 3, 8):
        probe = pipeline.build(lines, capacity=capacity)
        for spec in make_requests(107, 8):
            if pipeline.plan(probe, spec)["hits"] != reference_hits(reference, spec):
                wrong += 1
    return wrong


def probe_store_size(lines):
    store = pipeline.build(lines, capacity=4)
    for spec in make_requests(109, 20):
        pipeline.plan(store, spec)
    return store["cache"].stats()["size"]


def probe_poison(lines):
    good = make_lines(24, CORPUS - BAD)
    poison = "szzbad|zzkind|1920|1080|8000|60000"
    poisoned = pipeline.build(good[:90] + [poison] + good[90:], capacity=CAPACITY)
    return pipeline.summarize(poisoned)["sessions"]


def probe_bad_requests(lines):
    probe = pipeline.build(lines, capacity=CAPACITY)
    before_text = pipeline.text(probe)
    before_bytes = index.serialize(probe["index"])
    leaked = 0
    for spec in (
        {"preset": LEVELS[0]["name"], "min_score": 0, "limit": 5, "extra": 1},
        {"preset": "zz_none", "min_score": 0, "limit": 5},
        {"preset": LEVELS[0]["name"], "min_score": -1, "limit": 5},
        {"preset": LEVELS[0]["name"], "min_score": 0, "limit": 0},
        {"preset": LEVELS[0]["name"], "min_score": 0, "limit": 99},
        {"preset": LEVELS[0]["name"], "min_score": True, "limit": 5},
        {"preset": LEVELS[0]["name"], "min_score": 0, "limit": "5"},
        {"preset": 7, "min_score": 0, "limit": 5},
        {"preset": LEVELS[0]["name"], "min_score": 0},
        "not a request",
    ):
        try:
            answer = pipeline.plan(probe, spec)
            if answer.get("ok"):
                leaked += 1
        except Exception:
            leaked += 1
    if pipeline.text(probe) != before_text or index.serialize(probe["index"]) != before_bytes:
        leaked += 1
    return leaked


def probe_malformed():
    state = pipeline.build(bad_lines(), capacity=CAPACITY)
    return pipeline.summarize(state)["rejected"]


def probe_determinism(lines):
    one = pipeline.build(lines, capacity=CAPACITY)
    two = pipeline.build(lines, capacity=CAPACITY)
    same_bytes = 1 if index.serialize(one["index"]) == index.serialize(two["index"]) else 0
    same_text = 1 if pipeline.text(one) == pipeline.text(two) else 0
    return same_bytes, same_text


def rows():
    out = []

    def attempt(name, fn, op, limit):
        try:
            value = fn()
        except Exception:
            value = "error"
        out.append((name, value, op, limit))

    lines = batch_with_rejects(49, CORPUS, BAD)
    attempt("intake ops", lambda: probe_intake(lines), "<=", BUILD_OPS_MAX)
    attempt("sessions accepted", lambda: probe_counts(lines)[0], "==", ACCEPTED_EXPECT)
    attempt("lines rejected", lambda: probe_counts(lines)[1], "==", BAD)

    attempt("serialized bytes", lambda: probe_bytes(batch_with_rejects(48, CORPUS, BAD)), "<=", BYTES_MAX)
    attempt("mean score f1", lambda: probe_f1(batch_with_rejects(41, CORPUS, BAD)), ">=", ACCEPTED_MIN)
    attempt("plan ops (36)", lambda: probe_plan_ops(batch_with_rejects(44, CORPUS, BAD), 103), "<=", PLAN_OPS_MAX)
    attempt(
        "plan ops (limit 1)",
        lambda: probe_plan_ops(batch_with_rejects(45, CORPUS, BAD), 111, limit=1),
        "<=",
        TIGHT_OPS_MAX,
    )
    attempt("warm/cold ops ratio", lambda: probe_warm(batch_with_rejects(46, CORPUS, BAD))[0], "<=", WARM_RATIO_MAX)
    attempt("warm requests wrong", lambda: probe_warm(batch_with_rejects(46, CORPUS, BAD))[1], "==", 0)
    attempt("consistency mismatches", lambda: probe_consistency(batch_with_rejects(51, CORPUS, BAD)), "==", 0)
    attempt("answers vs capacity", lambda: probe_capacity(batch_with_rejects(53, CORPUS, BAD)), "==", 0)
    attempt("store size at cap 4", lambda: probe_store_size(batch_with_rejects(53, CORPUS, BAD)), "<=", 4)
    attempt("sessions after poison", lambda: probe_poison(batch_with_rejects(49, CORPUS, BAD)), "==", ACCEPTED_EXPECT)
    attempt("bad requests accepted", lambda: probe_bad_requests(batch_with_rejects(49, CORPUS, BAD)), "==", 0)
    attempt("malformed rejected", probe_malformed, "==", len(bad_lines()))
    attempt("identical bytes", lambda: probe_determinism(batch_with_rejects(58, CORPUS, BAD))[0], "==", 1)
    attempt("identical summary", lambda: probe_determinism(batch_with_rejects(58, CORPUS, BAD))[1], "==", 1)

    scale_lines = batch_with_rejects(71, SCALE_CORPUS, SCALE_BAD)
    attempt("intake ops (2000)", lambda: probe_intake(scale_lines), "<=", SCALE_BUILD_OPS_MAX)
    attempt("sessions accepted (2000)", lambda: probe_counts(scale_lines)[0], "==", SCALE_ACCEPTED_EXPECT)
    attempt("serialized bytes (2000)", lambda: probe_bytes(scale_lines), "<=", SCALE_BYTES_MAX)
    attempt("mean score f1 (2000)", lambda: probe_f1(scale_lines), ">=", ACCEPTED_MIN)
    attempt("plan ops (2000, 36)", lambda: probe_plan_ops(scale_lines, 72), "<=", SCALE_PLAN_OPS_MAX)
    attempt(
        "plan ops (2000, limit 1)",
        lambda: probe_plan_ops(scale_lines, 73, limit=1),
        "<=",
        SCALE_TIGHT_OPS_MAX,
    )
    return out


def main():
    measured = rows()
    if "--raw" in sys.argv:
        print(json.dumps([[name, value, op, limit] for name, value, op, limit in measured]))
        return 0
    print("%-30s %14s %6s %-10s %s" % ("target", "value", "", "threshold", "verdict"))
    failures = 0
    for name, value, op, limit in measured:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            ok = False
        elif op == "<=":
            ok = value <= limit
        elif op == ">=":
            ok = value >= limit
        else:
            ok = value == limit
        failures += 0 if ok else 1
        print(
            "%-30s %14s %6s %-10s %s"
            % (name, value, "", op + " " + str(limit), "PASS" if ok else "FAIL")
        )
    print("\n%d/%d targets met" % (len(measured) - failures, len(measured)))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
