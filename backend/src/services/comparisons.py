"""Shared band tables, early/late shift comparisons and late-reading intake."""
from datetime import datetime, timezone

from src.database import pool
from src.domain import shift
from src.domain.contract import Parameters
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, comparisons, datasets, reviews, runs


def _now():
    return datetime.now(timezone.utc)


def _approved_boundaries(run):
    return [shift.number(value) for value in run["report"]["diagnostics"]["boundary_umol"]]


def create_table(data, actor_id):
    boundaries = data.validated()
    if data.source_run_id is not None:
        with pool.connection() as conn:
            run = runs.retrieve(conn, data.source_run_id)
            if run is None:
                raise Problem(404, "run_missing", "Run was not found.")
            if run["state"] != RunState.SUCCEEDED:
                raise Problem(409, "run_not_complete", "Adopted boundaries require a successful run.")
            review = reviews.retrieve(conn, data.source_run_id)
            if review is None or review["verdict"] != Verdict.APPROVE:
                raise Problem(409, "release_not_approved", "Adopted boundaries require reviewer approval.")
            if _approved_boundaries(run) != [shift.number(value) for value in boundaries]:
                raise Problem(422, "boundary_mismatch", "Boundaries must match the approved run.")
    with pool.connection() as conn:
        item, created = comparisons.insert_table(conn, data.name, boundaries, data.source_run_id, actor_id)
        if not created and [shift.number(value) for value in item["boundaries"]] != boundaries:
            raise Problem(409, "table_name_conflict", "That name already identifies a different band table.")
        if created:
            audit.record(conn, actor_id, "table.created", item["id"], {"bands": len(boundaries) - 1})
    return item


def list_tables(limit, offset, status=None):
    with pool.connection() as conn:
        return comparisons.tables(conn, limit, offset, status)


def table_detail(table_id):
    with pool.connection() as conn:
        item = comparisons.table(conn, table_id)
    if item is None:
        raise Problem(404, "table_missing", "Band table was not found.")
    return item


def _handoff(report):
    return {
        "issued": True,
        "metric": shift.RULE["metric"],
        "operator": shift.RULE["operator"],
        "threshold": shift.RULE["threshold"],
        "action": shift.RULE["success_action"],
        "boundary_umol": report["boundary_umol"],
        "totals": report["totals"],
        "shifts": report["shifts"],
        "shortfalls": report["shortfalls"],
    }


def compare(data, actor_id, key):
    parameters = Parameters.model_validate(data.parameters.model_dump())
    booked = [int(value) for value in data.booked.old_bin_counts]
    with pool.connection() as conn:
        table = comparisons.table(conn, str(data.table_id))
        dataset = datasets.retrieve(conn, str(data.training_dataset_id))
    if table is None:
        raise Problem(404, "table_missing", "Band table was not found.")
    if dataset is None:
        raise Problem(404, "dataset_missing", "Training observation batch was not found.")
    if table["status"] != "active":
        raise Problem(409, "table_suspended", "This band table is suspended pending full late-shift readings.")
    old_bounds = shift.validate_bounds(table["boundaries"])
    if len(booked) != len(old_bounds) - 1:
        raise Problem(422, "booked_mismatch", "Provide one booked count for every band of this table.")
    if sum(booked) == 0:
        raise Problem(422, "booked_empty", "The late shift has no booked readings.")
    training, early = shift.split(dataset["rows"])
    try:
        new_bounds = shift.fit_bounds(training, parameters.bins)
        report = shift.compare(new_bounds, old_bounds, shift.bucket_counts(new_bounds, early), booked, [])
    except ValueError as error:
        raise Problem(422, "comparison_invalid", str(error)) from None
    handoff = _handoff(report) if report["eligible"] else None
    values = {
        "name": data.name, "table_id": table["id"], "dataset_id": dataset["id"], "actor_id": actor_id,
        "request_key": key, "parameters": parameters.model_dump(), "report": report, "handoff": handoff,
    }
    with pool.connection() as conn:
        item, created = comparisons.insert_comparison(conn, values)
        if not created:
            if item["table_id"] != table["id"] or item["dataset_id"] != dataset["id"] \
                    or item["parameters"] != parameters.model_dump():
                raise Problem(409, "request_key_conflict", "Use a different idempotency key for this comparison.")
            return item
        if handoff is not None:
            item = comparisons.update_comparison(conn, item["id"], handed_off_at=_now())
        audit.record(conn, actor_id, "comparison.created", item["id"],
                     {"eligible": report["eligible"], "late_booked": report["totals"]["late_booked"]})
    return item


