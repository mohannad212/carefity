"""
identity and the P0 ops tables (M1 S3).

prd/14 §3: DB-1 (constraints), DB-2 (row-level security), DB-3 (composite foreign keys) and
DB-11 (the job queue), plus the grants of prd/01 §16.1, the pre-sign-in lookups and the
object clean-up trigger of prd/01 §10.2.
"""

import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.core.uuid7 import new_id
from app.db.queries.jobs import requeue_stale_jobs, take_ready_jobs

USER_TABLES = (
    "identity.auth_identity",
    "identity.device",
    "identity.refresh_token",
    "identity.one_time_token",
    "identity.consent_event",
    "identity.staff_role",
    "ops.idempotency_key",
)


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


def _seed_user(conn: Connection, email: str) -> dict[str, uuid.UUID]:
    """One user with a row in every identity table and an idempotency key."""
    ids = {name: new_id() for name in ("user", "device", "auth", "refresh", "otp", "consent")}
    params = {**ids, "email": email, "hash": uuid.uuid4().bytes, "subject": email}
    for statement in (
        """INSERT INTO identity.app_user (id, email, display_name, birth_date)
           VALUES (:user, :email, 'Test', '1990-01-01')""",
        """INSERT INTO identity.device (user_id, id, platform, app_version)
           VALUES (:user, :device, 'ios', '1.0.0')""",
        """INSERT INTO identity.auth_identity (user_id, id, provider, provider_subject)
           VALUES (:user, :auth, 'google', :subject)""",
        """INSERT INTO identity.refresh_token (user_id, id, family_id, token_hash, device_id,
                                               expires_at)
           VALUES (:user, :refresh, :refresh, :hash, :device, now() + interval '30 days')""",
        """INSERT INTO identity.one_time_token (user_id, id, purpose, token_hash, expires_at)
           VALUES (:user, :otp, 'verify_email', :hash, now() + interval '1 day')""",
        """INSERT INTO identity.consent_event (user_id, id, purpose, document_version, granted,
                                               source)
           VALUES (:user, :consent, 'terms', 'terms-2026-11', true, 'onboarding')""",
        """INSERT INTO identity.staff_role (user_id, role, granted_by)
           VALUES (:user, 'data_collector', 'test')""",
        """INSERT INTO ops.idempotency_key (user_id, key, request_fingerprint, status)
           VALUES (:user, :consent, :hash, 'done')""",
    ):
        conn.execute(text(statement), params)
    return ids


def _act_as(conn: Connection, role: str, user_id: uuid.UUID | None) -> None:
    conn.execute(text(f"SET LOCAL ROLE {role}"))
    if user_id is not None:
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})


@pytest.fixture
def two_users(conn: Connection) -> tuple[dict[str, uuid.UUID], dict[str, uuid.UUID]]:
    return _seed_user(conn, "a@example.com"), _seed_user(conn, "b@example.com")


# ---- DB-1: every constraint rejects a bad row ----

BAD_ROWS = {
    "email is unique, ignoring case": """INSERT INTO identity.app_user
        (id, email, display_name, birth_date) VALUES (:new, 'A@Example.COM', 'X', '1990-01-01')""",
    "display name 1..60": """INSERT INTO identity.app_user (id, email, display_name, birth_date)
        VALUES (:new, 'n@example.com', '', '1990-01-01')""",
    "birth date after 1900": """INSERT INTO identity.app_user (id, email, display_name,
        birth_date) VALUES (:new, 'n@example.com', 'X', '1899-12-31')""",
    "sex is female or male": """INSERT INTO identity.app_user (id, email, display_name,
        birth_date, sex) VALUES (:new, 'n@example.com', 'X', '1990-01-01', 'other')""",
    "height 100..250 cm": """INSERT INTO identity.app_user (id, email, display_name, birth_date,
        height_cm) VALUES (:new, 'n@example.com', 'X', '1990-01-01', 99.9)""",
    "unit system": """UPDATE identity.app_user SET unit_system = 'furlongs' WHERE id = :user""",
    "status": """UPDATE identity.app_user SET status = 'deleted' WHERE id = :user""",
    "failed logins 0..1000": """UPDATE identity.app_user SET failed_login_count = -1
        WHERE id = :user""",
    "provider is apple or google": """INSERT INTO identity.auth_identity (user_id, id, provider,
        provider_subject) VALUES (:user, :new, 'facebook', 's')""",
    "provider subject is unique": """INSERT INTO identity.auth_identity (user_id, id, provider,
        provider_subject) VALUES (:user, :new, 'google', 'a@example.com')""",
    "platform": """INSERT INTO identity.device (user_id, id, platform, app_version)
        VALUES (:user, :new, 'symbian', '1.0')""",
    "push token is unique": """UPDATE identity.device SET push_token = 'same'
        WHERE user_id IN (SELECT id FROM identity.app_user)""",
    "refresh token hash is unique": """INSERT INTO identity.refresh_token (user_id, id,
        family_id, token_hash, expires_at) SELECT user_id, :new, :new, token_hash, now()
        FROM identity.refresh_token LIMIT 1""",
    "one-time token purpose": """INSERT INTO identity.one_time_token (user_id, id, purpose,
        token_hash, expires_at) VALUES (:user, :new, 'login', '\\x01', now())""",
    "consent purpose": """INSERT INTO identity.consent_event (user_id, id, purpose,
        document_version, granted, source) VALUES (:user, :new, 'selling_data', 'v1', true,
        'settings')""",
    "consent source": """INSERT INTO identity.consent_event (user_id, id, purpose,
        document_version, granted, source) VALUES (:user, :new, 'terms', 'v1', true, 'email')""",
    "staff role": """INSERT INTO identity.staff_role (user_id, role, granted_by)
        VALUES (:user, 'admin', 'test')""",
    "a row needs a real user": """INSERT INTO identity.device (user_id, id, platform,
        app_version) VALUES (:new, :new, 'ios', '1.0')""",
    "job status": """INSERT INTO ops.job (id, kind, payload, status)
        VALUES (:new, 'k', '{}', 'paused')""",
    "idempotency status": """INSERT INTO ops.idempotency_key (user_id, key,
        request_fingerprint, status) VALUES (:user, :new, '\\x01', 'pending')""",
}


