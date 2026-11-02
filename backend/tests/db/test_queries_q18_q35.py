"""
Named queries Q18-Q35 (M1 S8, prd/01 §12.2), and DB-15 (the sync overlap, prd/14 §3).

Like the Q1-Q17 suite, each query runs as `app_api` scoped to user A (or as `app_worker` for
the job-side queries) over data that also holds user B's rows.
"""

import json
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Connection, Engine, text

from app.core.uuid7 import new_id
from app.db.queries import billing, body, coach, foods, identity, ml, ops, sync
from app.db.queries.catalogue import CATALOGUE
from app.db.rls import set_request_user

TODAY = date(2026, 11, 2)


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


def _as(conn: Connection, role: str, user_id: uuid.UUID | None = None) -> None:
    conn.execute(text(f"SET LOCAL ROLE {role}"))
    if user_id is not None:
        set_request_user(conn, user_id)


def _user(conn: Connection, email: str) -> uuid.UUID:
    user_id = new_id()
    conn.execute(
        text("""INSERT INTO identity.app_user (id, email, display_name, birth_date)
        VALUES (:id, :e, 'T', '1990-01-01')"""),
        {"id": user_id, "e": email},
    )
    return user_id


def _food(
    conn: Connection,
    name: str,
    source: str = "usda_foundation",
    owner: uuid.UUID | None = None,
    brand: str | None = None,
) -> uuid.UUID:
    food_id = new_id()
    conn.execute(
        text("""INSERT INTO nutrition.food (id, source, owner_user_id, name, brand,
        kcal, protein_g, carbs_g, fat_g, quality)
        VALUES (:id, :s, :o, :n, :b, 100, 5, 10, 2, :q)"""),
        {
            "id": food_id,
            "s": source,
            "o": owner,
            "n": name,
            "b": brand,
            "q": "user" if owner else "lab",
        },
    )
    return food_id


def test_the_catalogue_now_covers_q1_to_q35():
    assert set(CATALOGUE) == {f"Q{n}" for n in range(1, 36)}


# ---- Q18, Q19: body ----


def test_q18_weights_in_the_window_newest_first(conn: Connection):
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    for user, days_ago, kg in ((a, 1, 80.2), (a, 30, 81.0), (a, 120, 84.0), (b, 2, 99.0)):
        conn.execute(
            text("""INSERT INTO body.weight_entry (user_id, id, measured_at, local_date,
            weight_kg, source) VALUES (:u, gen_random_uuid(), now() - make_interval(days => :d),
            current_date, :kg, 'manual')"""),
            {"u": user, "d": days_ago, "kg": kg},
        )
    _as(conn, "app_api", a)
    assert [float(r.weight_kg) for r in body.weights(conn, a)] == [80.2, 81.0]


def test_q19_the_latest_confirmed_inbody_reading_only(conn: Connection):
    a = _user(conn, "a@example.com")
    for days_ago, kg, confirmed in ((10, 80.0, True), (1, 79.0, False)):
        conn.execute(
            text("""INSERT INTO body.inbody_result (user_id, id, measured_at, local_date,
            source, weight_kg, confirmed_at) VALUES (:u, gen_random_uuid(),
            now() - make_interval(days => :d), current_date, 'photo_extract', :kg,
            CASE WHEN :c THEN now() END)"""),
            {"u": a, "d": days_ago, "kg": kg, "c": confirmed},
        )
    _as(conn, "app_api", a)
    assert float(body.latest_inbody(conn, a).weight_kg) == 80.0  # the unconfirmed one is ignored


# ---- Q20-Q23: finding a food ----


