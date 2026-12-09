"""Bounded store for assembled quota results.

The key of an entry is the *whole* request ``(preset, min_score, limit)``:
all three decide the answer, so two requests that share a preset and a limit
but differ in the score floor must never share a resident.  Values are the
final, already ordered and trimmed hit lists; the store never mutates them.

The resident count is a hard bound: capacity ``0`` disables storage entirely
(a request is always assembled), capacity ``c`` keeps at most ``c`` entries.
When the store is full a resident is dropped; the victim is the first key in
sort order, which keeps a run reproducible while the popularity of quotas is
still unknown.
"""

from __future__ import annotations


class Cache:
    """A small key/value store with a bounded resident count."""

    def __init__(self, capacity=8):
        self.capacity = int(capacity)
        self._data = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key_of(spec):
        """The full identity of a quota request."""
        return (spec.get("preset"), spec.get("min_score"), spec.get("limit"))

    def get(self, spec):
        key = self.key_of(spec)
        if key in self._data:
            self.hits += 1
            return self._data[key]
        self.misses += 1
        return None

    def put(self, spec, value):
        key = self.key_of(spec)
        if key in self._data:
            self._data[key] = value
            return
        if self.capacity <= 0:
            return
        if len(self._data) >= self.capacity:
            victims = sorted(self._data)
            self._data.pop(victims[0])
        self._data[key] = value

    def stats(self):
        return {"hits": self.hits, "misses": self.misses, "size": len(self._data)}

    def keys(self):
        return sorted(self._data, key=repr)
