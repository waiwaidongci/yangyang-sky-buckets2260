"""End-to-end service behaviour over an in-memory stand-in for the SQL models.

The local Python environment ships no database client, so the model layer is
swapped for a store that mirrors the SQL contract.  Service transitions,
idempotency and the suspend/restore flow run unchanged.
"""
import sys
import uuid

import numpy as np
import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from src.domain import shift  # noqa: E402
from src.errors import Problem  # noqa: E402
from src.models import comparisons as table_models, datasets as dataset_models  # noqa: E402
from src.schemas.comparisons import (  # noqa: E402
    BandTableInput, BookedInput, ComparisonInput, LateReadingsInput,
)
from src.services import comparisons as service  # noqa: E402


STATE = {}
TABLE_IDS = {name: str(uuid.uuid4()) for name in ("aligned", "offset")}
DATASET_IDS = {"early": str(uuid.uuid4())}


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakePool:
    def connection(self):
        return FakeConnection()


def _copy(item):
    return None if item is None else dict(item)


def install(monkeypatch):
    STATE.clear()
    STATE.update(tables={}, comparisons={}, readings={}, datasets={})
    monkeypatch.setattr(service, "pool", FakePool())
    monkeypatch.setattr(service, "audit", type("A", (), {"record": staticmethod(lambda *a, **k: None)}))
    monkeypatch.setattr(service, "reviews", type("R", (), {"retrieve": staticmethod(lambda conn, run: None)}))

    def insert_table(conn, name, boundaries, source_run_id, actor_id):
        if name in STATE["tables"]:
            return _copy(STATE["tables"][name]), False
        item = {"id": TABLE_IDS.get(name, str(uuid.uuid4())), "name": name,
                "boundaries": list(boundaries), "status": "active", "suspension_reason": None,
                "source_run_id": source_run_id, "created_at": "t", "updated_at": "t"}
        STATE["tables"][name] = item
        return _copy(item), True

    def table(conn, table_id, lock=False):
        for item in STATE["tables"].values():
            if item["id"] == table_id or item["name"] == table_id:
                return _copy(item)
        return None

    def set_table_status(conn, table_id, status, reason, actor_id):
        for item in STATE["tables"].values():
            if item["id"] == table_id:
                item["status"] = status
                item["suspension_reason"] = reason
                return _copy(item)
        return None

    def tables(conn, limit, offset, status=None):
        return [dict(i) for i in STATE["tables"].values() if status in (None, i["status"])]

    def insert_comparison(conn, values):
        if values["name"] in STATE["comparisons"]:
            return _copy(STATE["comparisons"][values["name"]]), False
        item = {
            "id": str(uuid.uuid4()), "name": values["name"], "table_id": values["table_id"],
            "dataset_id": values["dataset_id"], "parameters": values["parameters"],
            "report": values["report"], "handoff": values["handoff"],
            "handed_off_at": "t" if values["handoff"] else None,
            "overbooked": False, "completed_at": None, "verification": None,
            "restored_at": None, "created_at": "t",
        }
        STATE["comparisons"][values["name"]] = item
        return _copy(item), True

    def comparison(conn, comparison_id, lock=False):
        for item in STATE["comparisons"].values():
            if item["id"] == comparison_id:
                return _copy(item)
        return None

    def update_comparison(conn, comparison_id, **fields):
        for item in STATE["comparisons"].values():
            if item["id"] == comparison_id:
                item.update(fields)
                return _copy(item)
        return None

    def readings(conn, comparison_id):
        return [_copy(r) for r in STATE["readings"].get(comparison_id, [])]

    def insert_reading(conn, comparison_id, reading):
        bucket = STATE["readings"].setdefault(comparison_id, [])
        if any(r["id"] == reading["id"] for r in bucket):
            return None
        bucket.append({**reading, "received_at": "t"})
        return reading

    def retrieve(conn, dataset_id):
        return _copy(STATE["datasets"].get(dataset_id))

    monkeypatch.setattr(table_models, "insert_table", insert_table)
    monkeypatch.setattr(table_models, "table", table)
    monkeypatch.setattr(table_models, "set_table_status", set_table_status)
    monkeypatch.setattr(table_models, "tables", tables)
    monkeypatch.setattr(table_models, "insert_comparison", insert_comparison)
    monkeypatch.setattr(table_models, "comparison", comparison)
    monkeypatch.setattr(table_models, "update_comparison", update_comparison)
    monkeypatch.setattr(table_models, "readings", readings)
    monkeypatch.setattr(table_models, "insert_reading", insert_reading)
    monkeypatch.setattr(dataset_models, "retrieve", retrieve)
    monkeypatch.setattr(service.datasets, "retrieve", retrieve)


