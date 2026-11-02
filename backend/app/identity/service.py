"""
app/identity/service.py
=======================

WHY THIS FILE EXISTS
--------------------
Signing up, signing in and keeping a session alive (prd/02 §4.3-§4.4, §4.7). The HTTP layer
(`app/api/v1/auth.py`) only parses requests and shapes responses; every rule lives here.

HOW IT WORKS
------------
- **Rate limits first** (prd/02 §4.3, §8), counted in `ops.rate_limit` so they hold across every
  API instance: login 20 per 10 minutes per IP and 5 per 15 minutes per email, signup 5 per
  hour per IP, reset and resend 3 per hour per email (dropped silently). The email bucket is
  keyed by `sha256(lowercase email)` and exists whether or not the account does, so a locked
  real account and a missing one look the same: `429 TOO_MANY_ATTEMPTS`.
- **The expiring lockout** (F1): 5 consecutive failures lock the account for 1 minute, and each
  further failure doubles it (2, 4, 8 ...), up to 60. A success or a password reset clears it.
  A failed attempt's count is committed **before** the `401` is raised, or the rollback would
  undo it.
- **Sessions:** a login opens a refresh-token family. Refreshing uses a token once (Q9); an
  already-used token coming back revokes the family (`REFRESH_TOKEN_REUSED`), and a family
  ends 180 days after its first login.
- **Emails** (verification, reset) are queued as jobs carrying only the user id. The worker
  creates the one-time token when it sends, so no plaintext token is ever stored.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.core.problems import ApiError
from app.core.uuid7 import new_id
from app.db.queries import ops
from app.db.queries.identity import RotationOutcome, login_row, rotate_refresh_token
from app.db.rls import set_request_user
from app.db.session import Database
from app.identity import oauth, passwords, tokens

ADULT_AGE = 18
LOCK_AFTER_FAILURES = 5
MAX_LOCK = timedelta(minutes=60)
REQUIRED_CONSENTS = ("terms", "privacy", "health_data")
IMPERIAL_REGIONS = frozenset({"US"})


@dataclass(frozen=True)
class Limit:
    hits: int
    window: timedelta


LOGIN_PER_IP = Limit(20, timedelta(minutes=10))
LOGIN_PER_EMAIL = Limit(5, timedelta(minutes=15))
SIGNUP_PER_IP = Limit(5, timedelta(hours=1))
EMAIL_SEND_PER_EMAIL = Limit(3, timedelta(hours=1))


@dataclass(frozen=True)
class DeviceInfo:
    id: uuid.UUID
    platform: str
    app_version: str
    model: str | None = None
    os_version: str | None = None
    has_lidar: bool = False
    has_arcore_depth: bool = False


@dataclass(frozen=True)
class Session:
    user_id: uuid.UUID
    family_id: uuid.UUID
    access_token: str
    access_expires_at: datetime
    refresh_token: str


# ---- small helpers ----


def email_bucket(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


def unit_system_for(locale: str) -> str:
    region = (
        locale.replace("_", "-").split("-")[1].upper() if "-" in locale.replace("_", "-") else ""
    )
    return "imperial" if region in IMPERIAL_REGIONS else "metric"


def age_on(birth_date: date, today: date) -> int:
    return (
        today.year
        - birth_date.year
        - ((today.month, today.day) < (birth_date.month, birth_date.day))
    )


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ApiError(
            "VALIDATION_ERROR",
            details={"fields": [{"field": "timezone", "issue": "not an IANA time zone"}]},
        ) from None


def _limited(db: Database, bucket: str, limit: Limit, now: datetime) -> int | None:
    """Count one hit; the seconds until the window resets when the limit is passed."""
    with db.transaction() as conn:
        hits = ops.hit_rate_limit(conn, bucket, now, limit.window)
    if hits <= limit.hits:
        return None
    seconds = int(limit.window.total_seconds())
    return seconds - int(now.timestamp()) % seconds


def _too_many(retry_after: int) -> ApiError:
    return ApiError(
        "TOO_MANY_ATTEMPTS",
        headers={"Retry-After": str(max(retry_after, 1))},
        message="Too many attempts. Please wait and try again.",
    )


def _lock_for(failures: int) -> timedelta | None:
    if failures < LOCK_AFTER_FAILURES:
        return None
    return min(timedelta(minutes=2 ** (failures - LOCK_AFTER_FAILURES)), MAX_LOCK)


def upsert_device(conn: Connection, user_id: uuid.UUID, device: DeviceInfo) -> None:
    conn.execute(
        text("""
        INSERT INTO identity.device (user_id, id, platform, model, os_version, app_version,
                                     has_lidar, has_arcore_depth, last_seen_at)
        VALUES (:u, :id, :platform, :model, :os, :app, :lidar, :arcore, now())
        ON CONFLICT (user_id, id) DO UPDATE SET
          platform = EXCLUDED.platform, model = EXCLUDED.model, os_version = EXCLUDED.os_version,
          app_version = EXCLUDED.app_version, has_lidar = EXCLUDED.has_lidar,
          has_arcore_depth = EXCLUDED.has_arcore_depth, last_seen_at = now()
        """),
        {
            "u": user_id,
            "id": device.id,
            "platform": device.platform,
            "model": device.model,
            "os": device.os_version,
            "app": device.app_version,
            "lidar": device.has_lidar,
            "arcore": device.has_arcore_depth,
        },
    )


def _open_family(
    conn: Connection,
    user_id: uuid.UUID,
    device_id: uuid.UUID | None,
    family_id: uuid.UUID | None = None,
    family_started: datetime | None = None,
) -> Session:
    family_id = family_id or new_id()
    now = datetime.now(UTC)
    refresh, refresh_hash = tokens.new_opaque_token()
    expires = now + tokens.REFRESH_TTL
    if family_started is not None:
        expires = min(expires, family_started + tokens.FAMILY_MAX_AGE)
    conn.execute(
        text("""
        INSERT INTO identity.refresh_token (user_id, id, family_id, token_hash, device_id,
                                            expires_at)
        VALUES (:u, :id, :f, :h, :d, :exp)
        """),
        {
            "u": user_id,
            "id": new_id(),
            "f": family_id,
            "h": refresh_hash,
            "d": device_id,
            "exp": expires,
        },
    )
    access, access_expires = tokens.issue_access_token(user_id, family_id, now)
    return Session(user_id, family_id, access, access_expires, refresh)


def enqueue_email(conn: Connection, user_id: uuid.UUID, kind: str) -> None:
    """Queue `kind` ('send_verify_email', 'send_password_reset') once while it's pending."""
    conn.execute(
        text("""
        INSERT INTO ops.job (id, kind, payload, dedupe_key)
        VALUES (:id, :kind, CAST(:payload AS jsonb), :dedupe)
        ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued','running')
        DO NOTHING
        """),
        {
            "id": new_id(),
            "kind": kind,
            "payload": f'{{"user_id": "{user_id}"}}',
            "dedupe": f"{kind}:{user_id}",
        },
    )


