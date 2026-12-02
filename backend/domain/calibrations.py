"""Tie a worker fit to the immutable set of readings in a tile revision."""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from core.jobs import enqueue
from domain.drip_curve import fit_curve
from domain.tile_store import tile

FIT = "fit_tile_drip_curve"
DETAIL = """
    SELECT c.*, j.status AS job_status, j.error, t.code AS tile_code, t.revision AS tile_revision
    FROM tile_calibrations c JOIN jobs j ON j.id=c.job_id JOIN tile_profiles t ON t.id=c.tile_id
"""


def request_fit(conn, tile_id, user_id):
    tile(conn, tile_id, lock=True)
    sample = conn.execute(
        """SELECT max(id) AS cutoff, count(*) AS readings
           FROM rain_trials WHERE tile_id=%s""",
        (tile_id,),
    ).fetchone()
    if sample["readings"] < 20:
        raise DomainError(409, "At least 20 rain-rig readings are required for a fit")
    cutoff = sample["cutoff"]
    existing = conn.execute(DETAIL + "WHERE c.tile_id=%s AND c.sample_through_id=%s", (tile_id, cutoff)).fetchone()
    if existing and existing["job_status"] != "failed":
        return existing
    job = enqueue(conn, FIT, {"tile_id": tile_id, "sample_through_id": cutoff})
    conn.execute(
        """
        INSERT INTO tile_calibrations(tile_id, sample_through_id, job_id, requested_by) VALUES (%s,%s,%s,%s)
        ON CONFLICT (tile_id, sample_through_id) DO UPDATE
        SET job_id=excluded.job_id, requested_by=excluded.requested_by
        """,
        (tile_id, cutoff, job["id"], user_id),
    )
    return conn.execute(DETAIL + "WHERE c.job_id=%s", (job["id"],)).fetchone()


def finish_fit(conn, tile_id, cutoff):
    readings = conn.execute(
        """
        SELECT measured_on, rig_session, slope_deg, rain_mm_h, crosswind_m_s, landing_mm
        FROM rain_trials WHERE tile_id=%s AND id<=%s ORDER BY id
        """,
        (tile_id, cutoff),
    ).fetchall()
    result = fit_curve(readings)
    selected = conn.execute(
        """
        UPDATE tile_calibrations SET model=%s WHERE tile_id=%s AND sample_through_id=%s AND model IS NULL
        RETURNING id
        """,
        (Jsonb(result), tile_id, cutoff),
    ).fetchone()
    if selected is None:
        raise DomainError(409, "Calibration fit has already been recorded")
    return {"calibration_id": selected["id"], "sample_through_id": cutoff, "model": result}


def calibration(conn, calibration_id):
    row = conn.execute(DETAIL + "WHERE c.id=%s", (calibration_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Calibration not found")
    return row


def recent(conn, tile_id):
    tile(conn, tile_id)
    return conn.execute(
        DETAILS_FOR_TILE, (tile_id,),
    ).fetchall()


DETAILS_FOR_TILE = DETAIL + "WHERE c.tile_id=%s ORDER BY c.id DESC LIMIT 30"
