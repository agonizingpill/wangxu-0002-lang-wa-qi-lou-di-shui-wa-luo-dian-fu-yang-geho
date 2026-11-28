"""Handle the calibration workload submitted by the rain-rig API."""
from core.errors import DomainError
from domain.calibrations import FIT, finish_fit


def run(conn, kind, payload):
    if kind == FIT:
        return finish_fit(conn, payload["tile_id"], payload["sample_through_id"])
    raise DomainError(422, "Unsupported arcade worker task")
