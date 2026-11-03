"""The staging smoke test (prd/11 §5.2): a failure stops the pipeline before production.

    python backend/scripts/smoke_staging.py https://staging.example --wait 600

Waits for `/ready`, then, as a throwaway user: signs up with the current legal documents,
recognises a fixture photo, finds its food, logs the meal, checks the day's total, and deletes
the account. The coach message joins in M5. Uses only `httpx`, so it runs anywhere.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

PHOTO = Path(__file__).resolve().parents[1] / "data" / "weighed" / "images" / "spaghetti_316.jpg"
PASSWORD = "smoke-test-Passphrase-42"


def uuid7() -> str:
    millis = int(time.time() * 1000)
    value = (millis << 80) | (0x7 << 76) | (0b10 << 62) | (uuid.uuid4().int & ((1 << 62) - 1))
    return str(uuid.UUID(int=value))


def check(condition: bool, message: str) -> None:
    if not condition:
        sys.exit(f"SMOKE FAILED: {message}")
    print(f"ok  {message}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument("--wait", type=int, default=300, help="seconds to wait for /ready")
    args = parser.parse_args()
    http = httpx.Client(base_url=args.base_url.rstrip("/"), timeout=30)

    deadline = time.monotonic() + args.wait
    while http.get("/ready").status_code != 200:
        check(time.monotonic() < deadline, "/ready within the wait")
        time.sleep(5)
    check(True, "/ready")

    legal = http.get("/v1/meta/config").json()["legal"]
    email = f"smoke+{uuid.uuid4().hex[:12]}@example.com"  # reserved for tests (RFC 2606)
    session = http.post("/v1/auth/register", json={
        "email": email, "password": PASSWORD, "display_name": "Smoke", "birth_date": "1990-01-01",
        "timezone": "UTC", "locale": "en-GB",
        "consents": {k: legal[k] for k in ("terms", "privacy", "health_data")},
        "device": {"id": uuid7(), "platform": "ios", "app_version": "1.0.0"}})  # fmt: skip
    ok = session.status_code == 201
    check(ok, "sign up" if ok else f"sign up ({session.status_code} {session.text[:200]})")
    auth = {"Authorization": f"Bearer {session.json()['access_token']}"}

    def write(method: str, url: str, **kwargs: object) -> httpx.Response:
        headers = {**auth, "Idempotency-Key": str(uuid.uuid4())}
        return http.request(method, url, headers=headers, **kwargs)  # type: ignore[arg-type]

    recognised = write("POST", "/v1/recognitions",
                       files={"image": ("photo.jpg", PHOTO.read_bytes(), "image/jpeg")},
                       data={"capture": json.dumps({"photo_id": uuid7()})})  # fmt: skip
    check(recognised.status_code == 200, f"recognition ({recognised.status_code})")
    item = recognised.json()["items"][0]
    food_id = (item["suggested"] or {}).get("food_id")
    if food_id is None:
        found = http.get("/v1/foods/search", headers=auth, params={"q": "spaghetti"}).json()
        food_id = found["items"][0]["id"]
    meal = write("PUT", f"/v1/meals/{uuid7()}", json={
        "occurred_at": "2026-11-03T12:00:00Z", "timezone": "UTC", "meal_type": "lunch",
        "source": "photo", "row_version": None,
        "items": [{"id": uuid7(), "food_id": food_id, "quantity_g": 300, "display_name": "Lunch",
                   "recognition_id": item["recognition_id"]}]})  # fmt: skip
    check(meal.status_code == 201, "log the meal")
    day = http.get("/v1/days/2026-11-03", headers=auth).json()
    check(day["summary"]["kcal"] > 0 and day["summary"]["meal_count"] == 1, "day total")

    reauth = http.post("/v1/auth/reauth", headers=auth, json={"password": PASSWORD}).json()
    gone = http.delete("/v1/me", headers={**auth, "X-Reauth-Token": reauth["reauth_token"],
                                          "Idempotency-Key": str(uuid.uuid4())})  # fmt: skip
    check(gone.status_code == 202, "delete the throwaway account")


if __name__ == "__main__":
    main()