def test_q20_my_foods_by_prefix_then_shared_foods_by_similarity(conn: Connection):
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    mine = _food(conn, "Chicken shawarma (mine)", "custom", owner=a)
    _food(conn, "Chicken shawarma (B's)", "custom", owner=b)
    grilled = _food(conn, "Chicken breast, grilled")
    _food(conn, "Chicken nuggets", "off", brand="Brandco")
    _food(conn, "Lentil soup")
    _as(conn, "app_api", a)
    rows = foods.search(conn, a, "Chicken")
    ids = [r.id for r in rows]
    assert ids[0] == mine  # own foods first
    assert grilled in ids
    assert all("Brandco" != r.brand for r in rows)  # branded only on request
    assert "Chicken shawarma (B's)" not in {r.name for r in rows}
    branded = foods.search(conn, a, "chicken nuggets", branded=True)
    assert [r.brand for r in branded] == ["Brandco"]


def test_q20_search_ignores_accents_and_treats_wildcards_literally(conn: Connection):
    a = _user(conn, "a@example.com")
    creme = _food(conn, "Crème brûlée")
    _food(conn, "100% juice", "custom", owner=a)
    _food(conn, "1000 island dressing", "custom", owner=a)
    _as(conn, "app_api", a)
    assert creme in {r.id for r in foods.search(conn, a, "creme brulee")}
    assert [r.name for r in foods.search(conn, a, "100%")] == ["100% juice"]


@pytest.mark.parametrize("code", ["036000291452", "0036000291452", "00036000291452"])
def test_q21_upc_ean_and_gtin_find_the_same_product(conn: Connection, code):
    food_id = _food(conn, "Tissues", "off")
    conn.execute(
        text("INSERT INTO nutrition.food_barcode VALUES ('00036000291452', :f, now())"),
        {"f": food_id},
    )
    _as(conn, "app_api", _user(conn, "a@example.com"))
    assert foods.by_barcode(conn, code).id == food_id


@pytest.mark.parametrize("code", ["036000291453", "12345", "abc"])
def test_q21_a_bad_barcode_is_refused_before_any_lookup(code):
    with pytest.raises(foods.InvalidBarcodeError):
        foods.normalise_gtin(code)


def test_q22_label_to_food_prefers_the_cooking_method(conn: Connection):
    plain, fried = _food(conn, "Potato"), _food(conn, "Potato, fried")
    for method, food_id in (("none", plain), ("fried", fried)):
        conn.execute(
            text("""INSERT INTO nutrition.label_food_map (label_key, cooking_method,
            food_id, mapped_by) VALUES ('food101/french_fries', :m, :f, 'curated')"""),
            {"m": method, "f": food_id},
        )
    _as(conn, "app_api", _user(conn, "a@example.com"))
    assert foods.for_label(conn, "food101/french_fries", "fried").id == fried
    assert foods.for_label(conn, "food101/french_fries", "steamed").id == plain
    assert foods.for_label(conn, "food101/pizza") is None


def test_q23_recent_foods_most_recent_first(conn: Connection):
    a = _user(conn, "a@example.com")
    older, newer = _food(conn, "Rice"), _food(conn, "Beans")
    for food_id, hours_ago in ((older, 5), (newer, 1)):
        conn.execute(
            text("""INSERT INTO nutrition.user_food_recent (user_id, food_id,
            last_used_at) VALUES (:u, :f, now() - make_interval(hours => :h))"""),
            {"u": a, "f": food_id, "h": hours_ago},
        )
    _as(conn, "app_api", a)
    assert [r.id for r in foods.recent(conn, a)] == [newer, older]


# ---- Q24: consent ----


def test_q24_the_latest_decision_per_purpose_wins(conn: Connection):
    a = _user(conn, "a@example.com")
    for purpose, granted, minutes_ago in (
        ("analytics", True, 30),
        ("analytics", False, 5),
        ("terms", True, 60),
    ):
        conn.execute(
            text("""INSERT INTO identity.consent_event (user_id, id, purpose,
            document_version, granted, source, created_at)
            VALUES (:u, gen_random_uuid(), :p, 'v1', :g, 'settings',
                    now() - make_interval(mins => :m))"""),
            {"u": a, "p": purpose, "g": granted, "m": minutes_ago},
        )
    _as(conn, "app_api", a)
    assert identity.consents(conn, a) == {"analytics": False, "terms": True}


