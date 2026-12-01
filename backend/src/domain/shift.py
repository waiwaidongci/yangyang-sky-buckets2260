"""Compare early and late shifts against one fitted lighting band table.

The early shift fits the reusable band boundaries on its training readings and
measures occupancy on its untouched holdout readings.  The late shift only kept
the number of holdout readings booked in each *old* band, so a new boundary
may cut through an old band.  Until the raw late readings arrive, every way of
distributing a straddling old band across the new bands it covers is possible,
so each new band's late share is a range.  A handoff is issued only when every
band of both shifts clears the share floor under every possible split.  Each
transposed original reading deducts one booking from its old band, shrinking
those ranges; a retry never deducts twice because readings are keyed by ID.
"""
from __future__ import annotations

import math

import numpy as np

from src.domain.decision import RULE
from src.domain.numeric import number


FLOOR = RULE["threshold"]


def validate_bounds(values) -> list[float]:
    """Validate the boundaries of a reusable band table."""
    bounds = [float(value) for value in values]
    if not 3 <= len(bounds) <= 11:
        raise ValueError("A band table needs between 2 and 10 bands.")
    if any(not math.isfinite(value) for value in bounds):
        raise ValueError("Band boundaries must be finite.")
    if any(right <= left for left, right in zip(bounds, bounds[1:])):
        raise ValueError("Band boundaries must increase strictly.")
    return bounds


def validate_counts(counts, bands: int, label: str) -> list[int]:
    values = [int(value) for value in counts]
    if len(values) != bands:
        raise ValueError(f"Provide exactly one {label} count for every old band.")
    if any(value < 0 for value in values):
        raise ValueError(f"{label.capitalize()} counts cannot be negative.")
    return values


def fit_bounds(values, bins: int) -> list[float]:
    """Fit empirical quantile boundaries on the early-shift training readings."""
    sample = np.asarray(list(values), dtype=float)
    if sample.size == 0:
        raise ValueError("No early-shift training observations were supplied.")
    bounds = np.unique(np.quantile(sample, np.linspace(0.0, 1.0, bins + 1)))
    if bounds.size < 3:
        raise ValueError("Too few distinct lighting quantiles for useful bands.")
    return [float(value) for value in bounds]


def split(rows):
    """Reuse the project's untouched-reading split; holdout rows measure occupancy."""
    order = np.arange(len(rows))
    holdout = order % 5 == 0
    return [rows[i]["light_umol"] for i in order[~holdout]], [rows[i]["light_umol"] for i in order[holdout]]


def bucket_index(bounds, value) -> int:
    """New band for a reading; the outer bands extend past their bounds."""
    return int(np.searchsorted(np.asarray(bounds, dtype=float)[1:-1], value, side="right"))


def bucket_counts(bounds, values) -> list[int]:
    size = len(bounds) - 1
    placed = np.searchsorted(
        np.asarray(bounds, dtype=float)[1:-1], np.asarray(list(values), dtype=float), side="right",
    ).astype(int)
    return [int(count) for count in np.bincount(placed, minlength=size)]


def crossing_span(old_bounds, new_bounds, index: int) -> list[int]:
    """New bands readings booked in old band ``index`` may land in."""
    low = bucket_index(new_bounds, old_bounds[index])
    # The old band covers [left, right); the upper edge itself belongs to the
    # next old band, so probe the largest float strictly below it.
    upper = math.nextafter(old_bounds[index + 1], -math.inf)
    high = bucket_index(new_bounds, upper)
    return list(range(low, high + 1))


def late_bounds(new_bounds, old_bounds, booked, received_old, received_new, outstanding):
    """Worst-case and best-case late count per new band under every possible split."""
    new_count = len(new_bounds) - 1
    # Readings whose old band sits wholly inside one new band cannot move.
    # Readings from a straddling old band can land in any new band it covers,
    # so that new band may receive none or all of the outstanding booking.
    fixed = [0] * new_count
    movable = [0] * new_count
    for index in range(len(old_bounds) - 1):
        due = max(outstanding[index], 0)
        targets = crossing_span(old_bounds, new_bounds, index)
        if len(targets) == 1:
            fixed[targets[0]] += due
        else:
            for target in targets:
                movable[target] += due
    low = [received_new[index] + fixed[index] for index in range(new_count)]
    high = [low[index] + movable[index] for index in range(new_count)]
    return low, high


