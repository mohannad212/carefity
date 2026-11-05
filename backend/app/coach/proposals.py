"""
app/coach/proposals.py
======================

WHY THIS FILE EXISTS
--------------------
The coach can't change the plan or the targets (C3, prd/05 §6). `propose_plan_change` and
`propose_target_change` ask the engine to check a change, and on success save a **proposal**
the user accepts in the app. Accepting re-checks it against the plan as it is then, applies it
in place, and keeps what it replaced, so it can be undone for 7 days.

HOW IT WORKS
------------
- **`create()`** runs the engine's check in dry-run mode (`swap.py`, `edits.py`, or the target
  rule below) and writes a `pending` `coach.proposal` with a one-line summary. A failed check
  raises the engine's `PLAN_VALIDATION_FAILED`, which the tool turns into the violations the
  model can explain. Proposals expire after 7 days, or when the plan they're for stops being
  the active one.
- **`accept()`** applies it (the same functions, for real); `previous` stores the rows as they
  were. **`decline()`** closes it. **`undo()`** restores `previous` within 7 days of accepting.
- **A target change** moves the calories 100 kcal up or down from the current target and splits
  the macros anew with the engine's own rules (`compute_targets`), so the floors (§3.5) and the
  safety restrictions hold; the coach never names a number itself (C2). It takes effect from
  the day it's accepted, `method = 'manual'`, with the formula's inputs in `inputs` (F15).
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import Connection, text

from app.core.problems import ApiError
from app.core.uuid7 import new_id
from app.engine import edits, swap
from app.engine.core.targets import compute_targets
from app.engine.service import USER, active_plan_id, load_catalogue, load_input, local_today

Kind = Literal["swap_exercise", "adjust_sets", "move_session", "deload_week", "target_change"]
TTL = timedelta(days=7)
UNDO_DAYS = timedelta(days=7)
KCAL_STEP = 100

INSERT = text("""
    INSERT INTO coach.proposal (user_id, id, kind, plan_id, payload, summary, reason, expires_at)
    VALUES (:u, :id, :kind, :plan, CAST(:payload AS jsonb), :summary, :reason, :expires)
    """)
ONE = text("""
    SELECT id, kind, plan_id, payload, summary, reason, status, previous, created_at,
           expires_at, decided_at
      FROM coach.proposal WHERE user_id = :u AND id = :id FOR UPDATE
    """)
LIST = text("""
    SELECT id, kind, plan_id, payload, summary, reason, status, previous, created_at,
           expires_at, decided_at
      FROM coach.proposal
     WHERE user_id = :u AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
     ORDER BY created_at DESC LIMIT 20
    """)
DECIDE = text("""
    UPDATE coach.proposal SET status = :status, decided_at = :at, previous = CAST(:prev AS jsonb)
     WHERE user_id = :u AND id = :id
    """)
TARGET = text("""
    SELECT effective_from, kcal, protein_g, carbs_g, fat_g, method, inputs, plan_id
      FROM nutrition.target WHERE user_id = :u AND effective_from <= :d
     ORDER BY effective_from DESC LIMIT 1
    """)
TARGET_AT = text("""
    SELECT effective_from, kcal, protein_g, carbs_g, fat_g, method, inputs, plan_id
      FROM nutrition.target WHERE user_id = :u AND effective_from = :d
    """)
UPSERT_TARGET = text("""
    INSERT INTO nutrition.target (user_id, effective_from, kcal, protein_g, carbs_g, fat_g,
                                  method, inputs, plan_id)
    VALUES (:u, :day, :kcal, :protein, :carbs, :fat, :method, CAST(:inputs AS jsonb), :plan_id)
    ON CONFLICT (user_id, effective_from) DO UPDATE SET
        kcal = EXCLUDED.kcal, protein_g = EXCLUDED.protein_g, carbs_g = EXCLUDED.carbs_g,
        fat_g = EXCLUDED.fat_g, method = EXCLUDED.method, inputs = EXCLUDED.inputs,
        plan_id = EXCLUDED.plan_id
    """)
DELETE_TARGET = text("DELETE FROM nutrition.target WHERE user_id = :u AND effective_from = :d")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


def out(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "kind": r.kind,
        "summary": r.summary,
        "reason": r.reason,
        "status": r.status,
        "plan_id": str(r.plan_id) if r.plan_id else None,
        "created_at": _iso(r.created_at),
        "expires_at": _iso(r.expires_at),
        "decided_at": _iso(r.decided_at),
        "undo_until": (
            _iso(r.decided_at + UNDO_DAYS) if r.status == "accepted" and r.decided_at else None
        ),
    }


def _today(conn: Connection, user_id: uuid.UUID, now: datetime) -> date:
    return local_today(conn.execute(USER, {"u": user_id}).one().timezone, now)


# ---- the target rule ----


def _target_change(
    conn: Connection, user_id: uuid.UUID, direction: str, now: datetime
) -> tuple[str, dict[str, Any]]:
    today = _today(conn, user_id, now)
    current = conn.execute(TARGET, {"u": user_id, "d": today}).one_or_none()
    if current is None:
        raise _invalid("There's no calorie target yet; build a plan first.")
    inp = load_input(conn, user_id, today)
    if direction == "down" and inp.restrictions & {"no_weight_loss_targets", "pregnancy_mode"}:
        raise _invalid("Lowering calories isn't available for this account.")
    wanted = float(current.kcal) + (KCAL_STEP if direction == "up" else -KCAL_STEP)
    t = compute_targets(inp, kcal_override=wanted)
    if t.kcal == int(current.kcal):
        raise _invalid("Your calories are already at the lowest level that's safe for you.")
    inputs = {**t.inputs, "source": "coach_proposal", "previous_kcal": int(current.kcal),
              "step_kcal": t.kcal - int(current.kcal)}  # fmt: skip
    payload = {
        "kcal": t.kcal,
        "protein_g": t.protein_g,
        "carbs_g": t.carbs_g,
        "fat_g": t.fat_g,
        "inputs": inputs,
        "plan_id": str(current.plan_id) if current.plan_id else None,
    }
    summary = (
        f"Daily calories {int(current.kcal):,} → {t.kcal:,} "
        f"(protein {t.protein_g} g, carbs {t.carbs_g} g, fat {t.fat_g} g)"
    )
    return summary, payload


def _invalid(message: str) -> ApiError:
    return ApiError(
        "PLAN_VALIDATION_FAILED",
        details={"violations": [{"rule": "proposal", "severity": "hard", "message": message,
                                 "path": "proposal"}]},
    )  # fmt: skip


# ---- create / list ----


def create(
    conn: Connection,
    user_id: uuid.UUID,
    tier: str,
    kind: Kind,
    details: dict[str, Any],
    reason: str | None,
    now: datetime,
) -> dict[str, Any]:
    """Check the change with the engine and save it as pending. Raises the engine's errors."""
    plan_id: uuid.UUID | None
    if kind == "target_change":
        summary, payload = _target_change(conn, user_id, details["direction"], now)
        plan_id = None
    elif kind == "swap_exercise":
        pe = uuid.UUID(details["plan_exercise_id"])
        replacement = _exercise_id(conn, details.get("replacement_exercise_slug"))
        s = swap.swap_exercise(conn, user_id, tier, pe, "preference", replacement, now,
                               dry_run=True)  # fmt: skip
        summary = f"{s.old_name} → {s.new_name} ({s.sessions} session"
        summary += "s)" if s.sessions != 1 else ")"
        payload = {"plan_exercise_id": str(pe), "replacement_exercise_slug": s.new_slug}
        plan_id = s.plan_id
    elif kind == "adjust_sets":
        pe = uuid.UUID(details["plan_exercise_id"])
        e = edits.adjust_sets(conn, user_id, pe, int(details["sets_delta"]), now, dry_run=True)
        summary, plan_id = e.summary, e.plan_id
        payload = {"plan_exercise_id": str(pe), "sets_delta": int(details["sets_delta"])}
    elif kind == "move_session":
        f, t = int(details["from_day"]), int(details["to_day"])
        e = edits.move_session(conn, user_id, f, t, now, dry_run=True)
        summary, plan_id = e.summary, e.plan_id
        payload = {"from_day": f, "to_day": t}
    elif kind == "deload_week":
        e = edits.deload_week(conn, user_id, now, dry_run=True)
        summary, plan_id = e.summary, e.plan_id
        payload = {}
    else:  # pragma: no cover - the tool's schema allows no other kind
        raise ValueError(kind)
    pid = new_id()
    conn.execute(
        INSERT,
        {"u": user_id, "id": pid, "kind": kind, "plan": plan_id, "payload": json.dumps(payload),
         "summary": summary[:300], "reason": (reason or None) and reason[:300],
         "expires": now + TTL},
    )  # fmt: skip
    row = conn.execute(ONE, {"u": user_id, "id": pid}).one()
    return out(row)


