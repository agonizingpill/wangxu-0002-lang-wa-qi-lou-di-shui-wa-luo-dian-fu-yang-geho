"""Domain rule tests for shift re-test planning (in-memory PostgreSQL stand-in)."""
import threading
from datetime import date

import pytest

from core.errors import DomainError
from domain import retest_book
from domain.contracts import (
    RetestGroupForm, RetestPlanForm, RetestReadingForm, RetestShiftForm,
)
from tests.fake_db import MemoryDB, UniqueViolation

MODEL = {
    "feature_order": ["slope_deg", "rain_mm_h", "crosswind_m_s", "slope_x_rain"],
    "centers": [18.0, 60.0, 0.0, 1080.0],
    "scales": [6.0, 25.0, 1.6, 500.0],
    "coefficients": [40.0, 30.0, 12.0, 10.0],
    "intercept_mm": 200.0,
    "training_limits": {
        "slope_deg": [10.0, 26.0], "rain_mm_h": [30.0, 90.0], "crosswind_m_s": [-2.0, 2.0],
    },
}


@pytest.fixture
def db(monkeypatch):
    memory = MemoryDB()
    # psycopg UniqueViolation / Jsonb are what retest_book imports; alias the fakes.
    import domain.retest_book as rb
    monkeypatch.setattr(rb, "UniqueViolation", UniqueViolation)
    from tests.fake_db import Jsonb as FakeJsonb
    monkeypatch.setattr(rb, "Jsonb", FakeJsonb)
    memory.tables["tile_profiles"] = [
        {"id": 1, "code": "WK-21", "revision": 1},
        {"id": 2, "code": "WK-25", "revision": 2},
    ]
    memory.tables["jobs"] = [{"id": 10, "status": "succeeded"}]
    memory.tables["tile_calibrations"] = [
        {"id": 100, "tile_id": 1, "job_id": 10, "model": MODEL},
        {"id": 101, "tile_id": 2, "job_id": 10, "model": MODEL},
    ]
    memory.tables["arcade_spans"] = [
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
    for slope in (10, 16, 20, 26):
        for rain in (30, 52, 74, 90):
            for wind in (-2, 0, 2):
                history.append({"id": len(history) + 1, "tile_id": 2,
                                "slope_deg": slope, "rain_mm_h": rain,
                                "crosswind_m_s": wind, "landing_mm": 235.0})
    memory.tables["rain_trials"] = history
    monkeypatch.setattr("domain.retest_book.transaction", lambda: _Tx(memory), raising=False)
    monkeypatch.setattr("domain.rig_book.transaction", lambda: _Tx(memory), raising=False)
    return memory


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.snapshot()
        return self.db.connect()

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.db.commit()
        else:
            self.db.rollback()
        return False


def shift_form(capacity=3):
    return RetestShiftForm(shift_date=date(2026, 12, 2), team="day", capacity=capacity)


def plan_form(tile_id=1, span_id=5):
    return RetestPlanForm(
        span_id=span_id,
        candidates=[
            RetestGroupForm(tile_id=tile_id, slope_deg=26, rain_mm_h=90, crosswind_m_s=-2),
            RetestGroupForm(tile_id=tile_id, slope_deg=10, rain_mm_h=30, crosswind_m_s=2),
            RetestGroupForm(tile_id=tile_id, slope_deg=16, rain_mm_h=52, crosswind_m_s=0),
            RetestGroupForm(tile_id=tile_id, slope_deg=20, rain_mm_h=74, crosswind_m_s=1),
        ],
        plan_limit=8,
    )


def reading_form(token="TOK-0001", no=1):
    return RetestReadingForm(
        reading_no=no, landing_mm=312.5, measured_on=date(2026, 12, 2),
        tray_file="wk-1-tray-dec02.csv", client_token=token,
    )


# 1) planning ranks by uncertainty and respects the shift capacity
def test_plan_respects_capacity_and_ranks(db):
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form(capacity=2))
        result = retest_book.plan_shift(conn, shift["id"], plan_form())
    assert len(result["planned"]) == 2
    assert result["skipped_quota_full"] == 2
    scores = [g["uncertainty_score"] for g in result["planned"]]
    assert scores == sorted(scores, reverse=True)
    with _Tx(db) as conn:
        assert retest_book.quota_used(conn, shift["id"]) == 2
    # all candidates appear in the full ranking, even the ones quota cut
    assert len(result["ranked_candidates"]) == 4