# ---- Q26, Q27, Q28, Q33, Q34: caps and schedules ----


def _notification(conn: Connection, user, status: str, local_date: date, due_in=timedelta(0)):
    conn.execute(
        text("""INSERT INTO ops.notification (user_id, id, category, template_key,
        scheduled_for, local_date, status) VALUES (:u, gen_random_uuid(), 'log_reminder', 't',
        now() + :due, :d, :s)"""),
        {"u": user, "due": due_in, "d": local_date, "s": status},
    )


def test_q26_due_notifications_are_claimed_once(engine: Engine):
    with engine.begin() as setup:
        user = _user(setup, f"{uuid.uuid4().hex[:8]}@n.example")
        for _ in range(3):
            _notification(setup, user, "scheduled", TODAY, -timedelta(minutes=1))
        _notification(setup, user, "scheduled", TODAY, timedelta(hours=1))  # not yet due
    try:
        with engine.connect() as first, engine.connect() as second:
            with first.begin(), second.begin():
                _as(first, "app_worker")
                _as(second, "app_worker")
                a = ops.claim_due_notifications(first, batch=2)
                b = ops.claim_due_notifications(second, batch=10)
            assert (len(a), len(b)) == (2, 1)
            assert not {r.id for r in a} & {r.id for r in b}
    finally:
        with engine.begin() as cleanup:
            cleanup.execute(text("DELETE FROM identity.app_user WHERE id = :u"), {"u": user})


def test_q27_counts_what_was_sent_today_and_in_the_last_seven_days(conn: Connection):
    a = _user(conn, "a@example.com")
    for days_ago, status in (
        (0, "sent"),
        (0, "sent"),
        (3, "sent"),
        (6, "sent"),
        (7, "sent"),
        (0, "skipped"),
    ):
        _notification(conn, a, status, TODAY - timedelta(days=days_ago))
    _as(conn, "app_worker")
    assert ops.sent_counts(conn, a, TODAY) == ops.SentCounts(today=2, last_7_days=4)


def test_q28_recent_upgrade_prompts(conn: Connection):
    a = _user(conn, "a@example.com")
    for hours_ago, surface in ((2, "sheet"), (30, "banner"), (200, "paywall_full")):
        conn.execute(
            text("""INSERT INTO ops.prompt_impression (user_id, id, shown_at,
            prompt_key, surface) VALUES (:u, gen_random_uuid(), now() - make_interval(hours => :h),
            'quota_chat', :s)"""),
            {"u": a, "h": hours_ago, "s": surface},
        )
    _as(conn, "app_api", a)
    week_ago = datetime.now(UTC) - timedelta(days=7)
    assert [r.surface for r in ops.recent_prompts(conn, a, week_ago)] == ["sheet", "banner"]


def test_q33_rate_limit_counts_per_fixed_window(conn: Connection):
    _as(conn, "app_api")
    at = datetime(2026, 11, 2, 10, 3, tzinfo=UTC)
    window = timedelta(minutes=10)
    hits = [
        ops.hit_rate_limit(conn, "login:ip:198.51.100.7", at + timedelta(minutes=m), window)
        for m in (0, 2, 5)
    ]
    assert hits == [1, 2, 3]
    assert ops.hit_rate_limit(conn, "login:ip:198.51.100.7", at + timedelta(minutes=8), window) == 1
    assert ops.hit_rate_limit(conn, "login:ip:203.0.113.9", at, window) == 1


