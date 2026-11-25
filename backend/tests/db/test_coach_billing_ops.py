"""
coach, billing and the P1 ops tables (M1 S6).

prd/14 §3: DB-1 (constraints), DB-2 (row-level security), DB-6 (exact quotas), DB-10 (webhook
order), DB-13 (partition runway and retention) and DB-16 (the transcript round-trip), plus
the grants that keep billing and evidence out of the API's reach.
"""

import json
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.core.uuid7 import new_id
from app.db.queries.billing import (
    apply_entitlement_event,
    grant_ad_bonus,
    refund_unit,
    use_unit,
)

TODAY = date(2026, 11, 2)


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


def _act_as(conn: Connection, role: str, user_id: uuid.UUID | None) -> None:
    conn.execute(text(f"SET LOCAL ROLE {role}"))
    if user_id is not None:
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})


def _user(conn: Connection, email: str) -> uuid.UUID:
    user_id = new_id()
    conn.execute(
        text("""INSERT INTO identity.app_user (id, email, display_name, birth_date)
                VALUES (:id, :email, 'Test', '1990-01-01')"""),
        {"id": user_id, "email": email},
    )
    return user_id


def _seed(conn: Connection, user: uuid.UUID) -> None:
    for statement in (
        """INSERT INTO coach.profile (user_id, goal, experience, training_days_per_week,
           session_minutes, training_location, activity_level)
           VALUES (:u, 'build_muscle', 'beginner', 3, 45, 'gym', 'moderate')""",
        """INSERT INTO coach.health_screening (user_id, id, instrument, instrument_version,
           answers, result) VALUES (:u, gen_random_uuid(), 'parq_plus', '2026', '{}', 'clear')""",
        """INSERT INTO coach.injury (user_id, id, body_region, severity, source)
           VALUES (:u, gen_random_uuid(), 'knee', 'mild', 'onboarding')""",
        """INSERT INTO coach.food_exclusion (user_id, id, kind, item)
           VALUES (:u, gen_random_uuid(), 'allergy', 'peanut')""",
        """INSERT INTO coach.message (user_id, created_at, id, role, content)
           VALUES (:u, now(), gen_random_uuid(), 'user', 'Hi coach')""",
        """INSERT INTO coach.context_state (user_id, epoch_started_at) VALUES (:u, now())""",
        """INSERT INTO coach.api_turn (user_id, created_at, id, epoch_no, seq, role, content)
           VALUES (:u, now(), gen_random_uuid(), 0, 0, 'user', '[{"type":"text","text":"Hi"}]')""",
        """INSERT INTO coach.memory_fact (user_id, id, kind, content)
           VALUES (:u, gen_random_uuid(), 'schedule', 'Trains before work')""",
        """INSERT INTO coach.safety_event (user_id, id, category, action, detector)
           VALUES (:u, gen_random_uuid(), 'other', 'resources_shown', 'model_flag')""",
        """INSERT INTO coach.message_feedback (user_id, id, message_created_at, message_id, kind)
           VALUES (:u, gen_random_uuid(), now(), gen_random_uuid(), 'helpful')""",
        """INSERT INTO coach.weekly_review (user_id, week_start, kind, metrics, body_text)
           VALUES (:u, '2026-10-26', 'template', '{}', 'Good week.')""",
        """INSERT INTO billing.entitlement (user_id) VALUES (:u)""",
        """INSERT INTO billing.subscription (user_id, id, provider, provider_subscription_id,
           product_id, billing_period, status, is_trial, started_at, currency,
           storefront_country)
           VALUES (:u, gen_random_uuid(), 'app_store', 'otx-' || :u, 'pro_month', 'month',
                   'active', true, now(), 'USD', 'JO')""",
        """INSERT INTO billing.usage_counter (user_id, feature, period_start, used)
           VALUES (:u, 'coach_message', '2026-11-02', 1)""",
        """INSERT INTO billing.ad_reward (user_id, id, network, ssv_transaction_id, ad_unit,
           reward_feature, local_date)
           VALUES (:u, gen_random_uuid(), 'admob', 'ssv-' || :u, 'unit-1', 'coach_message',
                   '2026-11-02')""",
        """INSERT INTO ops.notification (user_id, id, category, template_key, scheduled_for,
           local_date)
           VALUES (:u, gen_random_uuid(), 'log_reminder', 'log_1', now(), '2026-11-02')""",
        """INSERT INTO ops.prompt_impression (user_id, id, prompt_key, surface)
           VALUES (:u, gen_random_uuid(), 'quota_chat', 'sheet')""",
        """INSERT INTO ops.notification_preference (user_id) VALUES (:u)""",
        """INSERT INTO ops.sync_tombstone (user_id, entity, entity_id)
           VALUES (:u, 'meal', gen_random_uuid())""",
    ):
        conn.execute(text(statement), {"u": user})