def issue_one_time_token(conn: Connection, user_id: uuid.UUID, purpose: str, ttl: timedelta) -> str:
    """Create a one-time token; the email job (or reauth) hands the raw value to the user."""
    token, token_hash = tokens.new_opaque_token()
    conn.execute(
        text("""
        INSERT INTO identity.one_time_token (user_id, id, purpose, token_hash, expires_at)
        VALUES (:u, :id, :p, :h, now() + :ttl)
        """),
        {"u": user_id, "id": new_id(), "p": purpose, "h": token_hash, "ttl": ttl},
    )
    return token


def _use_one_time_token(conn: Connection, token: str, purpose: str) -> uuid.UUID | None:
    """Mark a live token used; its user id, with the transaction scoped to that user."""
    token_hash = tokens.hash_token(token)
    user_id = conn.execute(
        text("SELECT identity.user_id_for_one_time_token(:h)"), {"h": token_hash}
    ).scalar()
    if user_id is None:
        return None
    set_request_user(conn, user_id)
    used = conn.execute(
        text("""
        UPDATE identity.one_time_token SET used_at = now()
         WHERE user_id = :u AND token_hash = :h AND purpose = :p
           AND used_at IS NULL AND expires_at > now()
        """),
        {"u": user_id, "h": token_hash, "p": purpose},
    ).rowcount
    return user_id if used == 1 else None


