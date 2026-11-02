"""
Tests for the M1 S1 core utilities: UUIDv7 ids, the naming convention, and request-id logging.

Specs: prd/01 §2.2 (ids and the client-id window), prd/01 §2.6 (names), prd/11 §7 (logs).
"""

import io
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, Integer, Table, UniqueConstraint
from sqlalchemy.schema import CreateIndex, CreateTable

from app.core.logging import RequestIdMiddleware, configure_logging
from app.core.uuid7 import (
    CLIENT_ID_MAX_AGE,
    CLIENT_ID_MAX_AHEAD,
    InvalidClientIdError,
    check_client_id,
    id_time,
    new_id,
)
from app.db.naming import carefity_metadata

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)


def _v7_at(when: datetime) -> uuid.UUID:
    """A UUIDv7 whose embedded clock is `when`: version 7, RFC 4122 variant, random tail."""
    millis = int(when.timestamp() * 1000)
    value = (millis << 80) | (0x7 << 76) | (0b10 << 62) | (uuid.uuid4().int & ((1 << 62) - 1))
    return uuid.UUID(int=value)


# ---- UUIDv7 ----


def test_new_id_is_version_7_with_the_rfc_variant():
    value = new_id()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_new_ids_sort_by_creation_time():
    ids = [new_id() for _ in range(200)]
    assert [id_time(i) for i in ids] == sorted(id_time(i) for i in ids)


def test_id_time_reads_the_embedded_clock():
    when = datetime(2026, 1, 15, 8, 30, 12, 345000, tzinfo=UTC)
    assert id_time(_v7_at(when)) == when


def test_id_time_of_a_fresh_id_is_now():
    assert abs(id_time(new_id()) - datetime.now(UTC)) < timedelta(seconds=2)


# ---- The client-id window (-30 days ... +5 minutes) ----


@pytest.mark.parametrize(
    "offset",
    [
        -CLIENT_ID_MAX_AGE,
        timedelta(0),
        CLIENT_ID_MAX_AHEAD,
    ],
    ids=["oldest-accepted", "now", "furthest-ahead-accepted"],
)
def test_client_id_inside_the_window_is_accepted(offset):
    check_client_id(_v7_at(NOW + offset), now=NOW)


@pytest.mark.parametrize(
    "offset",
    [
        -CLIENT_ID_MAX_AGE - timedelta(milliseconds=1),
        CLIENT_ID_MAX_AHEAD + timedelta(milliseconds=1),
    ],
    ids=["one-ms-too-old", "one-ms-too-far-ahead"],
)
def test_client_id_outside_the_window_is_rejected(offset):
    with pytest.raises(InvalidClientIdError, match="outside the window"):
        check_client_id(_v7_at(NOW + offset), now=NOW)


def test_client_id_that_is_not_version_7_is_rejected():
    with pytest.raises(InvalidClientIdError, match="not 7"):
        check_client_id(uuid.uuid4(), now=NOW)


# ---- Naming convention (prd/01 §2.6) ----


def test_naming_convention_names_every_kind_of_constraint_and_index():
    md = carefity_metadata(schema="nutrition")
    Table(
        "meal",
        md,
        Column("user_id", Integer, primary_key=True),
        Column("id", Integer, primary_key=True),
    )
    item = Table(
        "meal_item",
        md,
        Column("user_id", Integer, primary_key=True),
        Column("id", Integer, primary_key=True),
        Column("meal_id", Integer, ForeignKey("nutrition.meal.id")),
        Column("grams", Integer),
        Column("food_id", Integer),
        CheckConstraint("grams > 0", name="grams_positive"),
        UniqueConstraint("user_id", "food_id"),
    )
    by_index = [
        Index(None, item.c.user_id, item.c.meal_id),
        Index(None, item.c.food_id, unique=True),
    ]

    names = {c.name for c in item.constraints}
    assert names == {
        "pk_meal_item",
        "fk_meal_item__meal_id",
        "ck_meal_item__grams_positive",
        "ux_meal_item__user_id_food_id",
    }
    assert "CONSTRAINT pk_meal_item PRIMARY KEY" in str(CreateTable(item))
    assert "ix_meal_item__user_id_meal_id" in str(CreateIndex(by_index[0]))
    assert "ux_meal_item__food_id" in str(CreateIndex(by_index[1]))


def test_an_explicit_name_is_kept():
    md = carefity_metadata()
    table = Table("refresh_token", md, Column("family", Integer))
    index = Index("ix_refresh_token__family", table.c.family)
    assert "ix_refresh_token__family" in str(CreateIndex(index))


# ---- Request-id logging ----


class _LogBuffer(io.StringIO):
    """Collects log output; `lines()` returns the JSON lines written since the last call."""

    def __init__(self) -> None:
        super().__init__()
        self._read = 0

    def lines(self) -> list[dict]:
        text = self.getvalue()[self._read :]
        self._read += len(text)
        return [json.loads(line) for line in text.splitlines() if line.startswith("{")]


@pytest.fixture
def logs():
    buffer = _LogBuffer()
    configure_logging(json_logs=True, stream=buffer)
    yield buffer
    configure_logging(json_logs=False)


@pytest.fixture
def client(logs):
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        logging.getLogger("app.test").info("pinged")
        return {"ok": "yes"}

    return TestClient(app)


def _events(logs: _LogBuffer, event: str) -> list[dict]:
    return [entry for entry in logs.lines() if entry.get("event") == event]


def test_log_line_is_json_with_the_callers_request_id(client, logs):
    response = client.get("/ping", headers={"X-Request-ID": "req-abc-123"})

    assert response.headers["x-request-id"] == "req-abc-123"
    [line] = _events(logs, "pinged")
    assert line["request_id"] == "req-abc-123"
    assert line["level"] == "info"
    assert line["logger"] == "app.test"
    assert datetime.fromisoformat(line["timestamp"]).tzinfo is not None


def test_a_missing_or_oversized_request_id_is_replaced(client, logs):
    for headers in ({}, {"X-Request-ID": "x" * 65}):
        response = client.get("/ping", headers=headers)
        made = response.headers["x-request-id"]
        assert len(made) == 32 and made != "x" * 65
        [line] = _events(logs, "pinged")
        assert line["request_id"] == made


def test_request_id_does_not_leak_into_the_next_request(client, logs):
    client.get("/ping", headers={"X-Request-ID": "first"})
    logs.lines()
    logging.getLogger("app.test").info("between requests")
    [line] = _events(logs, "between requests")
    assert "request_id" not in line
