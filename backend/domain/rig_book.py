"""Maintain versioned tile profiles and slot-keyed rain-rig observations."""
from core.errors import DomainError


def tile(conn, tile_id, *, lock=False):
    lock_clause = " FOR UPDATE" if lock else ""
    row = conn.execute("SELECT * FROM tile_profiles WHERE id=%s" + lock_clause, (tile_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Tile profile not found")
    return row


def list_tiles(conn, offset, limit):
    return conn.execute(
        """
        SELECT t.*, (SELECT count(*) FROM rain_trials r WHERE r.tile_id=t.id) AS rig_reading_count
        FROM tile_profiles t ORDER BY code, revision DESC OFFSET %s LIMIT %s
        """,
        (offset, limit),
    ).fetchall()


def add_tile(conn, form, *, on_conflict=False):
    conflict = " ON CONFLICT(code, revision) DO NOTHING" if on_conflict else ""
    row = conn.execute(
        """
        INSERT INTO tile_profiles(code, revision, lip_style, width_mm, supplier)
        VALUES (%(code)s, %(revision)s, %(lip_style)s, %(width_mm)s, %(supplier)s)
        """ + conflict + " RETURNING *",
        form.model_dump(),
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM tile_profiles WHERE code=%s AND revision=%s", (form.code, form.revision)
        ).fetchone()
    return row


def add_trial(conn, tile_id, form, *, on_conflict=False):
    tile(conn, tile_id, lock=True)
    conflict = " ON CONFLICT(tile_id, rig_session, reading_no) DO NOTHING" if on_conflict else ""
    return conn.execute(
        """
        INSERT INTO rain_trials(tile_id, rig_session, tray_file, reading_no, measured_on,
                                slope_deg, rain_mm_h, crosswind_m_s, landing_mm)
        VALUES (%(tile_id)s, %(rig_session)s, %(tray_file)s, %(reading_no)s, %(measured_on)s,
                %(slope_deg)s, %(rain_mm_h)s, %(crosswind_m_s)s, %(landing_mm)s)
        """ + conflict + " RETURNING *",
        {"tile_id": tile_id, **form.model_dump()},
    ).fetchone()


def tile_readings(conn, tile_id, limit, offset=0):
    tile(conn, tile_id)
    return conn.execute(
        """SELECT * FROM rain_trials WHERE tile_id=%s
           ORDER BY measured_on DESC, rig_session, reading_no LIMIT %s OFFSET %s""",
        (tile_id, limit, offset),
    ).fetchall()