def _meets_floor(count: int, total: int) -> bool:
    return total > 0 and count / total >= FLOOR


def _rows(min_counts, max_counts, total: int) -> list[dict]:
    return [
        {
            "bin": index + 1,
            "min_count": int(low),
            "max_count": int(high),
            "min_share": number(low / total) if total else 0.0,
            "max_share": number(high / total) if total else 0.0,
        }
        for index, (low, high) in enumerate(zip(min_counts, max_counts))
    ]


def _shortfalls(label, counts, total) -> list[dict]:
    return [
        {"shift": label, "bin": index + 1, "share": number(count / total) if total else 0.0}
        for index, count in enumerate(counts)
        if not _meets_floor(count, total)
    ]


def compare(new_bounds, old_bounds, early_counts, booked, received) -> dict:
    """Evaluate both shifts given only the late readings transposed so far."""
    booked = validate_counts(booked, len(old_bounds) - 1, "booked")
    if sum(booked) == 0:
        raise ValueError("The late shift has no booked readings.")

    received = list(received)
    received_old = bucket_counts(old_bounds, received)
    received_new = bucket_counts(new_bounds, received)
    outstanding = [booked[index] - received_old[index] for index in range(len(booked))]
    overbooked = any(value < 0 for value in outstanding)

    late_min, late_max = late_bounds(new_bounds, old_bounds, booked, received_old, received_new, outstanding)
    late_total = max(sum(booked), len(received))

    early = [int(value) for value in early_counts]
    early_total = sum(early)
    shortfalls = _shortfalls("early", early, early_total)
    shortfalls += _shortfalls("late", late_min, late_total)
    complete = all(value <= 0 for value in outstanding)
    eligible = not shortfalls and not overbooked
    return {
        "eligible": eligible,
        "overbooked": overbooked,
        "complete": complete,
        "rule": RULE,
        "boundary_umol": [number(value) for value in new_bounds],
        "old_boundary_umol": [number(value) for value in old_bounds],
        "totals": {
            "early_holdout": early_total,
            "late_booked": late_total,
            "late_received": len(received),
            "late_outstanding": sum(max(value, 0) for value in outstanding),
            "late_excess": sum(max(-value, 0) for value in outstanding),
        },
        "shifts": {
            "early": {"total": early_total, "bins": _rows(early, early, early_total)},
            "late": {"total": late_total, "bins": _rows(late_min, late_max, late_total)},
        },
        "old_bins": [
            {
                "bin": index + 1,
                "booked": booked[index],
                "received": received_old[index],
                "outstanding": outstanding[index],
            }
            for index in range(len(booked))
        ],
        "shortfalls": shortfalls,
    }


def verify(new_bounds, old_bounds, early_counts, booked, received) -> dict:
    """Re-check both shifts exactly once every old band's booking is filled."""
    booked = validate_counts(booked, len(old_bounds) - 1, "booked")
    received = list(received)
    received_old = bucket_counts(old_bounds, received)
    if any(received_old[index] < booked[index] for index in range(len(booked))):
        raise ValueError("Verification requires every old band's booking to be filled.")
    early = [int(value) for value in early_counts]
    late_counts = bucket_counts(new_bounds, received)
    early_total = sum(early)
    late_total = len(received)
    shortfalls = _shortfalls("early", early, early_total)
    shortfalls += _shortfalls("late", late_counts, late_total)
    eligible = late_total > 0 and not shortfalls
    return {
        "eligible": eligible,
        "rule": RULE,
        "boundary_umol": [number(value) for value in new_bounds],
        "old_boundary_umol": [number(value) for value in old_bounds],
        "complete": True,
        "totals": {"early_holdout": early_total, "late": late_total},
        "shifts": {
            "early": {"total": early_total, "bins": _rows(early, early, early_total)},
            "late": {"total": late_total, "bins": _rows(late_counts, late_counts, late_total)},
        },
        "old_bins": [
            {"bin": index + 1, "booked": booked[index], "received": received_old[index]}
            for index in range(len(booked))
        ],
        "shortfalls": shortfalls,
    }
