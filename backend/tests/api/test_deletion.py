"""
Account deletion (M2 S4b): DELETE /me, the delete_account job, the worker loop and the file
clean-up. DB-4 (prd/14 §3) here on a heavy user; the 5-second bound on the volume seed is in
tests/db/test_explain_plans.py. prd/01 §10.1, §10.2, §11.1; prd/02 §5.2.
"""

import uuid

import httpx
import pytest
from sqlalchemy import text

from app.config import settings
from app.core.uuid7 import new_id
from app.db.queries.jobs import ClaimedJob
from app.db.session import WORKER_ROLE
from app.identity import deletion, oauth
from app.ops import object_gc
from app.worker import WorkerContext, backoff, run_once
from tests.api.conftest import wipe_users
from tests.api.test_auth import PASSWORD, _register

SCHEMAS = ("identity", "coach", "nutrition", "training", "body", "billing", "ml", "ops")


def user_owned_tables(db) -> list[str]:
    """Every table and partition with a user_id column, read from the catalogue."""
    with db.engine.connect() as conn:
        return list(
            conn.execute(
                text("""
            SELECT table_schema || '.' || table_name FROM information_schema.columns
             WHERE column_name = 'user_id' AND table_schema = ANY(:s) ORDER BY 1"""),
                {"s": list(SCHEMAS)},
            ).scalars()
        )


def rows_for(db, user_id: uuid.UUID) -> dict[str, int]:
    counts = {}
    with db.engine.connect() as conn:
        for table in user_owned_tables(db):
            n = conn.execute(
                text(f"SELECT count(*) FROM {table} WHERE user_id = :u"), {"u": user_id}
            ).scalar()
            if n:
                counts[table] = n
    return counts


