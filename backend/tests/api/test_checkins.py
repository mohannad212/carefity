"""M7 S4 on Postgres 17: body check-ins through the real routes (prd/02 §5.12, prd/07 §4.3-§4.5;
FR-B4, PR-2). The models are a stub analyzer; everything else is the real pipeline.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import text

from app.body.checkins.analyzer import (
    AnalyzerUnavailable,
    BodyAnalysis,
    StubBodyAnalyzer,
    View,
    standing_pose,
)
from app.config import settings
from app.media import make_token
from app.storage import LocalStorage


class Analyzer:
    """The stub's answer, unless a test sets `override` (an analysis or an exception)."""

    def __init__(self) -> None:
        self.override: BodyAnalysis | Exception | None = None
        self.seen: list[tuple[bytes, str]] = []

    def analyze(self, jpeg: bytes, view: View) -> BodyAnalysis:
        self.seen.append((jpeg, view))
        if isinstance(self.override, Exception):
            raise self.override
        return self.override or StubBodyAnalyzer().analyze(jpeg, view)


@pytest.fixture
def store(app, tmp_path):  # type: ignore[no-untyped-def]
    app.state.storage = LocalStorage(tmp_path)
    return app.state.storage


@pytest.fixture
def models(app) -> Analyzer:  # type: ignore[no-untyped-def]
    app.state.body_analyzer = Analyzer()
    return app.state.body_analyzer


@pytest.fixture
def adult(person, app):  # type: ignore[no-untyped-def]
    client, headers, user_id, _ = person
    ok = client.put(
        "/v1/me/consents/body_photos_store",
        headers=headers,
        json={"granted": True, "document_version": settings.legal_body_photos_store},
    )
    assert ok.status_code == 200, ok.text  # fmt: skip
    return client, headers, user_id, app.state.database


def _photo(exif_maker: bool = True) -> bytes:
    image = Image.new("RGB", (1200, 1600), (130, 130, 130))
    out = io.BytesIO()
    exif = Image.Exif()
    if exif_maker:
        exif[0x010F] = "PhoneMaker"
        exif[0x8825] = {1: "N", 2: (31.0, 57.0, 0.0)}
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


def _create(client, headers, checkin_id=None):  # type: ignore[no-untyped-def]
    return client.post("/v1/checkins", headers=headers, json={
        "id": str(checkin_id or uuid.uuid4()), "taken_at": datetime.now(UTC).isoformat(),
        "timezone": "Asia/Amman"})  # fmt: skip


def _put(client, headers, checkin_id, view, raw=None, meta=None):  # type: ignore[no-untyped-def]
    return client.put(
        f"/v1/checkins/{checkin_id}/photos/{view}",
        headers=headers,
        files={"image": ("p.jpg", raw if raw is not None else _photo(), "image/jpeg")},
        data={"capture_meta": meta} if meta is not None else None,
    )


def _objects(store: LocalStorage) -> list[str]:
    return sorted(str(p.relative_to(store.root)) for p in store.root.rglob("*") if p.is_file())


def _rows(db, sql: str, **params: Any) -> list[Any]:  # type: ignore[no-untyped-def]
    with db.engine.begin() as conn:
        return list(conn.execute(text(sql), params))


def _media_path(url: str) -> str:
    return url[url.index("/v1/media/") :]


# ---- the happy path -----------------------------------------------------------------------