@pytest.fixture
def two_users(conn: Connection) -> tuple[uuid.UUID, uuid.UUID]:
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    _seed(conn, a)
    _seed(conn, b)
    return a, b


# ---- Seed data ----


def test_the_launch_limits_are_seeded(conn: Connection):
    limits = {
        (tier, feature, period): value
        for tier, feature, period, value in conn.execute(
            text("SELECT tier, feature, period, limit_value FROM billing.plan_limit")
        ).all()
    }
    assert len(limits) == 11
    assert limits[("free", "coach_message", "day")] == 5
    assert limits[("free", "rewarded_bonus", "day")] == 3
    assert limits[("pro", "coach_message", "day")] == 100


# ---- DB-1: constraints ----

BAD_ROWS = {
    "goal": "UPDATE coach.profile SET goal = 'get_rich' WHERE user_id = :a",
    "training weekdays are 1..7": """UPDATE coach.profile
        SET training_weekdays = '{1,8}' WHERE user_id = :a""",
    "session 15..180 minutes": "UPDATE coach.profile SET session_minutes = 5 WHERE user_id = :a",
    "screening result": """UPDATE coach.health_screening SET result = 'maybe'
        WHERE user_id = :a""",
    "an injury resolves after it starts": """UPDATE coach.injury
        SET started_on = '2026-10-10', resolved_on = '2026-10-01' WHERE user_id = :a""",
    "body region": "UPDATE coach.injury SET body_region = 'tail' WHERE user_id = :a",
    "a food exclusion is listed once": """INSERT INTO coach.food_exclusion (user_id, id, kind,
        item) VALUES (:a, :new, 'allergy', 'peanut')""",
    "message role": """INSERT INTO coach.message (user_id, created_at, id, role, content)
        VALUES (:a, now(), :new, 'tool', 'x')""",
    "a message holds at most 8000 characters": """INSERT INTO coach.message (user_id,
        created_at, id, role, content) VALUES (:a, now(), :new, 'user', repeat('x', 8001))""",
    "a message needs a month partition": """INSERT INTO coach.message (user_id, created_at, id,
        role, content) VALUES (:a, '1999-01-01', :new, 'user', 'x')""",
    "safety category": """UPDATE coach.safety_event SET category = 'boredom'
        WHERE user_id = :a""",
    "one feedback of each kind per message": """INSERT INTO coach.message_feedback (user_id,
        id, message_created_at, message_id, kind)
        SELECT user_id, :new, message_created_at, message_id, kind FROM coach.message_feedback
         WHERE user_id = :a""",
    "one weekly review per week": """INSERT INTO coach.weekly_review (user_id, week_start,
        kind, metrics, body_text) VALUES (:a, '2026-10-26', 'ai', '{}', 'Again')""",
    "pro exactly when the status pays": """UPDATE billing.entitlement SET tier = 'pro'
        WHERE user_id = :a""",
    "a free tier can't be active": """UPDATE billing.entitlement SET status = 'active'
        WHERE user_id = :a""",
    "currency is ISO 4217": """UPDATE billing.subscription SET currency = 'usd'
        WHERE user_id = :a""",
    "storefront is ISO 3166 alpha-2": """UPDATE billing.subscription
        SET storefront_country = 'JOR' WHERE user_id = :a""",
    "a store subscription is recorded once": """INSERT INTO billing.subscription (user_id, id,
        provider, provider_subscription_id, product_id, billing_period, status, is_trial,
        started_at) SELECT user_id, :new, provider, provider_subscription_id, product_id,
        billing_period, status, is_trial, started_at FROM billing.subscription
         WHERE user_id = :a""",
    "a used count can't go negative": """UPDATE billing.usage_counter SET used = -1
        WHERE user_id = :a""",
    "a replayed ad callback is rejected": """INSERT INTO billing.ad_reward (user_id, id,
        network, ssv_transaction_id, ad_unit, reward_feature, local_date)
        SELECT user_id, :new, network, ssv_transaction_id, ad_unit, reward_feature, local_date
          FROM billing.ad_reward WHERE user_id = :a""",
    "an ad rewards a chat or a scan": """UPDATE billing.ad_reward SET reward_feature = 'plan_regen'
        WHERE user_id = :a""",
    "a webhook event is stored once": """INSERT INTO billing.provider_event (provider,
        event_id, event_type, event_at) VALUES ('revenuecat', 'e1', 'RENEWAL', now()),
        ('revenuecat', 'e1', 'RENEWAL', now())""",
    "notification status": "UPDATE ops.notification SET status = 'queued' WHERE user_id = :a",
    "prompt surface": "UPDATE ops.prompt_impression SET surface = 'modal' WHERE user_id = :a",
    "AI cost can't be negative": """INSERT INTO ops.ai_usage_event (created_at, id, tier,
        feature, model, input_tokens, output_tokens, cost_micro_usd, latency_ms, outcome)
        VALUES (now(), :new, 'free', 'coach_chat', 'm', 1, 1, -1, 1, 'ok')""",
    "tombstone entity": "UPDATE ops.sync_tombstone SET entity = 'photo' WHERE user_id = :a",
}


