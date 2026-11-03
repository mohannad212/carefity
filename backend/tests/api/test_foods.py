"""
Food search, custom foods, recipes, the nutrition preview and the label catalogue (M3 S3):
prd/02 §5.6, prd/03 §8, FR-N7, FR-N8.
"""

import uuid

import pytest
from sqlalchemy import text

from app.core.uuid7 import new_id
from app.nutrition import catalogue
from tests.api.test_auth import _register


def _shared(db, name, source="usda_sr_legacy", quality="lab", brand=None, **per_100g):
    values = {"kcal": 130, "protein_g": 2.7, "carbs_g": 28.2, "fat_g": 0.3, "fiber_g": 0.4}
    values.update(per_100g)
    food_id = new_id()
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO nutrition.food (id, source, source_ref, name, brand, kcal,
                    protein_g, carbs_g, fat_g, fiber_g, quality)
                    VALUES (:id, :source, :ref, :name, :brand, :kcal, :protein_g, :carbs_g,
                            :fat_g, :fiber_g, :quality)"""),
            {"id": food_id, "source": source, "ref": str(food_id), "name": name, "brand": brand,
             "quality": quality, **values},
        )  # fmt: skip
    return food_id


@pytest.fixture
def foods(client, api_database):
    with api_database.engine.begin() as conn:
        conn.execute(text("DELETE FROM nutrition.label_food_map"))
        conn.execute(text("DELETE FROM nutrition.food_barcode"))
        conn.execute(text("DELETE FROM nutrition.food"))
    catalogue.BRANDS.forget()
    session = _register(client).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    ids = {
        "lab_rice": _shared(api_database, "Rice, white, long-grain, regular, cooked"),
        "fndds_rice": _shared(api_database, "Rice, white, cooked, NFS", "usda_fndds", "estimate"),
        "branded_rice": _shared(api_database, "Uncle Ben's Original Rice", "off", "label",
                                brand="Uncle Ben's"),
        "lentils": _shared(api_database, "Lentils, mature seeds, cooked, boiled", kcal=116,
                           protein_g=9, carbs_g=20.1, fat_g=0.4, fiber_g=7.9),
        "creme": _shared(api_database, "Crème fraîche", kcal=292, protein_g=2.4, carbs_g=2.9,
                         fat_g=30, fiber_g=None),
    }  # fmt: skip
    return client, headers, ids, api_database, uuid.UUID(session["user_id"])


def _search(client, headers, q, **params):
    return client.get("/v1/foods/search", headers=headers, params={"q": q, **params})


def _names(response):
    assert response.status_code == 200, response.text
    return [i["name"] for i in response.json()["items"]]


def _custom(client, headers, name="My granola", **overrides):
    body = {
        "id": str(new_id()),
        "name": name,
        "per_100g": {"kcal": 450, "protein_g": 10, "carbs_g": 60, "fat_g": 18, "fiber_g": 7},
        "default_serving_g": 45,
    }
    body.update(overrides)
    return client.post("/v1/foods", headers=headers, json=body)


# ---- search (FR-N7, prd/03 §8) ----


def test_lab_data_outranks_fndds_for_the_same_food_and_brands_stay_hidden(foods):
    client, headers, ids, *_ = foods
    names = _names(_search(client, headers, "rice"))
    assert names.index("Rice, white, long-grain, regular, cooked") < names.index(
        "Rice, white, cooked, NFS"
    )
    assert "Uncle Ben's Original Rice" not in names  # generic searches aren't buried in brands


def test_a_brand_in_the_query_or_the_filter_brings_branded_products_in(foods):
    client, headers, *_ = foods
    assert "Uncle Ben's Original Rice" in _names(_search(client, headers, "uncle bens rice"))
    assert "Uncle Ben's Original Rice" in _names(_search(client, headers, "rice", branded="true"))


def test_recent_foods_rank_higher(foods):
    client, headers, ids, db, user_id = foods
    with db.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO nutrition.user_food_recent (user_id, food_id, last_used_at)
                    VALUES (:u, :f, now())"""),
            {"u": user_id, "f": ids["fndds_rice"]},
        )
    items = _search(client, headers, "rice").json()["items"]
    assert items[0]["name"] == "Rice, white, cooked, NFS" and items[0]["recent"] is True


