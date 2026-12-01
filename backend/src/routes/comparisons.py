from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.comparisons import (
    BandTableInput, ComparisonInput, LateReadingsInput,
)
from src.services import comparisons


router = APIRouter(tags=["Shift comparison"])


@router.get("/band-tables")
def list_tables(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    status: Annotated[str | None, Query(pattern=r"^(active|suspended)$")] = None,
    _user=Depends(current_user),
):
    return comparisons.list_tables(limit, offset, status)


@router.post("/band-tables", status_code=201)
def create_table(data: BandTableInput, user=Depends(require(Role.REVIEWER))):
    if not write_allowed(f"table:{user['id']}", 12):
        raise Problem(429, "table_limited", "Band table quota reached.")
    return comparisons.create_table(data, user["id"])


@router.get("/band-tables/{table_id}")
def table_detail(table_id: UUID, _user=Depends(current_user)):
    return comparisons.table_detail(table_id)


@router.get("/comparisons")
def list_comparisons(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return comparisons.list_comparisons(limit, offset)


@router.post("/comparisons", status_code=201)
def submit(
    data: ComparisonInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"compare:{user['id']}", 20):
        raise Problem(429, "compare_limited", "Comparison quota reached.")
    return comparisons.compare(data, user["id"], key)


@router.get("/comparisons/{comparison_id}")
def comparison_detail(comparison_id: UUID, _user=Depends(current_user)):
    return comparisons.detail(comparison_id)


@router.get("/comparisons/{comparison_id}/handoff")
def handoff(comparison_id: UUID, _user=Depends(current_user)):
    return comparisons.handoff(comparison_id)


@router.post("/comparisons/{comparison_id}/readings")
def add_readings(
    comparison_id: UUID,
    data: LateReadingsInput,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"readings:{user['id']}", 60):
        raise Problem(429, "readings_limited", "Late-reading quota reached.")
    return comparisons.add_readings(comparison_id, data, user["id"])


@router.post("/comparisons/{comparison_id}/verify")
def verify(comparison_id: UUID, user=Depends(require(Role.REVIEWER))):
    if not write_allowed(f"verify:{user['id']}", 12):
        raise Problem(429, "verify_limited", "Verification quota reached.")
    return comparisons.verify(comparison_id, user["id"])
