"""
The USDA import, the label-map seed and its check (M3 S1): prd/03 §4, §6.1; R7; F12.

The fixtures are tiny FoodData Central downloads in the official CSV layout. The last test
runs the real release when it has been downloaded to `backend/.data/usda/` (CI downloads it).
"""

from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.session import Database
from app.nutrition import label_map
from app.nutrition.importers import usda
from scripts import import_usda
from tests.nutrition.conftest import FIXTURES

FOUNDATION = FIXTURES / "usda" / "foundation_2026-04-30"
SR_LEGACY = FIXTURES / "usda" / "sr_legacy_2018-04"
FNDDS = FIXTURES / "usda" / "fndds_2024-10-31"
REAL = Path(__file__).resolve().parents[2] / ".data" / "usda"


def _food(db: Database, name: str) -> dict:
    with db.engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM nutrition.food WHERE name = :n"), {"n": name})
        return dict(row.mappings().one())


def _import(db: Database, *folders: Path) -> list[usda.ImportResult]:
    results = []
    for folder in folders:
        with db.transaction() as conn:
            results.append(usda.import_dataset(conn, folder, import_usda.release_of(folder)))
    return results


def test_each_dataset_is_detected_from_its_own_marker_file():
    assert usda.Dataset.detect(FOUNDATION) is usda.Dataset.FOUNDATION
    assert usda.Dataset.detect(SR_LEGACY) is usda.Dataset.SR_LEGACY
    assert usda.Dataset.detect(FNDDS) is usda.Dataset.FNDDS
    with pytest.raises(ValueError):
        usda.Dataset.detect(FIXTURES)


def test_foundation_keeps_only_its_own_foods_and_skips_missing_macros(db):
    (result,) = _import(db, FOUNDATION)
    assert result.imported == 2  # the sample row isn't a food; the fat-less one is skipped
    assert result.skipped == {"missing_macros": 1}
    assert result.release == "2026-04-30"


def test_energy_follows_the_priority_order(db):
    _import(db, FOUNDATION, SR_LEGACY)
    assert float(_food(db, "Fish, salmon, Atlantic, farm raised, raw")["kcal"]) == 203.1  # 2048
    assert float(_food(db, "Chicken, thigh, meat and skin, raw")["kcal"]) == 192.0  # 2047
    assert float(_food(db, "Fish, salmon, pink, cooked, dry heat")["kcal"]) == 153.0  # 1008
    computed = _food(db, "Lasagna, cheese, frozen, prepared")  # no energy row at all
    assert float(computed["kcal"]) == round(4 * 8.3 + 4 * 14 + 9 * 4.9, 1)
    assert computed["quality"] == "estimate"


def test_values_usda_rounds_below_zero_or_past_900_kcal_are_kept(db):
    _import(db, FOUNDATION, SR_LEGACY)
    assert float(_food(db, "Chicken, thigh, meat and skin, raw")["carbs_g"]) == 0.0
    lard = _food(db, "Lard")  # 902 kcal: migration 0002
    assert (float(lard["kcal"]), float(lard["sat_fat_g"])) == (902.0, 39.2)


def test_fndds_nutrient_numbers_are_translated(db):
    """FNDDS writes 205 for carbohydrate; 205.2 (by summation) must not take its place."""
    (result,) = _import(db, FNDDS)
    lasagna = _food(db, "Lasagna with meat")
    assert result.imported == 2
    assert (float(lasagna["carbs_g"]), float(lasagna["fiber_g"])) == (13.6, 1.1)
    assert (lasagna["source"], lasagna["quality"]) == ("usda_fndds", "estimate")
    assert lasagna["food_group"] == "Pasta mixed dishes"


def test_quality_source_version_and_serving(db):
    _import(db, SR_LEGACY)
    salmon = _food(db, "Fish, salmon, pink, cooked, dry heat")
    assert (salmon["source"], salmon["quality"], salmon["source_ref"]) == (
        "usda_sr_legacy",
        "lab",
        "201",
    )
    assert salmon["source_version"] == "2018-04"
    assert float(salmon["sodium_mg"]) == 90.0
    assert salmon["food_group"] == "Finfish and Shellfish Products"
    lasagna = _food(db, "Lasagna, cheese, frozen, prepared")
    assert float(lasagna["default_serving_g"]) == 215.0  # the lowest seq_num, not the package


def test_a_rerun_updates_in_place_and_keeps_ids(db):
    _import(db, SR_LEGACY)
    before = _food(db, "Lard")
    with db.engine.begin() as conn:
        conn.execute(text("UPDATE nutrition.food SET kcal = 1, archived_at = now() WHERE id = :i"),
                     {"i": before["id"]})  # fmt: skip
    _import(db, SR_LEGACY)
    after = _food(db, "Lard")
    with db.engine.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM nutrition.food")).scalar()
    assert after["id"] == before["id"]
    assert (float(after["kcal"]), after["archived_at"]) == (902.0, None)
    assert count == 4


