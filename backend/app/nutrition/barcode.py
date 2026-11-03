"""
app/nutrition/barcode.py
========================

WHY THIS FILE EXISTS
--------------------
`GET /foods/barcode/{gtin}` (prd/02 §5.6) and its background retry share one lookup order:
our own database first, then one live Open Food Facts lookup while the global budget has room,
then a retry later, so the next scan of a new product is likely to succeed.

HOW IT WORKS
------------
`lookup` uses three short transactions, never holding one open across the HTTP call
(prd/01 §15.3): read and take the budget; call Open Food Facts; save the product, or queue
the retry. The `off_barcode_retry` job does the same with the worker's role, and backs off
while the budget is spent.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row

from app.db.queries import foods
from app.db.queries.jobs import ClaimedJob
from app.db.session import WORKER_ROLE, Database
from app.nutrition import off_live


class BudgetSpent(Exception):
    """The global live-lookup budget is used up this minute; the worker backs off."""


@dataclass
class Lookup:
    food: Row[Any] | None
    live: bool = False  # a live lookup was made for this request


def lookup(
    db: Database, user_id: uuid.UUID | None, gtin: str, client: off_live.OffClient
) -> Lookup:
    """Our database, then one live lookup within budget, else queue a retry. `gtin` is
    already normalised."""
    with db.transaction(user_id) as conn:
        found = foods.by_barcode(conn, gtin)
        if found is not None:
            return Lookup(found)
        allowed = off_live.take_budget(conn)
    product = None
    if allowed:
        try:
            product = client.product(gtin)
        except off_live.OffUnavailable:
            product = None
    with db.transaction(user_id) as conn:
        if product is not None and off_live.save(conn, gtin, product):
            return Lookup(foods.by_barcode(conn, gtin), live=True)
        off_live.enqueue_retry(conn, gtin)
    return Lookup(None, live=allowed)


def retry_lookup(ctx: Any, job: ClaimedJob) -> None:
    """The `off_barcode_retry` job: one more live lookup, within the same global budget."""
    db: Database = ctx.db
    client: off_live.OffClient = ctx.clients["off"]
    gtin = job.payload["gtin"]
    with db.transaction(role=WORKER_ROLE) as conn:
        if _known(conn, gtin):
            return
        if not off_live.take_budget(conn):
            raise BudgetSpent(gtin)
    product = client.product(gtin)  # OffUnavailable retries the job with backoff
    if product is None:
        return  # Open Food Facts doesn't know it; the user can create a custom food
    with db.transaction(role=WORKER_ROLE) as conn:
        off_live.save(conn, gtin, product)


def _known(conn: Connection, gtin: str) -> bool:
    return foods.by_barcode(conn, gtin) is not None