def heavy_user(client, db, email: str) -> tuple[dict, uuid.UUID, set[str]]:
    """A user with rows in every user-owned table, files included; returns its file keys."""
    session = _register(client, email).json()
    user_id = uuid.UUID(session["user_id"])
    keys = {
        f"u/{user_id}/{name}"
        for name in ("front.jpg", "front_t.jpg", "inbody.jpg", "recognition.jpg", "sample.jpg")
    }
    statements = [
        "INSERT INTO identity.auth_identity (user_id, id, provider, provider_subject, "
        "provider_refresh_token_enc) VALUES (:u, gen_random_uuid(), 'apple', 'apple-' || :u, :enc)",
        "INSERT INTO identity.one_time_token (user_id, id, purpose, token_hash, expires_at) "
        "VALUES (:u, gen_random_uuid(), 'verify_email', decode(md5(CAST(:u AS text)), 'hex'), "
        "now())",
        "INSERT INTO identity.staff_role (user_id, role, granted_by) "
        "VALUES (:u, 'data_collector', 't')",
        "INSERT INTO coach.profile (user_id, goal, experience, training_days_per_week, "
        "session_minutes, training_location, activity_level) "
        "VALUES (:u, 'recomp', 'beginner', 3, 45, 'gym', 'light')",
        "INSERT INTO coach.health_screening (user_id, id, instrument, instrument_version, answers, "
        "result) VALUES (:u, gen_random_uuid(), 'parq_plus', '1', '{}', 'clear')",
        "INSERT INTO coach.injury (user_id, id, body_region, severity, source) "
        "VALUES (:u, gen_random_uuid(), 'knee', 'mild', 'settings')",
        "INSERT INTO coach.food_exclusion (user_id, id, kind, item) "
        "VALUES (:u, gen_random_uuid(), 'allergy', 'peanut')",
        "INSERT INTO coach.message (user_id, created_at, id, role, content) "
        "VALUES (:u, now(), gen_random_uuid(), 'user', 'hi')",
        "INSERT INTO coach.context_state (user_id) VALUES (:u)",
        "INSERT INTO coach.api_turn (user_id, created_at, id, epoch_no, seq, role, content) "
        "VALUES (:u, now(), gen_random_uuid(), 0, 0, 'user', '[]')",
        "INSERT INTO coach.memory_fact (user_id, id, kind, content) "
        "VALUES (:u, gen_random_uuid(), 'goal', 'Run 5k')",
        "INSERT INTO coach.safety_event (user_id, id, category, action, detector) "
        "VALUES (:u, gen_random_uuid(), 'other', 'resources_shown', 'model_flag')",
        "INSERT INTO coach.message_feedback (user_id, id, message_created_at, message_id, kind) "
        "VALUES (:u, gen_random_uuid(), now(), gen_random_uuid(), 'helpful')",
        "INSERT INTO coach.weekly_review (user_id, week_start, kind, metrics, body_text) "
        "VALUES (:u, '2026-10-26', 'template', '{}', 'x')",
        "INSERT INTO nutrition.food (id, source, owner_user_id, name, kcal, protein_g, carbs_g, "
        "fat_g, quality) VALUES (:food, 'custom', :u, 'My bowl', 400, 20, 40, 15, 'user')",
        "INSERT INTO nutrition.meal (user_id, id, occurred_at, local_date, meal_type, source) "
        "VALUES (:u, :meal, now(), current_date, 'lunch', 'search')",
        "INSERT INTO nutrition.meal_item (user_id, id, meal_id, food_id, display_name, "
        "quantity_g, kcal, protein_g, carbs_g, fat_g) "
        "VALUES (:u, gen_random_uuid(), :meal, :food, 'Bowl', 300, 400, 20, 40, 15)",
        "INSERT INTO nutrition.daily_summary (user_id, local_date) VALUES (:u, current_date)",
        "INSERT INTO nutrition.target (user_id, effective_from, kcal, protein_g, carbs_g, fat_g, "
        "method, inputs) VALUES (:u, current_date, 2000, 120, 200, 60, 'manual', '{}')",
        "INSERT INTO nutrition.user_food_recent (user_id, food_id, last_used_at) "
        "VALUES (:u, :food, now())",
        "INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source) "
        "VALUES (:u, gen_random_uuid(), now(), current_date, 80, 'manual')",
        "INSERT INTO body.trend_daily (user_id, local_date, intake_days) "
        "VALUES (:u, current_date, 3)",
        "INSERT INTO body.inbody_result (user_id, id, measured_at, local_date, source, weight_kg, "
        "source_object_key) VALUES (:u, gen_random_uuid(), now(), current_date, 'photo_extract', "
        "80, 'u/' || :u || '/inbody.jpg')",
        "INSERT INTO body.checkin (user_id, id, taken_at, local_date, sequence_no, status) "
        "VALUES (:u, :checkin, now(), current_date, 1, 'complete')",
        "INSERT INTO body.photo (user_id, id, checkin_id, view, object_key, thumb_object_key, "
        "width, height, capture_meta, nudity_score, face_redacted) VALUES (:u, gen_random_uuid(), "
        ":checkin, 'front', 'u/' || :u || '/front.jpg', 'u/' || :u || '/front_t.jpg', 1, 1, '{}', "
        "0, true)",
        "INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id, "
        "classifier_version_id, depth_source, gate_food_prob, top_k, latency_ms, image_object_key) "
        "VALUES (:u, now(), gen_random_uuid(), gen_random_uuid(), :model, 'monocular', 0.9, '[]', "
        "100, 'u/' || :u || '/recognition.jpg')",
        "INSERT INTO ml.training_sample (id, user_id, source, licence, object_key, label_key, "
        "label_status) VALUES (gen_random_uuid(), :u, 'user_contributed', 'consent', "
        "'u/' || :u || '/sample.jpg', 'food101/pizza', 'user_confirmed')",
        "INSERT INTO billing.subscription (user_id, id, provider, provider_subscription_id, "
        "product_id, billing_period, status, is_trial, started_at) VALUES (:u, gen_random_uuid(), "
        "'app_store', 'otx-' || :u, 'pro_month', 'month', 'active', false, now())",
        "INSERT INTO billing.usage_counter (user_id, feature, period_start, used) "
        "VALUES (:u, 'coach_message', current_date, 2)",
        "INSERT INTO billing.ad_reward (user_id, id, network, ssv_transaction_id, ad_unit, "
        "reward_feature, local_date) VALUES (:u, gen_random_uuid(), 'admob', 'ssv-' || :u, 'a', "
        "'coach_message', current_date)",
        "INSERT INTO ops.idempotency_key (user_id, key, request_fingerprint, status) "
        "VALUES (:u, gen_random_uuid(), '\\x00', 'done')",
        "INSERT INTO ops.notification (user_id, id, category, template_key, scheduled_for, "
        "local_date) VALUES (:u, gen_random_uuid(), 'system', 't', now(), current_date)",
        "INSERT INTO ops.prompt_impression (user_id, id, prompt_key, surface) "
        "VALUES (:u, gen_random_uuid(), 'k', 'sheet')",
        "INSERT INTO ops.sync_tombstone (user_id, entity, entity_id) "
        "VALUES (:u, 'meal', gen_random_uuid())",
        "INSERT INTO ops.ai_usage_event (created_at, id, user_id, tier, feature, model, "
        "input_tokens, output_tokens, cost_micro_usd, latency_ms, outcome) VALUES (now(), "
        "gen_random_uuid(), :u, 'free', 'coach_chat', 'm', 10, 10, 100, 1, 'ok')",
        "INSERT INTO ops.job (id, kind, payload, user_id) "
        "VALUES (gen_random_uuid(), 'weekly_review', '{}', :u)",
    ]
    with db.engine.begin() as conn:
        model = conn.execute(text("""INSERT INTO ml.model_version (id, task, version, artifact_uri,
            artifact_sha256, metrics, training_data_manifest, status)
            VALUES (gen_random_uuid(), 'food_classifier', 'del-' || gen_random_uuid(), 's3://m',
                    '\\x00', '{}', 'm', 'candidate') RETURNING id""")).scalar()
        params = {
            "u": user_id,
            "food": new_id(),
            "meal": new_id(),
            "checkin": new_id(),
            "model": model,
            "enc": oauth.encrypt_token("apple-refresh-for-" + str(user_id)),
        }
        for statement in statements:
            conn.execute(text(statement), params)
    return (
        {"Authorization": f"Bearer {session['access_token']}", "refresh": session["refresh_token"]},
        user_id,
        keys,
    )