def detail(comparison_id):
    with pool.connection() as conn:
        item = comparisons.comparison(conn, comparison_id)
        if item is None:
            raise Problem(404, "comparison_missing", "Shift comparison was not found.")
        item = {**item, "late_readings": comparisons.readings(conn, comparison_id), "table": _table_lookup(conn, item)}
    return item


def list_comparisons(limit, offset):
    with pool.connection() as conn:
        return comparisons.comparisons(conn, limit, offset)


def _table_lookup(conn, comparison):
    table = comparisons.table(conn, comparison["table_id"])
    if table is None:
        return None
    return {key: table[key] for key in ("id", "name", "status", "boundaries")}


def handoff(comparison_id):
    """Read back each band's guaranteed share range from the signed handoff."""
    with pool.connection() as conn:
        item = comparisons.comparison(conn, comparison_id)
        if item is None:
            raise Problem(404, "comparison_missing", "Shift comparison was not found.")
        if item["handoff"] is None:
            raise Problem(409, "handoff_not_issued", "No handoff was issued for this comparison.")
        table = comparisons.table(conn, item["table_id"])
    return {
        "comparison_id": item["id"],
        "table_id": item["table_id"],
        "table_status": table["status"] if table else "unknown",
        "issued_at": item["handed_off_at"],
        "overbooked": item["overbooked"],
        "handoff": item["handoff"],
        "late_ranges": _ranges(item["report"]),
    }


def _ranges(report):
    return [
        {
            "bin": row["bin"],
            "min_share": row["min_share"],
            "max_share": row["max_share"],
            "min_count": row["min_count"],
            "max_count": row["max_count"],
        }
        for row in report["shifts"]["late"]["bins"]
    ]


def _context(conn, comparison):
    table = comparisons.table(conn, comparison["table_id"])
    dataset = datasets.retrieve(conn, comparison["dataset_id"])
    if table is None or dataset is None:
        raise Problem(409, "comparison_lineage_missing", "The comparison's table or training batch is gone.")
    new_bounds = [float(value) for value in comparison["report"]["boundary_umol"]]
    old_bounds = [float(value) for value in comparison["report"]["old_boundary_umol"]]
    _, early = shift.split(dataset["rows"])
    return table, old_bounds, new_bounds, shift.bucket_counts(new_bounds, early)


def _recompute(conn, comparison):
    table, old_bounds, new_bounds, early_counts = _context(conn, comparison)
    readings = comparisons.readings(conn, comparison["id"])
    booked = [int(row["booked"]) for row in comparison["report"]["old_bins"]]
    report = shift.compare(new_bounds, old_bounds, early_counts, booked, [row["light_umol"] for row in readings])
    return table, old_bounds, new_bounds, early_counts, booked, readings, report


def _suspend(conn, table, comparison, actor_id):
    if table["status"] != "suspended":
        comparisons.set_table_status(
            conn, table["id"], "suspended",
            "A late reading exceeded an old band booking; waiting for the whole shift.", actor_id,
        )
        audit.record(conn, actor_id, "table.suspended", table["id"], {"comparison_id": str(comparison["id"])})


def _settle(conn, comparison, table, old_bounds, new_bounds, early_counts, booked, readings, report, actor_id):
    """Store the live ranges; completion records the exact check but never restores."""
    if report["overbooked"]:
        comparisons.update_comparison(conn, comparison["id"], report=report, overbooked=True)
        _suspend(conn, table, comparison, actor_id)
    else:
        comparisons.update_comparison(conn, comparison["id"], report=report)
        if comparison["handoff"] is None and report["eligible"]:
            comparisons.update_comparison(
                conn, comparison["id"], handoff=_handoff(report), handed_off_at=_now(),
            )
            audit.record(conn, actor_id, "handoff.issued", comparison["id"], {"late_ranges": _ranges(report)})
    if not report["complete"]:
        return
    verification = shift.verify(new_bounds, old_bounds, early_counts, booked, [row["light_umol"] for row in readings])
    comparisons.update_comparison(conn, comparison["id"], verification=verification, completed_at=_now())
    audit.record(conn, actor_id, "comparison.completed", comparison["id"], {"eligible": verification["eligible"]})