# 2) claimed (unreturned) groups occupy quota when the next group is picked
def test_claimed_groups_hold_quota(db):
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form(capacity=3))
        first = retest_book.plan_shift(
            conn, shift["id"],
            RetestPlanForm(span_id=5, candidates=[
                RetestGroupForm(tile_id=1, slope_deg=26, rain_mm_h=90, crosswind_m_s=-2),
                RetestGroupForm(tile_id=1, slope_deg=10, rain_mm_h=30, crosswind_m_s=2),
            ]),
        )
        assert len(first["planned"]) == 2
        claimed = retest_book.claim(conn, shift["id"], first["planned"][0]["id"], user_id=7)
        assert claimed["status"] == "claimed" and claimed["claimed_by"] == 7
        assert retest_book.quota_used(conn, shift["id"]) == 2
        # second round: one claimed-but-unreturned + one unclaimed already hold
        # two of three slots, so only one of the two new groups can be created
        second = retest_book.plan_shift(
            conn, shift["id"],
            RetestPlanForm(span_id=5, candidates=[
                RetestGroupForm(tile_id=2, slope_deg=16, rain_mm_h=52, crosswind_m_s=0),
                RetestGroupForm(tile_id=2, slope_deg=20, rain_mm_h=74, crosswind_m_s=1),
            ]),
        )
    assert retest_book_quota(db, shift["id"]) == 3
    assert len(second["planned"]) == 1
    assert second["skipped_quota_full"] == 1


def retest_book_quota(db, shift_id):
    with _Tx(db) as conn:
        return retest_book.quota_used(conn, shift_id)


# 3) two workers claiming the same group: exactly one wins
def test_concurrent_claim_single_winner(db):
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form())
        planned = retest_book.plan_shift(conn, shift["id"], plan_form())
        group_id = planned["planned"][0]["id"]

    outcomes = []

    def worker(user_id):
        try:
            with _Tx(db) as conn:
                outcomes.append(("ok", retest_book.claim(conn, shift["id"], group_id, user_id)["claimed_by"]))
        except DomainError as exc:
            outcomes.append(("conflict", exc.detail))

    threads = [threading.Thread(target=worker, args=(uid,)) for uid in (11, 12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [value for kind, value in outcomes if kind == "ok"]
    conflicts = [value for kind, value in outcomes if kind == "conflict"]
    assert len(winners) == 1 and winners[0] in (11, 12)
    assert len(conflicts) == 1
    with _Tx(db) as conn:
        stored = conn.execute("SELECT * FROM retest_groups WHERE id=%s", [group_id]).fetchone()
    assert stored["status"] == "claimed" and stored["claimed_by"] == winners[0]


# 4) fresh rig readings re-rank unclaimed groups; claimed worksheet is untouched
def test_new_reading_rescores_unclaimed_only(db):
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form(capacity=4))
        planned = retest_book.plan_shift(conn, shift["id"], plan_form())
        claimed_group = planned["planned"][0]
        retest_book.claim(conn, shift["id"], claimed_group["id"], user_id=11)
        before = {g["id"]: g["uncertainty_score"] for g in planned["planned"][1:]}
        claimed_before = (claimed_group["uncertainty_score"], claimed_group["score_detail"])

    # a new rig reading lands for the tile -> automatic refresh via rig_book hook path
    from domain.contracts import RainTrial
    from domain.rig_fixtures import rain_sheets  # noqa: F401  (ensures contract import path)
    new_trial = RainTrial(
        rig_session="DEC02", tray_file="wk-1-tray-dec02.csv", reading_no=7,
        measured_on=date(2026, 12, 2), slope_deg=26, rain_mm_h=90,
        crosswind_m_s=-2, landing_mm=288.4,
    )
    with _Tx(db) as conn:
        # emulate rig_book.add_trial's refresh hook directly
        db.tables["rain_trials"].append(
            {"id": len(db.tables["rain_trials"]) + 1, "tile_id": 1,
             "slope_deg": 26, "rain_mm_h": 90, "crosswind_m_s": -2, "landing_mm": 288.4})
        retest_book.refresh_tile_plans(conn, 1)
        rows = retest_book.groups(conn, shift["id"])
    by_id = {g["id"]: g for g in rows}
    # unclaimed groups were rescored (history grew by one row)
    for group_id, score in before.items():
        assert by_id[group_id]["status"] == "unclaimed"
        assert by_id[group_id]["score_detail"]["history_rows"] >= 49
    # claimed group keeps its original worksheet: same score, detail and status
    claimed_after = by_id[claimed_group["id"]]
    assert claimed_after["status"] == "claimed"
    assert claimed_after["uncertainty_score"] == claimed_before[0]
    assert claimed_after["score_detail"] == claimed_before[1]


# 5) disconnect retry: same client_token never double-records or double-charges quota
def test_handin_retry_is_idempotent(db):
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form())
        planned = retest_book.plan_shift(conn, shift["id"], plan_form())
        group_id = planned["planned"][0]["id"]
        retest_book.claim(conn, shift["id"], group_id, user_id=11)
        first = retest_book.submit_reading(conn, shift["id"], group_id, reading_form(), user_id=11)
        assert first["deduplicated"] is False
        quota_after_first = retest_book.quota_used(conn, shift["id"])
        # retry the identical packet after a broken connection
        retry = retest_book.submit_reading(conn, shift["id"], group_id, reading_form(), user_id=11)
        assert retry["deduplicated"] is True
        assert retry["reading"]["id"] == first["reading"]["id"]
        assert retest_book.quota_used(conn, shift["id"]) == quota_after_first
        readings = retest_book.readings(conn, shift["id"], group_id)["items"]
        assert len(readings) == 1
        closed = retest_book.hand_in(conn, shift["id"], group_id, user_id=11)
        assert closed["status"] == "submitted"