class RecordingApple:
    def __init__(self, succeed: bool = True) -> None:
        self.succeed = succeed
        self.revoked: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.revoked.append(request.content.decode())
        return httpx.Response(200 if self.succeed else 503)


@pytest.fixture
def apple(monkeypatch) -> RecordingApple:
    from tests.api.test_oauth import apple_configured  # noqa: F401  (the same settings)

    monkeypatch.setattr(settings, "apple_team_id", "TEAM123456")
    monkeypatch.setattr(settings, "apple_key_id", "KEY1234567")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(
        settings,
        "apple_private_key",
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )
    return RecordingApple()


def _worker(db, apple: RecordingApple) -> WorkerContext:
    client = oauth.OAuthClient(httpx.Client(transport=httpx.MockTransport(apple.handler)))
    return WorkerContext(db, clients={"oauth": client})


def _request_deletion(client, headers) -> dict:
    reauth = client.post("/v1/auth/reauth", json={"password": PASSWORD}, headers=headers).json()
    response = client.delete(
        "/v1/me", headers={**headers, "X-Reauth-Token": reauth["reauth_token"]}
    )
    assert response.status_code == 202
    return response.json()


# ---- DELETE /me ----


def test_deleting_needs_a_fresh_reauth(client, api_database):
    headers, _, _ = heavy_user(client, api_database, "sam@example.com")
    response = client.delete("/v1/me", headers=headers)
    assert response.json()["error"]["code"] == "REAUTH_REQUIRED"