def test_three_photos_to_a_complete_check_in(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = adult
    created = _create(client, headers)
    assert created.status_code == 201, created.text
    checkin = created.json()
    assert checkin["sequence_no"] == 1 and checkin["status"] == "capturing"
    assert checkin["missing_views"] == ["front", "side", "back"]
    cid = checkin["id"]

    early = client.post(f"/v1/checkins/{cid}/complete", headers=headers)
    assert early.status_code == 409 and early.json()["error"]["code"] == "CHECKIN_INCOMPLETE"
    assert early.json()["error"]["details"]["missing_views"] == ["front", "side", "back"]

    meta = '{"pitch_deg": 1.0, "roll_deg": -0.5, "landmarks": []}'
    for view in ("front", "side", "back"):
        r = _put(client, headers, cid, view, meta=meta)
        assert r.status_code == 200, r.text
    body = r.json()
    assert body["missing_views"] == []
    back = body["photos"]["back"]
    assert back["face_redacted"] is True and len(back["landmarks"]) == 33
    assert all(p["warnings"] == [] for p in body["photos"].values())  # the guided poses pass
    assert (back["width"], back["height"]) == (1200, 1600)  # never upscaled (≤ 2,048 px)

    # PR-2: what the models saw, and what's stored, has no EXIF, GPS or maker bytes.
    assert all(b"PhoneMaker" not in jpeg for jpeg, _ in models.seen)
    keys = _objects(store)
    assert len(keys) == 6  # three photos and three thumbnails
    for key in keys:
        data = store.get(key)
        assert b"PhoneMaker" not in data and len(Image.open(io.BytesIO(data)).getexif()) == 0
    assert all(k.startswith(f"u/{user_id}/checkins/{cid}/") for k in keys)
    thumbs = [k for k in keys if k.endswith("-thumb.jpg")]
    assert all(max(Image.open(io.BytesIO(store.get(k))).size) == 512 for k in thumbs)

    rows = _rows(db, "SELECT view, nudity_score, face_redacted, capture_meta FROM body.photo "
                     "WHERE checkin_id = :c ORDER BY view", c=cid)  # fmt: skip
    assert [r.view for r in rows] == ["back", "front", "side"]
    assert all(r.face_redacted and r.nudity_score == 0.0 for r in rows)
    assert rows[0].capture_meta["client"]["pitch_deg"] == 1.0
    assert rows[0].capture_meta["server"]["tolerance"] == 1.2

    done = client.post(f"/v1/checkins/{cid}/complete", headers=headers)
    assert done.status_code == 200 and done.json()["status"] == "complete"
    late = _put(client, headers, cid, "front")
    assert late.status_code == 409 and late.json()["error"]["code"] == "CHECKIN_NOT_CAPTURING"


def test_create_is_idempotent_on_the_id_and_numbers_in_order(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = adult
    cid = uuid.uuid4()
    assert _create(client, headers, cid).status_code == 201
    again = _create(client, headers, cid)
    assert again.status_code == 200 and again.json()["sequence_no"] == 1
    assert _create(client, headers).json()["sequence_no"] == 2


# ---- nothing is stored after a rejection or an outage -------------------------------------


@pytest.mark.parametrize(
    ("analysis", "reason"),
    [
        (BodyAnalysis([], [], 0.0), "no_person"),
        (BodyAnalysis([standing_pose("front")] * 2, [], 0.0), "multiple_people"),
        (BodyAnalysis([standing_pose("front")], [], 0.97), "nudity"),
    ],
)
def test_a_rejected_photo_stores_nothing(adult, store, models, analysis, reason) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = adult
    cid = _create(client, headers).json()["id"]
    models.override = analysis
    r = _put(client, headers, cid, "front")
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "PHOTO_REJECTED" and error["details"]["reason"] == reason
    assert error["details"]["view"] == "front" and error["details"]["check"]
    assert _objects(store) == []
    assert _rows(db, "SELECT id FROM body.photo WHERE checkin_id = :c", c=cid) == []


def test_tilted_dark_and_off_pose_photos_are_kept_with_warnings(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    # prd/07 B5 (amended 2026-11-13): only no person, two people and nudity reject.
    client, headers, _, db = adult
    cid = _create(client, headers).json()["id"]

    def warnings(r):  # type: ignore[no-untyped-def]
        assert r.status_code == 200, r.text
        return [w["check"] for w in r.json()["photos"]["front"]["warnings"]]

    assert "phone_upright" in warnings(_put(client, headers, cid, "front", meta='{"pitch_deg": 9}'))
    dark = io.BytesIO()
    Image.new("RGB", (1200, 1600), (20, 20, 20)).save(dark, "JPEG")
    assert "light" in warnings(_put(client, headers, cid, "front", dark.getvalue()))
    models.override = BodyAnalysis([standing_pose("side")], [], 0.0)  # a profile in the front slot
    assert "arms_away" in warnings(_put(client, headers, cid, "front"))
    stored = _rows(db, "SELECT capture_meta FROM body.photo WHERE checkin_id = :c", c=cid)
    assert "arms_away" in stored[0][0]["server"]["warnings"]  # kept with the photo


@pytest.mark.parametrize("failure", ["down", "no_score"])
def test_an_analyzer_outage_is_a_503_and_stores_nothing(adult, store, models, failure) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = adult
    cid = _create(client, headers).json()["id"]
    models.override = (AnalyzerUnavailable("down") if failure == "down"
                       else BodyAnalysis([standing_pose("front")], [], None))  # fmt: skip
    r = _put(client, headers, cid, "front")
    assert r.status_code == 503 and r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert r.headers["Retry-After"] == "60"
    assert _objects(store) == []
    assert _rows(db, "SELECT id FROM body.photo WHERE checkin_id = :c", c=cid) == []


def test_a_failed_insert_removes_the_new_objects(adult, store, models, app) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = adult
    cid = _create(client, headers).json()["id"]
    # the insert fails: the check-in disappears between storing the objects and the insert
    original = store.put

    def put_then_vanish(key: str, data: bytes, content_type: str = "") -> None:
        original(key, data, content_type)
        if key.endswith("-thumb.jpg"):
            _rows(db, "DELETE FROM body.checkin WHERE id = :c RETURNING id", c=cid)

    store.put = put_then_vanish  # type: ignore[method-assign]
    r = _put(client, headers, cid, "front")
    assert r.status_code == 404
    assert _objects(store) == []


# ---- replacing, deleting, signed URLs -----------------------------------------------------


def test_replacing_a_view_queues_the_old_objects(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = adult
    cid = _create(client, headers).json()["id"]
    assert _put(client, headers, cid, "front").status_code == 200
    first = _rows(db, "SELECT object_key, thumb_object_key FROM body.photo WHERE checkin_id = :c",
                  c=cid)[0]  # fmt: skip
    assert _put(client, headers, cid, "front").status_code == 200
    queued = {r.object_key for r in _rows(db, "SELECT object_key FROM ops.object_gc")}
    assert {first.object_key, first.thumb_object_key} <= queued
    assert len(_rows(db, "SELECT id FROM body.photo WHERE checkin_id = :c", c=cid)) == 1


def test_signed_urls_serve_privately_and_expire(adult, store, models, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = adult
    cid = _create(client, headers).json()["id"]
    _put(client, headers, cid, "front")
    listed = client.get("/v1/checkins", headers=headers).json()
    photo = listed["items"][0]["photos"]["front"]
    assert photo["url"] is None and photo["thumb_url"]  # the list carries thumbnails only
    full = client.get(f"/v1/checkins/{cid}", headers=headers).json()["photos"]["front"]["url"]
    served = client.get(_media_path(full))  # no Authorization: the URL is the permission
    assert served.status_code == 200 and served.headers["content-type"] == "image/jpeg"
    assert served.headers["cache-control"] == "private, max-age=300"
    assert Image.open(io.BytesIO(served.content)).size == (1200, 1600)

    import app.media as media_module

    later = media_module.time.time() + 301
    monkeypatch.setattr(media_module.time, "time", lambda: later)
    assert client.get(_media_path(full)).status_code == 404
    monkeypatch.undo()
    assert client.get(f"/v1/media/{make_token('u/nobody/x.jpg')}").status_code == 404
    assert client.get("/v1/media/forged.token").status_code == 404


def test_deleting_a_photo_and_a_check_in(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = adult
    cid = _create(client, headers).json()["id"]
    for view in ("front", "side", "back"):
        _put(client, headers, cid, view)
    assert client.post(f"/v1/checkins/{cid}/complete", headers=headers).status_code == 200
    assert client.delete(f"/v1/checkins/{cid}/photos/side", headers=headers).status_code == 204
    after = client.get(f"/v1/checkins/{cid}", headers=headers).json()
    assert after["missing_views"] == ["side"] and after["status"] == "capturing"
    assert client.delete(f"/v1/checkins/{cid}", headers=headers).status_code == 204
    assert client.get(f"/v1/checkins/{cid}", headers=headers).status_code == 404
    assert _rows(db, "SELECT id FROM body.photo WHERE checkin_id = :c", c=cid) == []
    queued = {r.object_key for r in _rows(db, "SELECT object_key FROM ops.object_gc")}
    assert set(_objects(store)) == queued  # every stored object is queued for cleanup
    assert client.delete(f"/v1/checkins/{cid}", headers=headers).status_code == 404


# ---- who may ------------------------------------------------------------------------------


def test_consent_is_required(person, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = person
    r = _create(client, headers)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CONSENT_REQUIRED"
    assert r.json()["error"]["details"]["purpose"] == "body_photos_store"


def test_under_18_is_refused(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = adult
    cid = _create(client, headers).json()["id"]
    teen = datetime.now(UTC).date().replace(year=datetime.now(UTC).year - 17)
    _rows(db, "UPDATE identity.app_user SET birth_date = :b WHERE id = :u RETURNING id",
          b=teen, u=user_id)  # fmt: skip
    for r in (_create(client, headers), _put(client, headers, cid, "front")):
        assert r.status_code == 403 and r.json()["error"]["code"] == "AGE_RESTRICTED"
    assert _objects(store) == [] and models.seen == []


def test_another_users_check_in_is_not_found(adult, store, models, client) -> None:  # type: ignore[no-untyped-def]
    owner, owner_headers, _, _ = adult
    cid = _create(owner, owner_headers).json()["id"]
    from tests.api.test_auth import _register

    other = _register(client, email="other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    grant = {"granted": True, "document_version": settings.legal_body_photos_store}
    client.put("/v1/me/consents/body_photos_store", headers=other_headers, json=grant)
    assert client.get(f"/v1/checkins/{cid}", headers=other_headers).status_code == 404
    assert _put(client, other_headers, cid, "front").status_code == 404
    assert client.delete(f"/v1/checkins/{cid}", headers=other_headers).status_code == 404
    assert _objects(store) == []


def test_the_stored_photo_has_the_head_blurred(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    from PIL import ImageStat

    from app.body.checkins import redact

    client, headers, _, _ = adult
    cid = _create(client, headers).json()["id"]
    pattern = Image.new("L", (1200, 1600))
    pattern.putdata([96 + 64 * (((x // 6) + (y // 6)) % 2) for y in range(1600)
                     for x in range(1200)])  # fmt: skip
    raw = io.BytesIO()
    pattern.convert("RGB").save(raw, "JPEG", quality=95)
    assert _put(client, headers, cid, "front", raw.getvalue()).status_code == 200
    key = next(k for k in _objects(store) if not k.endswith("-thumb.jpg"))
    stored = Image.open(io.BytesIO(store.get(key))).convert("L")
    x0, y0, x1, y1 = redact.head_region(standing_pose("front"), stored.size)
    head = stored.crop((int(x0 * 1200), int(y0 * 1600), int(x1 * 1200), int(y1 * 1600)))
    body = stored.crop((500, 1000, 700, 1200))
    assert ImageStat.Stat(body).stddev[0] > 20  # the pattern is still there elsewhere...
    assert ImageStat.Stat(head).stddev[0] < 6  # ...and gone from the head


def test_the_server_uses_its_looser_tolerance(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = adult
    cid = _create(client, headers).json()["id"]
    # 3.5° fails the phone's ±3° but passes the server's ±3.6° (POSE_SERVER_TOLERANCE 1.2)
    r = _put(client, headers, cid, "front", meta='{"pitch_deg": 3.5}')
    assert r.status_code == 200 and r.json()["photos"]["front"]["warnings"] == []
