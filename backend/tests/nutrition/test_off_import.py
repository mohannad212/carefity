"""
The Open Food Facts import (M3 S2): prd/03 §7.1, F16. Products are written as export lines,
gzipped into a temporary file the way the real export is.
"""

import gzip
import io
import json
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.session import Database
from app.nutrition.importers import off
from scripts import import_off

# 5449000000996 is a real EAN-13 check digit; 036000291452 a real UPC-A.
COLA = "5449000000996"
UPC = "036000291452"


def product(code: str = COLA, **overrides) -> dict:
    base = {
        "code": code,
        "product_name": "Cola",
        "product_name_en": "Cola classic",
        "brands": "Fizz Co, Fizz Holdings",
        "nutriments": {
            "energy-kcal_100g": 42,
            "proteins_100g": 0,
            "carbohydrates_100g": 10.6,
            "fat_100g": 0,
            "sugars_100g": 10.6,
            "salt_100g": 0.025,
        },
        "categories_tags": ["en:beverages", "en:sodas"],
        "serving_quantity": "330",
    }
    base.update(overrides)
    return base


def export(tmp_path: Path, products: list, name: str = "export.jsonl.gz") -> Path:
    path = tmp_path / name
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for p in products:
            handle.write((p if isinstance(p, str) else json.dumps(p)) + "\n")
    return path


def _off_rows(db: Database) -> dict[str, dict]:
    with db.engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM nutrition.food WHERE source = 'off'")).mappings()
        return {r["source_ref"]: dict(r) for r in rows}


# ---- parse ----


def test_a_good_product_becomes_a_food_row():
    row = off.parse(product())
    assert row["gtin"] == "0" + COLA
    assert (row["name"], row["brand"]) == ("Cola classic", "Fizz Co")
    assert (row["kcal"], row["carbs_g"], row["sugar_g"]) == (42, 10.6, 10.6)
    assert row["sodium_mg"] == 10.0  # salt 0.025 g / 2.5 -> 0.01 g of sodium
    assert (row["food_group"], row["default_serving_g"], row["quality"]) == (
        "beverages",
        330,
        "label",
    )


def test_energy_in_kj_is_converted():
    n = {"energy_100g": 1046, "proteins_100g": 5, "carbohydrates_100g": 50, "fat_100g": 1}
    assert off.parse(product(nutriments=n))["kcal"] == round(1046 / 4.184, 1)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"code": "5449000000997"}, "bad_barcode"),
        ({"code": "abc"}, "bad_barcode"),
        ({"product_name": "", "product_name_en": " "}, "no_name"),
        ({"nutriments": {"energy-kcal_100g": 42, "proteins_100g": 1}}, "no_nutrition"),
        ({"nutriments": {"energy-kcal_100g": 400, "proteins_100g": 60, "carbohydrates_100g": 40,
                         "fat_100g": 5}}, "macros_over_100"),
        ({"nutriments": {"energy-kcal_100g": 900, "proteins_100g": 1, "carbohydrates_100g": 10,
                         "fat_100g": 1}}, "energy_mismatch"),
        ({"nutriments": {"energy-kcal_100g": -5, "proteins_100g": 1, "carbohydrates_100g": 1,
                         "fat_100g": 1}}, "bad_number"),
    ],
)  # fmt: skip
def test_unusable_products_are_skipped_with_a_reason(changes, reason):
    with pytest.raises(off.Skip, match=reason):
        off.parse(product(**changes))


def test_energy_off_by_more_than_a_quarter_is_kept_but_flagged():
    n = {"energy-kcal_100g": 300, "proteins_100g": 10, "carbohydrates_100g": 40, "fat_100g": 3}
    # 4*10 + 4*40 + 9*3 = 227; 300 is 32% away: kept, marked as an estimate
    assert off.parse(product(nutriments=n))["quality"] == "estimate"