def test_q34_quiet_hours_with_defaults(conn: Connection):
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    conn.execute(
        text("""INSERT INTO ops.notification_preference (user_id, quiet_start, quiet_end,
        log_reminder_time) VALUES (:u, '22:30', '07:00', '19:00')"""),
        {"u": a},
    )
    _as(conn, "app_api", a)
    assert ops.quiet_hours(conn, a).start.hour == 22
    assert ops.quiet_hours(conn, a).log_reminder.hour == 19
    set_request_user(conn, b)
    assert ops.quiet_hours(conn, b) == ops.QuietHours(
        ops.DEFAULT_QUIET_START, ops.DEFAULT_QUIET_END, None, None
    )


# ---- Q29: the webhook inbox ----


def test_q29_an_event_is_recorded_once_and_claimed_oldest_first(conn: Connection):
    _as(conn, "app_api")
    at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    first = billing.record_provider_event(
        conn, "revenuecat", "evt-1", "RENEWAL", at, None, json.dumps({"x": 1})
    )
    again = billing.record_provider_event(conn, "revenuecat", "evt-1", "RENEWAL", at, None, "{}")
    billing.record_provider_event(conn, "revenuecat", "evt-2", "CANCELLATION", at, None, "{}")
    assert (first, again) == (True, False)
    conn.execute(text("RESET ROLE"))
    _as(conn, "app_worker")
    assert [e.event_id for e in billing.claim_pending_events(conn, batch=10)] == ["evt-1", "evt-2"]


# ---- Q30 and DB-15: the sync pull ----


def _meal(conn: Connection, user, updated_at: datetime | None = None) -> uuid.UUID:
    meal_id = new_id()
    conn.execute(
        text("""INSERT INTO nutrition.meal (user_id, id, occurred_at, local_date,
        meal_type, source) VALUES (:u, :id, now(), current_date, 'lunch', 'manual')"""),
        {"u": user, "id": meal_id},
    )
    return meal_id


def test_q30_pull_returns_changes_and_tombstones_since_the_cursor(conn: Connection):
    a, b = _user(conn, "a@example.com"), _user(conn, "b@example.com")
    _as(conn, "app_api", a)
    first = sync.pull(conn, a, cursor=None)
    conn.execute(text("RESET ROLE"))
    mine, _ = _meal(conn, a), _meal(conn, b)
    conn.execute(
        text("""INSERT INTO ops.sync_tombstone (user_id, entity, entity_id)
        VALUES (:u, 'workout', gen_random_uuid())"""),
        {"u": a},
    )
    _as(conn, "app_api", a)
    changes = sync.pull(conn, a, cursor=first.cursor)
    assert [m.id for m in changes.meals] == [mine]
    assert [t.entity for t in changes.tombstones] == ["workout"]


def test_db15_a_slow_transaction_still_reaches_the_phone(engine: Engine):
    """Its updated_at is from before the phone's pull, but it commits after it."""
    with engine.begin() as setup:
        user = _user(setup, f"{uuid.uuid4().hex[:8]}@sync.example")
    try:
        slow = engine.connect()
        slow_tx = slow.begin()
        late_meal = _meal(slow, user)  # updated_at = now() of this still-open transaction

        with engine.begin() as phone:
            _as(phone, "app_api", user)
            pulled = sync.pull(phone, user, cursor=None)
        assert late_meal not in {m.id for m in pulled.meals}  # not committed yet

        slow_tx.commit()
        slow.close()

        with engine.begin() as phone:
            _as(phone, "app_api", user)
            next_pull = sync.pull(phone, user, cursor=pulled.cursor)
        assert late_meal in {m.id for m in next_pull.meals}
    finally:
        with engine.begin() as cleanup:
            cleanup.execute(text("DELETE FROM identity.app_user WHERE id = :u"), {"u": user})


