"""
M7 S2 on Postgres 17: InBody from upload to a confirmed reading (prd/02 §5.11, prd/07 §2;
FR-B1, PR-2). The model is a stub (`tests/body/inbody_fixtures.py`); the worker runs the job.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image
from sqlalchemy import text

from app.body.inbody import service as inbody
from app.db.session import WORKER_ROLE, Database
from app.engine.service import load_input
from app.storage import LocalStorage
from app.worker import WorkerContext, run_once
from tests.api.test_plans import _generate, _ready
from tests.body.inbody_fixtures import StubModel, sheet


def _photo() -> bytes:
    image = Image.new("RGB", (1200, 1600), (240, 240, 240))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"
    exif[0x8825] = {1: "N", 2: (31.0, 57.0, 0.0)}
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


@pytest.fixture
def store(app, tmp_path):  # type: ignore[no-untyped-def]
    app.state.storage = LocalStorage(tmp_path)
    return app.state.storage


@pytest.fixture
def planned(person):  # type: ignore[no-untyped-def]
    client, headers, user_id, db = _ready(person)
    plan_id = _generate(client, headers, "onboarding").json()["plan_id"]
    assert client.post(f"/v1/plans/{plan_id}/activate", headers=headers).status_code == 200
    return client, headers, user_id, db


def _upload(client, headers, raw=None, name="sheet.jpg"):  # type: ignore[no-untyped-def]
    return client.post(
        "/v1/inbody",
        headers=headers,
        files={"file": (name, raw if raw is not None else _photo(), "image/jpeg")},
        data={"measured_at": datetime.now(UTC).isoformat(), "timezone": "UTC"},
    )


def _work(db: Database, store, model: StubModel) -> dict[str, int]:  # type: ignore[no-untyped-def]
    ctx = WorkerContext(
        Database(db.engine, WORKER_ROLE), clients={"inbody_model": model, "storage": store}
    )
    return run_once(ctx, {inbody.JOB_KIND: inbody.handle})


def _job(client, headers, job_id):  # type: ignore[no-untyped-def]
    return client.get(f"/v1/jobs/{job_id}", headers=headers).json()


def _used(db, user_id) -> int:  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        return int(
            conn.execute(
                text("""SELECT coalesce(sum(used), 0) FROM billing.usage_counter
                         WHERE user_id = :u AND feature = 'inbody_extract'"""),
                {"u": user_id},
            ).scalar_one()
        )


def _make_due(db: Database) -> None:
    with Database(db.engine, WORKER_ROLE).transaction() as conn:
        conn.execute(text("UPDATE ops.job SET run_at = now() WHERE status = 'queued'"))


# ---- the happy path ----


def test_a_clean_sheet_from_upload_to_confirmed_targets(planned, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = planned
    with db.transaction(user_id) as conn:
        before = load_input(conn, user_id, datetime.now(UTC).date())
    assert before.lean_mass_kg is None

    started = _upload(client, headers)
    assert started.status_code == 202, started.text
    job_id, inbody_id = started.json()["job_id"], started.json()["inbody_id"]
    assert _used(db, user_id) == 1
    model = StubModel(sheet())
    assert _work(db, store, model)["succeeded"] == 1

    # PR-2: what the model read, and what is stored, has no EXIF, GPS or maker data.
    stored = store.get(_key(db, user_id, inbody_id))
    assert model.seen[0][1] == stored and b"PhoneMaker" not in stored
    assert len(Image.open(io.BytesIO(stored)).getexif()) == 0

    assert _job(client, headers, job_id)["result"] == {"inbody_id": inbody_id}
    reading = client.get(f"/v1/inbody/{inbody_id}", headers=headers).json()
    assert reading["values"]["lean_body_mass_kg"] == 64.0 and reading["fields_needing_review"] == []
    assert reading["confirmed"] is False and reading["explainers"]["skeletal_muscle_mass_kg"]

    # Nothing unconfirmed reaches the engine (FR-B1).
    with db.transaction(user_id) as conn:
        assert load_input(conn, user_id, datetime.now(UTC).date()).lean_mass_kg is None

    done = client.post(f"/v1/inbody/{inbody_id}/confirm", headers=headers, json={"row_version": 1})
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["reading"]["confirmed"] is True
    assert body["targets"]["method"] == "katch_mcardle"
    with db.transaction(user_id) as conn:
        assert load_input(conn, user_id, datetime.now(UTC).date()).lean_mass_kg == 64.0
        entry = conn.execute(
            text("SELECT source, weight_kg FROM body.weight_entry WHERE id = :id"),
            {"id": inbody_id},
        ).one()
        target = conn.execute(
            text("""SELECT method FROM nutrition.target WHERE user_id = :u
                     ORDER BY effective_from DESC LIMIT 1"""),
            {"u": user_id},
        ).scalar_one()
    with Database(db.engine, WORKER_ROLE).transaction() as conn:
        usage = conn.execute(
            text("""SELECT model, outcome FROM ops.ai_usage_event
                     WHERE user_id = :u AND feature = 'inbody_extract'"""),
            {"u": user_id},
        ).all()
    assert (entry.source, float(entry.weight_kg)) == ("inbody", 80.0)
    assert target == "katch_mcardle"
    assert [tuple(u) for u in usage] == [("claude-sonnet-5-5", "ok")]

    again = client.post(f"/v1/inbody/{inbody_id}/confirm", headers=headers, json={"row_version": 1})
    assert again.status_code == 200 and again.json()["targets"] is None  # nothing twice
    late = client.patch(
        f"/v1/inbody/{inbody_id}", headers=headers,
        json={"row_version": 2, "values": {"bmr_kcal": 1700}},
    )  # fmt: skip
    assert late.json()["error"]["code"] == "INBODY_ALREADY_CONFIRMED"


def _key(db, user_id, inbody_id) -> str:  # type: ignore[no-untyped-def]
    with db.transaction(user_id) as conn:
        return str(
            conn.execute(
                text("SELECT source_object_key FROM body.inbody_result WHERE id = :id"),
                {"id": inbody_id},
            ).scalar_one()
        )


# ---- review ----


def test_flagged_fields_must_be_reviewed_and_corrections_are_kept(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    inbody_id = _upload(client, headers).json()["inbody_id"]
    # BMR misread (I4) and the weight hard to read (I10)
    _work(db, store, StubModel(sheet(bmr=(1852, "kcal"), low=["weight"])))
    reading = client.get(f"/v1/inbody/{inbody_id}", headers=headers).json()
    assert reading["fields_needing_review"] == ["bmr_kcal", "lean_body_mass_kg", "weight_kg"]
    assert reading["extracted"]["bmr_kcal"] == {"value": 1852, "unit": "kcal", "confidence": "high"}

    refused = client.post(
        f"/v1/inbody/{inbody_id}/confirm", headers=headers, json={"row_version": 1}
    ).json()["error"]
    assert refused["code"] == "CONFIRMATION_REQUIRED"
    assert refused["details"]["missing"] == ["bmr_kcal", "lean_body_mass_kg", "weight_kg"]

    stale = client.patch(
        f"/v1/inbody/{inbody_id}", headers=headers,
        json={"row_version": 9, "values": {"bmr_kcal": 1752}},
    )  # fmt: skip
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
    fixed = client.patch(
        f"/v1/inbody/{inbody_id}", headers=headers,
        json={"row_version": 1, "values": {"bmr_kcal": 1752}},
    )  # fmt: skip
    assert fixed.status_code == 200, fixed.text
    fixed_body = fixed.json()
    assert fixed_body["fields_needing_review"] == ["weight_kg"]  # I4 passes now; I10 remains
    assert fixed_body["corrected_fields"] == ["bmr_kcal"] and fixed_body["row_version"] == 2

    bad = client.patch(
        f"/v1/inbody/{inbody_id}", headers=headers,
        json={"row_version": 2, "values": {"body_fat_mass_kg": 30.0}},
    )  # fmt: skip
    assert bad.json()["error"]["code"] == "VALIDATION_ERROR"  # lean + fat ≠ weight

    ok = client.post(
        f"/v1/inbody/{inbody_id}/confirm", headers=headers,
        json={"row_version": 2, "reviewed_fields": ["weight_kg"], "keep_source": True},
    )  # fmt: skip
    assert ok.status_code == 200, ok.text
    with db.transaction(user_id) as conn:
        raw = conn.execute(
            text("SELECT raw_extraction, keep_source FROM body.inbody_result WHERE id = :id"),
            {"id": inbody_id},
        ).one()
    assert raw.raw_extraction["corrections"] == {"bmr_kcal": 1752}
    assert raw.raw_extraction["extraction"]["bmr"]["value"] == 1852  # the model's read, kept
    assert raw.keep_source is True


# ---- failures ----


def test_a_sheet_that_isnt_inbody_fails_refunds_and_deletes(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    started = _upload(client, headers).json()
    key_count = len(list(store.root.rglob("*.jpg")))
    assert key_count == 1 and _used(db, user_id) == 1
    out = _work(db, store, StubModel(sheet(is_report=False)))
    assert out["failed"] == 1
    job = _job(client, headers, started["job_id"])
    assert job["status"] == "failed" and job["error"]["code"] == "INBODY_UNREADABLE"
    assert _used(db, user_id) == 0
    assert list(store.root.rglob("*.jpg")) == []
    assert client.get(f"/v1/inbody/{started['inbody_id']}", headers=headers).status_code == 404


def test_errors_are_retried_then_refunded(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    started = _upload(client, headers).json()
    model = StubModel("error", "timeout", "error")
    assert _work(db, store, model)["retried"] == 1
    _make_due(db)
    assert _work(db, store, model)["retried"] == 1
    _make_due(db)
    assert _work(db, store, model)["failed"] == 1
    job = _job(client, headers, started["job_id"])
    assert job["error"]["code"] == "SERVICE_UNAVAILABLE" and _used(db, user_id) == 0


def test_a_retry_after_a_good_read_succeeds_and_runs_once(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    started = _upload(client, headers).json()
    model = StubModel("timeout", sheet())
    _work(db, store, model)
    _make_due(db)
    assert _work(db, store, model)["succeeded"] == 1
    assert client.get(f"/v1/inbody/{started['inbody_id']}", headers=headers).status_code == 200
    with Database(db.engine, WORKER_ROLE).transaction() as conn:  # every call is metered
        outcomes = (
            conn.execute(
                text(
                    "SELECT outcome FROM ops.ai_usage_event WHERE user_id = :u ORDER BY created_at"
                ),
                {"u": user_id},
            )
            .scalars()
            .all()
        )
    assert outcomes == ["timeout", "ok"]


def test_consent_quota_and_bad_files(person, store) -> None:  # type: ignore[no-untyped-def]
    from app.config import settings

    client, headers, user_id, db = person
    assert _upload(client, headers, raw=b"hello").json()["error"]["code"] == "IMAGE_BAD_FORMAT"
    assert _used(db, user_id) == 0  # a refused file costs nothing
    assert _upload(client, headers).status_code == 202
    second = _upload(client, headers).json()["error"]
    assert second["code"] == "QUOTA_EXHAUSTED" and second["details"]["reason"] == "monthly_limit"
    assert second["details"]["limit"] == 1 and list(store.root.rglob("*.jpg")).__len__() == 1

    client.put(
        "/v1/me/consents/health_data", headers=headers,
        json={"granted": False, "document_version": settings.legal_health_data},
    )  # fmt: skip
    refused = _upload(client, headers).json()["error"]
    assert refused["code"] == "CONSENT_REQUIRED"
    assert refused["details"]["purpose"] == "health_data"


# ---- listing, deleting and the sweep ----


def test_list_delete_and_the_30_day_sweep(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    worker = Database(db.engine, WORKER_ROLE)
    first = _upload(client, headers).json()["inbody_id"]
    _work(db, store, StubModel(sheet()))
    with worker.transaction() as conn:  # a new month, so the free allowance is back
        conn.execute(text("DELETE FROM billing.usage_counter WHERE user_id = :u"), {"u": user_id})
    second = _upload(client, headers).json()["inbody_id"]
    _work(db, store, StubModel(sheet(weight=(79.0, "kg"), lean_body_mass=(63.0, "kg"),
                                     bmr=(1731, "kcal"), total_body_water=(46.0, "l"),
                                     percent_body_fat=(20.3, "%"))))  # fmt: skip
    page = client.get("/v1/inbody", headers=headers, params={"limit": 1}).json()
    assert [i["id"] for i in page["items"]] == [second] and page["next_cursor"]
    rest = client.get("/v1/inbody", headers=headers, params={"cursor": page["next_cursor"]}).json()
    assert [i["id"] for i in rest["items"]] == [first] and rest["next_cursor"] is None

    client.post(f"/v1/inbody/{first}/confirm", headers=headers, json={"row_version": 1})
    client.post(f"/v1/inbody/{second}/confirm", headers=headers,
                json={"row_version": 1, "keep_source": True})  # fmt: skip
    with worker.transaction() as conn:
        assert inbody.sweep_sources(conn)["cleared"] == 0  # nothing is 30 days old yet
        later = datetime.now(UTC) + timedelta(days=31)
        assert inbody.sweep_sources(conn, later)["cleared"] == 1  # the kept one stays
        queued = conn.execute(text("SELECT count(*) FROM ops.object_gc")).scalar_one()
    assert queued >= 1

    assert client.delete(f"/v1/inbody/{second}", headers=headers).status_code == 204
    assert client.get(f"/v1/inbody/{second}", headers=headers).status_code == 404
    with db.transaction(user_id) as conn:
        left = (
            conn.execute(text("SELECT id FROM body.weight_entry WHERE source = 'inbody'"))
            .scalars()
            .all()
        )
    assert [str(x) for x in left] == [first]
    assert client.delete(f"/v1/inbody/{second}", headers=headers).status_code == 404


def test_an_unconfirmed_reading_is_swept_after_30_days(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = person
    _upload(client, headers)
    _work(db, store, StubModel(sheet()))
    with Database(db.engine, WORKER_ROLE).transaction() as conn:
        later = datetime.now(UTC) + timedelta(days=31)
        assert inbody.sweep_sources(conn, later)["cleared"] == 1


def test_a_value_outside_the_ranges_is_refused_on_patch(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = person
    inbody_id = _upload(client, headers).json()["inbody_id"]
    _work(db, store, StubModel(sheet()))
    for values in ({"weight_kg": None}, {"visceral_fat_level": 40}, {"nonsense": 1}):
        r = client.patch(
            f"/v1/inbody/{inbody_id}", headers=headers, json={"row_version": 1, "values": values}
        )
        assert r.json()["error"]["code"] == "VALIDATION_ERROR", values


# ---- the printed date ----


def test_an_ambiguous_date_is_flagged_until_the_user_sets_it(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = person
    inbody_id = _upload(client, headers).json()["inbody_id"]
    _work(db, store, StubModel(sheet(test_datetime="04.10.2026. 17:39")))
    reading = client.get(f"/v1/inbody/{inbody_id}", headers=headers).json()
    assert reading["fields_needing_review"] == ["measured_at"]
    assert reading["local_date"] == "2026-10-04"  # day first assumed, and flagged

    future = client.patch(
        f"/v1/inbody/{inbody_id}", headers=headers,
        json={"row_version": 1, "measured_at": "2099-01-01T10:00:00+00:00"},
    )  # fmt: skip
    assert future.json()["error"]["code"] == "VALIDATION_ERROR"
    fixed = client.patch(
        f"/v1/inbody/{inbody_id}", headers=headers,
        json={"row_version": 1, "measured_at": "2026-04-10T17:39:00+00:00"},
    ).json()  # fmt: skip
    assert fixed["local_date"] == "2026-04-10" and fixed["fields_needing_review"] == []
    assert fixed["corrected_fields"] == ["measured_at"]
    ok = client.post(f"/v1/inbody/{inbody_id}/confirm", headers=headers, json={"row_version": 2})
    assert ok.status_code == 200, ok.text


def test_a_correction_doesnt_move_todays_reading_into_the_future(person, store) -> None:  # type: ignore[no-untyped-def]
    """Uploaded in UTC+14, the profile in UTC-12: the two zones are 26 hours apart, so the
    reading's day in the upload's zone is always after today in the profile's. The re-check
    after a correction reads both dates in one zone, so I8 ("not in the future") stays quiet.
    (CI found this just after midnight UTC, with the upload in UTC and a profile behind it.)"""
    client, headers, user_id, db = person
    with db.transaction(user_id) as conn:
        conn.execute(text("UPDATE identity.app_user SET timezone = 'Etc/GMT+12' WHERE id = :u"),
                     {"u": user_id})  # fmt: skip
    now = datetime.now(UTC).replace(microsecond=0)
    uploaded = client.post(
        "/v1/inbody", headers=headers, files={"file": ("sheet.jpg", _photo(), "image/jpeg")},
        data={"measured_at": now.isoformat(), "timezone": "Etc/GMT-14"},
    )  # fmt: skip
    inbody_id = uploaded.json()["inbody_id"]
    _work(db, store, StubModel(sheet(test_datetime=now.isoformat(), bmr=(1852, "kcal"))))
    reading = client.get(f"/v1/inbody/{inbody_id}", headers=headers).json()
    assert "measured_at" not in reading["fields_needing_review"]
    fixed = client.patch(
        f"/v1/inbody/{inbody_id}", headers=headers,
        json={"row_version": 1, "values": {"bmr_kcal": 1752}},
    ).json()  # fmt: skip
    assert "measured_at" not in fixed["fields_needing_review"], fixed["fields_needing_review"]


def test_a_stale_sheet_is_caught_by_its_printed_date_not_the_upload_time(person, store) -> None:  # type: ignore[no-untyped-def]
    """The bug the owner's own sheets found: dates as InBody prints them used to be unreadable,
    so a 2023 sheet took the upload's time and passed I8."""
    client, headers, _, db = person
    inbody_id = _upload(client, headers).json()["inbody_id"]
    _work(db, store, StubModel(sheet(test_datetime="2023.08.20. 19:08")))
    reading = client.get(f"/v1/inbody/{inbody_id}", headers=headers).json()
    assert reading["local_date"] == "2023-08-20"
    assert "I8:measured_at" in reading["validation_flags"]


def test_no_printed_date_uses_the_upload_time_and_asks(person, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = person
    inbody_id = _upload(client, headers).json()["inbody_id"]
    _work(db, store, StubModel(sheet(test_datetime=None)))
    reading = client.get(f"/v1/inbody/{inbody_id}", headers=headers).json()
    assert reading["fields_needing_review"] == ["measured_at"]
    assert reading["local_date"] == datetime.now(UTC).date().isoformat()
