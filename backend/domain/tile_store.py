"""Tile profile lookups shared by the rig ledger and re-test planning."""
from core.errors import DomainError


def tile(conn, tile_id, *, lock=False):
    lock_clause = " FOR UPDATE" if lock else ""
    row = conn.execute("SELECT * FROM tile_profiles WHERE id=%s" + lock_clause, (tile_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Tile profile not found")
    return row
