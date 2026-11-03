"""
nutrition and ml (M1 S4).

prd/14 §3: DB-1 (constraints), DB-2 (row-level security), DB-3 (composite foreign keys),
DB-5 (NO ACTION on food), DB-7 (daily-summary race) and DB-8 (moving meals between days
without deadlock), plus the Food-101 seed, the generated columns, the recognition partitions
and their clean-up trigger.
"""

import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from app.core.uuid7 import new_id
from app.db.queries.meals import lock_days, recompute_days, recompute_meal

DAY = date(2026, 11, 2)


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


def _food(conn: Connection, owner: uuid.UUID | None = None, name: str = "Rice") -> uuid.UUID:
    food_id = new_id()
    conn.execute(
        text("""INSERT INTO nutrition.food (id, source, owner_user_id, name, kcal, protein_g,
                carbs_g, fat_g, quality)
                VALUES (:id, :source, :owner, :name, 130, 2.7, 28.0, 0.3, :quality)"""),
        {
            "id": food_id,
            "owner": owner,
            "name": name,
            "source": "custom" if owner else "usda_foundation",
            "quality": "user" if owner else "lab",
        },
    )
    return food_id


def _meal(
    conn: Connection, user_id: uuid.UUID, food_id: uuid.UUID, day: date = DAY, kcal: int = 100
) -> uuid.UUID:
    meal_id = new_id()
    conn.execute(
        text("""INSERT INTO nutrition.meal (user_id, id, occurred_at, local_date, meal_type,
                source) VALUES (:u, :id, :at, :day, 'lunch', 'search')"""),
        {
            "u": user_id,
            "id": meal_id,
            "day": day,
            "at": datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=12),
        },
    )
    conn.execute(
        text("""INSERT INTO nutrition.meal_item (user_id, id, meal_id, food_id, display_name,
                quantity_g, kcal, protein_g, carbs_g, fat_g, fiber_g)
                VALUES (:u, :id, :meal, :food, 'Rice', 100, :kcal, 2, 20, 1, 0.5)"""),
        {"u": user_id, "id": new_id(), "meal": meal_id, "food": food_id, "kcal": kcal},
    )
    return meal_id


def _model(conn: Connection) -> uuid.UUID:
    model_id = new_id()
    conn.execute(
        text("""INSERT INTO ml.model_version (id, task, version, artifact_uri, artifact_sha256,
                metrics, training_data_manifest, status)
                VALUES (:id, 'food_classifier', :v, 's3://m', '\\x00', '{}', 'm.json',
                        'candidate')"""),
        {"id": model_id, "v": f"v-{model_id}"},
    )
    return model_id


@pytest.fixture
def world(conn: Connection) -> dict[str, uuid.UUID]:
    """Two users, each with a meal, a summary, a target, a recent food, a recipe and ML rows."""
    ids: dict[str, uuid.UUID] = {"shared_food": _food(conn), "model": _model(conn)}
    for who in ("a", "b"):
        user = ids[who] = _user(conn, f"{who}@example.com")
        custom = ids[f"{who}_custom"] = _food(conn, owner=user, name=f"{who} custom")
        recipe = ids[f"{who}_recipe"] = new_id()
        params = {"u": user, "food": custom, "recipe": recipe, "model": ids["model"]}
        ids[f"{who}_meal"] = _meal(conn, user, custom)
        for statement in (
            """INSERT INTO nutrition.daily_summary (user_id, local_date)
               VALUES (:u, '2026-11-02')""",
            """INSERT INTO nutrition.target (user_id, effective_from, kcal, protein_g, carbs_g,
               fat_g, method, inputs)
               VALUES (:u, '2026-11-01', 2200, 150, 220, 70, 'manual', '{}')""",
            """INSERT INTO nutrition.user_food_recent (user_id, food_id, last_used_at)
               VALUES (:u, :food, now())""",
            """INSERT INTO nutrition.food (id, source, owner_user_id, name, kcal, protein_g,
               carbs_g, fat_g, quality)
               VALUES (:recipe, 'recipe', :u, 'Stew', 90, 5, 10, 3, 'user')""",
            """INSERT INTO nutrition.recipe_ingredient (recipe_food_id, position, food_id,
               quantity_g) VALUES (:recipe, 0, :food, 200)""",
            """INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id,
               classifier_version_id, depth_source, gate_food_prob, top_k, latency_ms,
               predicted_label, chosen_label)
               VALUES (:u, now(), gen_random_uuid(), gen_random_uuid(), :model, 'monocular',
                       0.9, '[]', 120, 'food101/pizza', 'food101/lasagna')""",
            """INSERT INTO ml.training_sample (id, user_id, source, licence, object_key,
               label_key, label_status)
               VALUES (gen_random_uuid(), :u, 'user_contributed', 'user-consent',
                       'u/' || :u || '/s.jpg', 'food101/pizza', 'user_confirmed')""",
        ):
            conn.execute(text(statement), params)
    return ids


