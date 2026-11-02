"""
app/db/naming.py
================

WHY THIS FILE EXISTS
--------------------
prd/01 §2.6 fixes the name of every key, constraint and index, so Alembic generates the same
names on every machine and a later migration can refer to a constraint by name:

    pk_<table>              primary key
    fk_<table>__<cols>      foreign key
    ck_<table>__<name>      check constraint
    ux_<table>__<cols>      unique constraint or unique index
    ix_<table>__<cols>      non-unique index

HOW IT WORKS
------------
SQLAlchemy's `MetaData(naming_convention=...)` builds a name from a template whenever a
constraint or index has none. SQLAlchemy uses one key ("ix") for both kinds of index, so the
`ux`/`ix` choice is a custom token that looks at `index.unique`. Names given explicitly (the
baseline migration names most of its indexes by hand, as `01` does) are kept unchanged.

The Carefity schema metadata is built on this. GP2's `app/db/base.py` keeps its own until M2
and M3 replace those models.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import MetaData


def _index_prefix(index: Any, _table: Any) -> str:
    return "ux" if index.unique else "ix"


NAMING_CONVENTION: dict[str, Any] = {
    "index_prefix": _index_prefix,
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s__%(column_0_N_name)s",
    "ck": "ck_%(table_name)s__%(constraint_name)s",
    "uq": "ux_%(table_name)s__%(column_0_N_name)s",
    "ix": "%(index_prefix)s_%(table_name)s__%(column_0_N_name)s",
}


def carefity_metadata(schema: str | None = None) -> MetaData:
    """Return a `MetaData` that follows the prd/01 §2.6 naming convention."""
    return MetaData(schema=schema, naming_convention=NAMING_CONVENTION)