def test_delete_me_marks_pending_signs_out_audits_and_queues_the_job(client, api_database):
    headers, user_id, _ = heavy_user(client, api_database, "sam@example.com")
    body = _request_deletion(client, headers)
    assert body == {"status": "deletion_pending", "completes_within_minutes": 15}
    assert (
        client.get("/v1/me", headers=headers).json()["error"]["code"] == "ACCOUNT_DELETION_PENDING"
    )
    refresh = client.post("/v1/auth/refresh", json={"refresh_token": headers["refresh"]})
    assert refresh.status_code == 401
    with api_database.engine.connect() as conn:
        job = conn.execute(
            text("SELECT user_id, payload FROM ops.job WHERE kind = 'delete_account'")
        ).one()
        audit = conn.execute(
            text("SELECT action FROM ops.audit_log WHERE target_user_id = :u"), {"u": user_id}
        ).scalar()
    assert (job.user_id, job.payload) == (None, {"user_id": str(user_id)})  # outlives the user
    assert audit == "delete_account"


def test_a_store_subscriber_is_told_to_cancel_in_the_store(client, api_database):
    headers, user_id, _ = heavy_user(client, api_database, "sam@example.com")
    with api_database.engine.begin() as conn:
        conn.execute(
            text("""UPDATE billing.entitlement SET tier = 'pro', status = 'active',
                             source = 'app_store' WHERE user_id = :u"""),
            {"u": user_id},
        )
    assert _request_deletion(client, headers)["subscription_notice"] == "cancel_in_store"


# ---- DB-4: the job removes everything ----


def test_db4_the_job_deletes_every_row_queues_every_file_and_keeps_only_what_it_should(
    client, api_database, apple
):
    headers, user_id, keys = heavy_user(client, api_database, "sam@example.com")
    _, other_id, _ = heavy_user(client, api_database, "other@example.com")
    before = rows_for(api_database, user_id)
    assert len(before) >= 30  # rows in (nearly) every user-owned table

    _request_deletion(client, headers)
    ctx = _worker(api_database, apple)
    assert run_once(ctx, {"delete_account": deletion.delete_account}) == {
        "succeeded": 1,
        "retried": 0,
        "dead": 0,
        "failed": 0,
    }

    assert rows_for(api_database, user_id) == {}
    assert len(apple.revoked) == 1 and "apple-refresh-for-" + str(user_id) in apple.revoked[0]
    with api_database.engine.connect() as conn:
        queued = set(conn.execute(text("SELECT object_key FROM ops.object_gc")).scalars())
        anonymised = conn.execute(text("""SELECT count(*) FROM ops.ai_usage_event
                                          WHERE user_id IS NULL""")).scalar()
        audit = conn.execute(
            text("SELECT count(*) FROM ops.audit_log WHERE target_user_id = :u"), {"u": user_id}
        ).scalar()
        notify = conn.execute(text("""SELECT payload FROM ops.job
                                      WHERE kind = 'notify_third_parties'""")).scalar()
    assert {k for k in queued if str(user_id) in k} == keys
    assert (anonymised, audit, notify) == (1, 1, {"user_id": str(user_id)})
    assert rows_for(api_database, other_id) != {}  # nobody else was touched


def test_db4_running_the_job_twice_is_harmless(client, api_database, apple):
    headers, user_id, _ = heavy_user(client, api_database, "sam@example.com")
    _request_deletion(client, headers)
    job = ClaimedJob(new_id(), "delete_account", {"user_id": str(user_id)}, None, 1)
    ctx = _worker(api_database, apple)
    deletion.delete_account(ctx, job)
    deletion.delete_account(ctx, job)
    assert rows_for(api_database, user_id) == {}