# ---- Seed data and generated columns ----


def test_the_food101_vocabulary_is_seeded(conn: Connection):
    keys = list(conn.execute(text("SELECT key FROM ml.label WHERE taxonomy = 'food101'")).scalars())
    assert len(keys) == 101
    assert "food101/apple_pie" in keys
    name = conn.execute(text("SELECT display_name FROM ml.label WHERE key = 'food101/apple_pie'"))
    assert name.scalar() == "Apple pie"


def test_search_name_is_lowercase_and_unaccented(conn: Connection):
    food_id = new_id()
    conn.execute(
        text("""INSERT INTO nutrition.food (id, source, name, brand, kcal, protein_g,
        carbs_g, fat_g, quality) VALUES (:id, 'off', 'Crème Brûlée', 'Señor', 300, 4, 30, 18,
        'label')"""),
        {"id": food_id},
    )
    search = conn.execute(
        text("SELECT search_name FROM nutrition.food WHERE id = :id"), {"id": food_id}
    )
    assert search.scalar() == "creme brulee senor"


def test_was_corrected_follows_the_users_choice(conn: Connection, world):
    rows = conn.execute(text("SELECT was_corrected FROM ml.recognition_event")).scalars()
    assert set(rows) == {True}


# ---- DB-1: constraints ----

BAD_ROWS = {
    "a custom food needs an owner": """INSERT INTO nutrition.food (id, source, name, kcal,
        protein_g, carbs_g, fat_g, quality) VALUES (:new, 'custom', 'X', 1, 1, 1, 1, 'user')""",
    "a shared food has no owner": """INSERT INTO nutrition.food (id, source, owner_user_id, name,
        kcal, protein_g, carbs_g, fat_g, quality)
        VALUES (:new, 'usda_foundation', :a, 'X', 1, 1, 1, 1, 'lab')""",
    "100 g can't hold more than 101 g of macros": """INSERT INTO nutrition.food (id, source,
        name, kcal, protein_g, carbs_g, fat_g, quality)
        VALUES (:new, 'usda_foundation', 'X', 500, 60, 40, 2, 'lab')""",
    "kcal per 100 g at most 910": """INSERT INTO nutrition.food (id, source, name, kcal,
        protein_g, carbs_g, fat_g, quality)
        VALUES (:new, 'usda_foundation', 'X', 911, 0, 0, 100, 'lab')""",
    "food source": """INSERT INTO nutrition.food (id, source, name, kcal, protein_g, carbs_g,
        fat_g, quality) VALUES (:new, 'wikipedia', 'X', 1, 1, 1, 1, 'lab')""",
    "source and source_ref are unique": """INSERT INTO nutrition.food (id, source, source_ref,
        name, kcal, protein_g, carbs_g, fat_g, quality)
        VALUES (:new, 'off', 'dup', 'X', 1, 1, 1, 1, 'label'),
               (gen_random_uuid(), 'off', 'dup', 'Y', 1, 1, 1, 1, 'label')""",
    "a barcode is 14 digits": """INSERT INTO nutrition.food_barcode (gtin, food_id)
        VALUES ('0123456789012', :shared)""",
    "a label key is taxonomy/name": """INSERT INTO ml.label (key, taxonomy, display_name)
        VALUES ('Pizza', 'food101', 'Pizza')""",
    "cooking method": """INSERT INTO nutrition.label_food_map (label_key, cooking_method,
        food_id, mapped_by) VALUES ('food101/pizza', 'microwaved', :shared, 'curated')""",
    "a map needs a known label": """INSERT INTO nutrition.label_food_map (label_key, food_id,
        mapped_by) VALUES ('food101/unicorn', :shared, 'curated')""",
    "meal type": """UPDATE nutrition.meal SET meal_type = 'brunch' WHERE id = :a_meal""",
    "a meal holds at most 50 items": """UPDATE nutrition.meal SET item_count = 51
        WHERE id = :a_meal""",
    "an item weighs 0..5000 g": """UPDATE nutrition.meal_item SET quantity_g = 5000.1
        WHERE user_id = :a""",
    "an item can't use another user's meal (DB-3)": """INSERT INTO nutrition.meal_item (user_id,
        id, meal_id, food_id, display_name, quantity_g, kcal, protein_g, carbs_g, fat_g)
        VALUES (:a, :new, :b_meal, :shared, 'X', 1, 1, 1, 1, 1)""",
    "target kcal 1000..6000": """INSERT INTO nutrition.target (user_id, effective_from, kcal,
        protein_g, carbs_g, fat_g, method, inputs)
        VALUES (:a, '2026-12-01', 900, 100, 100, 50, 'manual', '{}')""",
    "one target per user and day": """INSERT INTO nutrition.target (user_id, effective_from,
        kcal, protein_g, carbs_g, fat_g, method, inputs)
        VALUES (:a, '2026-11-01', 2000, 100, 100, 50, 'manual', '{}')""",
    "model task": """INSERT INTO ml.model_version (id, task, version, artifact_uri,
        artifact_sha256, metrics, training_data_manifest, status)
        VALUES (:new, 'mind_reader', 'v1', 's3://m', '\\x00', '{}', 'm', 'candidate')""",
    "only one model serves per task": """UPDATE ml.model_version SET status = 'serving'
        WHERE task = 'food_classifier'""",
    "a recognition's depth source": """UPDATE ml.recognition_event SET depth_source = 'sonar'
        WHERE user_id = :a""",
    "a user-contributed sample has a user, others don't": """INSERT INTO ml.training_sample
        (id, user_id, source, licence, object_key, label_key, label_status)
        VALUES (:new, :a, 'in_house', 'in-house', 'k/new.jpg', 'food101/pizza', 'model')""",
    "every sample has a licence": """INSERT INTO ml.training_sample (id, source, object_key,
        label_key, label_status) VALUES (:new, 'licensed', 'k/x.jpg', 'food101/pizza', 'model')""",
}


