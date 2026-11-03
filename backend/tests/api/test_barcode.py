"""
`GET /v1/foods/barcode/{gtin}` and its background retry (M3 S2): prd/02 §5.6, prd/03 §7.2,
FR-N6. Open Food Facts is a fake behind httpx's MockTransport that counts every call.
"""

import json
import time
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import text

from app.api.v1.app import create_v1_app
from app.config import settings
from app.core.uuid7 import new_id
from app.jobs import HANDLERS
from app.nutrition import off_live
from app.nutrition.off_live import OffClient
from app.worker import WorkerContext, run_once
from tests.api.conftest import app_client, wipe_users
from tests.api.test_auth import _register

COLA = "5449000000996"  # EAN-13
UPC = "036000291452"  # UPC-A


class FakeOff:
    """Open Food Facts: knows the products in `known`, counts every request."""

    def __init__(self, known: dict | None = None, fail: bool = False) -> None:
        self.known = known or {}
        self.fail = fail
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        code = request.url.path.rsplit("/", 1)[-1].removesuffix(".json")
        self.calls.append(code)
        if self.fail:
            return httpx.Response(503)
        if code in self.known:
            return httpx.Response(200, json={"status": 1, "product": self.known[code]})
        return httpx.Response(404, json={"status": 0})

    def client(self) -> OffClient:
        return OffClient(httpx.Client(transport=httpx.MockTransport(self.handler)))


def _product(name: str = "Cola classic") -> dict:
    return {
        "product_name_en": name,
        "brands": "Fizz Co",
        "nutriments": {
            "energy-kcal_100g": 42,
            "proteins_100g": 0,
            "carbohydrates_100g": 10.6,
            "fat_100g": 0,
        },
    }


@pytest.fixture
def setup(api_database, monkeypatch):
    """A signed-in client, the fake Open Food Facts, and an empty catalogue. The per-user
    limit is raised so a hundred scans in a row measure the live budget, not that limit."""
    monkeypatch.setattr(settings, "user_rate_burst", 1000)
    wipe_users(api_database)
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM nutrition.food_barcode"))
        conn.execute(text("DELETE FROM nutrition.food WHERE source = 'off'"))
    fake = FakeOff()
    client = app_client(create_v1_app(api_database, off_client=fake.client()))
    session = _register(client).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    return client, headers, fake, api_database


def _imported(db, gtin14: str, name: str = "Imported cola") -> None:
    with db.engine.begin() as conn:
        food = new_id()
        conn.execute(
            text("""INSERT INTO nutrition.food (id, source, source_ref, name, brand, kcal,
                    protein_g, carbs_g, fat_g, quality)
                    VALUES (:id, 'off', :g, :n, 'Fizz Co', 42, 0, 10.6, 0, 'label')"""),
            {"id": food, "g": gtin14, "n": name},
        )
        conn.execute(
            text("INSERT INTO nutrition.food_barcode VALUES (:g, :id)"), {"g": gtin14, "id": food}
        )


def _retry_jobs(db) -> list:
    with db.engine.connect() as conn:
        rows = conn.execute(text("SELECT payload, run_at > now() AS later FROM ops.job "
                                 "WHERE kind = 'off_barcode_retry'"))  # fmt: skip
        return list(rows)


