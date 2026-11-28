"""Arcade fitting review, field verification and approved installation records."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from core.access import allow
from core.db import transaction
from domain import arcade_book, field_checks, fitting
from domain.contracts import ArcadeSpan, FieldReading, SpanCandidate

router = APIRouter(tags=["Arcade fittings"])


@router.get("/arcade-spans")
def list_spans(
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    _=Depends(allow()),
):
    with transaction() as conn:
        return {"items": arcade_book.spans(conn, offset, limit)}


@router.post("/arcade-spans", status_code=201)
def create_span(form: ArcadeSpan, _=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return arcade_book.add_span(conn, form)


@router.get("/arcade-spans/{span_id}/fittings")
def get_log(span_id: int, _=Depends(allow())):
    with transaction() as conn:
        return {"items": arcade_book.trial_log(conn, span_id)}


@router.post("/arcade-spans/{span_id}/fittings", status_code=201)
def start_trial(span_id: int, form: SpanCandidate, _=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return fitting.evaluate(conn, span_id, form)


@router.get("/fittings/{trial_id}")
def get_fitting(trial_id: int, _=Depends(allow())):
    with transaction() as conn:
        selected = arcade_book.trial(conn, trial_id)
        span = arcade_book.span(conn, selected["span_id"])
        return {"fitting": selected, "span": span, "readings": field_checks.readings(conn, trial_id)}


@router.post("/fittings/{trial_id}/readings", status_code=201)
def post_reading(trial_id: int, form: FieldReading, user=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return field_checks.observe(conn, trial_id, form, user["id"])


@router.post("/fittings/{trial_id}/sign")
def sign(trial_id: int, user=Depends(allow("admin"))):
    with transaction() as conn:
        return field_checks.sign(conn, trial_id, user["id"])