@pytest.mark.parametrize("statement", BAD_ROWS.values(), ids=BAD_ROWS.keys())
def test_db1_constraint_rejects_a_bad_row(conn: Connection, world, statement):
    if "serving" in statement:
        _model(conn)  # two candidates, so promoting both breaks the one-serving rule
    params = {
        "a": world["a"],
        "a_meal": world["a_meal"],
        "b_meal": world["b_meal"],
        "shared": world["shared_food"],
        "new": new_id(),
    }
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(text(statement), params)


# ---- DB-2: row-level security ----

OWNED = (
    "nutrition.meal",
    "nutrition.meal_item",
    "nutrition.daily_summary",
    "nutrition.target",
    "nutrition.user_food_recent",
    "ml.recognition_event",
    "ml.training_sample",
)


@pytest.mark.parametrize("table", OWNED)
def test_db2_each_user_sees_and_changes_only_their_own_rows(conn: Connection, world, table):
    _act_as(conn, "app_api", world["a"])
    assert set(conn.execute(text(f"SELECT user_id FROM {table}")).scalars()) == {world["a"]}
    b = {"b": world["b"]}
    assert (
        conn.execute(text(f"UPDATE {table} SET user_id = user_id WHERE user_id = :b"), b).rowcount
        == 0
    )
    assert conn.execute(text(f"DELETE FROM {table} WHERE user_id = :b"), b).rowcount == 0


@pytest.mark.parametrize("table", (*OWNED, "nutrition.recipe_ingredient"))
def test_db2_with_no_user_set_nothing_is_visible(conn: Connection, world, table):
    _act_as(conn, "app_api", None)
    assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


def test_db2_foods_shared_rows_are_public_custom_rows_are_private(conn: Connection, world):
    _act_as(conn, "app_api", world["a"])
    visible = set(conn.execute(text("SELECT id FROM nutrition.food")).scalars())
    assert world["shared_food"] in visible
    assert {world["a_custom"], world["a_recipe"]} <= visible
    assert not {world["b_custom"], world["b_recipe"]} & visible


@pytest.mark.parametrize("attempt", ("edit", "create"))
def test_db2_the_api_cannot_create_or_edit_a_shared_food(conn: Connection, world, attempt):
    _act_as(conn, "app_api", world["a"])
    with pytest.raises(ProgrammingError, match="row-level security"):
        with conn.begin_nested():
            if attempt == "edit":
                conn.execute(
                    text("UPDATE nutrition.food SET name = 'X' WHERE id = :f"),
                    {"f": world["shared_food"]},
                )
            else:
                _food(conn)


