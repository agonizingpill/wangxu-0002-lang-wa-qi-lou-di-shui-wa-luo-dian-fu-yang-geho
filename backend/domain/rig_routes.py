"""Rain-rig intake and profile ledgers."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from core.access import allow
from core.db import transaction
from domain import rig_book
from domain.contracts import RainTrial, TileProfile

router = APIRouter(prefix="/tiles", tags=["Rain rig"])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


@router.get("")
def tiles(offset: Offset = 0, limit: Limit = 30, _=Depends(allow())):
    with transaction() as conn:
        return {"items": rig_book.list_tiles(conn, offset, limit)}


@router.post("", status_code=201)
def add_tile(body: TileProfile, _=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return rig_book.add_tile(conn, body)


@router.get("/{tile_id}/rain-trials")
def list_trials(tile_id: int, offset: Offset = 0, limit: Limit = 30, _=Depends(allow())):
    with transaction() as conn:
        return {"items": rig_book.tile_readings(conn, tile_id, limit, offset)}


@router.post("/{tile_id}/rain-trials", status_code=201)
def add_trial(tile_id: int, body: RainTrial, _=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return rig_book.add_trial(conn, tile_id, body)