@pytest.mark.parametrize("statement", BAD_ROWS.values(), ids=BAD_ROWS.keys())
def test_db1_constraint_rejects_a_bad_row(conn: Connection, two_users, statement):
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(text(statement), {"a": two_users[0], "new": new_id()})


# ---- DB-2: row-level security ----

OWNED = (
    "coach.profile",
    "coach.health_screening",
    "coach.injury",
    "coach.food_exclusion",
    "coach.message",
    "coach.context_state",
    "coach.api_turn",
    "coach.memory_fact",
    "coach.safety_event",
    "coach.message_feedback",
    "coach.weekly_review",
    "billing.entitlement",
    "billing.subscription",
    "billing.usage_counter",
    "billing.ad_reward",
    "ops.notification",
    "ops.prompt_impression",
    "ops.notification_preference",
    "ops.sync_tombstone",
)


@pytest.mark.parametrize("table", OWNED)
def test_db2_each_user_sees_only_their_own_rows(conn: Connection, two_users, table):
    a, _ = two_users
    _act_as(conn, "app_api", a)
    assert set(conn.execute(text(f"SELECT user_id FROM {table}")).scalars()) == {a}


@pytest.mark.parametrize("table", OWNED)
def test_db2_with_no_user_set_nothing_is_visible(conn: Connection, two_users, table):
    _act_as(conn, "app_api", None)
    assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


# ---- Grants (prd/01 §16.1) ----

FORBIDDEN_FOR_API = {
    "screenings are evidence (update)": "UPDATE coach.health_screening SET result = 'clear'",
    "safety events are evidence (delete)": "DELETE FROM coach.safety_event",
    "weekly reviews are written by the job": """INSERT INTO coach.weekly_review (user_id,
        week_start, kind, metrics, body_text) VALUES (:a, '2026-11-02', 'ai', '{}', 'x')""",
    # M8 S1: /billing/refresh may change the caller's entitlement state, but never its owner.
    "the API can't move an entitlement": "UPDATE billing.entitlement SET user_id = :a",
    "the API can't create a Pro entitlement": """INSERT INTO billing.entitlement (user_id,
        tier, status) VALUES (:a, 'pro', 'active')""",
    "subscriptions are written by the worker": "UPDATE billing.subscription SET status = 'x'",
    "the webhook inbox is write-only for the API": "SELECT payload FROM billing.provider_event",
    "limits are changed by the worker": "UPDATE billing.plan_limit SET limit_value = 999",
    "the audit log is insert-only": "SELECT count(*) FROM ops.audit_log",
    "AI usage is insert-only": "SELECT count(*) FROM ops.ai_usage_event",
    "notification status belongs to the sender": "UPDATE ops.notification SET status = 'sent'",
    "the API can't drop partitions": """SELECT ops.drop_partitions_older_than(
        'coach.message', interval '1 day')""",
}


@pytest.mark.parametrize("statement", FORBIDDEN_FOR_API.values(), ids=FORBIDDEN_FOR_API.keys())
def test_the_api_lacks_privileges_it_should_not_have(conn: Connection, two_users, statement):
    a, _ = two_users
    _act_as(conn, "app_api", a)
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text(statement), {"a": a})