def test_the_export_is_read_line_by_line_from_gzip_or_a_stream(tmp_path):
    path = export(tmp_path, [product(), product(UPC)])
    assert len(list(off.open_lines(path))) == 2
    data = gzip.compress(b'{"a": 1}\n\n{"b": 2}\n')
    chunks = [data[i : i + 7] for i in range(0, len(data), 7)]  # an HTTP body, in pieces
    assert list(off.open_lines(off.IterStream(chunks))) == ['{"a": 1}\n', '{"b": 2}\n']
    assert list(off.open_lines(io.BytesIO(b'{"c": 3}\n'))) == ['{"c": 3}\n']


# ---- import ----


def test_an_import_writes_foods_and_barcodes_and_counts(db, tmp_path):
    lines = [product(), product(UPC, product_name_en="Soup"), "{not json", product(code="1")]
    result = import_off.run(db, str(export(tmp_path, lines)), release="2026-11-01T03:00:00+00:00")
    assert (result["read"], result["imported"]) == (4, 2)
    assert result["skipped"] == {"bad_json": 1, "bad_barcode": 1}
    rows = _off_rows(db)
    assert set(rows) == {"0" + COLA, "00" + UPC}
    assert rows["00" + UPC]["source_version"] == "2026-11-01T03:00:00+00:00"
    with db.engine.connect() as conn:
        barcodes = conn.execute(text("SELECT count(*) FROM nutrition.food_barcode")).scalar()
        cron = conn.execute(text("""SELECT status, result FROM ops.job
                                     WHERE kind = 'cron:off_import'""")).one()
    assert barcodes == 2
    assert cron.status == "succeeded" and cron.result["imported"] == 2


def test_a_code_listed_twice_keeps_the_later_line(db, tmp_path):
    lines = [product(product_name_en="Old name"), product(product_name_en="New name")]
    import_off.run(db, str(export(tmp_path, lines)), release="2026-11-01T03:00:00+00:00")
    assert _off_rows(db)["0" + COLA]["name"] == "New name"


def test_a_reimport_updates_in_place(db, tmp_path):
    import_off.run(db, str(export(tmp_path, [product()])), release="2026-11-01T03:00:00+00:00")
    first = _off_rows(db)["0" + COLA]
    changed = product(nutriments={**product()["nutriments"], "energy-kcal_100g": 40})
    import_off.run(db, str(export(tmp_path, [changed])), release="2026-11-08T03:00:00+00:00")
    second = _off_rows(db)["0" + COLA]
    assert second["id"] == first["id"]
    assert (float(second["kcal"]), second["source_version"]) == (40.0, "2026-11-08T03:00:00+00:00")


def test_a_product_missing_from_three_imports_in_a_row_is_archived(db, tmp_path):
    weeks = ["2026-11-01", "2026-11-08", "2026-11-15", "2026-11-22"]
    import_off.run(db, str(export(tmp_path, [product(), product(UPC)])), f"{weeks[0]}T03:00Z")
    for week in weeks[1:3]:  # the UPC product is missing twice: still live
        import_off.run(db, str(export(tmp_path, [product()])), f"{week}T03:00Z")
        assert _off_rows(db)["00" + UPC]["archived_at"] is None
    result = import_off.run(db, str(export(tmp_path, [product()])), f"{weeks[3]}T03:00Z")
    assert result["archived"] == 1
    assert _off_rows(db)["00" + UPC]["archived_at"] is not None
    assert _off_rows(db)["0" + COLA]["archived_at"] is None
    # It comes back when it reappears.
    import_off.run(db, str(export(tmp_path, [product(UPC)])), "2026-11-29T03:00Z")
    assert _off_rows(db)["00" + UPC]["archived_at"] is None


def test_a_failed_import_commits_nothing_and_records_the_failure(db, tmp_path):
    with pytest.raises(FileNotFoundError):
        import_off.run(db, str(tmp_path / "missing.jsonl.gz"))
    with db.engine.connect() as conn:
        row = conn.execute(text("SELECT status, last_error FROM ops.job "
                                "WHERE kind = 'cron:off_import'")).one()  # fmt: skip
    assert row.status == "failed" and "missing.jsonl.gz" in row.last_error
    assert _off_rows(db) == {}


def test_the_worker_can_analyze_the_tables_it_imports(db):
    with db.transaction() as conn:
        off.analyze(conn)  # needs MAINTAIN (migration 0003); raises without it