def test_db2_recipe_ingredients_follow_the_recipes_owner(conn: Connection, world):
    _act_as(conn, "app_api", world["a"])
    recipes = set(
        conn.execute(text("SELECT recipe_food_id FROM nutrition.recipe_ingredient")).scalars()
    )
    assert recipes == {world["a_recipe"]}


def test_the_api_cannot_delete_from_catalogues(conn: Connection, world):
    _act_as(conn, "app_api", world["a"])
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text("DELETE FROM nutrition.food WHERE id = :f"), {"f": world["a_custom"]})


# ---- DB-5: NO ACTION on food (prd/01 §2.8) ----


def test_db5_deleting_a_user_whose_meals_use_their_custom_food_succeeds(conn: Connection, world):
    conn.execute(text("DELETE FROM identity.app_user WHERE id = :a"), {"a": world["a"]})
    conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # run the commit-time checks now
    left = conn.execute(
        text("SELECT count(*) FROM nutrition.food WHERE owner_user_id = :a"), {"a": world["a"]}
    )
    assert left.scalar() == 0


def test_a_food_that_meals_use_cannot_be_deleted(conn: Connection, world):
    with pytest.raises(IntegrityError, match="foreign key"):
        with conn.begin_nested():
            conn.execute(text("DELETE FROM nutrition.food WHERE id = :f"), {"f": world["b_custom"]})
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # the check runs at commit


# ---- Recognition partitions and clean-up ----


def test_recognition_events_have_four_monthly_partitions_owned_by_app_owner(conn: Connection):
    owners = conn.execute(text("""
        SELECT pg_get_userbyid(c.relowner) FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
         WHERE i.inhparent = 'ml.recognition_event'::regclass"""))
    assert list(owners.scalars()) == ["app_owner"] * 4


def test_the_worker_can_add_partitions_and_they_belong_to_app_owner(conn: Connection):
    _act_as(conn, "app_worker", None)
    assert (
        conn.execute(text("SELECT ops.ensure_partitions('ml.recognition_event', 5)")).scalar() == 2
    )
    conn.execute(text("RESET ROLE"))
    owners = conn.execute(text("""
        SELECT DISTINCT pg_get_userbyid(c.relowner) FROM pg_inherits i
          JOIN pg_class c ON c.oid = i.inhrelid
         WHERE i.inhparent = 'ml.recognition_event'::regclass"""))
    assert list(owners.scalars()) == ["app_owner"]


def test_the_api_cannot_add_partitions(conn: Connection):
    _act_as(conn, "app_api", None)
    with pytest.raises(ProgrammingError, match="permission denied"):
        with conn.begin_nested():
            conn.execute(text("SELECT ops.ensure_partitions('ml.recognition_event', 5)"))


def test_deleting_a_users_recognitions_and_samples_queues_their_images(conn: Connection, world):
    conn.execute(
        text("UPDATE ml.recognition_event SET image_object_key = 'u/' || user_id || '/r.jpg'")
    )
    conn.execute(text("DELETE FROM identity.app_user WHERE id = :a"), {"a": world["a"]})
    queued = set(conn.execute(text("SELECT object_key FROM ops.object_gc")).scalars())
    assert queued == {f"u/{world['a']}/r.jpg", f"u/{world['a']}/s.jpg"}


# ---- DB-7 and DB-8: concurrent meal writes (prd/01 §15.1, §15.5) ----


