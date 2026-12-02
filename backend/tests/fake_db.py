"""In-memory connection tailored to the SQL shapes used by retest_book.

Instead of parsing arbitrary SQL it normalises whitespace and matches the
exact statement templates in the domain module, while still exercising real
quota, row-lock and unique-constraint semantics.
"""
import re
import threading
from copy import deepcopy
from datetime import datetime, timezone


class UniqueViolation(Exception):
    pass


class Jsonb:
    """Stand-in for psycopg.types.json.Jsonb: store the adapted payload."""
    def __init__(self, obj):
        self.obj = obj


def _unwrap(value):
    return value.obj if isinstance(value, Jsonb) else value


def _now():
    return datetime.now(timezone.utc)


class MemoryDB:
    def __init__(self):
        self.lock = threading.RLock()
        self.tables = {
            "retest_shifts": [], "retest_groups": [], "retest_readings": [],
            "tile_profiles": [], "tile_calibrations": [], "jobs": [],
            "rain_trials": [], "arcade_spans": [], "audit_events": [],
        }
        self.ident = {name: 0 for name in self.tables}
        self._last = []
        self._stack = []

    def connect(self):
        return FakeConn(self)

    def snapshot(self):
        self._stack.append((deepcopy(self.tables), deepcopy(self.ident)))

    def commit(self):
        self._stack.pop()

    def rollback(self):
        self.tables, self.ident = self._stack.pop()
        self._last = []

    def next_id(self, table):
        self.ident[table] += 1
        return self.ident[table]

    # unique constraints from migration 040
    def check_group_unique(self, row):
        for existing in self.tables["retest_groups"]:
            if (existing["shift_id"] == row["shift_id"]
                    and existing["tile_id"] == row["tile_id"]
                    and existing["group_no"] == row["group_no"]):
                raise UniqueViolation("retest_groups shift/tile/group_no")
            if (existing["status"] in ("unclaimed", "claimed")
                    and row["status"] in ("unclaimed", "claimed")
                    and (existing["shift_id"], existing["tile_id"], existing["slope_deg"],
                         existing["rain_mm_h"], existing["crosswind_m_s"])
                    == (row["shift_id"], row["tile_id"], row["slope_deg"],
                        row["rain_mm_h"], row["crosswind_m_s"])):
                raise UniqueViolation("retest_groups partial active-condition")
        if row.get("claim_token"):
            for existing in self.tables["retest_groups"]:
                if existing.get("claim_token") == row["claim_token"]:
                    raise UniqueViolation("claim_token")

    def check_reading_unique(self, row):
        for existing in self.tables["retest_readings"]:
            if existing["client_token"] == row["client_token"]:
                raise UniqueViolation("retest_readings client_token")
            if (existing["retest_group_id"] == row["retest_group_id"]
                    and existing["reading_no"] == row["reading_no"]):
                raise UniqueViolation("retest_readings group/reading_no")


class FakeCursor:
    def __init__(self, db):
        self.db = db

    def fetchone(self):
        return self.db._last.pop(0) if self.db._last else None

    def fetchall(self):
        out, self.db._last = self.db._last, []
        return out


class FakeConn:
    def __init__(self, db):
        self.db = db

    def execute(self, sql, params=None):
        with self.db.lock:
            Handler(self.db).dispatch(sql, params or [])
        return FakeCursor(self.db)

    def transaction(self):
        return _Savepoint(self.db)


class _Savepoint:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.snapshot()

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.db.commit()
        else:
            self.db.rollback()
        return False


