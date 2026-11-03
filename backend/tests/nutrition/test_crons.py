"""The M3 cron jobs (prd/11 §6): the weekly recognition report and the USDA release check."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.core.uuid7 import new_id
from scripts import recognition_weekly_report as weekly
from scripts.usda_release_check import latest_releases, newer

# Late in next month: both weeks fall inside partitions the baseline already created.
_today = datetime.now(UTC)
NOW = (_today.replace(day=1) + timedelta(days=32)).replace(day=21, hour=6, minute=0)


def _events(db, label, day, photos, llm_photos, corrected):
    with db.engine.begin() as conn:
        model = conn.execute(text("SELECT id FROM ml.model_version LIMIT 1")).scalar()
        if model is None:
            model = new_id()
            conn.execute(text("""INSERT INTO ml.model_version (id, task, version, artifact_uri,
                artifact_sha256, metrics, training_data_manifest, status)
                VALUES (:m, 'food_classifier', 'cls-1', 'x', '\\x00', '{}', 'm', 'serving')"""),
                         {"m": model})  # fmt: skip
        user = conn.execute(text("SELECT id FROM identity.app_user LIMIT 1")).scalar()
        if user is None:
            user = new_id()
            conn.execute(
                text("""INSERT INTO identity.app_user (id, email, display_name, birth_date)
                                 VALUES (:u, 'w@example.com', 'W', '1990-01-01')"""),
                {"u": user},
            )
        for i in range(photos):
            conn.execute(text("""INSERT INTO ml.recognition_event (user_id, created_at, id,
                photo_id, classifier_version_id, depth_source, gate_food_prob, top_k, llm_used,
                predicted_label, chosen_label, latency_ms)
                VALUES (:u, :at, :id, :id, :m, 'monocular', 0.9, '{}', :llm, :label, :chosen,
                        900)"""),
                {"u": user, "at": day, "id": new_id(), "m": model, "llm": i < llm_photos,
                 "label": label,
                 "chosen": "food101/waffles" if i < corrected else label})  # fmt: skip


def test_the_weekly_report_raises_both_alerts_and_records_its_run(db):
    with db.engine.begin() as conn:
        conn.execute(text("DELETE FROM ml.recognition_event"))
        conn.execute(text("DELETE FROM ml.model_version"))
    _events(db, "food101/pancakes", NOW - timedelta(days=10), 10, 0, 1)  # last week: 10% wrong
    _events(db, "food101/pancakes", NOW - timedelta(days=2), 10, 4, 3)  # this week: 30% wrong
    result = weekly.run(db, NOW)
    assert result["items"] == 10 and result["correction_rate"] == 0.3
    assert any("fallback share 40%" in a for a in result["alerts"])
    assert any("food101/pancakes: correction rate 10% -> 30%" in a for a in result["alerts"])
    with db.engine.connect() as conn:
        status = conn.execute(text("""SELECT status FROM ops.job
                                       WHERE kind = 'cron:recognition_weekly_report'""")).scalar()
    assert status == "succeeded"


def test_a_quiet_week_raises_nothing(db):
    with db.engine.begin() as conn:
        conn.execute(text("DELETE FROM ml.recognition_event"))
    _events(db, "food101/pancakes", NOW - timedelta(days=2), 10, 1, 0)
    assert weekly.run(db, NOW)["alerts"] == []


PAGE = """
<a href="fdc-datasets/FoodData_Central_foundation_food_csv_2026-04-30.zip">
<a href="fdc-datasets/FoodData_Central_foundation_food_csv_2026-10-29.zip">
<a href="fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip">
<a href="fdc-datasets/FoodData_Central_survey_food_csv_2024-10-31.zip">
<a href="fdc-datasets/FoodData_Central_branded_food_csv_2026-10-29.zip">
"""


def test_the_release_check_finds_only_newer_releases(db):
    releases = latest_releases(PAGE)
    assert releases["usda_foundation"][0] == "2026-10-29"
    assert set(releases) == {"usda_foundation", "usda_sr_legacy", "usda_fndds"}  # no branded
    with db.engine.begin() as conn:
        conn.execute(text("""INSERT INTO nutrition.food (id, source, source_ref, source_version,
            name, kcal, protein_g, carbs_g, fat_g, quality)
            VALUES (:id, 'usda_sr_legacy', '1', '2018-04', 'Lard', 902, 0, 0, 100, 'lab')"""),
                     {"id": new_id()})  # fmt: skip
        assert set(newer(conn, releases)) == {"usda_foundation", "usda_fndds"}
