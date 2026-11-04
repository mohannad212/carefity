"""
app/engine/core/deload.py
=========================

The deload week (prd/06 §10): intermediate and advanced templates name one in `deload_week`;
its sets drop by 40 % (rounded, at least 1 per exercise), loads stay the same, and RIR rises
by 2 (at most 5, the schema's limit). Beginners have none scheduled; the weekly fatigue rule
(§8, M5 S8) can bring one forward for anybody.
"""

from __future__ import annotations

MAX_RIR = 5


def deload_sets(sets: int) -> int:
    return max(1, round(sets * 0.6))


def deload_rir(rir: int) -> int:
    return min(MAX_RIR, rir + 2)
