"""M7 S5 on Postgres 17: the two sweeps that keep storage honest (prd/01 §10.2).

- The object cleanup (`scripts/run_object_gc.py`, every 15 minutes) deletes what deleted rows
  queued. Before S5 nothing ran it.
- The weekly orphan sweep deletes old user objects that nothing refers to.
"""

from __future__ import annotations

import json
import os
import time
import uuid

from sqlalchemy import text

from app.db.session import WORKER_ROLE, Database
from app.ops import orphans
from scripts.run_object_gc import drain
from tests.api import test_checkins as base
from tests.api.test_checkins import _create, _objects, _put, _rows

DAY = 24 * 3600

# the check-in fixtures, shared with test_checkins.py
adult, models, store = base.adult, base.models, base.store


def _age(store, key: str, seconds: float) -> None:  # type: ignore[no-untyped-def]
    path = store.root / key
    then = time.time() - seconds
    os.utime(path, (then, then))


def _worker(db) -> Database:  # type: ignore[no-untyped-def]
    return Database(db.engine, WORKER_ROLE)


def test_the_object_cleanup_deletes_what_deleted_rows_queued(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, _, db = adult
    cid = _create(client, headers).json()["id"]
    _put(client, headers, cid, "front")
    assert len(_objects(store)) == 2
    assert client.delete(f"/v1/checkins/{cid}", headers=headers).status_code == 204
    assert len(_objects(store)) == 2  # the rows are gone, the files are queued
    assert drain(_worker(db), store) == {"deleted": 2, "failed": 0}
    assert _objects(store) == []
    pending = _rows(db, "SELECT object_key FROM ops.object_gc WHERE done_at IS NULL")
    assert pending == []
    assert drain(_worker(db), store) == {"deleted": 0, "failed": 0}  # nothing left to do


def test_the_orphan_sweep_deletes_only_old_unreferenced_user_objects(adult, store, models) -> None:  # type: ignore[no-untyped-def]
    client, headers, user_id, db = adult
    cid = _create(client, headers).json()["id"]
    _put(client, headers, cid, "front")
    referenced = _objects(store)  # a photo and its thumbnail, with their row
    u = f"u/{user_id}"
    keys = {
        "orphan": f"{u}/checkins/{cid}/front-crashed.jpg",  # stored, never inserted
        "recent": f"{u}/checkins/{cid}/front-uploading.jpg",  # an upload in progress
        "queued": f"{u}/food/deleted.jpg",  # already queued for the cleanup
        "job": f"{u}/inbody/{uuid.uuid4()}-waiting.jpg",  # an InBody sheet awaiting its job
        "catalogue": "exercises/squat.mp4",  # not a user upload
    }
    for key in keys.values():
        store.put(key, b"x")
    for key in [*referenced, keys["orphan"], keys["queued"], keys["job"], keys["catalogue"]]:
        _age(store, key, 2 * DAY)
    _age(store, keys["recent"], 3600)
    with db.engine.begin() as conn:
        conn.execute(text("INSERT INTO ops.object_gc (object_key) VALUES (:k)"),
                     {"k": keys["queued"]})  # fmt: skip
        conn.execute(text("""INSERT INTO ops.job (id, kind, payload, status)
                             VALUES (gen_random_uuid(), 'inbody_extract', CAST(:p AS jsonb),
                                     'queued')"""),
                     {"p": json.dumps({"object_key": keys["job"]})})  # fmt: skip

    result = orphans.sweep(_worker(db), store)
    assert result == {"old_objects": 5, "deleted": 1}  # the catalogue file isn't under u/
    left = set(_objects(store))
    assert keys["orphan"] not in left
    assert (
        set(referenced) | {keys["recent"], keys["queued"], keys["job"], keys["catalogue"]} <= left
    )
