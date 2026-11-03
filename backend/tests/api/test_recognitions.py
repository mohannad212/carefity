"""
`POST /v1/recognitions` (M3 S6): prd/02 §5.5, prd/03 §3.5, §5; FR-N2, PR-1, F10, R2-R6, R12.

The inference service and Anthropic are fakes: the inference fake returns canned analyses (the
real pipeline is tested in tests/inference/), and the Anthropic fake records every request and
answers as told, so each failure mode of prd/03 §5.5 can be produced on demand.
"""

from __future__ import annotations

import io
import json
import uuid
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from PIL import Image
from sqlalchemy import text

from app.api.v1.app import create_v1_app
from app.config import settings
from app.core.uuid7 import new_id
from app.recognition import rules
from app.recognition.fallback_llm import FallbackClient
from app.recognition.inference_client import InferenceUnavailable
from app.recognition.schemas import FallbackItem, FallbackResult
from app.storage import LocalStorage
from tests.api.conftest import app_client, wipe_users
from tests.api.test_auth import _register
from tests.api.test_foods import _shared

# ---- fakes ----


class FakeInference:
    def __init__(self) -> None:
        self.analysis: dict[str, Any] | Exception = {}
        self.calls = 0

    def analyze(self, image: bytes, capture_json: str | None = None) -> dict[str, Any]:
        self.calls += 1
        if isinstance(self.analysis, Exception):
            raise self.analysis
        return self.analysis


class FakeAnthropic:
    """`with_options(...).messages.parse(...)`, answering with `self.answer`."""

    def __init__(self) -> None:
        self.answer: Any = None
        self.requests: list[dict[str, Any]] = []
        self.options: list[dict[str, Any]] = []
        self.messages = self

    def with_options(self, **options: Any) -> FakeAnthropic:
        self.options.append(options)
        return self

    def parse(self, **request: Any) -> Any:
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def reply(result: FallbackResult | None, stop: str = "end_turn") -> SimpleNamespace:
    usage = SimpleNamespace(input_tokens=1200, output_tokens=80, cache_read_input_tokens=900,
                            cache_creation_input_tokens=0)  # fmt: skip
    return SimpleNamespace(stop_reason=stop, usage=usage, parsed_output=result)


OVERLOADED = httpx2.Response(529, request=httpx2.Request("POST", "https://api.anthropic.com"))
SCRAMBLED = FallbackResult(
    is_food=True,
    items=[FallbackItem(display_name="Scrambled eggs", search_terms=["egg scrambled"],
                        preparation="none", region=1, area_share=1.0, certainty="high")],
)  # fmt: skip


def region(label: str, p: float, x: float = 0.1, grams: float = 200.0, area: int = 50_000) -> dict:
    rest = (1 - p) / 4
    return {
        "segment_no": 0, "bbox": [x, 0.2, 0.3, 0.4], "area_px": area, "area_share": 0.5,
        "area_cm2": 150.0, "shadow": None,
        "top_k": [{"label": label, "p": p}]
        + [{"label": f"other_{i}", "p": rest} for i in range(4)],
        "portion": {"point_g": grams, "min_g": grams * 0.8, "max_g": grams * 1.2,
                    "method": "shape_only", "reference": None},
    }  # fmt: skip


def jpeg(exif: bool = False) -> bytes:
    import numpy as np

    pixels = np.random.default_rng(0).integers(40, 220, size=(600, 800, 3), dtype=np.uint8)
    image, out = Image.fromarray(pixels), io.BytesIO()
    if exif:
        data = Image.Exif()
        data[0x010F] = "SecretCameraMaker"  # Make
        image.save(out, "JPEG", quality=90, exif=data)
    else:
        image.save(out, "JPEG", quality=90)
    return out.getvalue()