def test_db4_an_unreachable_apple_is_retried_then_not_allowed_to_block_deletion(
    client, api_database, apple
):
    headers, user_id, _ = heavy_user(client, api_database, "sam@example.com")
    _request_deletion(client, headers)
    apple.succeed = False
    ctx = _worker(api_database, apple)
    assert run_once(ctx, {"delete_account": deletion.delete_account})["retried"] == 1
    assert rows_for(api_database, user_id) != {}  # not deleted yet: Apple gets more chances
    late = ClaimedJob(
        new_id(),
        "delete_account",
        {"user_id": str(user_id)},
        None,
        deletion.PROCEED_WITHOUT_REVOKE_FROM_ATTEMPT,
    )
    deletion.delete_account(ctx, late)
    assert rows_for(api_database, user_id) == {}


# ---- the file clean-up ----


class MemoryStorage:
    def __init__(self, keys: set[str], broken: set[str] = frozenset()) -> None:
        self.keys = set(keys)
        self.broken = broken

    def delete(self, key: str) -> None:
        if key in self.broken:
            raise OSError("storage unavailable")
        self.keys.discard(key)


def test_the_sweeper_deletes_queued_files_and_retries_failures(client, api_database, apple):
    headers, user_id, keys = heavy_user(client, api_database, "sam@example.com")
    _request_deletion(client, headers)
    run_once(_worker(api_database, apple), {"delete_account": deletion.delete_account})
    broken = {f"u/{user_id}/sample.jpg"}
    storage = MemoryStorage(keys, broken=broken)
    assert object_gc.sweep(api_database, storage) == (4, 1)
    assert storage.keys == broken
    with api_database.engine.connect() as conn:
        pending = conn.execute(text("""SELECT object_key, attempts FROM ops.object_gc
                                       WHERE done_at IS NULL""")).all()
    assert [(k, a) for k, a in pending] == [(f"u/{user_id}/sample.jpg", 1)]
    storage.broken = set()
    assert object_gc.sweep(api_database, storage) == (1, 0)
    assert storage.keys == set()


# ---- the worker loop ----


def _flaky(ctx, job) -> None:
    raise RuntimeError("the provider said no")


def test_a_failing_job_backs_off_then_is_buried(api_database):
    wipe_users(api_database)
    with api_database.engine.begin() as conn:
        conn.execute(text("""INSERT INTO ops.job (id, kind, payload, max_attempts)
                             VALUES (gen_random_uuid(), 'flaky', '{}', 2)"""))
    ctx = WorkerContext(api_database)
    assert run_once(ctx, {"flaky": _flaky})["retried"] == 1
    with api_database.engine.begin() as conn:
        status, error = conn.execute(text("SELECT status, last_error FROM ops.job")).one()
        conn.execute(text("UPDATE ops.job SET run_at = now()"))
    assert status == "queued" and "the provider said no" in error
    assert run_once(ctx, {"flaky": _flaky})["dead"] == 1
    with api_database.transaction(role=WORKER_ROLE) as conn:
        assert conn.execute(text("SELECT status FROM ops.job")).scalar() == "dead"


def test_jobs_without_a_handler_wait_instead_of_failing(api_database):
    wipe_users(api_database)
    with api_database.engine.begin() as conn:
        conn.execute(text("""INSERT INTO ops.job (id, kind, payload)
                             VALUES (gen_random_uuid(), 'send_verify_email', '{}')"""))
    assert run_once(WorkerContext(api_database), {"flaky": _flaky}) == {
        "succeeded": 0,
        "retried": 0,
        "dead": 0,
        "failed": 0,
    }
    with api_database.engine.connect() as conn:
        assert conn.execute(text("SELECT status, attempts FROM ops.job")).one() == ("queued", 0)


def test_backoff_grows_exponentially_with_jitter_and_is_capped():
    import random

    rng = random.Random(7)
    waits = [backoff(n, rng).total_seconds() for n in (1, 2, 3, 4, 20)]
    assert 15 <= waits[0] <= 30 and 30 <= waits[1] <= 60 and 60 <= waits[2] <= 120
    assert waits[-1] <= 3600