def test_what_the_api_may_write(conn: Connection):
    user = _user(conn, "c@example.com")
    conn.execute(
        text("""INSERT INTO ops.notification (user_id, id, category, template_key,
        scheduled_for, local_date) VALUES (:u, :n, 'trial', 't', now(), '2026-11-02')"""),
        {"u": user, "n": (notification := new_id())},
    )
    _act_as(conn, "app_api", user)
    conn.execute(text("INSERT INTO billing.entitlement (user_id) VALUES (:u)"), {"u": user})
    conn.execute(
        text("UPDATE ops.notification SET opened_at = now() WHERE id = :n"), {"n": notification}
    )
    conn.execute(
        text("""INSERT INTO billing.provider_event (provider, event_id, event_type,
        event_at) VALUES ('revenuecat', :e, 'INITIAL_PURCHASE', now())"""),
        {"e": str(new_id())},
    )
    conn.execute(
        text("""INSERT INTO ops.audit_log (id, actor, action, reason)
        VALUES (:id, 'system:test', 'export', 'user asked')"""),
        {"id": new_id()},
    )
    tier, status = conn.execute(text("SELECT tier, status FROM billing.entitlement")).one()
    assert (tier, status) == ("free", "none")


def test_the_api_refresh_changes_only_its_own_entitlement(conn: Connection, two_users):
    """M8 S1 (migration 0015, prd/02 §5.13): column-level UPDATE, limited by row security."""
    a, b = two_users
    conn.execute(
        text("INSERT INTO billing.entitlement (user_id) VALUES (:a), (:b) ON CONFLICT DO NOTHING"),
        {"a": a, "b": b},
    )
    _act_as(conn, "app_api", a)
    state = """UPDATE billing.entitlement SET tier = 'pro', status = 'active', will_renew = true,
               last_event_at = now() WHERE user_id = :u"""
    assert conn.execute(text(state), {"u": a}).rowcount == 1
    assert conn.execute(text(state), {"u": b}).rowcount == 0  # another user's row is invisible
    conn.execute(text("RESET ROLE"))
    tiers = dict(
        conn.execute(
            text("SELECT user_id, tier FROM billing.entitlement WHERE user_id IN (:a, :b)"),
            {"a": a, "b": b},
        ).all()
    )
    assert tiers == {a: "pro", b: "free"}


def test_the_readonly_role_never_sees_chat_screenings_or_webhook_payloads(
    conn: Connection, two_users
):
    conn.execute(text("SET LOCAL ROLE app_readonly"))
    for sql in (
        "SELECT 1 FROM coach.message",
        "SELECT 1 FROM coach.api_turn",
        "SELECT 1 FROM coach.health_screening",
        "SELECT payload FROM billing.provider_event",
    ):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with conn.begin_nested():
                conn.execute(text(sql))
    assert conn.execute(text("SELECT count(*) FROM coach.profile")).scalar() == 2
    conn.execute(text("SELECT event_type FROM billing.provider_event"))


# ---- DB-6: exact quotas (prd/01 §15.2) ----


@pytest.fixture
def committed_user(engine: Engine) -> Iterator[uuid.UUID]:
    with engine.begin() as conn:
        user = _user(conn, f"{uuid.uuid4().hex[:8]}@quota.example")
    yield user
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM identity.app_user WHERE id = :u"), {"u": user})