class Handler:
    def __init__(self, db):
        self.db = db

    def dispatch(self, sql, params):
        text = " ".join(sql.split())
        for pattern, method in PATTERNS:
            m = re.fullmatch(pattern, text)
            if m:
                method(self, m, params)
                return
        raise AssertionError(f"unhandled SQL: {text[:100]}")

    # ------------------------------------------------------------- shifts
    def insert_shift(self, m, params):
        form = params
        date_, team, capacity, note = (form["shift_date"], form["team"], form["capacity"], form["note"])
        for row in self.db.tables["retest_shifts"]:
            if row["shift_date"] == date_ and row["team"] == team:
                row["capacity"] = capacity
                if note:
                    row["note"] = note
                self.db._last = [dict(row)]
                return
        row = {"id": self.db.next_id("retest_shifts"), "shift_date": date_, "team": team,
               "capacity": capacity, "note": note, "created_at": _now()}
        self.db.tables["retest_shifts"].append(row)
        self.db._last = [dict(row)]

    def get_shift(self, m, params):
        rows = [dict(r) for r in self.db.tables["retest_shifts"] if r["id"] == params[0]]
        self.db._last = rows

    def list_shifts(self, m, params):
        limit, offset = params[-1], params[-2]
        out = []
        for shift in sorted(self.db.tables["retest_shifts"],
                            key=lambda s: (s["shift_date"], s["team"]), reverse=True)[offset: offset + limit]:
            groups = [g for g in self.db.tables["retest_groups"] if g["shift_id"] == shift["id"]]
            out.append({
                **dict(shift),
                "groups_total": sum(g["status"] in ("unclaimed", "claimed", "submitted") for g in groups),
                "quota_used": sum(g["status"] in ("unclaimed", "claimed") for g in groups),
                "unclaimed": sum(g["status"] == "unclaimed" for g in groups),
                "claimed": sum(g["status"] == "claimed" for g in groups),
                "submitted": sum(g["status"] == "submitted" for g in groups),
            })
        self.db._last = out

    def quota_used(self, m, params):
        rows = [g for g in self.db.tables["retest_groups"]
                if g["shift_id"] == params[0] and g["status"] in ("unclaimed", "claimed", "submitted")]
        self.db._last = [{"used": len(rows)}]

    # ------------------------------------------------------------- planning
    def latest_model(self, m, params):
        calibs = [c for c in self.db.tables["tile_calibrations"] if c["tile_id"] == params[0]]
        calibs.sort(key=lambda c: c["id"], reverse=True)
        for cal in calibs:
            job = next(j for j in self.db.tables["jobs"] if j["id"] == cal["job_id"])
            if job["status"] == "succeeded" and cal["model"] is not None:
                self.db._last = [{"model": cal["model"], "calibration_id": cal["id"]}]
                return
        self.db._last = []

    def tile_history(self, m, params):
        rows = [dict(r) for r in self.db.tables["rain_trials"] if r["tile_id"] == params[0]]
        rows.sort(key=lambda r: r["id"])
        self.db._last = rows

    def tile_lookup(self, m, params):
        rows = [dict(t) for t in self.db.tables["tile_profiles"] if t["id"] == params[0]]
        self.db._last = rows

    def span_lookup(self, m, params):
        rows = [dict(s) for s in self.db.tables["arcade_spans"] if s["id"] == params[0]]
        self.db._last = rows

    def list_tile_ids(self, m, params):
        rows = [{"id": t["id"]} for t in sorted(self.db.tables["tile_profiles"],
                                                key=lambda t: (t["code"], t["revision"]))]
        self.db._last = rows

    def open_groups(self, m, params):
        rows = [dict(g) for g in self.db.tables["retest_groups"]
                if g["shift_id"] == params[0] and g["status"] in ("unclaimed", "claimed")]
        self.db._last = rows
    def next_group_no(self, m, params):
        shift_id, tile_id = params
        current = [g["group_no"] for g in self.db.tables["retest_groups"]
                   if g["shift_id"] == shift_id and g["tile_id"] == tile_id]
        self.db._last = [{"next_no": (max(current) + 1 if current else 1)}]

    def insert_group(self, m, params):
        item = params
        row = {
            "id": self.db.next_id("retest_groups"), "shift_id": item["shift_id"],
            "tile_id": item["tile_id"], "group_no": item["group_no"],
            "slope_deg": item["slope_deg"], "rain_mm_h": item["rain_mm_h"],
            "crosswind_m_s": item["crosswind_m_s"],
            "uncertainty_score": item["uncertainty_score"], "score_detail": _unwrap(item["score_detail"]),
            "status": "unclaimed", "claimed_by": None, "claimed_at": None,
            "claim_token": None, "created_at": _now(), "submitted_at": None,
        }
        self.db.check_group_unique(row)
        self.db.tables["retest_groups"].append(row)
        self.db._last = [dict(row)]

    # ------------------------------------------------------------- queries
    def groups_for_shift(self, m, params):
        shift_id = params[0]
        rows = [dict(g) for g in self.db.tables["retest_groups"] if g["shift_id"] == shift_id]
        if len(params) > 1 and isinstance(params[1], str):
            rows = [g for g in rows if g["status"] == params[1]]
        rows.sort(key=lambda g: (-g["uncertainty_score"], g["id"]))
        self.db._last = rows

    def group_for_update(self, m, params):
        group_id, shift_id = params
        rows = [dict(g) for g in self.db.tables["retest_groups"]
                if g["id"] == group_id and g["shift_id"] == shift_id]
        self.db._last = rows

    def unclaimed_for_tile(self, m, params):
        rows = [dict(g) for g in self.db.tables["retest_groups"]
                if g["tile_id"] == params[0] and g["status"] == "unclaimed"]
        rows.sort(key=lambda g: (g["shift_id"], g["id"]))
        self.db._last = rows

    def unclaimed_in_shift_lock(self, m, params):
        rows = [dict(g) for g in self.db.tables["retest_groups"]
                if g["shift_id"] == params[0] and g["status"] == "unclaimed"]
        self.db._last = rows
    def distinct_shifts(self, m, params):
        ids = sorted({g["shift_id"] for g in self.db.tables["retest_groups"]
                      if g["tile_id"] == params[0] and g["status"] == "unclaimed"})
        self.db._last = [{"shift_id": i} for i in ids]

    # ------------------------------------------------------------- mutations
    def claim_update(self, m, params):
        user_id, token, group_id = params
        for group in self.db.tables["retest_groups"]:
            if group["id"] == group_id and group["status"] == "unclaimed":
                group.update(status="claimed", claimed_by=user_id, claimed_at=_now(), claim_token=token)
                self.db._last = [dict(group)]
                return
        self.db._last = []

    def get_group_by_id(self, m, params):
        rows = [dict(g) for g in self.db.tables["retest_groups"] if g["id"] == params[0]]
        self.db._last = rows

    def cancel_group(self, m, params):
        group_id = params[0]
        for group in self.db.tables["retest_groups"]:
            if group["id"] == group_id:
                group.update(status="cancelled", claim_token=None)
                self.db._last = [dict(group)]
                return
        self.db._last = []

    def submit_group(self, m, params):
        group_id = params[0]
        for group in self.db.tables["retest_groups"]:
            if group["id"] == group_id:
                group.update(status="submitted", submitted_at=_now())
                self.db._last = [dict(group)]
                return
        self.db._last = []

    def rescore_update(self, m, params):
        score, detail, group_id = params
        for group in self.db.tables["retest_groups"]:
            if group["id"] == group_id:
                group.update(uncertainty_score=score, score_detail=_unwrap(detail))
                self.db._last = [dict(group)]
                return
        self.db._last = []

    # ------------------------------------------------------------- readings
    def find_reading_token(self, m, params):
        rows = [dict(r) for r in self.db.tables["retest_readings"] if r["client_token"] == params[0]]
        self.db._last = rows

    def insert_reading(self, m, params):
        item = params
        row = {
            "id": self.db.next_id("retest_readings"),
            "retest_group_id": item["group_id"], "reading_no": item["reading_no"],
            "landing_mm": item["landing_mm"], "measured_on": item["measured_on"],
            "tray_file": item["tray_file"], "client_token": item["client_token"],
            "recorded_by": item["user_id"], "recorded_at": _now(),
        }
        self.db.check_reading_unique(row)
        self.db.tables["retest_readings"].append(row)
        self.db._last = [dict(row)]

    def count_readings(self, m, params):
        n = sum(r["retest_group_id"] == params[0] for r in self.db.tables["retest_readings"])
        self.db._last = [{"n": n}]

    def readings_for_group(self, m, params):
        rows = [dict(r) for r in self.db.tables["retest_readings"]
                if r["retest_group_id"] == params[0]]
        rows.sort(key=lambda r: r["reading_no"])
        self.db._last = rows

    def insert_audit(self, m, params):
        row = {"id": self.db.next_id("audit_events"),
               "request_id": params[0], "actor": params[1], "method": params[2],
               "path": params[3], "status": params[4], "happened_at": _now()}
        self.db.tables["audit_events"].append(row)
        self.db._last = []

    def user_active(self, m, params):
        rows = [{"id": u["id"], "username": u["username"], "role": u["role"]}
                for u in self.db.tables["users"] if u["id"] == params[0] and u.get("active")]
        self.db._last = rows


