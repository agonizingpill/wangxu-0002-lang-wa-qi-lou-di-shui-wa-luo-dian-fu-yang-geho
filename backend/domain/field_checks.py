"""Collect independent on-site tape measurements and certify a passing revision."""
from core.errors import DomainError
from domain import arcade_book
from domain.fitting import limit_mm


def readings(conn, trial_id):
    return conn.execute(
        "SELECT * FROM field_readings WHERE span_trial_id=%s ORDER BY id", (trial_id,)
    ).fetchall()


def _open_trial(conn, trial_id):
    stub = arcade_book.trial(conn, trial_id)
    span = arcade_book.span(conn, stub["span_id"], lock=True)
    selected = arcade_book.trial(conn, trial_id, lock=True)
    if selected["status"] != "awaiting_field":
        raise DomainError(409, "Only the active field trial accepts observations or signoff")
    return span, selected


def observe(conn, trial_id, form, user_id):
    span, selected = _open_trial(conn, trial_id)
    if abs(form.rain_mm_h - selected["rain_mm_h"]) > 8:
        raise DomainError(409, "Reproduce the calibration rainfall within 8 mm/h")
    if abs(form.crosswind_m_s - selected["crosswind_m_s"]) > 1:
        raise DomainError(409, "Reproduce the calibration crosswind within 1 m/s")
    reading = conn.execute(
        """
        INSERT INTO field_readings
            (span_trial_id,field_ticket,measured_from_wall_mm,rain_mm_h,crosswind_m_s,observed_by)
        VALUES (%(trial_id)s,%(field_ticket)s,%(measured_from_wall_mm)s,%(rain_mm_h)s,
                %(crosswind_m_s)s,%(user_id)s) RETURNING *
        """,
        {**form.model_dump(), "trial_id": trial_id, "user_id": user_id},
    ).fetchone()
    if form.measured_from_wall_mm > limit_mm(span):
        status = conn.execute(
            """
            UPDATE span_trials SET status='retest_required', rejection='Field reading entered the protected strip'
            WHERE id=%s RETURNING status
            """,
            (trial_id,),
        ).fetchone()["status"]
    else:
        status = selected["status"]
    return {"reading": reading, "trial_status": status}


def sign(conn, trial_id, reviewer):
    _open_trial(conn, trial_id)
    measurements = readings(conn, trial_id)
    independent = [m for m in measurements if m["observed_by"] != reviewer]
    if len(independent) < 2:
        raise DomainError(409, "The reviewer needs two separate field tickets observed by somebody else")
    return conn.execute(
        """
        UPDATE span_trials SET status='signed', signed_by=%s, signed_at=now()
        WHERE id=%s RETURNING *
        """,
        (reviewer, trial_id),
    ).fetchone()
