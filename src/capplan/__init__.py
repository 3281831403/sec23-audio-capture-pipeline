"""Audio capture planning pipeline

Stages talk to each other through plain dicts.  The shapes below are part of the
public contract and must stay stable:

    Record = {"id": int, "session": str, "codec": str, "ch": int,
              "khz": int, "kbps": int, "ms": int}
    Hit    = {"id": str, "preset": str, "score": int, "kbps": int}
    Spec   = {"preset": str, "min_score": int, "limit": int}
    State  = see :mod:`capplan.pipeline`

Target presets are ``c_mono``, ``c_stereo``, ``c_multi``, ``c_immersive``; the table lives in :mod:`capplan.index`.

Work is accounted in abstract units.  Every stage charges a unit for each item
it touches (a manifest line, a filed session, a posting entry, an emitted hit).
When a caller supplies a meter the stage charges that one, otherwise it charges
a throw-away meter; that keeps the accounting free of module level state and
reproducible from run to run.
"""

__all__ = ["Meter", "__version__"]

__version__ = "1"


class Meter:
    """Accumulates abstract work units."""

    __slots__ = ("ops",)

    def __init__(self):
        self.ops = 0

    def charge(self, units=1):
        units = int(units)
        if units > 0:
            self.ops += units

    def reset(self):
        self.ops = 0

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Meter(ops=%d)" % self.ops