def test_seed_prefers_fndds_for_a_composite_dish_and_lab_data_otherwise(db):
    _import(db, FOUNDATION, SR_LEGACY, FNDDS)
    with db.transaction() as conn:
        planned = label_map.seed(conn)
        rows = {
            (r.label_key, r.cooking_method): r.name
            for r in conn.execute(text("""SELECT m.label_key, m.cooking_method, f.name
                FROM nutrition.label_food_map m JOIN nutrition.food f ON f.id = m.food_id"""))
        }
        problems = label_map.check(conn, {"food101/lasagna", "food101/grilled_salmon"})
    assert problems == []
    assert rows[("food101/lasagna", "none")] == "Lasagna with meat"  # FNDDS beats SR's entrée
    # grilled_salmon defaults to its own method, and only methods that change the food appear
    assert rows[("food101/grilled_salmon", "none")] == "Fish, salmon, pink, cooked, dry heat"
    assert rows[("food101/grilled_salmon", "grilled")] == "Fish, salmon, pink, cooked, dry heat"
    assert rows[("food101/grilled_salmon", "boiled")] == (
        "Fish, salmon, coho, wild, cooked, moist heat"
    )
    assert rows[("food101/grilled_salmon", "fried")] == "Fish, salmon, fried"
    assert rows[("food101/grilled_salmon", "raw")] == "Fish, salmon, Atlantic, farm raised, raw"
    assert ("food101/lasagna", "baked") not in rows  # composite dishes get no picker
    assert planned["food101/pizza"] == {}  # nothing in the fixtures can be pizza


def test_seed_never_replaces_existing_rows(db):
    _import(db, SR_LEGACY, FNDDS)
    with db.transaction() as conn:
        label_map.seed(conn)
    with db.transaction() as conn:
        again = label_map.seed(conn)  # only labels with no rows are planned
        mapped = conn.execute(text("""SELECT count(*) FROM nutrition.label_food_map
                                       WHERE label_key = 'food101/lasagna'""")).scalar()
    assert "food101/lasagna" not in again
    assert mapped == 1


def test_check_reports_missing_and_archived_rows(db):
    _import(db, SR_LEGACY, FNDDS)
    with db.transaction() as conn:
        label_map.seed(conn)
        conn.execute(text("""UPDATE nutrition.food SET archived_at = now()
                              WHERE name = 'Lasagna with meat'"""))
        problems = label_map.check(conn, {"food101/lasagna", "food101/pizza"})
    assert "food101/lasagna: 1 row(s) point at an archived food" in problems
    assert "food101/pizza: no default food" in problems


def test_check_insists_composite_dishes_resolve_to_fndds(db):
    _import(db, SR_LEGACY)
    with db.transaction() as conn:
        lasagna = conn.execute(text("SELECT id FROM nutrition.food WHERE name LIKE 'Lasagna%'"))
        conn.execute(
            text("""INSERT INTO nutrition.label_food_map (label_key, food_id, mapped_by)
                    VALUES ('food101/lasagna', :f, 'curated')"""),
            {"f": lasagna.scalar()},
        )
        assert label_map.check(conn, {"food101/lasagna"}) == [
            "food101/lasagna: expected an FNDDS dish, got usda_sr_legacy"
        ]


def test_an_import_that_breaks_a_mapped_label_commits_nothing(db, monkeypatch):
    _import(db, SR_LEGACY, FNDDS)
    with db.transaction() as conn:
        label_map.seed(conn)
    original = usda.import_dataset

    def breaking_import(conn, folder, release):
        result = original(conn, folder, release)
        archive = "UPDATE nutrition.food SET archived_at = now() WHERE source = 'usda_fndds'"
        conn.execute(text(archive))
        return result

    monkeypatch.setattr(usda, "import_dataset", breaking_import)
    with db.engine.begin() as conn:
        conn.execute(text("UPDATE nutrition.food SET name = 'Lard, renamed' WHERE name = 'Lard'"))
    results = import_usda.run(db, [SR_LEGACY])
    assert any("food101/lasagna" in p for p in results["problems"])
    assert results["datasets"] == []
    assert _food(db, "Lard, renamed")["name"] == "Lard, renamed"  # the import rolled back
    assert _food(db, "Lasagna with meat")["archived_at"] is None


def test_the_release_comes_from_the_folder_name():
    assert import_usda.release_of(Path("FoodData_Central_sr_legacy_food_csv_2018-04")) == "2018-04"
    assert import_usda.release_of(Path("x_survey_food_csv_2024-10-31")) == "2024-10-31"
    with pytest.raises(SystemExit):
        import_usda.release_of(Path("no-date-here"))


@pytest.mark.skipif(not REAL.exists(), reason="the USDA release isn't downloaded")
def test_the_real_release_maps_every_food101_label(db):
    """F12 and the 101/101 check (prd/03 §4, §13) on the downloaded release."""
    folders = sorted(p for p in REAL.iterdir() if p.is_dir())
    results = import_usda.run(db, folders)
    assert results["problems"] == []
    assert results["seeded"] == 101
    with db.transaction() as conn:
        assert label_map.check(conn) == []
        fndds = conn.execute(text("""
            SELECT count(*) FROM nutrition.label_food_map m
              JOIN nutrition.food f ON f.id = m.food_id
             WHERE m.cooking_method = 'none' AND f.source = 'usda_fndds'""")).scalar()
    counts = {d["dataset"]: d["imported"] for d in results["datasets"]}
    assert counts["usda_fndds"] > 5000 and counts["usda_sr_legacy"] > 7000
    assert fndds >= 40  # composite dishes resolve to FNDDS, which GP2 never searched (F12)