@pytest.fixture
def env(api_database, tmp_path, monkeypatch):
    wipe_users(api_database)
    monkeypatch.setattr(settings, "user_rate_burst", 1000)
    with api_database.engine.begin() as conn:
        for table in (
            "nutrition.label_food_map",
            "nutrition.food_barcode",
            "nutrition.food",
            "ml.recognition_event",
            "ml.training_sample",
            "ops.ai_usage_event",
            "ml.model_version",
        ):
            conn.execute(text(f"DELETE FROM {table}"))  # fmt: skip
        conn.execute(text("DELETE FROM ml.label WHERE taxonomy = 'llm'"))
        model = new_id()
        conn.execute(text("""INSERT INTO ml.model_version (id, task, version, artifact_uri,
                             artifact_sha256, taxonomy, metrics, training_data_manifest, status)
                             VALUES (:m, 'food_classifier', 'cls-1', 'x', '\\x00', 'food101',
                                     '{}', 'm', 'serving')"""), {"m": model})  # fmt: skip
    pizza = _shared(api_database, "Pizza, cheese, regular crust", kcal=266, protein_g=11,
                    carbs_g=33, fat_g=10, fiber_g=2)  # fmt: skip
    eggs = _shared(api_database, "Egg, whole, cooked, scrambled", kcal=148, protein_g=10,
                   carbs_g=1.6, fat_g=11, fiber_g=0)  # fmt: skip
    with api_database.engine.begin() as conn:
        conn.execute(text("""INSERT INTO nutrition.label_food_map (label_key, food_id, mapped_by)
                             VALUES ('food101/pizza', :f, 'curated')"""), {"f": pizza})  # fmt: skip
    inference, claude = FakeInference(), FakeAnthropic()
    storage = LocalStorage(tmp_path / "store")
    app = create_v1_app(api_database, inference=inference, llm_fallback=FallbackClient(claude),
                        storage=storage)  # fmt: skip
    client = app_client(app)
    session = _register(client).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}

    def analysis(*regions_: dict, person: bool | None = False, food: bool = True) -> None:
        inference.analysis = {
            "is_food": food, "gate": {"food_prob": 0.9 if food else 0.01, "top_label": "pizza"},
            "person_detected": person, "regions": list(regions_),
            "models": {"food_classifier": {"id": str(model), "version": "cls-1",
                                           "taxonomy": "food101"}},
        }  # fmt: skip

    return SimpleNamespace(
        client=client, headers=headers, db=api_database, inference=inference, claude=claude,
        storage=storage, analysis=analysis, user_id=uuid.UUID(session["user_id"]),
        pizza=pizza, eggs=eggs, model=model,
    )  # fmt: skip


def post(env, photo_id=None, image=None, extra_files=None, capture=None):
    files = {"image": ("food.jpg", image or jpeg(), "image/jpeg"), **(extra_files or {})}
    data = {"capture": capture if capture is not None else
            json.dumps({"photo_id": str(photo_id or new_id()), "timezone": "UTC"})}  # fmt: skip
    return env.client.post("/v1/recognitions", headers=env.headers, files=files, data=data)


def used_today(env) -> int:
    with env.db.engine.connect() as conn:
        value = conn.execute(text("""SELECT coalesce(max(used), 0) FROM billing.usage_counter
                                      WHERE user_id = :u AND feature = 'ai_food_scan'"""),
                             {"u": env.user_id}).scalar()  # fmt: skip
    return int(value)


def rows(env, query: str) -> list:
    with env.db.engine.connect() as conn:
        return list(conn.execute(text(query), {"u": env.user_id}))


# ---- FR-N2: the decision table (prd/03 §3.5) ----


@pytest.mark.parametrize(
    ("p1", "expected"),
    [
        (0.95, "accept"),
        (0.60, "accept"),
        (0.5999, "ask"),
        (0.25, "ask"),
        (0.2499, "unknown"),
        (0.0, "unknown"),
    ],
)
def test_each_confidence_gets_its_verdict(p1, expected):
    assert rules.verdict(p1) == expected


@pytest.mark.parametrize(
    ("top1", "person", "user", "client", "flags", "run", "reason", "mode"),
    [
        ([0.9], False, True, True, True, False, None, "regions"),  # nothing eligible
        ([0.4], False, True, True, True, True, None, "regions"),
        ([0.1], False, True, True, True, True, None, "regions"),
        ([0.4], False, False, True, True, False, "disabled", "regions"),  # the user's setting
        ([0.4], False, True, True, False, False, "disabled", "regions"),  # the server switch
        ([0.4], True, True, True, True, False, "person_in_photo", "regions"),
        ([0.4], None, True, True, True, False, "person_in_photo", "regions"),  # unchecked
        ([0.4], False, True, False, True, False, "unavailable", "regions"),  # no API key
        ([0.9, 0.4, 0.3], False, True, True, True, True, None, "whole_plate"),  # mixed plate
        ([0.9, 0.9, 0.3], False, True, True, True, True, None, "regions"),  # only one eligible
        ([0.4, 0.3], False, True, True, True, True, None, "regions"),  # 2 regions, not mixed
    ],
)  # fmt: skip
def test_fr_n2_the_fallback_runs_exactly_under_the_rules(
    monkeypatch, top1, person, user, client, flags, run, reason, mode
):
    monkeypatch.setattr(settings, "llm_fallback_enabled", flags)
    plan = rules.plan(top1, person, user, client)
    assert (plan.run, plan.skipped_reason, plan.mode) == (run, reason, mode)