def test_db15_control_without_the_overlap_the_change_is_lost(engine: Engine, monkeypatch):
    monkeypatch.setattr(sync, "OVERLAP", timedelta(0))
    with engine.begin() as setup:
        user = _user(setup, f"{uuid.uuid4().hex[:8]}@sync.example")
    try:
        slow = engine.connect()
        slow_tx = slow.begin()
        late_meal = _meal(slow, user)
        threading.Event().wait(0.05)  # the pull's cursor is now later than the meal's updated_at
        with engine.begin() as phone:
            _as(phone, "app_api", user)
            pulled = sync.pull(phone, user, cursor=None)
        slow_tx.commit()
        slow.close()
        with engine.begin() as phone:
            _as(phone, "app_api", user)
            next_pull = sync.pull(phone, user, cursor=pulled.cursor)
        assert late_meal not in {m.id for m in next_pull.meals}
    finally:
        with engine.begin() as cleanup:
            cleanup.execute(text("DELETE FROM identity.app_user WHERE id = :u"), {"u": user})


# ---- Q31, Q32: models ----


def _model(conn: Connection, task: str, status: str) -> uuid.UUID:
    model_id = new_id()
    conn.execute(
        text("""INSERT INTO ml.model_version (id, task, version, artifact_uri,
        artifact_sha256, metrics, training_data_manifest, status)
        VALUES (:id, :t, :v, 's3://m', '\\x00', '{}', 'm.json', :s)"""),
        {"id": model_id, "t": task, "v": str(model_id), "s": status},
    )
    return model_id


def test_q31_one_serving_model_per_task(conn: Connection):
    serving = _model(conn, "food_classifier", "serving")
    _model(conn, "food_classifier", "candidate")
    gate = _model(conn, "food_gate", "serving")
    _as(conn, "app_api")
    models = ml.serving_models(conn)
    assert {task: row.id for task, row in models.items()} == {
        "food_classifier": serving,
        "food_gate": gate,
    }


def test_q32_evaluation_counts_and_portion_error(conn: Connection):
    a, version = _user(conn, "a@example.com"), _model(conn, "food_classifier", "serving")
    for predicted, chosen, point, confirmed in (
        ("food101/pizza", "food101/pizza", 110, 100),
        ("food101/pizza", "food101/lasagna", 90, 100),
        ("food101/sushi", None, None, None),
    ):
        conn.execute(
            text("""INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id,
            classifier_version_id, depth_source, gate_food_prob, top_k, latency_ms,
            predicted_label, chosen_label, portion_point_g, confirmed_g)
            VALUES (:u, now(), gen_random_uuid(), gen_random_uuid(), :v, 'monocular', 0.9,
                    '[]', 100, :p, :c, :pt, :cf)"""),
            {"u": a, "v": version, "p": predicted, "c": chosen, "pt": point, "cf": confirmed},
        )
    _as(conn, "app_worker")
    now = datetime.now(UTC)
    row = ml.evaluate(conn, version, now - timedelta(days=1), now + timedelta(days=1))
    assert (row.events, row.labelled, row.top1_correct, row.portions) == (3, 2, 1, 2)
    assert float(row.portion_mape) == pytest.approx(0.10)


# ---- Q35: the current epoch's transcript ----


def test_q35_the_current_epochs_turns_in_order_byte_for_byte(conn: Connection):
    a = _user(conn, "a@example.com")
    conn.execute(
        text("""INSERT INTO coach.context_state (user_id, epoch_no, epoch_started_at)
        VALUES (:u, 2, now() - interval '1 hour')"""),
        {"u": a},
    )
    turns = [(1, 0, "old epoch"), (2, 1, '{"b": 1,  "a": 2}'), (2, 0, '[{"type":"text"}]')]
    for epoch, seq, content in turns:
        conn.execute(
            text("""INSERT INTO coach.api_turn (user_id, created_at, id, epoch_no, seq,
            role, content) VALUES (:u, now(), gen_random_uuid(), :e, :s, 'user', :c)"""),
            {"u": a, "e": epoch, "s": seq, "c": content},
        )
    _as(conn, "app_api", a)
    assert [(r.seq, r.content) for r in coach.epoch_transcript(conn, a)] == [
        (0, '[{"type":"text"}]'),
        (1, '{"b": 1,  "a": 2}'),
    ]