def _batch(values):
    STATE["datasets"][DATASET_IDS["early"]] = {
        "id": DATASET_IDS["early"],
        "rows": [{"id": f"e{i}", "light_umol": float(v), "shade_pct": 0.0} for i, v in enumerate(values)],
    }


def _values(seed, size=500):
    return np.random.default_rng(seed).lognormal(6.2, 0.45, size).tolist()


def _late_values(old_bounds, booked, seed):
    generator = np.random.default_rng(seed)
    values = []
    for index, count in enumerate(booked):
        values.extend(generator.uniform(old_bounds[index] + 1e-6, old_bounds[index + 1] - 1e-6, count))
    return values


def _readings(values, prefix="late"):
    return [{"id": f"{prefix}-{i}", "light_umol": round(v, 9), "shade_pct": 10.0} for i, v in enumerate(values)]


def _submit(name, table, booked, key, bins=5):
    return service.compare(
        ComparisonInput(name=name, table_id=uuid.UUID(TABLE_IDS[table]),
                        training_dataset_id=uuid.UUID(DATASET_IDS["early"]),
                        booked=BookedInput(old_bin_counts=booked),
                        parameters={"bins": bins}),
        "analyst", key,
    )


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    install(monkeypatch)
    values = _values(31)
    _batch(values)
    training, _ = shift.split(STATE["datasets"][DATASET_IDS["early"]]["rows"])
    yield training, shift.fit_bounds(training, 5)


def test_signed_handoff_ranges_deduct_once(fresh):
    training, bounds = fresh
    service.create_table(BandTableInput(name="aligned", boundaries=bounds), "reviewer")
    booked = [10] * (len(bounds) - 1)
    item = _submit("morning-vs-evening", "aligned", booked, "k1")
    assert item["handoff"] is not None
    signed = service.handoff(item["id"])
    assert signed["table_status"] == "active"
    assert len(signed["late_ranges"]) == len(bounds) - 1
    for row in signed["late_ranges"]:
        assert row["min_count"] <= row["max_count"]

    late = _late_values(bounds, booked, 9)
    first = LateReadingsInput(readings=_readings(late)[:20])
    once = service.add_readings(item["id"], first, "analyst")
    retried = service.add_readings(item["id"], first, "analyst")
    # A retry is stored once and never deducts a second booking.
    assert len(retried["late_readings"]) == 20
    assert retried["report"]["totals"]["late_outstanding"] == once["report"]["totals"]["late_outstanding"] == 30
    before = service.handoff(item["id"])["late_ranges"]
    after = once["report"]["shifts"]["late"]["bins"]
    for original, now in zip(before, after):
        assert now["min_count"] >= original["min_count"]
        assert now["max_count"] <= original["max_count"]