def test_an_imported_product_is_found_by_any_of_its_codes(setup):
    client, headers, fake, db = setup
    _imported(db, "00" + UPC)
    for code in (UPC, "0" + UPC, "00" + UPC):  # UPC-A, EAN-13 and GTIN-14 of one product
        response = client.get(f"/v1/foods/barcode/{code}", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["name"] == "Imported cola"
        assert body["attribution"] == "Food facts from Open Food Facts (ODbL)"
        assert body["per_100g"]["carbs_g"] == 10.6
    assert fake.calls == []  # our own database first, no live call


def test_a_bad_barcode_is_a_validation_error(setup):
    client, headers, fake, _ = setup
    for code in ("5449000000997", "12345", "abc"):
        response = client.get(f"/v1/foods/barcode/{code}", headers=headers)
        assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")
    assert fake.calls == []


def test_a_new_product_gets_one_live_lookup_and_is_then_ours(setup):
    client, headers, fake, _ = setup
    fake.known[COLA] = _product("Brand new cola")
    first = client.get(f"/v1/foods/barcode/{COLA}", headers=headers)
    second = client.get(f"/v1/foods/barcode/{COLA}", headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["name"] == "Brand new cola"
    assert fake.calls == [COLA]  # the second scan read our database


def test_an_unknown_product_is_404_with_a_retry_queued_once(setup):
    client, headers, fake, db = setup
    for _ in range(2):
        response = client.get(f"/v1/foods/barcode/{COLA}", headers=headers)
        error = response.json()["error"]
        assert (response.status_code, error["code"]) == (404, "FOOD_NOT_FOUND")
        assert error["details"] == {"gtin": "0" + COLA, "suggest": "create_custom"}
    jobs = _retry_jobs(db)
    assert len(jobs) == 1 and jobs[0].payload == {"gtin": "0" + COLA} and jobs[0].later


def test_open_food_facts_being_down_is_a_404_not_an_error(setup):
    client, headers, fake, db = setup
    fake.fail = True
    response = client.get(f"/v1/foods/barcode/{COLA}", headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (404, "FOOD_NOT_FOUND")
    assert len(_retry_jobs(db)) == 1


def test_fr_n6_the_live_budget_holds_under_100_unknown_barcodes_a_minute(setup, monkeypatch):
    """100 unknown barcodes inside one minute: never more than 10 live calls (prd/03 §13)."""
    client, headers, fake, _ = setup
    # The budget counts per clock minute; on the real clock a run that crosses a minute boundary
    # rightly gets 10 + 10. Pin every lookup to one minute so the test is about the budget.
    take_budget, minute = off_live.take_budget, datetime(2026, 11, 3, 12, 0, 30, tzinfo=UTC)
    monkeypatch.setattr(off_live, "take_budget", lambda conn, now=None: take_budget(conn, minute))
    codes = [_ean13(f"400000000{i:03d}") for i in range(100)]
    statuses = {client.get(f"/v1/foods/barcode/{c}", headers=headers).status_code for c in codes}
    assert statuses == {404}
    assert len(fake.calls) <= 10


def test_fr_n6_imported_products_answer_in_under_300_ms_at_p95(setup):
    client, headers, _, db = setup
    codes = [_ean13(f"500000000{i:03d}") for i in range(60)]
    for code in codes:
        _imported(db, code.zfill(14), name=f"Product {code}")
    timings = []
    for code in codes:
        start = time.perf_counter()
        assert client.get(f"/v1/foods/barcode/{code}", headers=headers).status_code == 200
        timings.append(time.perf_counter() - start)
    timings.sort()
    assert timings[int(len(timings) * 0.95) - 1] < 0.300


def test_the_retry_job_saves_a_product_found_later(setup):
    client, headers, fake, db = setup
    client.get(f"/v1/foods/barcode/{COLA}", headers=headers)  # unknown: queues the retry
    with db.engine.begin() as conn:
        conn.execute(text("UPDATE ops.job SET run_at = now() WHERE kind = 'off_barcode_retry'"))
        conn.execute(text("DELETE FROM ops.rate_limit"))
    fake.known[COLA] = _product("Cola, found later")
    ctx = WorkerContext(db, clients={"off": fake.client()})
    assert run_once(ctx, HANDLERS)["succeeded"] == 1
    response = client.get(f"/v1/foods/barcode/{COLA}", headers=headers)
    assert (response.status_code, response.json()["name"]) == (200, "Cola, found later")


def test_the_retry_job_backs_off_while_the_budget_is_spent(setup):
    client, headers, fake, db = setup
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO ops.job (id, kind, payload, dedupe_key)
                    VALUES (:id, 'off_barcode_retry', CAST(:p AS jsonb), 'x')"""),
            {"id": new_id(), "p": json.dumps({"gtin": "0" + COLA})},
        )
        conn.execute(text("""INSERT INTO ops.rate_limit (bucket, window_start, hits)
                             VALUES ('off_live:global', date_trunc('minute', now()), 10)"""))
    ctx = WorkerContext(db, clients={"off": fake.client()})
    assert run_once(ctx, HANDLERS)["retried"] == 1
    assert fake.calls == []


def _ean13(body12: str) -> str:
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body12))
    return body12 + str((10 - total % 10) % 10)


def test_the_api_can_save_a_live_product_only_through_the_owner_function(setup):
    _, _, _, db = setup
    _imported(db, "0" + COLA, name="Imported first")
    with db.transaction(new_id()) as conn:
        with pytest.raises(Exception, match="row-level security"):
            conn.execute(text("""INSERT INTO nutrition.food (id, source, name, kcal, protein_g,
                                 carbs_g, fat_g, quality)
                                 VALUES (:id, 'off', 'Sneaky', 1, 0, 0, 0, 'label')"""),
                         {"id": new_id()})  # fmt: skip
    from app.nutrition import off_live

    with db.transaction(new_id()) as conn:  # an existing product is never changed
        off_live.save(conn, "0" + COLA, _product("Overwritten?"))
    with db.engine.connect() as conn:
        names = conn.execute(text("SELECT name FROM nutrition.food WHERE source = 'off'"))
        assert list(names.scalars()) == ["Imported first"]