def _revoke_families(
    conn: Connection, user_id: uuid.UUID, family_id: uuid.UUID | None = None
) -> None:
    conn.execute(
        text("""
        UPDATE identity.refresh_token SET revoked_at = now()
         WHERE user_id = :u AND revoked_at IS NULL
           AND (CAST(:f AS uuid) IS NULL OR family_id = CAST(:f AS uuid))
        """),
        {"u": user_id, "f": family_id},
    )


def _invalid_field(field: str, issue: str) -> ApiError:
    return ApiError("VALIDATION_ERROR", details={"fields": [{"field": field, "issue": issue}]})


# ---- sign-up ----


def current_legal() -> dict[str, str]:
    return {
        "terms": settings.legal_terms,
        "privacy": settings.legal_privacy,
        "health_data": settings.legal_health_data,
    }


def check_new_account(
    consents: dict[str, str] | None, birth_date: date | None, timezone: str, now: datetime
) -> None:
    """The rules every new account passes, whichever way it signs up (prd/02 §4.4, §4.5)."""
    current = current_legal()
    fields = [
        {"field": f"consents.{p}", "issue": f"agree to {current[p]}"}
        for p in REQUIRED_CONSENTS
        if (consents or {}).get(p) != current[p]
    ]
    if birth_date is None:
        fields.append({"field": "birth_date", "issue": "required for a new account"})
    if fields:
        raise ApiError("VALIDATION_ERROR", details={"fields": fields})
    assert birth_date is not None
    today = now.astimezone(_zone(timezone)).date()
    if age_on(birth_date, today) < ADULT_AGE:
        # Nothing is stored for someone under 18, not even the email (D3).
        raise ApiError("AGE_RESTRICTED", message="Carefity is for adults 18 and over.")


def create_account(
    conn: Connection,
    *,
    user_id: uuid.UUID,
    email: str,
    password_hash: str | None,
    display_name: str,
    birth_date: date,
    timezone: str,
    locale: str,
    device: DeviceInfo,
    email_verified: bool,
) -> Session:
    """Everything a new account starts with, in the caller's transaction (scoped to user_id)."""
    conn.execute(
        text("""
        INSERT INTO identity.app_user (id, email, email_verified_at, password_hash, display_name,
                                       birth_date, timezone, quota_timezone, locale, unit_system)
        VALUES (:id, :email, CASE WHEN :verified THEN now() END, :hash, :name, :birth, :tz,
                :tz, :locale, :units)
        """),
        {
            "id": user_id,
            "email": email.strip(),
            "verified": email_verified,
            "hash": password_hash,
            "name": display_name,
            "birth": birth_date,
            "tz": timezone,
            "locale": locale,
            "units": unit_system_for(locale),
        },
    )
    upsert_device(conn, user_id, device)
    for purpose, version in current_legal().items():
        conn.execute(
            text("""
            INSERT INTO identity.consent_event (user_id, id, purpose, document_version, granted,
                                                source)
            VALUES (:u, :id, :p, :v, true, 'onboarding')
            """),
            {"u": user_id, "id": new_id(), "p": purpose, "v": version},
        )
    conn.execute(text("INSERT INTO billing.entitlement (user_id) VALUES (:u)"), {"u": user_id})
    conn.execute(
        text("INSERT INTO ops.notification_preference (user_id) VALUES (:u)"), {"u": user_id}
    )
    if not email_verified:
        enqueue_email(conn, user_id, "send_verify_email")
    return _open_family(conn, user_id, device.id)


def email_taken(exc: IntegrityError) -> bool:
    return "ux_app_user__email" in str(exc.orig)


def register(
    db: Database,
    *,
    email: str,
    password: str,
    display_name: str,
    birth_date: date,
    timezone: str,
    locale: str,
    consents: dict[str, str],
    device: DeviceInfo,
    ip: str,
    now: datetime | None = None,
) -> Session:
    now = now or datetime.now(UTC)
    if (wait := _limited(db, f"register:ip:{ip}", SIGNUP_PER_IP, now)) is not None:
        raise ApiError("RATE_LIMITED", headers={"Retry-After": str(wait)})
    if failed := passwords.rules_failed(password):
        raise ApiError(
            "WEAK_PASSWORD",
            details={"rules_failed": failed},
            message="Choose a longer or less common password.",
        )
    check_new_account(consents, birth_date, timezone, now)
    user_id = new_id()
    password_hash = passwords.hash_password(password)
    try:
        with db.transaction(user_id) as conn:
            return create_account(
                conn,
                user_id=user_id,
                email=email,
                password_hash=password_hash,
                display_name=display_name,
                birth_date=birth_date,
                timezone=timezone,
                locale=locale,
                device=device,
                email_verified=False,
            )
    except IntegrityError as exc:
        if email_taken(exc):
            raise ApiError(
                "EMAIL_TAKEN", message="An account with this email already exists."
            ) from None
        raise