# ---- through the API ----


def test_a_confident_photo_never_calls_claude_or_uses_quota(env):
    env.analysis(region("pizza", 0.92))
    response = post(env)
    assert response.status_code == 200, response.text
    body = response.json()
    item = body["items"][0]
    assert (item["needs_confirmation"], item["suggested"]["food_id"]) == (False, str(env.pizza))
    assert item["candidates"][0] == {"label": "food101/pizza", "display_name": "Pizza",
                                     "confidence": 0.92, "source": "model"}  # fmt: skip
    assert body["fallback"] == {"used": False, "skipped_reason": None}
    assert env.claude.requests == [] and used_today(env) == 0
    event = rows(env, "SELECT predicted_label, llm_used, top_k, classifier_version_id "
                      "FROM ml.recognition_event WHERE user_id = :u")[0]  # fmt: skip
    assert (event.predicted_label, event.llm_used, event.classifier_version_id) == (
        "food101/pizza",
        False,
        env.model,
    )
    assert event.top_k["model"][0] == {"label": "pizza", "p": 0.92}


def test_f10_an_unsure_photo_gets_claudes_name_resolved_to_our_food(env):
    env.analysis(region("carrot_cake", 0.40))
    env.claude.answer = reply(SCRAMBLED)
    body = post(env).json()
    item = body["items"][0]
    assert body["fallback"] == {"used": True, "skipped_reason": None}
    assert item["needs_confirmation"] is True  # R3
    assert item["llm_suggestion"]["display_name"] == "Scrambled eggs"
    assert "confidence" not in item["llm_suggestion"]  # R4: a word, never a number
    assert item["llm_suggestion"]["certainty"] == "high"
    assert item["suggested"]["food_id"] == str(env.eggs)  # R2: nutrition from our database
    assert item["candidates"][0]["label"] == "food101/carrot_cake"  # kept for the picker
    assert used_today(env) == 1
    usage = rows(env, "SELECT outcome, cost_micro_usd, cached_input_tokens "
                      "FROM ops.ai_usage_event WHERE user_id = :u")  # fmt: skip
    assert [(u.outcome, u.cached_input_tokens) for u in usage] == [("ok", 900)]
    assert usage[0].cost_micro_usd == round(1200 * 0.10 + 80 * 0.50 + 900 * 0.01)
    event = rows(env, "SELECT predicted_label, llm_used, llm_model FROM ml.recognition_event "
                      "WHERE user_id = :u")[0]  # fmt: skip
    assert (event.predicted_label, event.llm_used, event.llm_model) == (
        "llm/scrambled_eggs",
        True,
        "claude-haiku-5-5",
    )
    # R6: the next user with the same dish skips the search.
    cached = rows(env, "SELECT mapped_by FROM nutrition.label_food_map "
                       "WHERE label_key = 'llm/scrambled_eggs'")  # fmt: skip
    assert [c.mapped_by for c in cached] == ["llm"]


