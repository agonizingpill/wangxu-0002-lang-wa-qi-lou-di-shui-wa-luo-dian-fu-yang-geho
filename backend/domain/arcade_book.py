"""Read and append arcade spans and their candidate installation angles."""
from core.errors import DomainError


def span(conn, span_id, *, lock=False):
    lock_clause = " FOR UPDATE" if lock else ""
    row = conn.execute("SELECT * FROM arcade_spans WHERE id=%s" + lock_clause, (span_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Arcade span not found")
    return row


def add_span(conn, body, *, on_conflict=False):
    conflict = " ON CONFLICT(span_code) DO NOTHING" if on_conflict else ""
    return conn.execute(
        """
        INSERT INTO arcade_spans(span_code, site_name, lip_projection_mm, pedestrian_line_mm, clearance_mm)
        VALUES (%(span_code)s,%(site_name)s,%(lip_projection_mm)s,%(pedestrian_line_mm)s,%(clearance_mm)s)
        """ + conflict + " RETURNING *",
        body.model_dump(),
    ).fetchone()


def spans(conn, offset, limit):
    return conn.execute(
        """
        SELECT s.*, t.revision AS last_revision, t.status AS last_status
        FROM arcade_spans s LEFT JOIN LATERAL (
            SELECT revision, status FROM span_trials WHERE span_id=s.id ORDER BY revision DESC LIMIT 1
        ) t ON true ORDER BY s.span_code LIMIT %s OFFSET %s
        """,
        (limit, offset),
    ).fetchall()


def latest_trial(conn, span_id):
    return conn.execute(
        "SELECT * FROM span_trials WHERE span_id=%s ORDER BY revision DESC LIMIT 1", (span_id,)
    ).fetchone()


def insert_trial(conn, span_id, revision, form, predicted, upper, rejection):
    return conn.execute(
        """
        INSERT INTO span_trials(span_id,revision,calibration_id,slope_deg,rain_mm_h,crosswind_m_s,
                                predicted_from_wall_mm,estimated_upper_mm,status,rejection)
        VALUES (%(span_id)s,%(revision)s,%(calibration_id)s,%(slope_deg)s,%(rain_mm_h)s,%(crosswind_m_s)s,
                %(predicted)s,%(upper)s,%(status)s,%(rejection)s) RETURNING *
        """,
        {
            **form.model_dump(), "span_id": span_id, "revision": revision,
            "predicted": predicted, "upper": upper, "rejection": rejection,
            "status": "retest_required" if rejection else "awaiting_field",
        },
    ).fetchone()


def trial(conn, trial_id, *, lock=False):
    lock_clause = " FOR UPDATE" if lock else ""
    row = conn.execute("SELECT * FROM span_trials WHERE id=%s" + lock_clause, (trial_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Span trial not found")
    return row


def trial_log(conn, span_id):
    span(conn, span_id)
    return conn.execute(
        "SELECT * FROM span_trials WHERE span_id=%s ORDER BY revision DESC LIMIT 50", (span_id,)
    ).fetchall()
