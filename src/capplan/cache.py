"""Bounded store for assembled quota results.

The key is the full request triple ``(preset, min_score, limit)``: any of the
three changes the answer, so two requests that differ in one field must never
share an entry.  A store of capacity zero keeps nothing, and a full store
evicts its oldest entry (insertion order), which is deterministic and needs
no wall clock or random choice.

Values are handed back exactly as they were stored.
"""

from __future__ import annotations


class Cache:
    """A small key/value store with a bounded resident count."""

    def __init__(self, capacity=8):
        self.capacity = max(0, int(capacity))
        self._data = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key_of(spec):
        return (spec.get("preset"), spec.get("min_score"), spec.get("limit"))

    def get(self, spec):
        key = self.key_of(spec)
        if key in self._data:
            self.hits += 1
            return self._data[key]
        self.misses += 1
        return None

    def put(self, spec, value):
        if self.capacity == 0:
            return
        key = self.key_of(spec)
        if key in self._data:
            self._data[key] = value
            return
        if len(self._data) >= self.capacity:
            oldest = next(iter(self._data))
            self._data.pop(oldest)
        self._data[key] = value

    def stats(self):
        return {"hits": self.hits, "misses": self.misses, "size": len(self._data)}

    def keys(self):
        return sorted(self._data, key=repr)