def test_the_query_is_normalised_and_bounded(foods):
    client, headers, *_ = foods
    assert "Crème fraîche" in _names(_search(client, headers, "  CREME   fraiche "))
    for bad in ("r", " a ", "x" * 61):
        response = _search(client, headers, bad)
        assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_the_users_own_foods_are_found_and_nobody_elses(foods, client):
    client, headers, *_ = foods
    _custom(client, headers, name="Rice pudding, grandma's")
    assert "Rice pudding, grandma's" in _names(_search(client, headers, "rice"))
    other = _register(client, "other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    assert "Rice pudding, grandma's" not in _names(_search(client, other_headers, "rice"))


# ---- foods by id, custom foods, recipes (FR-N8) ----


def test_a_custom_food_is_created_once_per_id(foods):
    client, headers, *_ = foods
    first = _custom(client, headers)
    assert first.status_code == 201, first.text
    body = first.json()
    assert (body["source"], body["quality"], body["is_custom"]) == ("custom", "user", True)
    again = client.post("/v1/foods", headers=headers, json={
        "id": body["id"], "name": "My granola",
        "per_100g": {"kcal": 450, "protein_g": 10, "carbs_g": 60, "fat_g": 18}})  # fmt: skip
    assert (again.status_code, again.json()["id"]) == (200, body["id"])


@pytest.mark.parametrize(
    "overrides",
    [
        {"per_100g": {"kcal": 400, "protein_g": 60, "carbs_g": 40, "fat_g": 5}},  # 105 g of macros
        {"id": str(uuid.uuid4())},  # not a UUIDv7
        {"per_100g": None},  # neither values nor ingredients
        {"ingredients": [{"food_id": str(new_id()), "quantity_g": 10}]},  # both
    ],
)
def test_a_bad_custom_food_is_refused(foods, overrides):
    client, headers, *_ = foods
    response = _custom(client, headers, **overrides)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_fr_n8_a_recipe_is_the_weighted_sum_of_its_ingredients(foods):
    client, headers, ids, *_ = foods
    recipe = client.post("/v1/foods", headers=headers, json={
        "id": str(new_id()), "name": "Rice and lentils",
        "ingredients": [{"food_id": str(ids["lab_rice"]), "quantity_g": 300},
                        {"food_id": str(ids["lentils"]), "quantity_g": 100}]})  # fmt: skip
    assert recipe.status_code == 201, recipe.text
    body = recipe.json()
    per = body["per_100g"]
    # 300 g at 130 kcal and 100 g at 116 kcal per 100 g: (390 + 116) / 4 = 126.5
    assert abs(per["kcal"] - 126.5) <= 0.1
    assert abs(per["protein_g"] - (2.7 * 3 + 9) / 4) <= 0.1
    assert abs(per["fiber_g"] - (0.4 * 3 + 7.9) / 4) <= 0.1
    assert body["source"] == "recipe" and [i["quantity_g"] for i in body["ingredients"]] == [
        300,
        100,
    ]
    # Editing the ingredients recomputes the values.
    edited = client.patch(f"/v1/foods/{body['id']}", headers=headers, json={
        "ingredients": [{"food_id": str(ids["lentils"]), "quantity_g": 50}]})  # fmt: skip
    assert edited.json()["per_100g"]["kcal"] == 116.0
    # An unknown fibre value makes the recipe's fibre unknown, not zero.
    with_creme = client.post("/v1/foods", headers=headers, json={
        "id": str(new_id()), "name": "Rice with creme",
        "ingredients": [{"food_id": str(ids["lab_rice"]), "quantity_g": 100},
                        {"food_id": str(ids["creme"]), "quantity_g": 20}]})  # fmt: skip
    assert with_creme.json()["per_100g"]["fiber_g"] is None


def test_a_recipe_can_only_use_foods_the_user_can_see(foods, client):
    client, headers, *_ = foods
    other = _register(client, "other@example.com").json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    secret = _custom(client, other_headers, name="Secret sauce").json()
    response = client.post("/v1/foods", headers=headers, json={
        "id": str(new_id()), "name": "Copycat",
        "ingredients": [{"food_id": secret["id"], "quantity_g": 100}]})  # fmt: skip
    assert (response.status_code, response.json()["error"]["code"]) == (404, "FOOD_NOT_FOUND")
    assert client.get(f"/v1/foods/{secret['id']}", headers=headers).status_code == 404


def test_editing_and_archiving_a_custom_food(foods, client):
    client, headers, ids, *_ = foods
    food = _custom(client, headers).json()
    edited = client.patch(f"/v1/foods/{food['id']}", headers=headers, json={
        "name": "Granola, less sugar",
        "per_100g": {"kcal": 400, "protein_g": 12, "carbs_g": 50, "fat_g": 16}})  # fmt: skip
    assert (edited.json()["name"], edited.json()["per_100g"]["kcal"]) == (
        "Granola, less sugar",
        400,
    )
    assert edited.json()["default_serving_g"] == 45  # untouched fields stay
    assert client.delete(f"/v1/foods/{food['id']}", headers=headers).status_code == 204
    assert client.get(f"/v1/foods/{food['id']}", headers=headers).json()["archived"] is True
    assert "Granola, less sugar" not in _names(_search(client, headers, "granola"))
    # Shared foods and other people's foods can't be edited or archived.
    for food_id in (ids["lab_rice"], new_id()):
        assert client.delete(f"/v1/foods/{food_id}", headers=headers).status_code == 404
        response = client.patch(f"/v1/foods/{food_id}", headers=headers, json={"name": "Mine"})
        assert response.status_code == 404


def test_a_shared_food_is_readable_with_its_values(foods):
    client, headers, ids, *_ = foods
    body = client.get(f"/v1/foods/{ids['lentils']}", headers=headers).json()
    assert body["per_100g"] == {
        "kcal": 116.0,
        "protein_g": 9.0,
        "carbs_g": 20.1,
        "fat_g": 0.4,
        "fiber_g": 7.9,
    }
    assert (body["is_custom"], body["ingredients"], body["archived"]) == (False, None, False)


# ---- preview and labels ----


def test_the_preview_computes_a_portion_and_writes_nothing(foods):
    client, headers, ids, db, _ = foods
    items = [
        {"food_id": str(ids["lab_rice"]), "quantity_g": 180},
        {"food_id": str(ids["lentils"]), "quantity_g": 50, "cooking_method": "boiled"},
    ]
    response = client.post("/v1/nutrition/preview", headers=headers, json={"items": items})
    assert response.status_code == 200, response.text
    items, totals = response.json()["items"], response.json()["totals"]
    assert items[0]["kcal"] == 234.0 and items[1]["kcal"] == 58.0
    assert totals["kcal"] == 292.0 and totals["fiber_g"] == round(0.72 + 3.95, 1)
    one_unknown = {"items": [{"food_id": str(new_id()), "quantity_g": 10}]}
    unknown = client.post("/v1/nutrition/preview", headers=headers, json=one_unknown)
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "FOOD_NOT_FOUND")
    empty = client.post("/v1/nutrition/preview", headers=headers, json={"items": []})
    assert empty.status_code == 422


def test_food_labels_list_cooking_methods_and_revalidate_with_an_etag(foods):
    client, headers, ids, db, _ = foods
    with db.engine.begin() as conn:
        for method in ("none", "fried", "boiled"):
            conn.execute(
                text("""INSERT INTO nutrition.label_food_map (label_key, cooking_method,
                        food_id, mapped_by) VALUES ('food101/grilled_salmon', :m, :f,
                        'curated')"""),
                {"m": method, "f": ids["lab_rice"]},
            )
    response = client.get("/v1/meta/food-labels", headers=headers)
    labels = {label["key"]: label for label in response.json()["labels"]}
    assert len(labels) == 101
    assert labels["food101/grilled_salmon"]["cooking_methods"] == ["none", "boiled", "fried"]
    assert labels["food101/pizza"]["cooking_methods"] == []
    etag = response.headers["etag"]
    again = client.get("/v1/meta/food-labels", headers={**headers, "If-None-Match": etag})
    assert (again.status_code, again.content) == (304, b"")