def _exercise_id(conn: Connection, slug: str | None) -> uuid.UUID | None:
    if not slug:
        return None
    _, ids = load_catalogue(conn)
    if slug not in ids:
        raise _invalid(f"There's no exercise called {slug!r} in the catalogue.")
    return ids[slug]


def list_(conn: Connection, user_id: uuid.UUID, status: str | None) -> list[dict[str, Any]]:
    return [out(r) for r in conn.execute(LIST, {"u": user_id, "status": status})]


# ---- accept / decline / undo ----


def _pending(conn: Connection, user_id: uuid.UUID, proposal_id: uuid.UUID, now: datetime) -> Any:
    row = conn.execute(ONE, {"u": user_id, "id": proposal_id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"proposal_id": str(proposal_id)})
    if row.status != "pending":
        raise ApiError("PROPOSAL_NOT_PENDING", details={"status": row.status})
    if now > row.expires_at:
        conn.execute(DECIDE, {"u": user_id, "id": row.id, "status": "expired", "at": now,
                              "prev": None})  # fmt: skip
        raise ApiError("PROPOSAL_NOT_PENDING", details={"status": "expired"})
    if row.plan_id is not None and active_plan_id(conn, user_id) != row.plan_id:
        conn.execute(DECIDE, {"u": user_id, "id": row.id, "status": "expired", "at": now,
                              "prev": None})  # fmt: skip
        raise ApiError("PROPOSAL_NOT_PENDING", details={"status": "expired",
                                                        "reason": "plan_changed"})  # fmt: skip
    return row