@pytest.mark.parametrize("statement", BAD_ROWS.values(), ids=BAD_ROWS.keys())
def test_db1_constraint_rejects_a_bad_row(conn: Connection, two_users, statement):
    user_a, _ = two_users
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(text(statement), {"user": user_a["user"], "new": new_id()})


# ---- DB-2: row-level security ----


@pytest.mark.parametrize("table", ("identity.app_user", *USER_TABLES))
def test_db2_the_api_sees_and_changes_only_its_own_rows(conn: Connection, two_users, table):
    user_a, user_b = two_users
    key = "id" if table == "identity.app_user" else "user_id"
    _act_as(conn, "app_api", user_a["user"])

    visible = set(conn.execute(text(f"SELECT {key} FROM {table}")).scalars())
    assert visible == {user_a["user"]}

    b_only = {"b": user_b["user"]}
    if table not in ("identity.consent_event", "identity.staff_role"):  # API can't edit these
        assert (
            conn.execute(
                text(f"UPDATE {table} SET {key} = {key} WHERE {key} = :b"), b_only
            ).rowcount
            == 0
        )
        assert conn.execute(text(f"DELETE FROM {table} WHERE {key} = :b"), b_only).rowcount == 0


@pytest.mark.parametrize("table", ("identity.app_user", *USER_TABLES))
def test_db2_with_no_user_set_nothing_is_visible_and_nothing_errors(
    conn: Connection, two_users, table
):
    _act_as(conn, "app_api", None)
    assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
    conn.execute(text("SELECT set_config('app.user_id', '', true)"))
    assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


def test_db2_the_api_cannot_write_a_row_for_another_user(conn: Connection, two_users):
    user_a, user_b = two_users
    _act_as(conn, "app_api", user_a["user"])
    with pytest.raises(ProgrammingError, match="row-level security"):
        with conn.begin_nested():
            conn.execute(
                text("""INSERT INTO identity.device (user_id, id, platform, app_version)
                        VALUES (:b, :id, 'ios', '1.0')"""),
                {"b": user_b["user"], "id": new_id()},
            )


def test_db2_the_worker_bypasses_rls(conn: Connection, two_users):
    _act_as(conn, "app_worker", None)
    assert conn.execute(text("SELECT count(*) FROM identity.device")).scalar() == 2


# ---- Pre-sign-in lookups return only a user id ----


def test_pre_sign_in_lookups_find_the_user_without_exposing_rows(conn: Connection, two_users):
    user_a, _ = two_users
    hashes = dict(
        conn.execute(
            text("""
            SELECT 'refresh', token_hash FROM identity.refresh_token WHERE user_id = :u
            UNION ALL
            SELECT 'otp', token_hash FROM identity.one_time_token WHERE user_id = :u
            """),
            {"u": user_a["user"]},
        ).all()
    )
    _act_as(conn, "app_api", None)
    assert conn.execute(text("SELECT count(*) FROM identity.app_user")).scalar() == 0
    lookups = {
        "SELECT identity.user_id_for_email('A@EXAMPLE.com')": {},
        "SELECT identity.user_id_for_refresh_token(:h)": {"h": hashes["refresh"]},
        "SELECT identity.user_id_for_one_time_token(:h)": {"h": hashes["otp"]},
        "SELECT identity.user_id_for_provider('google', 'a@example.com')": {},
    }
    for sql, params in lookups.items():
        assert conn.execute(text(sql), params).scalar() == user_a["user"], sql
    assert conn.execute(text("SELECT identity.user_id_for_email('nobody@x.com')")).scalar() is None


