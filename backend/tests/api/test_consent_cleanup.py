"""M7 S5 on Postgres 17: withdrawing a data consent deletes the data, files included (PR-7,
prd/07 §4.8, prd/02 §5.2). The real worker runs the job and the real object cleanup empties
storage. Before S5 the job had no handler and nothing ran the cleanup."""

from __future__ import annotations

import uuid

from sqlalchemy import text

from app.body.checkins.analyzer import BodyAnalysis, standing_pose
from app.config import settings
from app.core.uuid7 import new_id
from app.db.session import WORKER_ROLE, Database
from app.jobs import HANDLERS
from app.worker import WorkerContext, run_once
from scripts.run_object_gc import drain
from tests.api import test_checkins as base
from tests.api.test_checkins import _create, _objects, _put, _rows

# the check-in fixtures, shared with test_checkins.py
adult, models, store = base.adult, base.models, base.store


def _withdraw(client, headers, purpose: str):  # type: ignore[no-untyped-def]
    version = getattr(settings, f"legal_{purpose}")
    return client.put(f"/v1/me/consents/{purpose}", headers=headers,
                      json={"granted": False, "document_version": version,
                            "confirm_delete": True})  # fmt: skip


def _work(db: Database, store) -> dict[str, int]:  # type: ignore[no-untyped-def]
    ctx = WorkerContext(Database(db.engine, WORKER_ROLE), clients={"storage": store})
    return run_once(ctx, HANDLERS)


def _cleanup(db: Database, store) -> dict[str, int]:  # type: ignore[no-untyped-def]
    return drain(Database(db.engine, WORKER_ROLE), store)


def _complete(client, headers) -> str:  # type: ignore[no-untyped-def]
    cid = _create(client, headers).json()["id"]
    for view in ("front", "side", "back"):
        assert _put(client, headers, cid, view).status_code == 200
    assert client.post(f"/v1/checkins/{cid}/complete", headers=headers).status_code == 200
    return str(cid)