PATTERNS = [
    (r"SELECT pg_advisory_xact_lock\(\d+\)", lambda s, m, p: s.db.__setattr__("_last", [])),
    (r"INSERT INTO retest_shifts\(shift_date, team, capacity, note\).*", Handler.insert_shift),
    (r"SELECT \* FROM retest_shifts WHERE id=%s( FOR UPDATE)?", Handler.get_shift),
    (r"SELECT s\.\*, .* FROM retest_shifts s.*", Handler.list_shifts),
    (r"SELECT count\(\*\) AS used FROM retest_groups WHERE shift_id=%s AND status IN \('unclaimed','claimed','submitted'\)",
     Handler.quota_used),
    (r"SELECT c\.model, c\.id AS calibration_id FROM tile_calibrations c JOIN jobs j ON j\.id=c\.job_id.*",
     Handler.latest_model),
    (r"SELECT slope_deg, rain_mm_h, crosswind_m_s, landing_mm FROM rain_trials WHERE tile_id=%s ORDER BY id",
     Handler.tile_history),
    (r"SELECT \* FROM tile_profiles WHERE id=%s( FOR UPDATE)?", Handler.tile_lookup),
    (r"SELECT \* FROM arcade_spans WHERE id=%s( FOR UPDATE)?", Handler.span_lookup),
    (r"SELECT id FROM tile_profiles ORDER BY code, revision", Handler.list_tile_ids),
    (r"SELECT \* FROM retest_groups WHERE shift_id=%s AND status IN \('unclaimed','claimed'\)",
     Handler.open_groups),
    (r"SELECT \* FROM retest_groups WHERE shift_id=%s AND status='unclaimed' FOR UPDATE",
     Handler.unclaimed_in_shift_lock),
    (r"SELECT g\.\* FROM retest_groups g\s*WHERE g\.tile_id=%s AND g\.status='unclaimed'\s*ORDER BY g\.shift_id, g\.id",
     Handler.unclaimed_for_tile),
    (r"SELECT DISTINCT shift_id FROM retest_groups WHERE tile_id=%s AND status='unclaimed'",
     Handler.distinct_shifts),
    (r"SELECT \* FROM retest_groups WHERE id=%s AND shift_id=%s( FOR UPDATE)?",
     Handler.group_for_update),
    (r"SELECT COALESCE\(max\(group_no\), 0\) \+ 1 AS next_no FROM retest_groups WHERE shift_id=%s AND tile_id=%s",
     Handler.next_group_no),
    (r"INSERT INTO retest_groups\s*\(shift_id,tile_id,group_no,slope_deg,rain_mm_h,crosswind_m_s,\s*uncertainty_score,score_detail\).*",
     Handler.insert_group),
    (r"SELECT \* FROM retest_groups WHERE shift_id=%s.*", Handler.groups_for_shift),
    (r"UPDATE retest_groups\s*SET status='claimed', claimed_by=%s, claimed_at=now\(\), claim_token=%s\s*WHERE id=%s AND status='unclaimed' RETURNING \*",
     Handler.claim_update),
    (r"SELECT \* FROM retest_groups WHERE id=%s", Handler.get_group_by_id),
    (r"UPDATE retest_groups SET status='cancelled', claim_token=NULL\s*WHERE id=%s RETURNING \*",
     Handler.cancel_group),
    (r"UPDATE retest_groups SET status='submitted', submitted_at=now\(\) WHERE id=%s RETURNING \*",
     Handler.submit_group),
    (r"UPDATE retest_groups SET uncertainty_score=%s, score_detail=%s WHERE id=%s RETURNING \*",
     Handler.rescore_update),
    (r"SELECT \* FROM retest_readings WHERE client_token=%s", Handler.find_reading_token),
    (r"INSERT INTO retest_readings\s*\(retest_group_id,reading_no,landing_mm,measured_on,tray_file,client_token,recorded_by\).*",
     Handler.insert_reading),
    (r"SELECT count\(\*\) AS n FROM retest_readings WHERE retest_group_id=%s", Handler.count_readings),
    (r"SELECT \* FROM retest_readings WHERE retest_group_id=%s ORDER BY reading_no",
     Handler.readings_for_group),
    (r"INSERT INTO audit_events\(request_id, actor, method, path, status\).*",
     Handler.insert_audit),
    (r"SELECT id, username, role FROM users WHERE id = %s AND active",
     Handler.user_active),
]
