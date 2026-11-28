"""Submit and inspect versioned rain-curve fits."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import calibrations

router = APIRouter(tags=["Tile calibration"])


@router.post("/tiles/{tile_id}/calibrations", status_code=202)
def request_fit(tile_id: int, user=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return calibrations.request_fit(conn, tile_id, user["id"])


@router.get("/tiles/{tile_id}/calibrations")
def list_fits(tile_id: int, _=Depends(allow())):
    with transaction() as conn:
        return {"items": calibrations.recent(conn, tile_id)}


@router.get("/calibrations/{calibration_id}")
def read_fit(calibration_id: int, _=Depends(allow())):
    with transaction() as conn:
        return calibrations.calibration(conn, calibration_id)