# ---- sign-in ----


def login(
    db: Database,
    *,
    email: str,
    password: str,
    device: DeviceInfo,
    ip: str,
    now: datetime | None = None,
) -> Session:
    now = now or datetime.now(UTC)
    for bucket, limit in (
        (f"login:ip:{ip}", LOGIN_PER_IP),
        (f"login:email:{email_bucket(email)}", LOGIN_PER_EMAIL),
    ):
        if (wait := _limited(db, bucket, limit, now)) is not None:
            passwords.verify(None, password)  # the same cost as a real attempt
            raise _too_many(wait)

    outcome: ApiError | Session
    with db.transaction() as conn:
        row = login_row(conn, email)
        if row is None:
            passwords.verify(None, password)
            outcome = ApiError("INVALID_CREDENTIALS", message="Wrong email or password.")
        elif row.locked_until is not None and row.locked_until > now:
            passwords.verify(None, password)
            outcome = _too_many(int((row.locked_until - now).total_seconds()) + 1)
        elif not passwords.verify(row.password_hash, password):
            failures = row.failed_login_count + 1
            lock = _lock_for(failures)
            conn.execute(
                text("""
                UPDATE identity.app_user SET failed_login_count = :n, locked_until = :until
                 WHERE id = :u"""),
                {"n": min(failures, 1000), "u": row.id, "until": now + lock if lock else None},
            )
            outcome = ApiError("INVALID_CREDENTIALS", message="Wrong email or password.")
        elif row.status == "deletion_pending":
            outcome = ApiError("ACCOUNT_DELETION_PENDING")
        else:
            new_hash = (
                passwords.hash_password(password)
                if row.password_hash and passwords.needs_rehash(row.password_hash)
                else row.password_hash
            )
            conn.execute(
                text("""
                UPDATE identity.app_user SET failed_login_count = 0, locked_until = NULL,
                       password_hash = :h WHERE id = :u"""),
                {"u": row.id, "h": new_hash},
            )
            upsert_device(conn, row.id, device)
            outcome = _open_family(conn, row.id, device.id)
    # Raised only now, after the commit, so a failure's count is kept.
    if isinstance(outcome, ApiError):
        raise outcome
    return outcome


def refresh(db: Database, *, refresh_token: str, device_id: uuid.UUID | None) -> Session:
    outcome: ApiError | Session
    with db.transaction() as conn:
        rotation = rotate_refresh_token(conn, tokens.hash_token(refresh_token))
        if rotation.outcome is RotationOutcome.REUSED:
            outcome = ApiError(
                "REFRESH_TOKEN_REUSED",
                message="You were signed out for security. Please sign in again.",
            )
        elif rotation.outcome is RotationOutcome.INVALID:
            outcome = ApiError("REFRESH_TOKEN_INVALID", message="Please sign in again.")
        else:
            assert rotation.user_id and rotation.family_id
            started = conn.execute(
                text("""
                SELECT min(issued_at) FROM identity.refresh_token
                 WHERE user_id = :u AND family_id = :f"""),
                {"u": rotation.user_id, "f": rotation.family_id},
            ).scalar()
            if started is not None and started + tokens.FAMILY_MAX_AGE <= datetime.now(UTC):
                _revoke_families(conn, rotation.user_id, rotation.family_id)
                outcome = ApiError("REFRESH_TOKEN_INVALID", message="Please sign in again.")
            else:
                owned = conn.execute(
                    text("""SELECT 1 FROM identity.device
                    WHERE user_id = :u AND id = :d"""),
                    {"u": rotation.user_id, "d": device_id},
                ).scalar()
                outcome = _open_family(
                    conn,
                    rotation.user_id,
                    device_id if owned else None,
                    rotation.family_id,
                    started,
                )
    if isinstance(outcome, ApiError):
        raise outcome
    return outcome