def test_straddled_old_bands_keep_the_worst_case_visible(fresh):
    training, _bounds = fresh
    # Three new bands over eight old ones: some old bands straddle two new bands.
    values = _values(31)
    new = shift.fit_bounds(training, 3)
    old = [float(v) for v in np.quantile(np.asarray(training), np.linspace(0, 1, 9))]
    service.create_table(BandTableInput(name="offset", boundaries=old), "reviewer")
    booked = [15] * 8
    item = _submit("straddle", "offset", booked, "k2", bins=3)
    assert item["handoff"] is not None
    ranges = service.handoff(item["id"])["late_ranges"]
    assert any(row["min_count"] < row["max_count"] for row in ranges)

    late = _late_values(old, booked, 11)
    service.add_readings(item["id"], LateReadingsInput(readings=_readings(late[:60])), "analyst")
    narrowed = service.handoff(item["id"])["late_ranges"]
    for original, now in zip(ranges, narrowed):
        assert now["max_count"] <= original["max_count"]
        assert now["min_count"] >= original["min_count"]


def test_overbooking_suspends_but_keeps_the_signed_handoff(fresh):
    training, bounds = fresh
    service.create_table(BandTableInput(name="aligned", boundaries=bounds), "reviewer")
    booked = [10] * (len(bounds) - 1)
    item = _submit("signed-first", "aligned", booked, "k3")
    assert item["handoff"] is not None

    late = _late_values(bounds, booked, 13)
    service.add_readings(item["id"], LateReadingsInput(readings=_readings(late[:30])), "analyst")
    # Two extra readings in the first old band exceed its booking of ten.
    extra = LateReadingsInput(readings=[
        {"id": "spill-a", "light_umol": round(bounds[0] + 2, 6), "shade_pct": 5.0},
        {"id": "spill-b", "light_umol": round(bounds[0] + 4, 6), "shade_pct": 5.0},
    ])
    with pytest.raises(Problem) as raised:
        service.add_readings(item["id"], extra, "analyst")
    assert raised.value.code == "old_bin_overbooked"

    # The signed handoff stays readable even though the table is now suspended.
    still = service.handoff(item["id"])
    assert still["handoff"]["issued"] is True
    assert still["table_status"] == "suspended"
    with pytest.raises(Problem) as blocked:
        _submit("blocked-shift", "aligned", booked, "k4")
    assert blocked.value.code == "table_suspended"

    # Completing the whole late shift records the exact check but never restores.
    service.add_readings(item["id"], LateReadingsInput(readings=_readings(late[30:], "rest")), "analyst")
    final = service.detail(item["id"])
    assert final["completed_at"] is not None
    assert final["verification"] is not None
    assert service.table_detail(TABLE_IDS["aligned"])["status"] == "suspended"

    # A reviewer re-verifies: restoration follows the exact check, not the upload.
    verified = service.verify(item["id"], "reviewer")
    assert verified["completed_at"] is not None
    if verified["verification"]["eligible"]:
        assert service.table_detail(TABLE_IDS["aligned"])["status"] == "active"
        _submit("after-restore", "aligned", booked, "k5")
    else:
        assert service.table_detail(TABLE_IDS["aligned"])["status"] == "suspended"


def test_whole_shift_without_overbooking_restores_and_reopens(fresh):
    training, bounds = fresh
    service.create_table(BandTableInput(name="aligned", boundaries=bounds), "reviewer")
    booked = [10] * (len(bounds) - 1)
    item = _submit("clean-shift", "aligned", booked, "k6")
    late = _late_values(bounds, booked, 17)
    service.add_readings(item["id"], LateReadingsInput(readings=_readings(late)), "analyst")
    final = service.detail(item["id"])
    assert final["completed_at"] is not None
    assert final["verification"] is not None
    restored = service.verify(item["id"], "reviewer")
    assert restored["verification"]["eligible"] is True
    assert service.table_detail(TABLE_IDS["aligned"])["status"] == "active"
    # A completed comparison refuses fresh readings.
    with pytest.raises(Problem) as closed:
        service.add_readings(item["id"], LateReadingsInput(readings=_readings(late)[:1]), "analyst")
    assert closed.value.code == "comparison_complete"
