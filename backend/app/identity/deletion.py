"""
app/identity/deletion.py
========================

WHY THIS FILE EXISTS
--------------------
Deleting an account must remove everything, quickly and for good (prd/01 §11.1, FR-A6, fixes
F3), and Apple requires the app to revoke its Sign in with Apple tokens when the account goes.

HOW IT WORKS
------------
1. **`request_deletion`** (the API, after a fresh re-authentication), in one short transaction:
   - marks the account `deletion_pending`, so every later request gets `410`;
   - revokes every session;
   - writes an `ops.audit_log` row;
   - queues `delete_account`.

   The job is queued with `user_id = NULL` and the id in its payload, or the cascade would
   delete the job that does the deleting.
2. **`delete_account`** (the worker):
   - Revoke the user's Apple tokens, with no transaction open. Revoking can only happen
     before the cascade removes the token, so a failure is retried. From the fifth attempt
     on, the deletion goes ahead anyway: the user's right to be deleted outweighs a
     revocation Apple can't currently accept.
   - Then, in one transaction, delete the user (every user-owned table cascades, and the
     `object_gc` triggers queue every file), anonymise their AI cost rows, and queue
     `notify_third_parties`.

   Running it twice is harmless.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import Connection, text

from app.core.uuid7 import new_id
from app.db.queries.jobs import ClaimedJob
from app.db.session import WORKER_ROLE
from app.identity import oauth
from app.worker import WorkerContext

logger = logging.getLogger(__name__)

PROCEED_WITHOUT_REVOKE_FROM_ATTEMPT = 5

ENQUEUE = text("""
    INSERT INTO ops.job (id, kind, payload, dedupe_key)
    VALUES (:id, :kind, CAST(:payload AS jsonb), :dedupe)
    ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued','running')
    DO NOTHING
    """)


def request_deletion(conn: Connection, user_id: uuid.UUID) -> dict[str, Any]:
    """Start deleting the signed-in user's account; returns the 202 body."""
    conn.execute(
        text("UPDATE identity.app_user SET status = 'deletion_pending' WHERE id = :u"),
        {"u": user_id},
    )
    conn.execute(
        text("""UPDATE identity.refresh_token SET revoked_at = now()
                         WHERE user_id = :u AND revoked_at IS NULL"""),
        {"u": user_id},
    )
    conn.execute(
        text("""
        INSERT INTO ops.audit_log (id, actor, action, target_user_id, reason)
        VALUES (:id, 'user:self', 'delete_account', :u, 'the user asked to delete their account')
        """),
        {"id": new_id(), "u": user_id},
    )
    conn.execute(
        ENQUEUE,
        {
            "id": new_id(),
            "kind": "delete_account",
            "payload": f'{{"user_id": "{user_id}"}}',
            "dedupe": f"delete_account:{user_id}",
        },
    )
    store_subscription = conn.execute(
        text("""
        SELECT tier = 'pro' AND source IN ('app_store', 'play_store')
          FROM billing.entitlement WHERE user_id = :u"""),
        {"u": user_id},
    ).scalar()
    body: dict[str, Any] = {"status": "deletion_pending", "completes_within_minutes": 15}
    if store_subscription:
        # Deleting the account doesn't cancel a store subscription; only the user can.
        body["subscription_notice"] = "cancel_in_store"
    return body


def delete_account(ctx: WorkerContext, job: ClaimedJob) -> None:
    """The `delete_account` job handler."""
    user_id = uuid.UUID(job.payload["user_id"])
    with ctx.db.transaction(role=WORKER_ROLE) as conn:
        apple_tokens = list(
            conn.execute(
                text("""
            SELECT provider_refresh_token_enc FROM identity.auth_identity
             WHERE user_id = :u AND provider = 'apple'
               AND provider_refresh_token_enc IS NOT NULL"""),
                {"u": user_id},
            ).scalars()
        )

    client: oauth.OAuthClient | None = ctx.clients.get("oauth")
    for encrypted in apple_tokens:
        revoked = client is not None and client.apple_revoke(oauth.decrypt_token(bytes(encrypted)))
        if not revoked:
            if job.attempts < PROCEED_WITHOUT_REVOKE_FROM_ATTEMPT:
                raise RuntimeError("Apple token revocation failed; will retry")
            logger.error(
                "deleting %s without revoking an Apple token (attempt %s)", user_id, job.attempts
            )

    with ctx.db.transaction(role=WORKER_ROLE) as conn:
        conn.execute(text("DELETE FROM identity.app_user WHERE id = :u"), {"u": user_id})
        conn.execute(
            text("UPDATE ops.ai_usage_event SET user_id = NULL WHERE user_id = :u"), {"u": user_id}
        )
        conn.execute(
            ENQUEUE,
            {
                "id": new_id(),
                "kind": "notify_third_parties",
                "payload": f'{{"user_id": "{user_id}"}}',
                "dedupe": f"notify_third_parties:{user_id}",
            },
        )
