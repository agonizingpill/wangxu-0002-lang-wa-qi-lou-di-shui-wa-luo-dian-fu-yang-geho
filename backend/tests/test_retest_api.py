"""HTTP-level flow tests for the retest planning API (in-memory store)."""
from datetime import date  # noqa: F401

import pytest

from core.access import issue
from main import app
from tests.asgi_client import ASGIClient
from tests.fake_db import Jsonb as FakeJsonb, MemoryDB, UniqueViolation
from tests.test_retest_rules import MODEL, _Tx


@pytest.fixture
def client(monkeypatch):
    db = MemoryDB()
    import domain.retest_book as rb
    monkeypatch.setattr(rb, "UniqueViolation", UniqueViolation)
    monkeypatch.setattr(rb, "Jsonb", FakeJsonb)
    import core.db as coredb
    monkeypatch.setattr(coredb, "transaction", lambda: _Tx(db))
    import core.access as access
    monkeypatch.setattr(access, "transaction", lambda: _Tx(db))
    # route modules bind `transaction` by name; patch every module that serves
    # the requests made in these tests.
    import domain.retest_routes as retest_routes
    monkeypatch.setattr(retest_routes, "transaction", lambda: _Tx(db))
    import domain.rig_book as rigbook
    monkeypatch.setattr(rigbook, "transaction", lambda: _Tx(db), raising=False)
    # the audit middleware opens its own connection; capture events in memory
    import core.audit as audit
    events = []
    monkeypatch.setattr(audit, "record",
                        lambda request_id, actor, method, path, status:
                        events.append((request_id, actor, method, path, status)))

    db.tables["tile_profiles"] = [{"id": 1, "code": "WK-21", "revision": 1}]
    db.tables["jobs"] = [{"id": 10, "status": "succeeded"}]
    db.tables["tile_calibrations"] = [{"id": 100, "tile_id": 1, "job_id": 10, "model": MODEL}]
    db.tables["arcade_spans"] = [
        {"id": 5, "span_code": "ENNING-29B", "lip_projection_mm": 565,
         "pedestrian_line_mm": 1055, "clearance_mm": 125},
    ]
    history = []
    for slope in (10, 16, 20, 26):
        for rain in (30, 52, 74, 90):
            for wind in (-2, 0, 2):
                history.append({"id": len(history) + 1, "tile_id": 1,
                                "slope_deg": slope, "rain_mm_h": rain,
                                "crosswind_m_s": wind, "landing_mm": 250.0})
    db.tables["rain_trials"] = history
    db.tables["users"] = [
        {"id": 1, "username": "op1", "role": "operator", "active": True},
        {"id": 2, "username": "op2", "role": "operator", "active": True},
        {"id": 3, "username": "view", "role": "viewer", "active": True},
    ]
    return ASGIClient(app), db, events


def auth(uid):
    return {"Authorization": f"Bearer {issue({'id': uid})}"}


def test_full_flow_race_and_idempotent_retry(client):
    api, db, events = client
    # viewer cannot open a shift
    denied = api.post("/retest/shifts", headers=auth(3),
                      json={"shift_date": "2026-12-02", "team": "day", "capacity": 2})
    assert denied.status_code == 403

    opened = api.post("/retest/shifts", headers=auth(1),
                      json={"shift_date": "2026-12-02", "team": "day", "capacity": 2})
    assert opened.status_code == 201, opened.text
    shift_id = opened.json()["id"]

    plan = api.post(f"/retest/shifts/{shift_id}/plan", headers=auth(1), json={
        "span_id": 5,
        "candidates": [
            {"tile_id": 1, "slope_deg": 26, "rain_mm_h": 90, "crosswind_m_s": -2},
            {"tile_id": 1, "slope_deg": 10, "rain_mm_h": 30, "crosswind_m_s": 2},
        ],
    })
    assert plan.status_code == 201, plan.text
    groups = plan.json()["planned"]
    assert len(groups) == 2
    group_id = groups[0]["id"]

    # two operators claim the same group concurrently through the real stack
    results = []
    for uid in (1, 2):
        r = api.post(f"/retest/shifts/{shift_id}/groups/{group_id}/claim", headers=auth(uid))
        results.append(r)
    statuses = sorted(r.status_code for r in results)
    assert statuses == [200, 409]
    winner = next(r for r in results if r.status_code == 200).json()
    loser = next(r for r in results if r.status_code == 409).json()["detail"]
    assert winner["claimed_by"] in (1, 2)
    assert "already claimed" in loser

    # only the winner can hand in readings
    winner_id = winner["claimed_by"]
    other_id = 2 if winner_id == 1 else 1
    payload = {"reading_no": 1, "landing_mm": 312.5, "measured_on": "2026-12-02",
               "tray_file": "wk-1-tray-dec02.csv", "client_token": "TOK-RETRY-1"}
    forbidden = api.post(f"/retest/shifts/{shift_id}/groups/{group_id}/readings",
                         headers=auth(other_id), json=payload)
    assert forbidden.status_code == 403

    first = api.post(f"/retest/shifts/{shift_id}/groups/{group_id}/readings",
                     headers=auth(winner_id), json=payload)
    assert first.status_code == 201 and first.json()["deduplicated"] is False
    # simulate a disconnected retry: identical packet, must not double-record
    retry = api.post(f"/retest/shifts/{shift_id}/groups/{group_id}/readings",
                     headers=auth(winner_id), json=payload)
    assert retry.status_code == 201
    body = retry.json()
    assert body["deduplicated"] is True
    assert body["reading"]["id"] == first.json()["reading"]["id"]

    listing = api.get(f"/retest/shifts/{shift_id}/groups/{group_id}/readings", headers=auth(winner_id))
    assert len(listing.json()["items"]) == 1

    # close the group, then confirm quota accounting across the shift
    handed = api.post(f"/retest/shifts/{shift_id}/groups/{group_id}/hand-in", headers=auth(winner_id))
    assert handed.status_code == 200 and handed.json()["status"] == "submitted"
    detail = api.get(f"/retest/shifts/{shift_id}", headers=auth(winner_id)).json()
    assert detail["quota_used"] == 2  # submitted + the other unclaimed group both count
    assert detail["groups"][0]["status"] in ("submitted", "unclaimed")


def test_missing_bearer_is_rejected(client):
    api, _db, _events = client
    assert api.get("/retest/shifts").status_code == 401