def test_distinct_reading_numbers_and_owner_checks(db):
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form())
        planned = retest_book.plan_shift(conn, shift["id"], plan_form())
        group_id = planned["planned"][0]["id"]
        retest_book.claim(conn, shift["id"], group_id, user_id=11)
        retest_book.submit_reading(conn, shift["id"], group_id, reading_form("TOK-1", 1), 11)
        # same reading number, different token -> rejected
        with pytest.raises(DomainError, match="Reading number already recorded"):
            retest_book.submit_reading(conn, shift["id"], group_id, reading_form("TOK-2", 1), 11)
        # a second worker cannot act on somebody else's claim
        with pytest.raises(DomainError, match="Only the worker who claimed"):
            retest_book.submit_reading(conn, shift["id"], group_id, reading_form("TOK-3", 2), 12)
        retest_book.hand_in(conn, shift["id"], group_id, 11)
        # submitted groups reject further readings
        with pytest.raises(DomainError, match="Only a claimed group"):
            retest_book.submit_reading(conn, shift["id"], group_id, reading_form("TOK-4", 3), 11)


def test_duplicate_open_condition_is_skipped(db):
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form(capacity=4))
        retest_book.plan_shift(conn, shift["id"], plan_form())
        again = retest_book.plan_shift(conn, shift["id"], plan_form())
    assert again["skipped_already_open"] == 4
    assert again["planned"] == []


def test_release_frees_nothing_but_closes_group(db):
    # cancelled groups stop occupying quota; unclaimed peers remain available
    with _Tx(db) as conn:
        shift = retest_book.create_shift(conn, shift_form(capacity=2))
        planned = retest_book.plan_shift(conn, shift["id"], plan_form())
        target = planned["planned"][0]
        retest_book.claim(conn, shift["id"], target["id"], user_id=11)
        assert retest_book.quota_used(conn, shift["id"]) == 2
        retest_book.release(conn, shift["id"], target["id"], user_id=11)
        assert retest_book.quota_used(conn, shift["id"]) == 1
        with pytest.raises(DomainError, match="cancelled"):
            retest_book.claim(conn, shift["id"], target["id"], user_id=12)