# ---- Grants (prd/01 §16.1) ----

FORBIDDEN_FOR_API = {
    "consent history is append-only (update)": "UPDATE identity.consent_event SET granted = false",
    "consent history is append-only (delete)": "DELETE FROM identity.consent_event",
    "staff roles are granted by the admin procedure": """INSERT INTO identity.staff_role
        (user_id, role, granted_by) VALUES (:user, 'support_readonly', 'me')""",
    "the API only enqueues jobs": "SELECT payload FROM ops.job",
    "the clean-up queue is the worker's": "SELECT count(*) FROM ops.object_gc",
}


@pytest.mark.parametrize("statement", FORBIDDEN_FOR_API.values(), ids=FORBIDDEN_FOR_API.keys())
def test_the_api_role_lacks_privileges_it_should_not_have(conn: Connection, two_users, statement):
    user_a, _ = two_users
    _act_as(conn, "app_api", user_a["user"])
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text(statement), {"user": user_a["user"]})


def test_the_api_can_enqueue_a_deduplicated_job_but_not_read_jobs(conn: Connection, two_users):
    user_a, _ = two_users
    _act_as(conn, "app_api", user_a["user"])
    enqueue = text("""INSERT INTO ops.job (id, kind, payload, dedupe_key)
        VALUES (:id, 'weekly_review', '{}', 'weekly_review:a:2026-W45')
        ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued','running')
        DO NOTHING""")
    assert conn.execute(enqueue, {"id": new_id()}).rowcount == 1
    assert conn.execute(enqueue, {"id": new_id()}).rowcount == 0
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text("SELECT payload FROM ops.job"))


def test_the_api_can_enqueue_a_job(conn: Connection, two_users):
    user_a, _ = two_users
    _act_as(conn, "app_api", user_a["user"])
    conn.execute(
        text("INSERT INTO ops.job (id, kind, payload, user_id) VALUES (:id, 'k', '{}', :u)"),
        {"id": new_id(), "u": user_a["user"]},
    )


# ---- DB-3: composite foreign keys and SET NULL (column) ----


def test_db3_a_refresh_token_cannot_point_at_another_users_device(conn: Connection, two_users):
    user_a, user_b = two_users
    with pytest.raises(IntegrityError, match="foreign key"):
        with conn.begin_nested():
            conn.execute(
                text("""INSERT INTO identity.refresh_token (user_id, id, family_id, token_hash,
                        device_id, expires_at) VALUES (:a, :id, :id, '\\x02', :dev, now())"""),
                {"a": user_a["user"], "id": new_id(), "dev": user_b["device"]},
            )


def test_db3_deleting_a_device_clears_only_the_link(conn: Connection, two_users):
    user_a, _ = two_users
    conn.execute(text("DELETE FROM identity.device WHERE id = :d"), {"d": user_a["device"]})
    owner, device = conn.execute(
        text("SELECT user_id, device_id FROM identity.refresh_token WHERE id = :r"),
        {"r": user_a["refresh"]},
    ).one()
    assert (owner, device) == (user_a["user"], None)


def test_deleting_a_user_cascades_but_keeps_jobs_that_must_outlive_them(
    conn: Connection, two_users
):
    user_a, user_b = two_users
    for user_id in (user_a["user"], None):
        conn.execute(
            text("INSERT INTO ops.job (id, kind, payload, user_id) VALUES (:id, 'k', '{}', :u)"),
            {"id": new_id(), "u": user_id},
        )
    conn.execute(text("DELETE FROM identity.app_user WHERE id = :a"), {"a": user_a["user"]})
    for table in ("identity.app_user", *USER_TABLES):
        key = "id" if table == "identity.app_user" else "user_id"
        rows = conn.execute(
            text(f"SELECT count(*) FROM {table} WHERE {key} = :a"), {"a": user_a["user"]}
        )
        assert rows.scalar() == 0, table
    assert conn.execute(text("SELECT count(*) FROM ops.job WHERE user_id IS NULL")).scalar() == 1
    assert conn.execute(text("SELECT count(*) FROM identity.device")).scalar() == 1  # user B's


# ---- Object clean-up trigger (prd/01 §10.2) ----


