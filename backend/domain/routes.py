"""The tile rig, calibration and street fitting API."""
from fastapi import APIRouter

from domain import arcade_routes, calibration_routes, retest_routes, rig_routes

router = APIRouter()
for module in (rig_routes, calibration_routes, arcade_routes, retest_routes):
    router.include_router(module.router)
