"""
app/api/v1/params.py
====================

WHY THIS FILE EXISTS
--------------------
Entities logged offline get their ids from the phone (prd/01 §2.2), and a broken phone clock
must not scatter keys across the index. Every route that takes a phone-created id checks it
the same way: UUIDv7, made between 30 days ago and 5 minutes from now, else
`422 INVALID_CLIENT_ID` (prd/02 §2.1).

HOW IT WORKS
------------
`ClientId` is an annotated path parameter: a route declares `id: ClientId` and the check runs
before the handler. The meal, workout and weight routes (M3 onward) use it.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, Path

from app.core.problems import ApiError
from app.core.uuid7 import InvalidClientIdError, check_client_id


def _checked(id: Annotated[uuid.UUID, Path()]) -> uuid.UUID:  # noqa: A002 - the path's name
    try:
        check_client_id(id)
    except InvalidClientIdError:
        raise ApiError(
            "INVALID_CLIENT_ID",
            message="This id can't be used. Please try again.",
            details={"id": str(id)},
        ) from None
    return id


ClientId = Annotated[uuid.UUID, Depends(_checked)]