@pytest.fixture
def committed_user(engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    """A committed user and food, for tests whose threads each use their own connection."""
    with engine.begin() as conn:
        user_id = _user(conn, f"{uuid.uuid4().hex[:8]}@race.example")
        food_id = _food(conn, owner=user_id)
    yield user_id, food_id
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM identity.app_user WHERE id = :u"), {"u": user_id})


def _run_together(*jobs: Callable[[], None]) -> list[BaseException]:
    errors: list[BaseException] = []

    def wrap(job: Callable[[], None]) -> None:
        try:
            job()
        except BaseException as exc:  # reported by the caller; a thread can't fail a test
            errors.append(exc)

    threads = [threading.Thread(target=wrap, args=(job,)) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return errors


def _summary(engine: Engine, user_id: uuid.UUID, day: date) -> tuple:
    with engine.connect() as conn:
        return conn.execute(
            text("""SELECT kcal, meal_count, target_kcal FROM nutrition.daily_summary
                    WHERE user_id = :u AND local_date = :d"""),
            {"u": user_id, "d": day},
        ).one()


def test_db7_ten_parallel_meal_saves_add_up_exactly(engine: Engine, committed_user):
    user_id, food_id = committed_user
    start = threading.Barrier(10, timeout=15)

    def save(kcal: int) -> Callable[[], None]:
        def job() -> None:
            with engine.begin() as conn:
                _act_as(conn, "app_api", user_id)
                start.wait()
                lock_days(conn, user_id, [DAY])
                meal_id = _meal(conn, user_id, food_id, kcal=kcal)
                recompute_meal(conn, user_id, meal_id)
                recompute_days(conn, user_id, [DAY])

        return job

    errors = _run_together(*(save(kcal) for kcal in range(100, 1100, 100)))

    assert not errors
    kcal, meal_count, target_kcal = _summary(engine, user_id, DAY)
    assert (kcal, meal_count) == (Decimal(sum(range(100, 1100, 100))), 10)
    assert target_kcal is None  # the day was created even though no target exists


def test_db7_the_new_day_copies_the_target_in_force(engine: Engine, committed_user):
    user_id, food_id = committed_user
    with engine.begin() as conn:
        for effective, kcal in (("2026-10-01", 2000), ("2026-11-01", 2300), ("2026-12-01", 2500)):
            conn.execute(
                text("""INSERT INTO nutrition.target (user_id, effective_from, kcal,
                protein_g, carbs_g, fat_g, method, inputs)
                VALUES (:u, :e, :k, 150, 200, 70, 'manual', '{}')"""),
                {"u": user_id, "e": effective, "k": kcal},
            )
        _act_as(conn, "app_api", user_id)
        lock_days(conn, user_id, [DAY])
        recompute_days(conn, user_id, [DAY])
    assert _summary(engine, user_id, DAY) == (Decimal(0), 0, Decimal(2300))


def _move(
    engine: Engine,
    user_id: uuid.UUID,
    meal_id: uuid.UUID,
    src: date,
    dst: date,
    lock_order: Callable[[list[date]], list[date]],
    between: threading.Barrier,
) -> None:
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '10s'"))
        first, second = lock_order([src, dst])
        lock_days(conn, user_id, [first])
        between.wait()
        lock_days(conn, user_id, [second])
        conn.execute(
            text("UPDATE nutrition.meal SET local_date = :d WHERE user_id = :u AND id = :m"),
            {"d": dst, "u": user_id, "m": meal_id},
        )
        recompute_days(conn, user_id, [src, dst])


def _two_days_with_a_meal_each(engine: Engine, user_id, food_id) -> tuple[uuid.UUID, uuid.UUID]:
    monday, tuesday = DAY, DAY + timedelta(days=1)
    with engine.begin() as conn:
        meals = []
        for day, kcal in ((monday, 300), (tuesday, 500)):
            lock_days(conn, user_id, [day])
            meal_id = _meal(conn, user_id, food_id, day=day, kcal=kcal)
            recompute_meal(conn, user_id, meal_id)
            recompute_days(conn, user_id, [day])
            meals.append(meal_id)
    return meals[0], meals[1]


def test_db8_opposite_moves_in_ascending_lock_order_do_not_deadlock(engine: Engine, committed_user):
    user_id, food_id = committed_user
    monday, tuesday = DAY, DAY + timedelta(days=1)
    on_monday, on_tuesday = _two_days_with_a_meal_each(engine, user_id, food_id)
    # Both lock Monday first, so the second mover waits for the first to commit and neither
    # ever holds a lock the other needs. No pause between the two locks: a barrier there
    # would make the first mover wait on a second mover that is itself waiting on Monday.
    no_pause = threading.Barrier(1)
    errors = _run_together(
        lambda: _move(engine, user_id, on_monday, monday, tuesday, sorted, no_pause),
        lambda: _move(engine, user_id, on_tuesday, tuesday, monday, sorted, no_pause),
    )
    assert not errors
    assert _summary(engine, user_id, monday)[:2] == (Decimal(500), 1)
    assert _summary(engine, user_id, tuesday)[:2] == (Decimal(300), 1)


def test_db8_control_locking_in_request_order_does_deadlock(engine: Engine, committed_user):
    user_id, food_id = committed_user
    monday, tuesday = DAY, DAY + timedelta(days=1)
    on_monday, on_tuesday = _two_days_with_a_meal_each(engine, user_id, food_id)
    gate = threading.Barrier(2, timeout=10)
    as_given: Callable[[list[date]], list[date]] = list
    errors = _run_together(
        lambda: _move(engine, user_id, on_monday, monday, tuesday, as_given, gate),
        lambda: _move(engine, user_id, on_tuesday, tuesday, monday, as_given, gate),
    )
    assert any(isinstance(e, OperationalError) and "deadlock detected" in str(e) for e in errors)
