"""Domain behaviour of the shared band table and the two-shift comparison."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.domain import shift  # noqa: E402


def _split_rows(values):
    rows = [{"id": f"e-{i:03d}", "light_umol": float(v), "shade_pct": 0.0} for i, v in enumerate(values)]
    return rows


def _expect_eligible(values, old_bounds, booked):
    """Brute-force every integer split of every straddling old band."""
    from itertools import product
    training, early = shift.split(_split_rows(values))
    new = shift.fit_bounds(training, 5)
    early_counts = shift.bucket_counts(new, early)
    if min(early_counts) / sum(early_counts) < shift.FLOOR:
        return False
    bands = []
    for index in range(len(old_bounds) - 1):
        bands.append(shift.crossing_span(old_bounds, new, index))
    total = sum(booked)
    for allocation in product(*[(tuple() if len(span) == 1 else _compositions(booked[i], len(span))) for i, span in enumerate(bands)]):
        counts = [0] * (len(new) - 1)
        for i, span in enumerate(bands):
            share = allocation[i] if allocation[i] else (booked[i],)
            if len(span) == 1:
                counts[span[0]] += booked[i]
            else:
                for target, amount in zip(span, share):
                    counts[target] += amount
        if min(counts) / total < shift.FLOOR:
            return False
    return True


def _compositions(total, parts):
    if parts == 1:
        return [(total,)]
    result = []
    for head in range(total + 1):
        for rest in _compositions(total - head, parts - 1):
            result.append((head, *rest))
    return result


def _late_values(old_bounds, booked, rng):
    """Pick late readings inside each old band so the booking is exactly met."""
    values = []
    for index, count in enumerate(booked):
        low, high = old_bounds[index], old_bounds[index + 1]
        values.extend(rng.uniform(low + 1e-6, high - 1e-6, count).tolist())
    return values


def test_fit_and_split():
    training, early = shift.split(_split_rows(list(range(1, 181))))
    assert len(training) == 144 and len(early) == 36
    bounds = shift.fit_bounds(training, 5)
    assert len(bounds) == 6 and bounds == sorted(bounds)


def test_crossing_span_uses_half_open_old_bands():
    old = [0.0, 100.0, 200.0, 300.0]
    new = [0.0, 50.0, 100.0, 150.0, 200.0, 300.0]
    assert shift.crossing_span(old, new, 0) == [0, 1]
    assert shift.crossing_span(old, new, 1) == [2, 3]
    # An old band whose upper edge is exactly a new boundary does not spill over.
    assert shift.crossing_span(old, new, 2) == [4]


def test_ranges_are_monotone_and_bounded():
    rng = np.random.default_rng(12)
    values = rng.lognormal(6.2, 0.5, 300).tolist()
    old = [0.0, 150.0, 320.0, 500.0, 900.0]
    booked = [40, 40, 40, 40]
    training, early = shift.split(_split_rows(values))
    new = shift.fit_bounds(training, 5)
    report = shift.compare(new, old, shift.bucket_counts(new, early), booked, [])
    for row in report["shifts"]["late"]["bins"]:
        assert row["min_count"] <= row["max_count"]
        assert row["min_share"] <= row["max_share"]
    assert len(report["old_bins"]) == 4
    assert sum(row["outstanding"] for row in report["old_bins"]) == sum(booked)


def test_readings_shrink_ranges_without_double_counting():
    rng = np.random.default_rng(22)
    values = rng.lognormal(6.2, 0.5, 300).tolist()
    old = [0.0, 150.0, 320.0, 500.0, 900.0]
    booked = [40, 40, 40, 40]
    training, early = shift.split(_split_rows(values))
    new = shift.fit_bounds(training, 5)
    early_counts = shift.bucket_counts(new, early)
    late = _late_values(old, booked, np.random.default_rng(7))
    base = shift.compare(new, old, early_counts, booked, [])
    half = shift.compare(new, old, early_counts, booked, late[:80])
    # A retry of exactly the same readings is indistinguishable from one upload.
    again = shift.compare(new, old, early_counts, booked, late[:80])
    assert again == half
    assert half["totals"]["late_outstanding"] == base["totals"]["late_outstanding"] - 80
    for b, h in zip(base["shifts"]["late"]["bins"], half["shifts"]["late"]["bins"]):
        assert h["max_count"] <= b["max_count"]
        assert h["min_count"] >= b["min_count"]
    complete = shift.compare(new, old, early_counts, booked, late)
    assert complete["complete"] is True
    assert complete["totals"]["late_outstanding"] == 0
    assert complete["shifts"]["late"]["bins"][0]["min_count"] == complete["shifts"]["late"]["bins"][0]["max_count"]


def test_overbooking_is_reported_and_blocks_eligibility():
    old = [0.0, 100.0, 200.0]
    booked = [3, 3]
    new = [0.0, 100.0, 200.0]
    readings = [10, 20, 30, 40]  # four readings, only three booked in old band 1
    report = shift.compare(new, old, [10, 10], booked, readings)
    assert report["overbooked"] is True
    assert report["eligible"] is False
    assert report["complete"] is False
    assert report["totals"]["late_excess"] == 1


def test_worst_case_split_matches_brute_force():
    rng = np.random.default_rng(5)
    for _ in range(25):
        values = rng.lognormal(6.3, 0.6, 250).tolist()
        training, early = shift.split(_split_rows(values))
        new = shift.fit_bounds(training, 4)
        old = shift.fit_bounds(training, 3)[::1]
        old = [min(old), *sorted(old[1:-1]), max(old)]
        booked = [int(rng.integers(5, 40)) for _ in range(len(old) - 1)]
        report = shift.compare(new, old, shift.bucket_counts(new, early), booked, [])
        assert report["eligible"] == _expect_eligible(values, old, booked)