def test_withdrawing_photo_storage_deletes_every_photo_and_file(  # type: ignore[no-untyped-def]
    adult, store, models, client
) -> None:
    owner, headers, user_id, db = adult
    ids = [_complete(owner, headers) for _ in range(2)]
    # someone else's check-in, which must survive
    from tests.api.test_auth import _register

    other = _register(client, email="other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    grant = {"granted": True, "document_version": settings.legal_body_photos_store}
    client.put("/v1/me/consents/body_photos_store", headers=other_headers, json=grant)
    theirs = _complete(client, other_headers)
    assert len(_objects(store)) == 18  # 3 check-ins × 3 views × (photo + thumbnail)

    no_confirm = {"granted": False, "document_version": settings.legal_body_photos_store}
    unconfirmed = owner.put("/v1/me/consents/body_photos_store", headers=headers, json=no_confirm)
    assert unconfirmed.status_code == 409  # needs confirm_delete
    assert _withdraw(owner, headers, "body_photos_store").status_code == 200
    assert _work(db, store)["succeeded"] == 1
    assert _rows(db, "SELECT id FROM body.photo WHERE user_id = :u", u=user_id) == []
    kept = _rows(db, "SELECT id, taken_at, status FROM body.checkin WHERE user_id = :u",
                 u=user_id)  # fmt: skip
    assert {str(r.id) for r in kept} == set(ids)  # the dates stay
    assert all(r.taken_at is not None and r.status == "capturing" for r in kept)

    assert _cleanup(db, store)["deleted"] == 12
    left = _objects(store)
    assert len(left) == 6 and all(f"/checkins/{theirs}/" in k for k in left)  # PR-7: gone
    assert owner.get(f"/v1/checkins/{ids[0]}", headers=headers).json()["missing_views"] == [
        "front", "side", "back"]  # fmt: skip

    # running the job again (a retry) deletes nothing more
    with db.engine.begin() as conn:
        conn.execute(text("UPDATE ops.job SET status = 'queued', run_at = now() "
                          "WHERE kind = 'delete_consented_data'"))  # fmt: skip
    assert _work(db, store)["succeeded"] == 1 and len(_objects(store)) == 6


def test_an_upload_racing_the_withdrawal_stores_nothing(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = adult
    cid = _create(client, headers).json()["id"]

    class WithdrawsMidUpload:
        def analyze(self, jpeg: bytes, view: str) -> BodyAnalysis:
            assert _withdraw(client, headers, "body_photos_store").status_code == 200
            return BodyAnalysis([standing_pose("front")], [], 0.0)

    client.app.state.body_analyzer = WithdrawsMidUpload()  # type: ignore[attr-defined]
    r = _put(client, headers, cid, "front")
    assert r.status_code == 403 and r.json()["error"]["code"] == "CONSENT_REQUIRED"
    assert _objects(store) == []


def test_photos_taken_after_opting_in_again_survive_an_old_withdrawal(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = adult
    _complete(client, headers)
    assert _withdraw(client, headers, "body_photos_store").status_code == 200
    with db.engine.begin() as conn:  # photos 2 min ago, the withdrawal 1 min ago, not yet run
        conn.execute(text("UPDATE body.photo SET created_at = now() - interval '2 minutes' "
                          "WHERE user_id = :u"), {"u": user_id})  # fmt: skip
        conn.execute(text("UPDATE ops.job SET created_at = now() - interval '1 minute' "
                          "WHERE kind = 'delete_consented_data'"))  # fmt: skip
    grant = {"granted": True, "document_version": settings.legal_body_photos_store}
    assert client.put("/v1/me/consents/body_photos_store", headers=headers,
                      json=grant).status_code == 200  # fmt: skip
    newer = _complete(client, headers)
    assert _work(db, store)["succeeded"] == 1
    rows = _rows(db, "SELECT checkin_id FROM body.photo WHERE user_id = :u", u=user_id)
    assert {str(r.checkin_id) for r in rows} == {newer}


def test_withdrawing_training_images_deletes_samples_and_kept_photos(adult, store) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = adult
    sample_key = f"u/{user_id}/food/sample-{uuid.uuid4()}.jpg"
    photo_key = f"u/{user_id}/food/kept-{uuid.uuid4()}.jpg"
    for key in (sample_key, photo_key):
        store.put(key, b"jpeg", "image/jpeg")
    with db.engine.begin() as conn:
        model = new_id()
        conn.execute(text("""INSERT INTO ml.model_version (id, task, version, artifact_uri,
            artifact_sha256, metrics, training_data_manifest, status)
            VALUES (:id, 'food_classifier', :v, 's3://m', '\\x00', '{}', 'm.json', 'candidate')"""),
            {"id": model, "v": f"v-{model}"})  # fmt: skip
        conn.execute(text("""INSERT INTO ml.training_sample (id, user_id, source, licence,
            object_key, label_key, label_status) VALUES (gen_random_uuid(), :u,
            'user_contributed', 'user-consent', :k, 'food101/pizza', 'user_confirmed')"""),
            {"u": user_id, "k": sample_key})  # fmt: skip
        conn.execute(text("""INSERT INTO ml.recognition_event (user_id, created_at, id, photo_id,
            classifier_version_id, depth_source, gate_food_prob, top_k, latency_ms,
            image_object_key) VALUES (:u, now(), gen_random_uuid(), gen_random_uuid(), :m,
            'monocular', 0.9, '[]', 120, :k)"""),
            {"u": user_id, "m": model, "k": photo_key})  # fmt: skip
    grant = {"granted": True, "document_version": settings.legal_images_train}
    assert client.put("/v1/me/consents/images_train", headers=headers,
                      json=grant).status_code == 200  # fmt: skip
    assert _withdraw(client, headers, "images_train").status_code == 200
    assert _work(db, store)["succeeded"] == 1
    assert _rows(db, "SELECT id FROM ml.training_sample WHERE user_id = :u", u=user_id) == []
    events = _rows(db, "SELECT image_object_key FROM ml.recognition_event WHERE user_id = :u",
                   u=user_id)  # fmt: skip
    assert len(events) == 1 and events[0].image_object_key is None  # the numbers stay
    assert _cleanup(db, store)["deleted"] == 2
    assert _objects(store) == []
