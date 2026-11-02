"""
app/identity/passwords.py
=========================

WHY THIS FILE EXISTS
--------------------
Passwords are the most valuable thing the database holds, so only an Argon2id hash is stored
(prd/02 §4.2, replacing GP2's passlib and its bcrypt pin, F21).

HOW IT WORKS
------------
- **Argon2id** via `argon2-cffi`, starting at the OWASP minimum (19 MiB, time 2, parallelism 1).
  On production CPUs the parameters are tuned so one hash takes 50-150 ms. `needs_rehash`
  upgrades a stored hash at the next successful login whenever the parameters change.
- **Rules:** 10 to 128 characters, and not on the common-password list. There are no
  "must contain a symbol" rules; length beats composition.
- **Equal timing:** `verify(None, ...)` checks against a dummy hash, so a login for an email
  with no account (or one that only signs in with Apple or Google) costs the same as a real
  one, and the response time can't reveal which emails exist.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 10
MAX_LENGTH = 128
COMMON_PASSWORDS = Path(__file__).with_name("common_passwords.txt")

_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
_DUMMY_HASH = _hasher.hash("not a real password, only spends the same time")


@lru_cache(maxsize=1)
def _common() -> frozenset[str]:
    lines = COMMON_PASSWORDS.read_text().splitlines()
    return frozenset(line.strip().lower() for line in lines if line and not line.startswith("#"))


def rules_failed(password: str) -> list[str]:
    """The password rules this password breaks; empty when it's acceptable."""
    failed = []
    if len(password) < MIN_LENGTH:
        failed.append("too_short")
    if len(password) > MAX_LENGTH:
        failed.append("too_long")
    if password.lower() in _common():
        failed.append("too_common")
    return failed


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify(stored_hash: str | None, password: str) -> bool:
    """True when `password` matches; spends the same time when there's no hash at all."""
    try:
        return _hasher.verify(stored_hash or _DUMMY_HASH, password) and stored_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)