def test_db6_twenty_parallel_requests_at_a_limit_of_five_get_exactly_five(
    engine: Engine, committed_user
):
    start = threading.Barrier(20, timeout=15)
    granted: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def request() -> None:
        try:
            with engine.begin() as conn:
                _act_as(conn, "app_api", committed_user)
                start.wait()
                usage = use_unit(conn, committed_user, "coach_message", TODAY, limit=5)
            if usage is not None:
                with lock:
                    granted.append(usage.used)
        except BaseException as exc:  # reported below
            errors.append(exc)

    threads = [threading.Thread(target=request) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors
    assert sorted(granted) == [1, 2, 3, 4, 5]
    with engine.connect() as conn:
        used = conn.execute(
            text("""SELECT used FROM billing.usage_counter
                                    WHERE user_id = :u"""),
            {"u": committed_user},
        ).scalar()
    assert used == 5


def test_db6_refunds_never_go_below_zero(conn: Connection):
    user = _user(conn, "r@example.com")
    for _ in range(2):
        use_unit(conn, user, "ai_food_scan", TODAY, limit=5)
    refunds = [refund_unit(conn, user, "ai_food_scan", TODAY) for _ in range(4)]
    assert refunds == [True, True, False, False]
    assert (
        conn.execute(
            text("SELECT used FROM billing.usage_counter WHERE user_id = :u"), {"u": user}
        ).scalar()
        == 0
    )


def test_db6_the_ad_cap_is_shared_and_each_bonus_raises_its_features_limit(conn: Connection):
    user = _user(conn, "ads@example.com")
    for _ in range(5):
        assert use_unit(conn, user, "coach_message", TODAY, limit=5)
    assert use_unit(conn, user, "coach_message", TODAY, limit=5) is None

    picks = ["coach_message", "ai_food_scan", "coach_message", "ai_food_scan"]
    bonuses = [grant_ad_bonus(conn, user, f, TODAY, daily_cap=3) for f in picks]
    assert bonuses == [1, 1, 2, None]  # three ads a day in total, however they're split

    assert use_unit(conn, user, "coach_message", TODAY, limit=5)
    assert use_unit(conn, user, "coach_message", TODAY, limit=5)
    assert use_unit(conn, user, "coach_message", TODAY, limit=5) is None


# ---- DB-10: webhooks out of order (prd/01 §15.4) ----


def test_db10_an_older_event_after_a_newer_one_changes_nothing(conn: Connection):
    user = _user(conn, "w@example.com")
    conn.execute(text("INSERT INTO billing.entitlement (user_id) VALUES (:u)"), {"u": user})
    t0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    renewal = {
        "tier": "pro",
        "status": "active",
        "source": "app_store",
        "expires_at": t0 + timedelta(days=30),
        "will_renew": True,
    }
    expiry = {
        "tier": "free",
        "status": "expired",
        "source": "app_store",
        "expires_at": t0,
        "will_renew": False,
    }

    assert apply_entitlement_event(conn, user, t0 + timedelta(minutes=5), **renewal)
    assert not apply_entitlement_event(conn, user, t0, **expiry)  # older, arriving late
    row = conn.execute(
        text("""SELECT tier, status, last_event_at FROM billing.entitlement
                               WHERE user_id = :u"""),
        {"u": user},
    ).one()
    assert row == ("pro", "active", t0 + timedelta(minutes=5))

    assert apply_entitlement_event(conn, user, t0 + timedelta(days=31), **expiry)
    tier = conn.execute(
        text("SELECT tier FROM billing.entitlement WHERE user_id = :u"), {"u": user}
    ).scalar()
    assert tier == "free"


# ---- DB-13: partition runway and retention (prd/01 §11.2, §14) ----


def test_db13_every_partitioned_table_has_at_least_60_days_of_runway(conn: Connection):
    _act_as(conn, "app_worker", None)
    runway = {
        str(p): days for p, _, days in conn.execute(text("SELECT * FROM ops.partition_runway()"))
    }
    assert set(runway) == {
        "coach.message",
        "coach.api_turn",
        "ml.recognition_event",
        "ops.ai_usage_event",
    }
    assert all(days >= 60 for days in runway.values()), runway


def _monthly_probe(conn: Connection, months_back: int) -> None:
    """ops.retention_probe with partitions from `months_back` months ago to 3 months ahead."""
    conn.execute(text("SET LOCAL ROLE app_owner"))
    conn.execute(text("""CREATE TABLE ops.retention_probe (created_at timestamptz NOT NULL)
                         PARTITION BY RANGE (created_at)"""))
    conn.execute(
        text(
            """
        DO $$ DECLARE m date; BEGIN
          FOR i IN 1.."""
            + str(months_back)
            + """ LOOP
            m := (date_trunc('month', now() AT TIME ZONE 'UTC') - make_interval(months => i))::date;
            EXECUTE format('CREATE TABLE ops.retention_probe_p%s PARTITION OF ops.retention_probe
                            FOR VALUES FROM (%L) TO (%L)', to_char(m, 'YYYYMM'),
                           m::text || ' 00:00:00+00',
                           (m + interval '1 month')::date::text || ' 00:00:00+00');
          END LOOP;
        END $$"""
        )
    )
    conn.execute(text("SELECT ops.ensure_partitions('ops.retention_probe')"))
    conn.execute(text("RESET ROLE"))


def test_db13_a_missing_month_shows_up_in_the_runway(conn: Connection):
    _monthly_probe(conn, months_back=0)
    conn.execute(text("SET LOCAL ROLE app_owner"))
    for (name,) in conn.execute(text("""
            SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
             WHERE i.inhparent = 'ops.retention_probe'::regclass ORDER BY 1 DESC LIMIT 3""")).all():
        conn.execute(text(f"DROP TABLE ops.{name}"))
    conn.execute(text("RESET ROLE"))
    _act_as(conn, "app_worker", None)
    days = conn.execute(text("""SELECT days_left FROM ops.partition_runway()
                                WHERE parent = 'ops.retention_probe'::regclass""")).scalar()
    assert days < 60


def test_db13_retention_drops_only_partitions_past_the_window(conn: Connection):
    _monthly_probe(conn, months_back=6)
    _act_as(conn, "app_worker", None)
    dropped = list(conn.execute(text("""
        SELECT ops.drop_partitions_older_than('ops.retention_probe', interval '3 months')
        """)).scalars())
    # Partitions that ended more than 3 months ago go; the rest of the window stays.
    assert 2 <= len(dropped) <= 3
    left = conn.execute(
        text(
            "SELECT covered_until FROM ops.partition_runway() "
            "WHERE parent = 'ops.retention_probe'::regclass"
        )
    ).scalar()
    assert left > datetime.now(UTC) + timedelta(days=60)


def test_db13_retention_never_drops_the_current_epochs_partitions(conn: Connection):
    _monthly_probe(conn, months_back=6)
    epoch_started = datetime.now(UTC) - timedelta(days=150)  # an epoch open for ~5 months
    _act_as(conn, "app_worker", None)
    dropped = list(
        conn.execute(
            text("""
        SELECT ops.drop_partitions_older_than('ops.retention_probe', interval '90 days', :epoch)
        """),
            {"epoch": epoch_started},
        ).scalars()
    )
    remaining_from = conn.execute(text("""
        SELECT min((regexp_match(pg_get_expr(c.relpartbound, c.oid), 'FROM \\(''([^'']+)''\\)'))[1]
               ::timestamptz)
          FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
         WHERE i.inhparent = 'ops.retention_probe'::regclass""")).scalar()
    assert remaining_from <= epoch_started  # the partition holding the epoch's start is kept
    assert len(dropped) >= 1  # but older ones still go


# ---- DB-16: the coach transcript round-trip (prd/05 §4.2) ----

TRANSCRIPT = (
    '[{"type": "thinking",  "thinking": "Plan the reply…", "signature": "EqQBCkYIBxgCKkB+/="},'
    '{"text":"Ça va? Δ 💪\\u00e9", "type":"text"},'
    ' {"z": 1, "a": {"b": [1.10, 2e3, null]}, "type": "tool_use", "input": {}}]'
)


def test_db16_api_turn_content_comes_back_byte_for_byte(conn: Connection):
    user = _user(conn, "t@example.com")
    turn = new_id()
    conn.execute(
        text("""INSERT INTO coach.api_turn (user_id, created_at, id, epoch_no, seq,
        role, content) VALUES (:u, now(), :id, 0, 0, 'assistant', :c)"""),
        {"u": user, "id": turn, "c": TRANSCRIPT},
    )
    stored = conn.execute(
        text("SELECT content FROM coach.api_turn WHERE id = :id"), {"id": turn}
    ).scalar()
    assert stored.encode() == TRANSCRIPT.encode()
    assert json.loads(stored) == json.loads(TRANSCRIPT)


def test_db16_control_jsonb_would_have_changed_the_transcript(conn: Connection):
    rewritten = conn.execute(text("SELECT CAST(:c AS jsonb)::text"), {"c": TRANSCRIPT}).scalar()
    assert rewritten != TRANSCRIPT


def test_a_second_weekly_review_run_inserts_nothing(conn: Connection):
    user = _user(conn, "rev@example.com")
    review = text("""INSERT INTO coach.weekly_review (user_id, week_start, kind, metrics,
        body_text) VALUES (:u, '2026-10-26', 'ai', '{}', :t) ON CONFLICT DO NOTHING""")
    assert conn.execute(review, {"u": user, "t": "First"}).rowcount == 1
    assert conn.execute(review, {"u": user, "t": "Second"}).rowcount == 0