def test_the_claude_request_is_shaped_as_specified(env):
    env.analysis(region("carrot_cake", 0.40))
    env.claude.answer = reply(SCRAMBLED)
    post(env)
    request, options = env.claude.requests[0], env.claude.options[0]
    assert options == {"timeout": 6.0, "max_retries": 0}  # 6 s total, no retry
    assert (request["model"], request["max_tokens"]) == ("claude-haiku-5-5", 1024)
    assert (
        request["output_config"] == {"effort": "low"} and request["output_format"] is FallbackResult
    )
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert not {"temperature", "top_p", "top_k"} & set(request)
    image, words = request["messages"][0]["content"]
    assert (image["type"], image["source"]["media_type"]) == ("image", "image/jpeg")
    sent = Image.open(io.BytesIO(__import__("base64").b64decode(image["source"]["data"])))
    assert max(sent.size) == 800  # already under 1024: not upscaled
    assert "Region 1" in words["text"] and "carrot cake 0.40" in words["text"]


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (anthropic.APITimeoutError(request=httpx2.Request("POST", "https://x")), "timeout"),
        (anthropic.APIStatusError("down", response=OVERLOADED, body=None), "error"),
        (reply(None, stop="refusal"), "refusal"),
    ],
    ids=["timeout", "api-error", "refusal"],
)  # fmt: skip
def test_a_failed_fallback_refunds_the_unit_and_still_answers(env, answer, outcome):
    env.analysis(region("carrot_cake", 0.40))
    env.claude.answer = answer
    response = post(env)
    body = response.json()
    assert response.status_code == 200
    assert body["fallback"] == {"used": False, "skipped_reason": "unavailable"}
    assert body["items"][0]["candidates"][0]["label"] == "food101/carrot_cake"
    assert used_today(env) == 0  # refunded
    assert [u.outcome for u in rows(env, "SELECT outcome FROM ops.ai_usage_event "
                                         "WHERE user_id = :u")] == [outcome]  # fmt: skip


def test_claude_saying_not_food_keeps_the_unit_and_returns_our_candidates(env):
    env.analysis(region("carrot_cake", 0.40))
    env.claude.answer = reply(FallbackResult(is_food=False, items=[]))
    body = post(env).json()
    assert body["fallback"] == {"used": False, "skipped_reason": "disagreed"}
    assert body["items"][0]["llm_suggestion"] is None and used_today(env) == 1


def test_no_quota_left_still_recognises_without_calling_claude(env):
    env.analysis(region("carrot_cake", 0.40))
    with env.db.engine.begin() as conn:
        # Every day the user's quota time zone could be on right now.
        conn.execute(text("""INSERT INTO billing.usage_counter
                                    (user_id, feature, period_start, used)
                             SELECT :u, 'ai_food_scan', d::date, 5
                               FROM generate_series(current_date - 1, current_date + 1,
                                                    interval '1 day') AS d"""),
                     {"u": env.user_id})  # fmt: skip
    response = post(env)
    assert response.status_code == 200
    assert response.json()["fallback"] == {"used": False, "skipped_reason": "quota"}
    assert response.json()["usage"]["limit"] == 5 and env.claude.requests == []


def test_the_users_setting_and_a_person_in_the_photo_keep_it_from_claude(env):
    env.analysis(region("carrot_cake", 0.40), person=True)
    assert post(env).json()["fallback"]["skipped_reason"] == "person_in_photo"
    env.analysis(region("carrot_cake", 0.40))
    me = env.client.get("/v1/me", headers=env.headers).json()
    assert me["user"]["ai_food_fallback"] is True  # on by default
    env.client.patch("/v1/me", headers=env.headers,
                     json={"row_version": me["user"]["row_version"],
                           "ai_food_fallback": False})  # fmt: skip
    assert post(env).json()["fallback"]["skipped_reason"] == "disabled"
    assert env.claude.requests == [] and used_today(env) == 0


def test_f11_a_mixed_plate_is_described_whole(env):
    env.analysis(region("pizza", 0.9, x=0.0, grams=100), region("omelette", 0.4, x=0.3, grams=60),
                 region("donuts", 0.3, x=0.6, grams=40))  # fmt: skip
    env.claude.answer = reply(FallbackResult(is_food=True, items=[
        FallbackItem(display_name="Scrambled eggs", search_terms=["egg scrambled"],
                     preparation="none", region=None, area_share=0.75, certainty="medium"),
        FallbackItem(display_name="Toast", search_terms=["bread toasted"], preparation="none",
                     region=None, area_share=0.25, certainty="low")]))  # fmt: skip
    body = post(env).json()
    assert "Mode: whole_plate" in env.claude.requests[0]["messages"][0]["content"][1]["text"]
    assert [i["llm_suggestion"]["display_name"] for i in body["items"]] == [
        "Scrambled eggs",
        "Toast",
    ]
    assert [i["portion"]["point_g"] for i in body["items"]] == [150.0, 50.0]  # shares of 200 g
    assert body["items"][1]["suggested"] is None  # nothing in our foods: the app opens search


