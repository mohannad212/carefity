"""
app/core/uuid7.py
=================

WHY THIS FILE EXISTS
--------------------
Every Carefity row's `id` is a UUIDv7 made by the application (prd/01 §2.2): by the API, or
by the phone for anything created offline (meals, items, workouts, sets, weight entries).
This module is the one place the backend creates those ids and checks the ones phones send.

WHAT PROBLEM IT SOLVES
----------------------
- Ids made on the phone let an offline meal keep its identity when it syncs, so a retried
  upload is a no-op (`ON CONFLICT (user_id, id) DO NOTHING`).
- v7 starts with a millisecond timestamp, so new keys land at the right-hand edge of the
  B-tree, like a sequence. Random v4 keys would scatter inserts across the index.
- A phone with a broken clock could still scatter keys, so client ids are checked: version 7,
  and an embedded time between 30 days in the past and 5 minutes in the future.

HOW IT WORKS
------------
`new_id()` wraps `uuid_utils.compat.uuid7()`, which returns a standard-library `uuid.UUID`.
Python 3.14's `uuid.uuid7()` replaces it when the backend moves up. `id_time()` reads the
48-bit millisecond prefix, and `check_client_id()` applies the window.

The embedded time is not a secret, and nothing may rely on it being one.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from uuid_utils.compat import uuid7

# The window a phone-made id's clock must fall in (prd/01 §2.2).
CLIENT_ID_MAX_AGE = timedelta(days=30)
CLIENT_ID_MAX_AHEAD = timedelta(minutes=5)


class InvalidClientIdError(ValueError):
    """A phone-made id is not a UUIDv7, or its clock is outside the accepted window.

    The API turns this into `422 INVALID_CLIENT_ID` (prd/02).
    """


def new_id() -> uuid.UUID:
    """Return a new UUIDv7 for a row the server creates."""
    return uuid7()


def id_time(value: uuid.UUID) -> datetime:
    """Return the UTC instant embedded in a UUIDv7's first 48 bits (milliseconds)."""
    millis = value.int >> 80
    return datetime.fromtimestamp(millis / 1000, tz=UTC)


def check_client_id(value: uuid.UUID, now: datetime | None = None) -> None:
    """Raise `InvalidClientIdError` unless `value` is a v7 id made within the window."""
    if value.version != 7:
        raise InvalidClientIdError(f"id {value} is version {value.version}, not 7")
    now = now or datetime.now(UTC)
    made = id_time(value)
    if made < now - CLIENT_ID_MAX_AGE or made > now + CLIENT_ID_MAX_AHEAD:
        raise InvalidClientIdError(f"id {value} was made at {made.isoformat()}, outside the window")
