"""Shift-scoped rain-rig re-test ledger: quota, ranking, claims and idempotency."""
import uuid

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import arcade_book, retest_score
from domain.contracts import RetestGroupForm
from domain.drip_curve import predict_mm
from domain.tile_store import tile


# ---------------------------------------------------------------- shifts
def create_shift(conn, form):
    row = conn.execute(
        """
        INSERT INTO retest_shifts(shift_date, team, capacity, note)
        VALUES (%(shift_date)s, %(team)s, %(capacity)s, %(note)s)
        ON CONFLICT (shift_date, team) DO UPDATE
            SET capacity=EXCLUDED.capacity, note=COALESCE(EXCLUDED.note, retest_shifts.note)
        RETURNING *
        """,
        form.model_dump(),
    ).fetchone()
    return row


def shift(conn, shift_id, *, lock=False):
    lock_clause = " FOR UPDATE" if lock else ""
    row = conn.execute("SELECT * FROM retest_shifts WHERE id=%s" + lock_clause, (shift_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Retest shift not found")
    return row


def list_shifts(conn, offset, limit):
    return conn.execute(
        """
        SELECT s.*,
               count(g.id) FILTER (WHERE g.status IN ('unclaimed','claimed','submitted')) AS groups_total,
               count(g.id) FILTER (WHERE g.status IN ('unclaimed','claimed')) AS quota_used,
               count(g.id) FILTER (WHERE g.status='unclaimed') AS unclaimed,
               count(g.id) FILTER (WHERE g.status='claimed') AS claimed,
               count(g.id) FILTER (WHERE g.status='submitted') AS submitted
        FROM retest_shifts s
        LEFT JOIN retest_groups g ON g.shift_id=s.id
        GROUP BY s.id ORDER BY s.shift_date DESC, s.team LIMIT %s OFFSET %s
        """,
        (limit, offset),
    ).fetchall()


def quota_used(conn, shift_id):
    """领过的组都占名额：已领未交和已交都算，取消/不存在的组不算。"""
    row = conn.execute(
        "SELECT count(*) AS used FROM retest_groups WHERE shift_id=%s AND status IN ('unclaimed','claimed','submitted')",
        (shift_id,),
    ).fetchone()
    return row["used"]


# ---------------------------------------------------------------- planning
def _default_grid(tile_id, model):
    limits = model["training_limits"]
    slopes = [round(limits["slope_deg"][0] + k * (limits["slope_deg"][1] - limits["slope_deg"][0]) / 2, 2)
              for k in range(3)]
    rains = [round(limits["rain_mm_h"][0] + k * (limits["rain_mm_h"][1] - limits["rain_mm_h"][0]) / 2, 2)
             for k in range(3)]
    winds = [limits["crosswind_m_s"][0], 0.0, limits["crosswind_m_s"][1]]
    seen, grid = set(), []
    for slope in slopes:
        for rain in rains:
            for wind in winds:
                key = (slope, rain, wind)
                if key in seen:
                    continue
                seen.add(key)
                grid.append({"tile_id": tile_id, "slope_deg": slope,
                             "rain_mm_h": rain, "crosswind_m_s": wind})
    return grid


def _group_form(point):
    return RetestGroupForm(**point)


def _latest_succeeded_model(conn, tile_id):
    row = conn.execute(
        """
        SELECT c.model, c.id AS calibration_id
        FROM tile_calibrations c JOIN jobs j ON j.id=c.job_id
        WHERE c.tile_id=%s AND j.status='succeeded' AND c.model IS NOT NULL
        ORDER BY c.id DESC LIMIT 1
        """,
        (tile_id,),
    ).fetchone()
    if row is None:
        raise DomainError(409, "Tile needs a succeeded calibration before re-test planning")
    return row


def _tile_history(conn, tile_id):
    return conn.execute(
        """SELECT slope_deg, rain_mm_h, crosswind_m_s, landing_mm
           FROM rain_trials WHERE tile_id=%s ORDER BY id""",
        (tile_id,),
    ).fetchall()


def _rank_candidates(conn, span, candidate_forms):
    by_tile = {}
    for form in candidate_forms:
        by_tile.setdefault(form.tile_id, []).append(form)
    ranked = []
    for tile_id, forms in by_tile.items():
        tile(conn, tile_id)
        model_row = _latest_succeeded_model(conn, tile_id)
        model = model_row["model"]
        history = _tile_history(conn, tile_id)
        if len(history) < 4:
            raise DomainError(409, "Not enough rig history to score a re-test group")
        residuals = [row["landing_mm"] - predict_mm(model, row) for row in history]
        sigma2 = max(sum(r * r for r in residuals) / len(residuals), 1.0)
        x_rows = [retest_score.feature_vector(row) for row in history]
        covariance = retest_score.posterior_covariance(x_rows, sigma2)
        limit = span["pedestrian_line_mm"] - span["clearance_mm"]
        for form in forms:
            weather = form.model_dump()
            predicted = span["lip_projection_mm"] + predict_mm(model, weather)
            margin = limit - predicted  # 距保护线（含裕度前的硬边界）的剩余毫米
            scored = retest_score.score_candidate(weather, margin, sigma2, covariance, len(history))
            ranked.append({
                "tile_id": tile_id,
                "calibration_id": model_row["calibration_id"],
                "slope_deg": form.slope_deg, "rain_mm_h": form.rain_mm_h,
                "crosswind_m_s": form.crosswind_m_s,
                "predicted_from_wall_mm": round(predicted, 2),
                "protection_limit_mm": limit,
                **scored,
            })
    ranked.sort(key=lambda item: (-item["uncertainty_score"], item["tile_id"],
                                  item["slope_deg"], item["rain_mm_h"], item["crosswind_m_s"]))
    return ranked


def plan_shift(conn, shift_id, form):
    shift_row = shift(conn, shift_id, lock=True)
    span = arcade_book.span(conn, form.span_id)
    candidate_forms = form.candidates
    if not candidate_forms:
        tiles = conn.execute("SELECT id FROM tile_profiles ORDER BY code, revision").fetchall()
        for tile_row in tiles:
            model = _latest_succeeded_model(conn, tile_row["id"])["model"]
            for point in _default_grid(tile_row["id"], model):
                candidate_forms.append(_group_form(point))
    ranked = _rank_candidates(conn, span, candidate_forms)
    existing = {
        (row["tile_id"], row["slope_deg"], row["rain_mm_h"], row["crosswind_m_s"]): row
        for row in conn.execute(
            "SELECT * FROM retest_groups WHERE shift_id=%s AND status IN ('unclaimed','claimed')",
            (shift_id,),
        ).fetchall()
    }
    used = quota_used(conn, shift_id)
    chosen, skipped_full, skipped_duplicate = [], 0, 0
    for item in ranked:
        key = (item["tile_id"], item["slope_deg"], item["rain_mm_h"], item["crosswind_m_s"])
        if key in existing:
            skipped_duplicate += 1
            continue
        if used + len(chosen) >= shift_row["capacity"]:
            skipped_full += 1
            continue
        next_no = conn.execute(
            "SELECT COALESCE(max(group_no), 0) + 1 AS next_no FROM retest_groups WHERE shift_id=%s AND tile_id=%s",
            (shift_id, item["tile_id"]),
        ).fetchone()["next_no"]
        item["score_detail"]["calibration_id"] = item["calibration_id"]
        item["score_detail"]["predicted_from_wall_mm"] = item["predicted_from_wall_mm"]
        item["score_detail"]["protection_limit_mm"] = item["protection_limit_mm"]
        group = conn.execute(
            """
            INSERT INTO retest_groups
                (shift_id,tile_id,group_no,slope_deg,rain_mm_h,crosswind_m_s,
                 uncertainty_score,score_detail)
            VALUES (%(shift_id)s,%(tile_id)s,%(group_no)s,%(slope_deg)s,%(rain_mm_h)s,
                    %(crosswind_m_s)s,%(uncertainty_score)s,%(score_detail)s)
            RETURNING *
            """,
            {**item, "shift_id": shift_id, "group_no": next_no,
             "score_detail": Jsonb(item["score_detail"])},
        ).fetchone()
        existing[key] = group
        chosen.append(group)
    return {
        "shift": shift_row, "span": span, "planned": chosen,
        "ranked_candidates": ranked,
        "skipped_quota_full": skipped_full,
        "skipped_already_open": skipped_duplicate,
    }


def groups(conn, shift_id, status=None):
    shift(conn, shift_id)
    sql = "SELECT * FROM retest_groups WHERE shift_id=%s"
    params = [shift_id]
    if status:
        sql += " AND status=%s"
        params.append(status)
    sql += " ORDER BY uncertainty_score DESC, id"
    return conn.execute(sql, params).fetchall()


# ---------------------------------------------------------------- claims
def claim(conn, shift_id, group_id, user_id):
    shift(conn, shift_id, lock=True)  # serialize claims against the same shift quota
    group = conn.execute(
        "SELECT * FROM retest_groups WHERE id=%s AND shift_id=%s FOR UPDATE",
        (group_id, shift_id),
    ).fetchone()
    if group is None:
        raise DomainError(404, "Retest group not found in this shift")
    if group["status"] == "claimed":
        raise DomainError(409, "Group already claimed by another worker")
    if group["status"] == "submitted":
        raise DomainError(409, "Group has already been handed in")
    if group["status"] == "cancelled":
        raise DomainError(409, "Group was cancelled")
    token = uuid.uuid4().hex
    # the row lock above guarantees the status check and the update are atomic,
    # so two workers can never both pass the 'unclaimed' gate for one group
    updated = conn.execute(
        """
        UPDATE retest_groups
        SET status='claimed', claimed_by=%s, claimed_at=now(), claim_token=%s
        WHERE id=%s AND status='unclaimed' RETURNING *
        """,
        (user_id, token, group_id),
    ).fetchone()
    if updated is None:  # pragma: no cover - defensive; the row lock rules this out
        raise DomainError(409, "Group was claimed before the lock was acquired")
    return updated


def release(conn, shift_id, group_id, user_id):
    group = _owned_claimed(conn, shift_id, group_id, user_id)
    return conn.execute(
        """
        UPDATE retest_groups SET status='cancelled', claim_token=NULL
        WHERE id=%s RETURNING *
        """,
        (group["id"],),
    ).fetchone()


def _owned_claimed(conn, shift_id, group_id, user_id):
    group = conn.execute(
        "SELECT * FROM retest_groups WHERE id=%s AND shift_id=%s FOR UPDATE",
        (group_id, shift_id),
    ).fetchone()
    if group is None:
        raise DomainError(404, "Retest group not found in this shift")
    if group["status"] != "claimed":
        raise DomainError(409, "Only a claimed group can be handed in or released")
    if group["claimed_by"] != user_id:
        raise DomainError(403, "Only the worker who claimed the group may act on it")
    return group


# ---------------------------------------------------------------- readings
def submit_reading(conn, shift_id, group_id, form, user_id):
    group = _owned_claimed(conn, shift_id, group_id, user_id)
    duplicate = conn.execute(
        "SELECT * FROM retest_readings WHERE client_token=%s", (form.client_token,),
    ).fetchone()
    if duplicate is not None:
        # 断线重试：原单原读数直接回送，不重复记读数、不重复占名额
        return {"reading": duplicate, "group": group, "deduplicated": True}
    try:
        reading = conn.execute(
            """
            INSERT INTO retest_readings
                (retest_group_id,reading_no,landing_mm,measured_on,tray_file,client_token,recorded_by)
            VALUES (%(group_id)s,%(reading_no)s,%(landing_mm)s,%(measured_on)s,
                    %(tray_file)s,%(client_token)s,%(user_id)s)
            RETURNING *
            """,
            {**form.model_dump(), "group_id": group_id, "user_id": user_id},
        ).fetchone()
    except UniqueViolation as exc:
        raise DomainError(409, "Reading number already recorded for this group") from exc
    # 组保持 claimed，直到班长在交单接口收口；名额始终占用，不受状态影响。
    return {"reading": reading, "group": group, "deduplicated": False}


def hand_in(conn, shift_id, group_id, user_id):
    """Close a claimed group once its readings are complete."""
    group = _owned_claimed(conn, shift_id, group_id, user_id)
    count = conn.execute(
        "SELECT count(*) AS n FROM retest_readings WHERE retest_group_id=%s", (group_id,),
    ).fetchone()["n"]
    if count == 0:
        raise DomainError(409, "Record at least one rig reading before handing the group in")
    return conn.execute(
        "UPDATE retest_groups SET status='submitted', submitted_at=now() WHERE id=%s RETURNING *",
        (group_id,),
    ).fetchone()


def readings(conn, shift_id, group_id):
    shift(conn, shift_id)
    group = conn.execute(
        "SELECT * FROM retest_groups WHERE id=%s AND shift_id=%s", (group_id, shift_id),
    ).fetchone()
    if group is None:
        raise DomainError(404, "Retest group not found in this shift")
    rows = conn.execute(
        "SELECT * FROM retest_readings WHERE retest_group_id=%s ORDER BY reading_no", (group_id,),
    ).fetchall()
    return {"group": group, "items": rows}


def rescore_unclaimed(conn, shift_id):
    """Recompute scores of unclaimed groups after fresh rig readings land."""
    shift_row = shift(conn, shift_id, lock=True)
    groups_rows = conn.execute(
        "SELECT * FROM retest_groups WHERE shift_id=%s AND status='unclaimed' FOR UPDATE",
        (shift_id,),
    ).fetchall()
    if not groups_rows:
        return {"shift": shift_row, "rescored": []}
    # Re-ranking uses the span limit snapshot stored on each group at planning time.
    updated = []
    for group in groups_rows:
        detail = group["score_detail"]
        limit = detail.get("protection_limit_mm")
        history = _tile_history(conn, group["tile_id"])
        model = _latest_succeeded_model(conn, group["tile_id"])["model"]
        sigma2 = max(
            sum((row["landing_mm"] - predict_mm(model, row)) ** 2 for row in history) / len(history),
            1.0,
        )
        covariance = retest_score.posterior_covariance(
            [retest_score.feature_vector(row) for row in history], sigma2
        )
        weather = {"slope_deg": group["slope_deg"], "rain_mm_h": group["rain_mm_h"],
                   "crosswind_m_s": group["crosswind_m_s"]}
        margin = limit - detail["predicted_from_wall_mm"] if limit else 0.0
        scored = retest_score.score_candidate(weather, margin, sigma2, covariance, len(history))
        new_detail = {**detail, **scored["score_detail"]}
        row = conn.execute(
            "UPDATE retest_groups SET uncertainty_score=%s, score_detail=%s WHERE id=%s RETURNING *",
            (scored["uncertainty_score"], Jsonb(new_detail), group["id"]),
        ).fetchone()
        updated.append(row)
    updated.sort(key=lambda item: (-item["uncertainty_score"], item["id"]))
    return {"shift": shift_row, "rescored": updated}


def refresh_tile_plans(conn, tile_id):
    """New rig reading landed: re-rank every unclaimed group for this tile.

    Claimed groups keep their original worksheet and are never touched.
    """
    targets = conn.execute(
        "SELECT DISTINCT shift_id FROM retest_groups WHERE tile_id=%s AND status='unclaimed'",
        (tile_id,),
    ).fetchall()
    results = []
    for row in targets:
        results.append(rescore_unclaimed(conn, row["shift_id"]))
    return results
