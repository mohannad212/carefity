"""M7 S5 on Postgres 17: comparing check-ins (prd/07 §4.7, prd/02 §5.12 item 5, FR-B5).

Free users may compare their first complete check-in with their latest, and only that pair."""

from __future__ import annotations

import uuid

from sqlalchemy import text

from app.api.v1.deps import forget_cached_status
from tests.api import test_checkins as base
from tests.api.test_checkins import _create, _media_path, _put

# the check-in fixtures, shared with test_checkins.py
adult, models, store = base.adult, base.models, base.store


def _complete(client, headers) -> str:  # type: ignore[no-untyped-def]
    cid = _create(client, headers).json()["id"]
    for view in ("front", "side", "back"):
        assert _put(client, headers, cid, view).status_code == 200
    assert client.post(f"/v1/checkins/{cid}/complete", headers=headers).status_code == 200
    return str(cid)


def _compare(client, headers, a, b):  # type: ignore[no-untyped-def]
    return client.get("/v1/checkins/compare", headers=headers, params={"from": a, "to": b})


def _make_pro(db, user_id) -> None:  # type: ignore[no-untyped-def]
    with db.engine.begin() as conn:
        conn.execute(text("UPDATE billing.entitlement SET tier = 'pro', status = 'active', "
                          "source = 'promo' WHERE user_id = :u"), {"u": user_id})  # fmt: skip
    forget_cached_status(user_id)


def test_free_compares_first_with_latest_and_nothing_else(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = adult
    ids = [_complete(client, headers) for _ in range(4)]
    first, latest = ids[0], ids[-1]

    ok = _compare(client, headers, first, latest)
    assert ok.status_code == 200, ok.text
    assert _compare(client, headers, latest, first).status_code == 200  # either order
    body = ok.json()
    assert body["from"]["id"] == first and body["to"]["id"] == latest  # earlier first
    assert body["from"]["sequence_no"] < body["to"]["sequence_no"]

    # every other pair is a 403 for a free user
    pairs = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :] if {a, b} != {first, latest}]
    assert len(pairs) == 5
    for a, b in pairs:
        r = _compare(client, headers, a, b)
        assert r.status_code == 403, (a, b)
        error = r.json()["error"]
        assert error["code"] == "PRO_REQUIRED"
        assert error["details"]["upgrade_prompt_key"] == "compare_any_checkins"


def test_pro_compares_any_two(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = adult
    ids = [_complete(client, headers) for _ in range(3)]
    _make_pro(db, user_id)
    for a, b in ((ids[0], ids[1]), (ids[1], ids[2]), (ids[0], ids[2])):
        assert _compare(client, headers, a, b).status_code == 200


def test_the_answer_has_signed_urls_and_an_alignment_per_view(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = adult
    a, b = _complete(client, headers), _complete(client, headers)
    body = _compare(client, headers, a, b).json()
    for side in ("from", "to"):
        for view in ("front", "side", "back"):
            photo = body[side]["photos"][view]
            assert photo["url"] and photo["thumb_url"]
            assert client.get(_media_path(photo["url"])).status_code == 200
    for view in ("front", "side", "back"):
        alignment = body["alignment"][view]
        assert alignment["aspect"] == 0.75
        assert len(alignment["from"]["box"]) == 4 and alignment["to"]["padded"] is False


def test_both_must_be_complete_and_different(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, _ = adult
    done = _complete(client, headers)
    open_ = _create(client, headers).json()["id"]
    _put(client, headers, open_, "front")
    r = _compare(client, headers, done, open_)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CHECKIN_INCOMPLETE"
    assert r.json()["error"]["details"]["missing_views"] == ["side", "back"]
    assert _compare(client, headers, done, done).status_code == 422


def test_someone_elses_check_in_is_not_found(adult, store, models, client) -> None:  # type: ignore[no-untyped-def]
    owner, owner_headers, _, _ = adult
    theirs = _complete(owner, owner_headers)
    from app.config import settings
    from tests.api.test_auth import _register

    other = _register(client, email="other@example.com").json()
    headers = {"Authorization": f"Bearer {other['access_token']}"}
    grant = {"granted": True, "document_version": settings.legal_body_photos_store}
    client.put("/v1/me/consents/body_photos_store", headers=headers, json=grant)
    mine = _complete(client, headers)
    assert _compare(client, headers, mine, theirs).status_code == 404
    assert _compare(client, headers, mine, str(uuid.uuid4())).status_code == 404
