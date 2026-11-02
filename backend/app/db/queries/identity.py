"""
app/db/queries/identity.py
==========================

WHY THIS FILE EXISTS
--------------------
Signing in and refreshing a session happen before the API knows who the user is, while every
identity row sits behind row-level security. These queries bridge that gap with the
`SECURITY DEFINER` lookups (prd/01 Resolved questions), which return only a user id. After
the lookup, everything runs under the user's own policies.

HOW IT WORKS
------------
- **Q8, login by email** (`ux_app_user__email`, citext): resolve the id, scope the
  transaction to it, then read the row the password check needs.
- **Q9, refresh-token rotation** (`ux_refresh_token__hash`): one atomic `UPDATE` marks the
  token used, and only a live token (unused, unrevoked, unexpired) matches (prd/01 §3.5).
  If nothing matches but the hash exists and was already used, an old token has come back.
  That's the sign of a stolen token, so the whole family is revoked.
- **Q24, current consent state** (`ix_consent_event__user_purpose_time`): the latest event
  per purpose, via `DISTINCT ON`. Consent history is append-only, so withdrawing inserts a
  `granted = false` row. A purpose with no event is "not granted".
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, text

from app.db.rls import set_request_user

USER_ID_FOR_EMAIL = text("SELECT identity.user_id_for_email(:email)")
USER_ID_FOR_REFRESH_TOKEN = text("SELECT identity.user_id_for_refresh_token(:token_hash)")

# Q8 (prd/01 §12.2), after the id lookup.
Q8_LOGIN_ROW = text("""
    SELECT id, password_hash, status, failed_login_count, locked_until
      FROM identity.app_user WHERE id = :user_id
    """)

# Q9 (prd/01 §3.5).
Q9_ROTATE_REFRESH_TOKEN = text("""
    UPDATE identity.refresh_token SET used_at = now()
     WHERE user_id = :user_id AND token_hash = :token_hash
       AND used_at IS NULL AND revoked_at IS NULL AND expires_at > now()
    RETURNING family_id
    """)

TOKEN_STATE = text("""
    SELECT family_id, used_at IS NOT NULL AS was_used FROM identity.refresh_token
     WHERE user_id = :user_id AND token_hash = :token_hash
    """)

REVOKE_FAMILY = text("""
    UPDATE identity.refresh_token SET revoked_at = now()
     WHERE user_id = :user_id AND family_id = :family_id AND revoked_at IS NULL
    """)


@dataclass(frozen=True)
class LoginRow:
    id: uuid.UUID
    password_hash: str | None
    status: str
    failed_login_count: int
    locked_until: datetime | None


class RotationOutcome(enum.Enum):
    ROTATED = "rotated"  # the caller issues the next token in the same family
    REUSED = "reused"  # an already-used token came back: its family is now revoked
    INVALID = "invalid"  # unknown, expired or revoked: sign in again


@dataclass(frozen=True)
class Rotation:
    outcome: RotationOutcome
    user_id: uuid.UUID | None = None
    family_id: uuid.UUID | None = None


def login_row(conn: Connection, email: str) -> LoginRow | None:
    """Q8: the row a password check needs, with the transaction scoped to that user."""
    user_id = conn.execute(USER_ID_FOR_EMAIL, {"email": email}).scalar()
    if user_id is None:
        return None
    set_request_user(conn, user_id)
    row = conn.execute(Q8_LOGIN_ROW, {"user_id": user_id}).one()
    return LoginRow(*row)


def rotate_refresh_token(conn: Connection, token_hash: bytes) -> Rotation:
    """Q9: use a refresh token once; detect and contain reuse."""
    user_id = conn.execute(USER_ID_FOR_REFRESH_TOKEN, {"token_hash": token_hash}).scalar()
    if user_id is None:
        return Rotation(RotationOutcome.INVALID)
    set_request_user(conn, user_id)
    params = {"user_id": user_id, "token_hash": token_hash}
    family_id = conn.execute(Q9_ROTATE_REFRESH_TOKEN, params).scalar()
    if family_id is not None:
        return Rotation(RotationOutcome.ROTATED, user_id, family_id)
    family_id, was_used = conn.execute(TOKEN_STATE, params).one()
    if was_used:
        conn.execute(REVOKE_FAMILY, {"user_id": user_id, "family_id": family_id})
        return Rotation(RotationOutcome.REUSED, user_id, family_id)
    return Rotation(RotationOutcome.INVALID, user_id, family_id)


# Q24 (prd/01 §3.7, §12.2).
Q24_CONSENTS = text("""
    SELECT DISTINCT ON (purpose) purpose, granted, document_version, created_at
      FROM identity.consent_event
     WHERE user_id = :user_id
     ORDER BY purpose, created_at DESC
    """)


def consents(conn: Connection, user_id: uuid.UUID) -> dict[str, bool]:
    """Q24: purpose -> whether the latest decision grants it."""
    return {row.purpose: row.granted for row in conn.execute(Q24_CONSENTS, {"user_id": user_id})}
