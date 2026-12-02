"""Rain-rig re-test planning: shift quota, ranked groups, claims and readings."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from core.access import allow
from core.db import transaction
from domain import retest_book
from domain.contracts import RetestPlanForm, RetestReadingForm, RetestShiftForm

router = APIRouter(prefix="/retest", tags=["Retest planning"])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Staff = Annotated[dict, Depends(allow("admin", "operator"))]
AnyUser = Annotated[dict, Depends(allow())]


@router.get("/shifts")
def shifts(offset: Offset = 0, limit: Limit = 30, _user: AnyUser = None):
    with transaction() as conn:
        return {"items": retest_book.list_shifts(conn, offset, limit)}


@router.post("/shifts", status_code=201)
def open_shift(form: RetestShiftForm, _user: Staff = None):
    with transaction() as conn:
        return retest_book.create_shift(conn, form)


@router.get("/shifts/{shift_id}")
def shift_detail(shift_id: int, _user: AnyUser = None):
    with transaction() as conn:
        row = retest_book.shift(conn, shift_id)
        return {"shift": row, "quota_used": retest_book.quota_used(conn, shift_id),
                "groups": retest_book.groups(conn, shift_id)}


@router.post("/shifts/{shift_id}/plan", status_code=201)
def build_plan(shift_id: int, form: RetestPlanForm, _user: Staff = None):
    with transaction() as conn:
        return retest_book.plan_shift(conn, shift_id, form)


@router.post("/shifts/{shift_id}/rescore")
def rescore(shift_id: int, _user: Staff = None):
    with transaction() as conn:
        return retest_book.rescore_unclaimed(conn, shift_id)


@router.get("/shifts/{shift_id}/groups")
def list_groups(shift_id: int,
                status: Annotated[str | None, Query(pattern="^(unclaimed|claimed|submitted|cancelled)$")] = None,
                _user: AnyUser = None):
    with transaction() as conn:
        return {"items": retest_book.groups(conn, shift_id, status)}


@router.post("/shifts/{shift_id}/groups/{group_id}/claim", status_code=200)
def claim_group(shift_id: int, group_id: int, user: Staff = None):
    with transaction() as conn:
        return retest_book.claim(conn, shift_id, group_id, user["id"])


@router.post("/shifts/{shift_id}/groups/{group_id}/release", status_code=200)
def release_group(shift_id: int, group_id: int, user: Staff = None):
    with transaction() as conn:
        return retest_book.release(conn, shift_id, group_id, user["id"])


@router.get("/shifts/{shift_id}/groups/{group_id}/readings")
def group_readings(shift_id: int, group_id: int, _user: AnyUser = None):
    with transaction() as conn:
        return retest_book.readings(conn, shift_id, group_id)


@router.post("/shifts/{shift_id}/groups/{group_id}/readings", status_code=201)
def hand_in_reading(shift_id: int, group_id: int, form: RetestReadingForm, user: Staff = None):
    with transaction() as conn:
        return retest_book.submit_reading(conn, shift_id, group_id, form, user["id"])


@router.post("/shifts/{shift_id}/groups/{group_id}/hand-in", status_code=200)
def hand_in(shift_id: int, group_id: int, user: Staff = None):
    with transaction() as conn:
        return retest_book.hand_in(conn, shift_id, group_id, user["id"])