def logout(db: Database, user_id: uuid.UUID, family_id: uuid.UUID) -> None:
    with db.transaction(user_id) as conn:
        _revoke_families(conn, user_id, family_id)


def logout_all(db: Database, user_id: uuid.UUID) -> None:
    with db.transaction(user_id) as conn:
        _revoke_families(conn, user_id)


# ---- passwords and email ----


def forgot_password(db: Database, email: str, now: datetime | None = None) -> None:
    """Always succeeds from the caller's view; queues a reset email when allowed."""
    now = now or datetime.now(UTC)
    if _limited(db, f"reset:email:{email_bucket(email)}", EMAIL_SEND_PER_EMAIL, now) is not None:
        return
    with db.transaction() as conn:
        user_id = conn.execute(text("SELECT identity.user_id_for_email(:e)"), {"e": email}).scalar()
        if user_id is not None:
            set_request_user(conn, user_id)
            enqueue_email(conn, user_id, "send_password_reset")


def reset_password(db: Database, token: str, new_password: str) -> None:
    if failed := passwords.rules_failed(new_password):
        raise ApiError("WEAK_PASSWORD", details={"rules_failed": failed})
    new_hash = passwords.hash_password(new_password)
    with db.transaction() as conn:
        user_id = _use_one_time_token(conn, token, "reset_password")
        if user_id is not None:
            email = conn.execute(
                text("""
                UPDATE identity.app_user SET password_hash = :h, failed_login_count = 0,
                       locked_until = NULL WHERE id = :u RETURNING email"""),
                {"h": new_hash, "u": user_id},
            ).scalar_one()
            _revoke_families(conn, user_id)
            # The reset proves the user owns the mailbox, so the failed attempts that led
            # here no longer count against signing in (prd/02 Resolved questions).
            conn.execute(
                text("""UPDATE ops.rate_limit SET hits = 0
                        WHERE bucket = :b AND window_start > now() - interval '1 day'"""),
                {"b": f"login:email:{email_bucket(email)}"},
            )
    if user_id is None:
        raise _invalid_field("token", "invalid or expired")


def verify_email(db: Database, token: str) -> None:
    with db.transaction() as conn:
        user_id = _use_one_time_token(conn, token, "verify_email")
        if user_id is not None:
            conn.execute(
                text("""UPDATE identity.app_user SET email_verified_at = now()
                                 WHERE id = :u AND email_verified_at IS NULL"""),
                {"u": user_id},
            )
    if user_id is None:
        raise _invalid_field("token", "invalid or expired")