def accept(
    conn: Connection, user_id: uuid.UUID, tier: str, proposal_id: uuid.UUID, now: datetime
) -> dict[str, Any]:
    row = _pending(conn, user_id, proposal_id, now)
    p = row.payload
    previous: dict[str, Any]
    if row.kind == "target_change":
        today = _today(conn, user_id, now)
        existing = conn.execute(TARGET_AT, {"u": user_id, "d": today}).one_or_none()
        previous = {
            "effective_from": today.isoformat(),
            "replaced": (
                {"kcal": float(existing.kcal), "protein_g": float(existing.protein_g),
                 "carbs_g": float(existing.carbs_g), "fat_g": float(existing.fat_g),
                 "method": existing.method, "inputs": existing.inputs,
                 "plan_id": str(existing.plan_id) if existing.plan_id else None}
                if existing is not None else None
            ),
        }  # fmt: skip
        conn.execute(
            UPSERT_TARGET,
            {"u": user_id, "day": today, "kcal": p["kcal"], "protein": p["protein_g"],
             "carbs": p["carbs_g"], "fat": p["fat_g"], "method": "manual",
             "inputs": json.dumps(p["inputs"]), "plan_id": p.get("plan_id")},
        )  # fmt: skip
    elif row.kind == "swap_exercise":
        replacement = _exercise_id(conn, p["replacement_exercise_slug"])
        s = swap.swap_exercise(conn, user_id, tier, uuid.UUID(p["plan_exercise_id"]),
                               "preference", replacement, now)  # fmt: skip
        previous = {"rows": s.previous}
    elif row.kind == "adjust_sets":
        e = edits.adjust_sets(conn, user_id, uuid.UUID(p["plan_exercise_id"]),
                              int(p["sets_delta"]), now, dry_run=False)  # fmt: skip
        previous = e.previous
    elif row.kind == "move_session":
        e = edits.move_session(conn, user_id, int(p["from_day"]), int(p["to_day"]), now,
                               dry_run=False)  # fmt: skip
        previous = e.previous
    else:  # deload_week
        previous = edits.deload_week(conn, user_id, now, dry_run=False).previous
    conn.execute(DECIDE, {"u": user_id, "id": row.id, "status": "accepted", "at": now,
                          "prev": json.dumps(previous)})  # fmt: skip
    return out(conn.execute(ONE, {"u": user_id, "id": row.id}).one())


def decline(
    conn: Connection, user_id: uuid.UUID, proposal_id: uuid.UUID, now: datetime
) -> dict[str, Any]:
    row = _pending(conn, user_id, proposal_id, now)
    conn.execute(DECIDE, {"u": user_id, "id": row.id, "status": "declined", "at": now,
                          "prev": None})  # fmt: skip
    return out(conn.execute(ONE, {"u": user_id, "id": row.id}).one())


def undo(
    conn: Connection, user_id: uuid.UUID, proposal_id: uuid.UUID, now: datetime
) -> dict[str, Any]:
    row = conn.execute(ONE, {"u": user_id, "id": proposal_id}).one_or_none()
    if row is None:
        raise ApiError("NOT_FOUND", details={"proposal_id": str(proposal_id)})
    if row.status != "accepted" or row.decided_at is None:
        raise ApiError("UNDO_NOT_AVAILABLE", details={"reason": row.status})
    if now > row.decided_at + UNDO_DAYS:
        raise ApiError("UNDO_NOT_AVAILABLE", details={"reason": "expired"})
    prev = row.previous or {}
    if row.kind == "target_change":
        day = date.fromisoformat(prev["effective_from"])
        old = prev.get("replaced")
        if old is None:
            conn.execute(DELETE_TARGET, {"u": user_id, "d": day})
        else:
            conn.execute(
                UPSERT_TARGET,
                {"u": user_id, "day": day, "kcal": old["kcal"], "protein": old["protein_g"],
                 "carbs": old["carbs_g"], "fat": old["fat_g"], "method": old["method"],
                 "inputs": json.dumps(old["inputs"]), "plan_id": old["plan_id"]},
            )  # fmt: skip
    else:
        if row.plan_id is None or active_plan_id(conn, user_id) != row.plan_id:
            raise ApiError("UNDO_NOT_AVAILABLE", details={"reason": "plan_changed"})
        edits.restore(conn, user_id, row.kind, row.plan_id, prev)
    conn.execute(DECIDE, {"u": user_id, "id": row.id, "status": "undone", "at": row.decided_at,
                          "prev": json.dumps(prev)})  # fmt: skip
    return out(conn.execute(ONE, {"u": user_id, "id": row.id}).one())