def test_object_keys_are_queued_on_delete_and_on_change_even_for_the_api(conn: Connection):
    conn.execute(text("CREATE TABLE ops.file_probe (id int, object_key text, thumb_key text)"))
    conn.execute(text("""
        CREATE TRIGGER trg_file_probe_gc AFTER DELETE OR UPDATE OF object_key, thumb_key
        ON ops.file_probe FOR EACH ROW
        EXECUTE FUNCTION ops.enqueue_object_gc('object_key', 'thumb_key')
        """))
    conn.execute(text("GRANT SELECT, UPDATE, DELETE ON ops.file_probe TO app_api"))
    conn.execute(
        text("INSERT INTO ops.file_probe VALUES (1, 'u/a.jpg', 'u/a_t.jpg'), (2, 'u/b.jpg', NULL)")
    )

    _act_as(conn, "app_api", None)
    conn.execute(text("UPDATE ops.file_probe SET thumb_key = thumb_key WHERE id = 1"))  # no change
    conn.execute(text("UPDATE ops.file_probe SET object_key = 'u/a2.jpg' WHERE id = 1"))
    conn.execute(text("DELETE FROM ops.file_probe WHERE id = 2"))
    conn.execute(text("RESET ROLE"))

    queued = set(conn.execute(text("SELECT object_key FROM ops.object_gc")).scalars())
    assert queued == {"u/a.jpg", "u/b.jpg"}


# ---- DB-11: the job queue ----


def _enqueue(engine: Engine, count: int) -> set[uuid.UUID]:
    ids = [new_id() for _ in range(count)]
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO ops.job (id, kind, payload) VALUES (:id, 'probe', '{}')"),
            [{"id": i} for i in ids],
        )
    return set(ids)


@pytest.fixture
def empty_queue(engine: Engine) -> Iterator[None]:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM ops.job"))
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM ops.job"))


def test_db11_four_workers_take_a_thousand_jobs_each_exactly_once(engine: Engine, empty_queue):
    expected = _enqueue(engine, 1000)
    taken: list[uuid.UUID] = []
    lock = threading.Lock()
    errors: list[BaseException] = []

    def worker(name: str) -> None:
        try:
            with engine.connect() as conn:
                while True:
                    with conn.begin():
                        _act_as(conn, "app_worker", None)
                        batch = take_ready_jobs(conn, worker=name, batch=25)
                    if not batch:
                        return
                    with lock:
                        taken.extend(job.id for job in batch)
        except BaseException as exc:  # surfaced below; a thread can't fail the test itself
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert not errors
    assert len(taken) == 1000
    assert set(taken) == expected
    with engine.connect() as conn:
        workers = conn.execute(text("SELECT count(DISTINCT locked_by) FROM ops.job")).scalar()
        attempts = set(conn.execute(text("SELECT DISTINCT attempts FROM ops.job")).scalars())
    assert workers > 1  # the work really was shared
    assert attempts == {1}


def test_db11_the_reaper_requeues_only_jobs_whose_worker_went_quiet(engine: Engine, empty_queue):
    stale, fresh = sorted(_enqueue(engine, 2))
    with engine.begin() as conn:
        conn.execute(
            text("""UPDATE ops.job SET status = 'running', locked_by = 'gone',
                    locked_at = now() - interval '16 minutes' WHERE id = :id"""),
            {"id": stale},
        )
        conn.execute(
            text("""UPDATE ops.job SET status = 'running', locked_by = 'busy',
                    locked_at = now() - interval '1 minute' WHERE id = :id"""),
            {"id": fresh},
        )
    with engine.begin() as conn:
        _act_as(conn, "app_worker", None)
        assert requeue_stale_jobs(conn, timedelta(minutes=15)) == [stale]
    with engine.begin() as conn:
        _act_as(conn, "app_worker", None)
        [job] = take_ready_jobs(conn, worker="w-new", batch=10)
    assert job.id == stale


def test_a_job_scheduled_for_later_is_not_taken(engine: Engine, empty_queue):
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO ops.job (id, kind, payload, run_at)
                             VALUES (:id, 'later', '{}', now() + interval '1 hour')"""),
            {"id": new_id()},
        )
        _act_as(conn, "app_worker", None)
        assert take_ready_jobs(conn, worker="w", batch=10) == []


def test_a_dedupe_key_blocks_a_second_live_copy(conn: Connection):
    insert = text("""INSERT INTO ops.job (id, kind, payload, dedupe_key)
                     VALUES (:id, 'weekly_review', '{}', 'weekly_review:u:2026-W45')""")
    conn.execute(insert, {"id": new_id()})
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(insert, {"id": new_id()})
    conn.execute(text("UPDATE ops.job SET status = 'succeeded' WHERE dedupe_key IS NOT NULL"))
    conn.execute(insert, {"id": new_id()})  # a finished job no longer blocks a new one
