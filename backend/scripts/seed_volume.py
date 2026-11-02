"""
scripts/seed_volume.py
======================

WHY THIS FILE EXISTS
--------------------
An index that's missing or unusable only shows on a realistic amount of data: with 50 rows,
a sequential scan is the right plan, and nothing looks wrong. prd/01 §13 asks for 50,000
users' worth of rows in the hot tables, plus one **target user** with two years of heavy
history. The EXPLAIN harness (DB-12) measures every named query against that user.

HOW IT WORKS
------------
Everything is generated inside Postgres with `generate_series`, so seeding is a handful of
statements and no data crosses the network. Rows are spread over time the way real use
spreads them: meals over the last 30 days for the crowd, and two years for the target user.
That also means past monthly partitions must exist, so the seed creates them first. The
values are plausible, not random noise, so `CHECK` constraints hold and the planner's
statistics look like production's.

The seed runs as a superuser (it bypasses row-level security) and ends with `ANALYZE`.

    python scripts/seed_volume.py postgresql+psycopg://...   # or call seed(conn, users=...)
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

from sqlalchemy import Connection, create_engine, text

TARGET_USER = uuid.UUID("01900000-0000-7000-8000-000000000001")
TARGET_EXERCISE = uuid.UUID("01900000-0000-7000-8000-0000000000e1")
SERVING_MODEL = uuid.UUID("01900000-0000-7000-8000-0000000000a1")
DEFAULT_USERS = 50_000
PARTITIONED = ("coach.message", "coach.api_turn", "ml.recognition_event", "ops.ai_usage_event")

# Food-name pieces for a realistic trigram distribution in search (Q20).
WORDS = (
    "chicken beef lamb salmon tuna rice pasta bread oat lentil chickpea bean potato tomato "
    "onion garlic spinach yogurt cheese milk egg apple banana orange date fig almond walnut "
    "hummus falafel shawarma kebab soup salad curry stew pizza burger noodle tofu quinoa"
).split()
STYLES = ("raw grilled fried baked boiled steamed roasted sauteed plain spiced").split()
# Plus every word of the Food-101 dish names, for a wider vocabulary like a real catalogue's.
_LABELS = Path(__file__).resolve().parents[1] / "models" / "labels_food101.json"
WORDS = tuple(
    sorted(
        set(WORDS)
        | {
            w
            for name in json.loads(_LABELS.read_text()).values()
            for w in name.split("_")
            if len(w) > 2
        }
    )
)
# prd/01 §5.1: about 1-2 million Open Food Facts rows next to ~25,000 generic foods. The seed
# keeps that proportion at a size CI can build in about a minute.
BRANDED_FOODS = 300_000


def _past_partitions(conn: Connection, months: int) -> None:
    for parent in PARTITIONED:
        schema, table = parent.split(".")
        conn.execute(text(f"""
            DO $$ DECLARE m date; BEGIN
              FOR i IN 1..{months} LOOP
                m := (date_trunc('month', now() AT TIME ZONE 'UTC')
                      - make_interval(months => i))::date;
                EXECUTE format('CREATE TABLE IF NOT EXISTS {schema}.%I PARTITION OF {parent}
                                FOR VALUES FROM (%L) TO (%L)',
                               '{table}_p' || to_char(m, 'YYYYMM'), m::text || ' 00:00:00+00',
                               (m + interval '1 month')::date::text || ' 00:00:00+00');
                EXECUTE format('ALTER TABLE {schema}.%I OWNER TO app_owner',
                               '{table}_p' || to_char(m, 'YYYYMM'));
              END LOOP;
            END $$"""))


STATEMENTS = [
    # ---- catalogues ----
    """INSERT INTO nutrition.food (id, source, source_ref, name, kcal, protein_g, carbs_g, fat_g,
         fiber_g, quality)
       SELECT gen_random_uuid(), 'usda_sr_legacy', 'sr-' || g,
              initcap(w1.w || ', ' || s.s || ' ' || w2.w), 50 + (g % 500), (g % 30), (g % 50),
              (g % 20), (g % 10), 'lab'
         FROM generate_series(1, 20000) g
         CROSS JOIN LATERAL (SELECT (WORDS_ARR)[1 + (g % cardinality(WORDS_ARR))] AS w) w1
         CROSS JOIN LATERAL (SELECT (WORDS_ARR)[1 + ((g / 7) % cardinality(WORDS_ARR))] AS w) w2
         CROSS JOIN LATERAL (SELECT (STYLES_ARR)[1 + ((g / 3) % cardinality(STYLES_ARR))] AS s)
           s""",
    """INSERT INTO nutrition.food (id, source, source_ref, name, brand, kcal, protein_g, carbs_g,
         fat_g, quality)
       SELECT gen_random_uuid(), 'off', 'off-' || g, initcap((WORDS_ARR)[1 + (g % 40)] || ' snack'),
              'Brand ' || (g % 300), 100 + (g % 400), (g % 20), (g % 60), (g % 20), 'label'
         FROM generate_series(1, :branded) g""",
    """INSERT INTO nutrition.food_barcode (gtin, food_id)
       SELECT lpad(((row_number() OVER ()) * 10)::text, 14, '0'), id
         FROM nutrition.food WHERE source = 'off'""",
    """INSERT INTO nutrition.label_food_map (label_key, cooking_method, food_id, mapped_by)
       SELECT l.key, 'none', f.id, 'curated'
         FROM (SELECT key, row_number() OVER (ORDER BY key) AS n FROM ml.label) l
         JOIN (SELECT id, row_number() OVER (ORDER BY id) AS n FROM nutrition.food
                WHERE source = 'usda_sr_legacy') f ON f.n = l.n""",
    """INSERT INTO training.exercise (id, slug, name, pattern, primary_muscle, mechanic, level,
         is_bodyweight, instructions, source, licence)
       SELECT CASE WHEN g = 1 THEN :exercise ELSE gen_random_uuid() END, 'ex_' || g,
              'Exercise ' || g,
              'pattern_' || (g % 12), 'muscle_' || (g % 15), 'compound', 'beginner', false,
              'Do it.', 'in_house', 'in-house'
         FROM generate_series(1, 600) g""",
    """INSERT INTO training.program_template (id, slug, version, goal, level, days_per_week,
         location, weeks, author, status, body)
       VALUES (gen_random_uuid(), 'seed_template', 1, 'strength', 'beginner', 3, 'gym', 8, 'seed',
               'published', '{}')""",
    """INSERT INTO ml.model_version (id, task, version, artifact_uri, artifact_sha256, metrics,
         training_data_manifest, status)
       VALUES (:model, 'food_classifier', 'seed-1', 's3://seed', '\\x00', '{}', 'seed.json',
               'serving')""",
    # ---- the crowd ----
    """CREATE TEMP TABLE seed_user ON COMMIT DROP AS
       SELECT g AS n, CASE WHEN g = 1 THEN :target ELSE gen_random_uuid() END AS id
         FROM generate_series(1, :users) g""",
    """INSERT INTO identity.app_user (id, email, password_hash, display_name, birth_date)
       SELECT id, 'user' || n || '@volume.example', 'argon2', 'User ' || n,
              DATE '1970-01-01' + (n % 15000) FROM seed_user""",
    """INSERT INTO identity.refresh_token (user_id, id, family_id, token_hash, expires_at)
       SELECT id, gen_random_uuid(), gen_random_uuid(), decode(md5(id::text), 'hex'),
              now() + interval '30 days' FROM seed_user""",
    """INSERT INTO identity.consent_event (user_id, id, purpose, document_version, granted, source,
         created_at)
       SELECT u.id, gen_random_uuid(), p, 'v1', true, 'onboarding', now() - interval '20 days'
         FROM seed_user u CROSS JOIN unnest(ARRAY['terms','privacy','health_data']) p""",
    """INSERT INTO billing.entitlement (user_id, tier, status)
       SELECT id, CASE WHEN n % 20 = 0 THEN 'pro' ELSE 'free' END,
              CASE WHEN n % 20 = 0 THEN 'active' ELSE 'none' END FROM seed_user""",
    # Meals: 10 per user over the last 30 days, two items each.
    """INSERT INTO nutrition.meal (user_id, id, occurred_at, local_date, meal_type, source, kcal,
         protein_g, carbs_g, fat_g, item_count)
       SELECT u.id, gen_random_uuid(), now() - make_interval(hours => (m * 71 + u.n) % 720),
              (now() - make_interval(hours => (m * 71 + u.n) % 720))::date,
              (ARRAY['breakfast','lunch','dinner','snack'])[1 + m % 4], 'search', 500, 30, 60, 15, 2
         FROM seed_user u CROSS JOIN generate_series(1, 10) m WHERE u.n > 1""",
    # The target user: 3 meals a day for two years.
    """INSERT INTO nutrition.meal (user_id, id, occurred_at, local_date, meal_type, source, kcal,
         protein_g, carbs_g, fat_g, item_count)
       SELECT :target, gen_random_uuid(), d + make_interval(hours => 8 + 5 * m), d::date,
              (ARRAY['breakfast','lunch','dinner'])[m + 1], 'search', 600, 35, 70, 18, 2
         FROM generate_series(now() - interval '730 days', now(), interval '1 day') d
         CROSS JOIN generate_series(0, 2) m""",
    """INSERT INTO nutrition.meal_item (user_id, id, meal_id, food_id, display_name, quantity_g,
         kcal, protein_g, carbs_g, fat_g, position)
       SELECT m.user_id, gen_random_uuid(), m.id,
              f.ids[1 + (abs(hashtext(m.id::text)) + p) % 1000], 'Item', 150, 250, 15, 30, 7, p
         FROM nutrition.meal m CROSS JOIN generate_series(0, 1) p
         CROSS JOIN (SELECT array_agg(id) AS ids FROM (SELECT id FROM nutrition.food
                      WHERE source = 'usda_sr_legacy' ORDER BY id LIMIT 1000) x) f""",
    """INSERT INTO nutrition.daily_summary (user_id, local_date, kcal, protein_g, carbs_g, fat_g,
         meal_count)
       SELECT user_id, local_date, sum(kcal), sum(protein_g), sum(carbs_g), sum(fat_g), count(*)
         FROM nutrition.meal GROUP BY user_id, local_date""",
    """INSERT INTO nutrition.user_food_recent (user_id, food_id, last_used_at, use_count)
       SELECT DISTINCT ON (i.user_id, i.food_id) i.user_id, i.food_id, now(), 1
         FROM nutrition.meal_item i""",
    # Custom foods for 1 in 10 users.
    """INSERT INTO nutrition.food (id, source, owner_user_id, name, kcal, protein_g, carbs_g,
         fat_g, quality)
       SELECT gen_random_uuid(), 'custom', id, 'My ' || (WORDS_ARR)[1 + n % 40] || ' bowl',
              400, 20, 40, 15, 'user' FROM seed_user WHERE n % 10 = 1""",
    # Training: an active plan for 1 in 20 users (and the target), with 24 sessions.
    """INSERT INTO training.plan (user_id, id, status, kind, template_id, starts_on, ends_on,
         generated_by, engine_version, snapshot)
       SELECT u.id, gen_random_uuid(), 'active', 'starter', t.id, current_date - 14,
              current_date + 42, 'engine', 'seed', '{}'
         FROM seed_user u CROSS JOIN training.program_template t WHERE u.n % 20 = 1""",
    """INSERT INTO training.plan_session (user_id, id, plan_id, week_no, day_no, scheduled_on,
         title)
       SELECT p.user_id, gen_random_uuid(), p.id, w, d, p.starts_on + 7 * (w - 1) + d - 1,
              'W' || w || 'D' || d
         FROM training.plan p CROSS JOIN generate_series(1, 8) w
         CROSS JOIN unnest(ARRAY[1, 3, 5]) d""",
    """INSERT INTO training.plan_exercise (user_id, id, plan_session_id, position, exercise_id,
         sets, rep_min, rep_max)
       SELECT s.user_id, gen_random_uuid(), s.id, pos, :exercise, 3, 8, 12
         FROM training.plan_session s CROSS JOIN generate_series(0, 4) pos""",
    """INSERT INTO training.workout (user_id, id, started_at, local_date, source)
       SELECT u.id, gen_random_uuid(), now() - make_interval(days => w * 3 + u.n % 3),
              (now() - make_interval(days => w * 3 + u.n % 3))::date, 'app'
         FROM seed_user u CROSS JOIN generate_series(1, 2) w WHERE u.n > 1 AND u.n % 2 = 0""",
    """INSERT INTO training.workout (user_id, id, started_at, local_date, source)
       SELECT :target, gen_random_uuid(), d, d::date, 'app'
         FROM generate_series(now() - interval '730 days', now(), interval '43 hours') d""",
    """INSERT INTO training.workout_set (user_id, id, workout_id, exercise_id, set_no, reps,
         load_kg, is_warmup, completed_at)
       SELECT w.user_id, gen_random_uuid(), w.id,
              CASE WHEN s <= 5 THEN :exercise ELSE e.ids[s] END,
              s, 8, 40 + s, s = 1, w.started_at + make_interval(mins => s * 3)
         FROM training.workout w CROSS JOIN generate_series(1, 12) s
         CROSS JOIN (SELECT array_agg(id ORDER BY id) AS ids FROM training.exercise) e""",
    """INSERT INTO training.exercise_progress (user_id, exercise_id, last_performed_at,
         sessions_count)
       SELECT user_id, exercise_id, max(completed_at), count(*) FROM training.workout_set
        GROUP BY user_id, exercise_id""",
    # Body.
    """INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source)
       SELECT u.id, gen_random_uuid(), now() - make_interval(days => d), current_date - d,
              70 + u.n % 30, 'manual'
         FROM seed_user u CROSS JOIN generate_series(0, 4) d WHERE u.n > 1""",
    """INSERT INTO body.weight_entry (user_id, id, measured_at, local_date, weight_kg, source)
       SELECT :target, gen_random_uuid(), now() - make_interval(days => d), current_date - d,
              85 - d * 0.01, 'manual' FROM generate_series(0, 729) d""",
    """INSERT INTO body.inbody_result (user_id, id, measured_at, local_date, source, weight_kg,
         confirmed_at)
       SELECT :target, gen_random_uuid(), now() - make_interval(days => d * 30), current_date,
              'photo_extract', 85, now() FROM generate_series(0, 23) d""",
    # Coach: 4 recent messages per user; 10 a day for two years for the target.
    """INSERT INTO coach.message (user_id, created_at, id, role, content)
       SELECT u.id, now() - make_interval(hours => m * 5 + u.n % 24), gen_random_uuid(),
              (ARRAY['user','assistant'])[1 + m % 2], 'Seed message ' || m
         FROM seed_user u CROSS JOIN generate_series(1, 4) m WHERE u.n > 1""",
    """INSERT INTO coach.message (user_id, created_at, id, role, content)
       SELECT :target, t, gen_random_uuid(), 'user', 'Long history'
         FROM generate_series(now() - interval '700 days', now(), interval '144 minutes') t""",
    """INSERT INTO coach.context_state (user_id, epoch_no, epoch_started_at)
       SELECT id, 3, now() - interval '10 days' FROM seed_user""",
    """INSERT INTO coach.api_turn (user_id, created_at, id, epoch_no, seq, role, content)
       SELECT :target, now() - interval '700 days' + make_interval(hours => s), gen_random_uuid(),
              CASE WHEN s > 16560 THEN 3 ELSE s / 6000 END, s, 'user', '[]'
         FROM generate_series(1, 16800) s""",
    """INSERT INTO coach.memory_fact (user_id, id, kind, content, superseded_at)
       SELECT u.id, gen_random_uuid(), 'preference', 'Fact ' || f,
              CASE WHEN f % 3 = 0 THEN now() END
         FROM seed_user u CROSS JOIN generate_series(1, 3) f""",
    # ML: two recognitions a day for the target, and some for the crowd.
    """INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id, classifier_version_id,
         depth_source, gate_food_prob, top_k, latency_ms, predicted_label, chosen_label)
       SELECT u.id, now() - make_interval(hours => u.n % 600), gen_random_uuid(), gen_random_uuid(),
              :model, 'monocular', 0.9, '[]', 120, 'food101/pizza', 'food101/pizza'
         FROM seed_user u WHERE u.n % 2 = 0""",
    """INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id, classifier_version_id,
         depth_source, gate_food_prob, top_k, latency_ms, predicted_label, chosen_label)
       SELECT :target, t, gen_random_uuid(), gen_random_uuid(), :model, 'monocular', 0.9, '[]',
              120, 'food101/pizza', 'food101/pizza'
         FROM generate_series(now() - interval '700 days', now(), interval '12 hours') t""",
    # Billing and ops.
    """INSERT INTO billing.usage_counter (user_id, feature, period_start, used)
       SELECT id, 'coach_message', current_date - d, 3
         FROM seed_user CROSS JOIN generate_series(0, 2) d""",
    """INSERT INTO billing.provider_event (provider, event_id, event_type, event_at, processed_at)
       SELECT 'revenuecat', 'evt-' || g, 'RENEWAL', now() - make_interval(mins => g),
              CASE WHEN g > 50 THEN now() END FROM generate_series(1, 20000) g""",
    """INSERT INTO ops.notification (user_id, id, category, template_key, scheduled_for, local_date,
         status)
       SELECT u.id, gen_random_uuid(), 'log_reminder', 't', now() - make_interval(days => d),
              current_date - d, CASE WHEN d = 0 AND u.n % 50 = 0 THEN 'scheduled' ELSE 'sent' END
         FROM seed_user u CROSS JOIN generate_series(0, 6) d WHERE u.n % 2 = 1""",
    """INSERT INTO ops.prompt_impression (user_id, id, shown_at, prompt_key, surface)
       SELECT u.id, gen_random_uuid(), now() - make_interval(days => d), 'quota_chat', 'sheet'
         FROM seed_user u CROSS JOIN generate_series(0, 3) d""",
    """INSERT INTO ops.notification_preference (user_id)
       SELECT id FROM seed_user WHERE n % 3 = 0""",
    """INSERT INTO ops.sync_tombstone (user_id, entity, entity_id, deleted_at)
       SELECT u.id, 'meal', gen_random_uuid(), now() - make_interval(days => d)
         FROM seed_user u CROSS JOIN generate_series(0, 2) d""",
    """INSERT INTO ops.job (id, kind, payload, run_at, status)
       SELECT gen_random_uuid(), 'seed', '{}', now() - make_interval(mins => g % 100),
              CASE WHEN g % 100 = 0 THEN 'queued' ELSE 'succeeded' END
         FROM generate_series(1, 50000) g""",
    """INSERT INTO ops.rate_limit (bucket, window_start, hits)
       SELECT 'login:ip:' || g, date_trunc('hour', now()), 1 FROM generate_series(1, 20000) g""",
]


def seed(conn: Connection, users: int = DEFAULT_USERS) -> dict[str, float]:
    """Fill the hot tables; returns seconds taken per phase."""
    timings: dict[str, float] = {}
    started = time.perf_counter()
    _past_partitions(conn, months=25)
    params = {
        "users": users,
        "branded": BRANDED_FOODS,
        "target": TARGET_USER,
        "exercise": TARGET_EXERCISE,
        "model": SERVING_MODEL,
        "words": list(WORDS),
        "styles": list(STYLES),
    }
    for statement in STATEMENTS:
        sql = statement.replace("WORDS_ARR", "CAST(:words AS text[])")
        conn.execute(text(sql.replace("STYLES_ARR", "CAST(:styles AS text[])")), params)
    timings["insert"] = time.perf_counter() - started
    conn.execute(text("ANALYZE"))
    timings["total"] = time.perf_counter() - started
    return timings


if __name__ == "__main__":
    engine = create_engine(sys.argv[1])
    with engine.begin() as connection:
        print(seed(connection, int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_USERS))