def resend_verification(db: Database, user_id: uuid.UUID, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    with db.transaction(user_id) as conn:
        email = conn.execute(
            text("SELECT email FROM identity.app_user WHERE id = :u"), {"u": user_id}
        ).scalar_one()
    if _limited(db, f"resend:email:{email_bucket(email)}", EMAIL_SEND_PER_EMAIL, now) is None:
        with db.transaction(user_id) as conn:
            enqueue_email(conn, user_id, "send_verify_email")


# ---- re-authentication (prd/02 §4.7) ----


def reauth_with_password(db: Database, user_id: uuid.UUID, password: str) -> tuple[str, datetime]:
    with db.transaction(user_id) as conn:
        stored = conn.execute(
            text("SELECT password_hash FROM identity.app_user WHERE id = :u"), {"u": user_id}
        ).scalar()
        if not passwords.verify(stored, password):
            raise ApiError("INVALID_CREDENTIALS", message="Wrong password.")
        token = issue_one_time_token(conn, user_id, "reauth", tokens.REAUTH_TTL)
    return token, datetime.now(UTC) + tokens.REAUTH_TTL


def consume_reauth(conn: Connection, user_id: uuid.UUID, token: str | None) -> None:
    """Use the request's reauth token once, or raise `403 REAUTH_REQUIRED`."""
    if not token:
        raise ApiError("REAUTH_REQUIRED", message="Please confirm it's you.")
    used = conn.execute(
        text("""
        UPDATE identity.one_time_token SET used_at = now()
         WHERE user_id = :u AND token_hash = :h AND purpose = 'reauth'
           AND used_at IS NULL AND expires_at > now()
        """),
        {"u": user_id, "h": tokens.hash_token(token)},
    ).rowcount
    if used != 1:
        raise ApiError("REAUTH_REQUIRED", message="Please confirm it's you.")


# ---- Apple and Google sign-in (prd/02 §4.5-§4.6) ----

LINK_IDENTITY = text("""
    INSERT INTO identity.auth_identity (user_id, id, provider, provider_subject, email_at_link,
                                        provider_refresh_token_enc)
    VALUES (:u, :id, :p, :s, :e, :enc)
    """)


def oauth_sign_in(
    db: Database,
    client: oauth.OAuthClient,
    *,
    provider: oauth.Provider,
    id_token: str,
    nonce: str,
    authorization_code: str | None,
    display_name: str | None,
    birth_date: date | None,
    timezone: str,
    locale: str,
    consents: dict[str, str] | None,
    device: DeviceInfo,
    ip: str,
    now: datetime | None = None,
) -> tuple[Session, bool]:
    """Sign in with a provider; returns the session and whether an account was created.

    Three phases, so no transaction is ever held open across a call to Apple (prd/01 §15.3):
    look up, then talk to the provider, then write.
    """
    now = now or datetime.now(UTC)
    identity = client.verify(provider, id_token, nonce)

    # Phase 1: an existing link signs straight in.
    with db.transaction() as conn:
        linked = conn.execute(
            text("SELECT identity.user_id_for_provider(:p, :s)"),
            {"p": provider, "s": identity.subject},
        ).scalar()
        if linked is not None:
            set_request_user(conn, linked)
            status = conn.execute(
                text("SELECT status FROM identity.app_user WHERE id = :u"), {"u": linked}
            ).scalar_one()
            if status == "deletion_pending":
                raise ApiError("ACCOUNT_DELETION_PENDING")
            upsert_device(conn, linked, device)
            return _open_family(conn, linked, device.id), False
        existing = None
        if identity.email:
            existing = conn.execute(
                text("SELECT identity.user_id_for_email(:e)"), {"e": identity.email}
            ).scalar()
        account_verified = False
        if existing is not None:
            set_request_user(conn, existing)
            account_verified = conn.execute(
                text("""
                SELECT email_verified_at IS NOT NULL FROM identity.app_user WHERE id = :u"""),
                {"u": existing},
            ).scalar_one()

    # Linking is automatic only when both sides have verified the email (account takeover).
    if existing is not None and not (identity.email_verified and account_verified):
        raise ApiError(
            "ACCOUNT_LINK_REQUIRED",
            message="Log in with your password, then link this sign-in in Settings.",
        )
    if existing is None:
        if not identity.email:
            raise _invalid_field("email", "the provider shared no email address")
        if (wait := _limited(db, f"register:ip:{ip}", SIGNUP_PER_IP, now)) is not None:
            raise ApiError("RATE_LIMITED", headers={"Retry-After": str(wait)})
        check_new_account(consents, birth_date, timezone, now)

    # Phase 2: Apple's refresh token, which deletion must revoke later.
    encrypted = None
    if provider == "apple" and authorization_code:
        apple_token = client.apple_refresh_token(authorization_code)
        encrypted = oauth.encrypt_token(apple_token) if apple_token else None

    # Phase 3: link, or create the account with the link.
    user_id = existing or new_id()
    link = {
        "u": user_id,
        "id": new_id(),
        "p": provider,
        "s": identity.subject,
        "e": identity.email,
        "enc": encrypted,
    }
    try:
        with db.transaction(user_id) as conn:
            if existing is not None:
                conn.execute(LINK_IDENTITY, link)
                upsert_device(conn, user_id, device)
                return _open_family(conn, user_id, device.id), False
            assert birth_date is not None and identity.email
            session = create_account(
                conn,
                user_id=user_id,
                email=identity.email,
                password_hash=None,
                display_name=(display_name or "Carefity user")[:60],
                birth_date=birth_date,
                timezone=timezone,
                locale=locale,
                device=device,
                email_verified=identity.email_verified,
            )
            conn.execute(LINK_IDENTITY, link)
            return session, True
    except IntegrityError as exc:
        if email_taken(exc) or "ux_auth_identity__provider_subject" in str(exc.orig):
            # A parallel sign-in won the race; the retry finds the link or the account.
            raise ApiError("SERVICE_UNAVAILABLE", headers={"Retry-After": "1"}) from None
        raise