def test_regions_mode_keeps_the_sure_region_and_replaces_the_unsure_one(env):
    env.analysis(region("pizza", 0.9, x=0.0), region("carrot_cake", 0.35, x=0.5, grams=120))
    env.claude.answer = reply(SCRAMBLED)
    items = post(env).json()["items"]
    assert [i["candidates"][0]["label"] for i in items] == ["food101/pizza", "food101/carrot_cake"]
    assert items[0]["llm_suggestion"] is None and items[1]["llm_suggestion"] is not None
    assert items[1]["portion"]["point_g"] == 120.0


@pytest.mark.parametrize(
    ("setup", "status", "code"),
    [
        (lambda e: e.analysis(food=False), 422, "NO_FOOD_DETECTED"),
        (lambda e: setattr(e.inference, "analysis", InferenceUnavailable("down")), 503,
         "INFERENCE_UNAVAILABLE"),
    ],
)  # fmt: skip
def test_no_food_and_a_down_inference_service(env, setup, status, code):
    setup(env)
    response = post(env)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


def test_bad_uploads_are_refused_before_any_inference(env):
    env.analysis(region("pizza", 0.9))
    assert post(env, image=b"%PDF-1.4").json()["error"]["code"] == "IMAGE_BAD_FORMAT"
    assert post(env, capture="{}").json()["error"]["code"] == "VALIDATION_ERROR"
    assert env.inference.calls == 0


def test_a_depth_map_is_ignored_with_a_warning_not_an_error(env):
    env.analysis(region("pizza", 0.9))
    response = post(
        env, extra_files={"depth": ("depth.bin", b"\x00" * 100, "application/octet-stream")}
    )
    assert response.json()["warnings"] == ["depth_ignored"]
    assert response.json()["depth_source"] == "monocular"


# ---- PR-1 and R12: no image stored without consent ----


def test_pr1_without_images_train_nothing_is_stored(env):
    env.analysis(region("pizza", 0.9))
    post(env)
    assert not (env.storage.root.exists() and any(env.storage.root.rglob("*")))
    assert rows(env, "SELECT 1 FROM ml.training_sample WHERE user_id = :u") == []
    assert rows(env, "SELECT image_object_key FROM ml.recognition_event "
                     "WHERE user_id = :u")[0].image_object_key is None  # fmt: skip


def test_r12_with_consent_the_photo_is_kept_without_exif_as_a_training_candidate(env):
    with env.db.engine.begin() as conn:
        conn.execute(text("""INSERT INTO identity.consent_event (user_id, id, purpose,
                             document_version, granted, source)
                             VALUES (:u, :id, 'images_train', 'train-2026-11', true,
                                     'settings')"""),
                     {"u": env.user_id, "id": new_id()})  # fmt: skip
    env.analysis(region("pizza", 0.9))
    post(env, image=jpeg(exif=True))
    sample = rows(env, "SELECT object_key, licence, label_key, label_status, source "
                       "FROM ml.training_sample WHERE user_id = :u")  # fmt: skip
    assert len(sample) == 1
    key = sample[0].object_key
    assert key.startswith(f"u/{env.user_id}/food/") and key.endswith(".jpg")
    assert (sample[0].licence, sample[0].label_key, sample[0].label_status, sample[0].source) == (
        "user consent images_train train-2026-11",
        "food101/pizza",
        "model",
        "user_contributed",
    )
    stored = Image.open(io.BytesIO(env.storage.get(key)))
    assert "SecretCameraMaker" not in str(dict(stored.getexif()))


def test_saving_the_meal_confirms_the_recognition(env):
    env.analysis(region("pizza", 0.9))
    item = post(env).json()["items"][0]
    meal = {"occurred_at": "2026-11-03T12:00:00Z", "timezone": "UTC", "meal_type": "lunch",
            "source": "photo", "row_version": None,
            "items": [{"id": str(new_id()), "food_id": item["suggested"]["food_id"],
                       "quantity_g": 180, "display_name": "Pizza",
                       "recognition_id": item["recognition_id"]}]}  # fmt: skip
    assert (
        env.client.put(f"/v1/meals/{new_id()}", headers=env.headers, json=meal).status_code == 201
    )
    event = rows(
        env, "SELECT chosen_label, confirmed_g FROM ml.recognition_event WHERE user_id = :u"
    )[0]
    assert (event.chosen_label, float(event.confirmed_g)) == ("food101/pizza", 180.0)