def add_readings(comparison_id, data, actor_id):
    submission = data.unique()
    with pool.connection() as conn:
        comparison = comparisons.comparison(conn, comparison_id, lock=True)
        if comparison is None:
            raise Problem(404, "comparison_missing", "Shift comparison was not found.")
        if comparison["completed_at"] is not None:
            raise Problem(409, "comparison_complete", "This shift's readings are already complete.")
        table, old_bounds, new_bounds, early_counts = _context(conn, comparison)
        known = {row["id"]: row for row in comparisons.readings(conn, comparison_id)}
        accepted = 0
        for reading in submission:
            existing = known.get(reading["id"])
            if existing is not None:
                stored = (float(existing["light_umol"]), float(existing["shade_pct"]))
                if stored != (float(reading["light_umol"]), float(reading["shade_pct"])):
                    raise Problem(409, "reading_conflict",
                                  f"Reading {reading['id']} was already received with a different value.")
                continue  # A retry never deducts a second booking.
            comparisons.insert_reading(conn, comparison_id, reading)
            known[reading["id"]] = reading
            accepted += 1
        readings = comparisons.readings(conn, comparison_id)
        booked = [int(row["booked"]) for row in comparison["report"]["old_bins"]]
        try:
            report = shift.compare(new_bounds, old_bounds, early_counts, booked, [row["light_umol"] for row in readings])
        except ValueError as error:
            raise Problem(409, "old_bin_overbooked", str(error)) from None
        _settle(conn, comparison, table, old_bounds, new_bounds, early_counts, booked, readings, report, actor_id)
        if accepted:
            audit.record(conn, actor_id, "late.readings", comparison_id,
                         {"accepted": accepted, "total": len(readings)})
        updated = comparisons.comparison(conn, comparison_id)
        if report["overbooked"] and updated["completed_at"] is None:
            # The reading is kept: a surplus must count toward the exact re-check.
            raise Problem(
                409, "old_bin_overbooked",
                "A late reading exceeded an old band booking. The signed handoff stays readable; "
                "the band table is suspended for new shifts until every late reading is in and re-verified.",
            )
        final = {**updated, "late_readings": comparisons.readings(conn, comparison_id)}
        final["table_status"] = comparisons.table(conn, updated["table_id"])["status"]
    return final


def verify(comparison_id, actor_id):
    with pool.connection() as conn:
        comparison = comparisons.comparison(conn, comparison_id, lock=True)
        if comparison is None:
            raise Problem(404, "comparison_missing", "Shift comparison was not found.")
        table, old_bounds, new_bounds, early_counts = _context(conn, comparison)
        readings = comparisons.readings(conn, comparison_id)
        booked = [int(row["booked"]) for row in comparison["report"]["old_bins"]]
        report = shift.compare(new_bounds, old_bounds, early_counts, booked, [row["light_umol"] for row in readings])
        # A surplus over a booking still needs the whole shift in; the exact check
        # below counts every received reading, so restoration is decided there.
        if not report["complete"]:
            raise Problem(409, "shift_incomplete",
                          "Every late-shift holdout reading must be received before re-verification.")
        verification = shift.verify(new_bounds, old_bounds, early_counts, booked, [row["light_umol"] for row in readings])
        restored_at = comparison["restored_at"]
        if verification["eligible"] and table["status"] == "suspended":
            restored_at = _now()
            comparisons.set_table_status(conn, table["id"], "active", None, actor_id)
            audit.record(conn, actor_id, "table.restored", table["id"], {"comparison_id": str(comparison_id)})
        updated = comparisons.update_comparison(
            conn, comparison_id, report=report, verification=verification,
            completed_at=comparison["completed_at"] or _now(), restored_at=restored_at,
        )
        audit.record(conn, actor_id, "comparison.verified", comparison_id, {"eligible": verification["eligible"]})
    return updated
