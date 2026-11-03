"""
app/identity/account.py
=======================

WHY THIS FILE EXISTS
--------------------
`GET /me` is the app's single bootstrap call (prd/02 §5.2): who the user is, what they're
entitled to, how much of today's allowance is left, their consents and any safety pause. This
module builds it and handles the account changes the user can make on their own.

HOW IT WORKS
------------
- **The view** reads only primary keys and the small per-user indexes, in the request's
  transaction (scoped by row-level security).
- **Usage:** each daily feature's counter for today in the user's **quota** time zone, the free
  limit (`null` for Pro: fair use is enforced but not advertised, prd/00 §5), and when the
  day resets.
- **PATCH** uses optimistic concurrency (prd/01 §15.6): a stale `row_version` gets
  `409 VERSION_CONFLICT` with the server's copy. A new time zone shows dates at once, but the
  quota day follows only if it hasn't moved in the last 24 hours, so switching zones back and
  forth can't mint a fresh day of free messages (prd/01 §2.4).
- **Consents** are append-only. Withdrawing body photos or training images deletes that data,
  so it needs `confirm_delete` (`409 CONFIRMATION_REQUIRED` otherwise) and then runs as a job.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.config import settings
from app.core.problems import ApiError
from app.core.uuid7 import new_id
from app.db.queries import identity as identity_q
from app.db.queries import training as training_q

DAILY_FEATURES = ("coach_message", "ai_food_scan")
OPTIONAL_CONSENTS = (
    "health_data",
    "body_photos_store",
    "images_train",
    "ads_personalised",
    "analytics",
    "push_coach",
    "push_reminders",
    "push_marketing",
)
DATA_BEARING_CONSENTS = ("body_photos_store", "images_train")
QUOTA_ZONE_HOLD = timedelta(hours=24)

USER_ROW = text("""
    SELECT id, email, email_verified_at, display_name, birth_date, sex, height_cm, timezone,
           quota_timezone, quota_tz_changed_at, locale, unit_system, ai_food_fallback,
           created_at, row_version
      FROM identity.app_user WHERE id = :u
    """)


def legal_version(purpose: str) -> str | None:
    """The document a grant must name, for the purposes that have one."""
    return {
        "health_data": settings.legal_health_data,
        "body_photos_store": settings.legal_body_photos_store,
        "images_train": settings.legal_images_train,
    }.get(purpose)


def _user_json(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "email": row.email,
        "email_verified": row.email_verified_at is not None,
        "display_name": row.display_name,
        "birth_date": row.birth_date.isoformat(),
        "sex": row.sex,
        "height_cm": float(row.height_cm) if row.height_cm is not None else None,
        "timezone": row.timezone,
        "locale": row.locale,
        "unit_system": row.unit_system,
        "ai_food_fallback": row.ai_food_fallback,
        "created_at": row.created_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "row_version": row.row_version,
    }


def _usage(
    conn: Connection, user_id: uuid.UUID, tier: str, quota_zone: str, now: datetime
) -> list[dict[str, Any]]:
    zone = ZoneInfo(quota_zone)
    today = now.astimezone(zone).date()
    resets_at = datetime.combine(today + timedelta(days=1), time(), zone).astimezone(UTC)
    limits: dict[str, int] = dict(
        conn.execute(
            text("""SELECT feature, limit_value FROM billing.plan_limit
                                       WHERE tier = :t AND period = 'day'"""),
            {"t": tier},
        ).all()
    )
    counters = {
        row.feature: row
        for row in conn.execute(
            text("""
        SELECT feature, used, bonus FROM billing.usage_counter
         WHERE user_id = :u AND period_start = :d"""),
            {"u": user_id, "d": today},
        )
    }
    ads = counters.get("rewarded_bonus")
    ads_left = (
        max(limits.get("rewarded_bonus", 0) - (ads.used if ads else 0), 0)
        if tier == "free"
        else None
    )
    usage = []
    for feature in DAILY_FEATURES:
        counter = counters.get(feature)
        usage.append(
            {
                "feature": feature,
                "period": "day",
                "used": counter.used if counter else 0,
                "limit": limits.get(feature) if tier == "free" else None,
                "bonus": counter.bonus if counter else 0,
                "bonus_remaining_today": ads_left,
                "resets_at": resets_at.isoformat().replace("+00:00", "Z"),
            }
        )
    return usage


def me(conn: Connection, user_id: uuid.UUID, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    user = conn.execute(USER_ROW, {"u": user_id}).one()
    ent = conn.execute(
        text("""SELECT tier, status, source, expires_at, will_renew
                               FROM billing.entitlement WHERE user_id = :u"""),
        {"u": user_id},
    ).one_or_none()
    tier = ent.tier if ent else "free"
    profile = conn.execute(
        text("""SELECT onboarding_completed_at, safety_restrictions
                                   FROM coach.profile WHERE user_id = :u"""),
        {"u": user_id},
    ).one_or_none()
    paused = conn.execute(
        text("""SELECT EXISTS (SELECT 1 FROM coach.safety_event
        WHERE user_id = :u AND action = 'coaching_paused' AND resolved_at IS NULL)"""),
        {"u": user_id},
    ).scalar_one()
    granted = identity_q.consents(conn, user_id)
    return {
        "user": _user_json(user),
        "entitlement": {
            "tier": tier,
            "status": ent.status if ent else "none",
            "source": ent.source if ent else None,
            "expires_at": ent.expires_at.isoformat() if ent and ent.expires_at else None,
            "will_renew": ent.will_renew if ent else None,
        },
        "usage": _usage(conn, user_id, tier, user.quota_timezone, now),
        "onboarding": {
            "completed": bool(profile and profile.onboarding_completed_at),
            "has_active_plan": training_q.active_plan(conn, user_id) is not None,
        },
        "consents": {p: granted.get(p, False) for p in OPTIONAL_CONSENTS},
        "safety": {
            "coaching_paused": paused,
            "restrictions": list(profile.safety_restrictions) if profile else [],
        },
        "server_time": now.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }


def patch_me(
    conn: Connection,
    user_id: uuid.UUID,
    changes: dict[str, Any],
    row_version: int,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(UTC)
    current = conn.execute(USER_ROW, {"u": user_id}).one()
    if current.row_version != row_version:
        raise ApiError(
            "VERSION_CONFLICT",
            details={"current": _user_json(current)},
            message="This was updated on another device.",
        )
    values = dict(changes)
    if "timezone" in values and values["timezone"] != current.timezone:
        moved = current.quota_tz_changed_at
        if moved is None or now - moved >= QUOTA_ZONE_HOLD:
            values["quota_timezone"] = values["timezone"]
            values["quota_tz_changed_at"] = now
    if not values:
        return
    assignments = ", ".join(f"{column} = :{column}" for column in values)
    updated = conn.execute(
        text(f"""
        UPDATE identity.app_user SET {assignments}, row_version = row_version + 1
         WHERE id = :u AND row_version = :v"""),
        {**values, "u": user_id, "v": row_version},
    )
    if updated.rowcount != 1:  # another writer committed in between
        latest = conn.execute(USER_ROW, {"u": user_id}).one()
        raise ApiError("VERSION_CONFLICT", details={"current": _user_json(latest)})


def put_device(
    conn: Connection, user_id: uuid.UUID, device_id: uuid.UUID, fields: dict[str, Any]
) -> None:
    token = fields.get("push_token")
    if token:
        conn.execute(text("SELECT identity.release_push_token(:t, :u)"), {"t": token, "u": user_id})
    conn.execute(
        text("""
        INSERT INTO identity.device (user_id, id, platform, model, os_version, app_version,
                                     push_token, push_token_updated_at, has_lidar,
                                     has_arcore_depth, last_seen_at)
        VALUES (:u, :id, :platform, :model, :os_version, :app_version, :push_token,
                CASE WHEN CAST(:push_token AS text) IS NOT NULL THEN now() END, :has_lidar,
                :has_arcore_depth,
                now())
        ON CONFLICT (user_id, id) DO UPDATE SET
          platform = EXCLUDED.platform, model = EXCLUDED.model,
          os_version = EXCLUDED.os_version, app_version = EXCLUDED.app_version,
          push_token = EXCLUDED.push_token,
          push_token_updated_at = CASE WHEN identity.device.push_token
                                        IS DISTINCT FROM EXCLUDED.push_token
                                       THEN now() ELSE identity.device.push_token_updated_at END,
          has_lidar = EXCLUDED.has_lidar, has_arcore_depth = EXCLUDED.has_arcore_depth,
          last_seen_at = now()
        """),
        {"u": user_id, "id": device_id, **fields},
    )


def consents_detail(conn: Connection, user_id: uuid.UUID) -> dict[str, Any]:
    rows = conn.execute(identity_q.Q24_CONSENTS, {"user_id": user_id}).all()
    latest = {r.purpose: r for r in rows}
    return {
        p: {
            "granted": latest[p].granted if p in latest else False,
            "document_version": latest[p].document_version if p in latest else None,
        }
        for p in ("terms", "privacy", *OPTIONAL_CONSENTS)
    }


def put_consent(
    conn: Connection,
    user_id: uuid.UUID,
    purpose: str,
    granted: bool,
    document_version: str,
    confirm_delete: bool,
) -> None:
    if purpose not in OPTIONAL_CONSENTS:
        raise ApiError("NOT_FOUND")
    required = legal_version(purpose)
    if granted and required is not None and document_version != required:
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "document_version", "issue": f"agree to {required}"}]},
        )
    was_granted = identity_q.consents(conn, user_id).get(purpose, False)
    if not granted and was_granted and purpose in DATA_BEARING_CONSENTS and not confirm_delete:
        raise ApiError(
            "CONFIRMATION_REQUIRED",
            details={"confirm_field": "confirm_delete"},
            message="Withdrawing this deletes the matching data. Confirm to continue.",
        )
    conn.execute(
        text("""
        INSERT INTO identity.consent_event (user_id, id, purpose, document_version, granted,
                                            source)
        VALUES (:u, :id, :p, :v, :g, 'settings')
        """),
        {"u": user_id, "id": new_id(), "p": purpose, "v": document_version, "g": granted},
    )
    if not granted and was_granted and purpose in DATA_BEARING_CONSENTS:
        conn.execute(
            text("""
            INSERT INTO ops.job (id, kind, payload, dedupe_key)
            VALUES (:id, 'delete_consented_data', CAST(:payload AS jsonb), :dedupe)
            ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL
                                       AND status IN ('queued','running') DO NOTHING
            """),
            {
                "id": new_id(),
                "dedupe": f"delete_consented_data:{purpose}:{user_id}",
                "payload": f'{{"user_id": "{user_id}", "purpose": "{purpose}"}}',
            },
        )
