-- nutrition: food catalogue, meals, daily totals, targets (prd/01 §5). Runs as app_owner.

CREATE TABLE nutrition.food (
  id                 uuid PRIMARY KEY,
  source             text NOT NULL CHECK (source IN ('usda_foundation','usda_sr_legacy',
                       'usda_fndds','usda_branded','off','custom','recipe','llm_estimate')),
  source_ref         text,
  source_version     text,
  owner_user_id      uuid REFERENCES identity.app_user(id) ON DELETE CASCADE,
  name               text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
  brand              text,
  kcal               numeric(6,1) NOT NULL CHECK (kcal BETWEEN 0 AND 900),
  protein_g          numeric(5,1) NOT NULL CHECK (protein_g BETWEEN 0 AND 100),
  carbs_g            numeric(5,1) NOT NULL CHECK (carbs_g BETWEEN 0 AND 100),
  fat_g              numeric(5,1) NOT NULL CHECK (fat_g BETWEEN 0 AND 100),
  fiber_g            numeric(5,1) CHECK (fiber_g BETWEEN 0 AND 100),
  sugar_g            numeric(5,1) CHECK (sugar_g BETWEEN 0 AND 100),
  sat_fat_g          numeric(5,1) CHECK (sat_fat_g BETWEEN 0 AND 100),
  sodium_mg          numeric(7,1) CHECK (sodium_mg BETWEEN 0 AND 40000),
  micros             jsonb,
  is_liquid          boolean NOT NULL DEFAULT false,
  food_group         text,
  default_serving_g  numeric(6,1) CHECK (default_serving_g > 0),
  quality            text NOT NULL CHECK (quality IN ('lab','label','estimate','user')),
  archived_at        timestamptz,
  search_name        text GENERATED ALWAYS AS
                       (lower(ops.f_unaccent(name || coalesce(' ' || brand, '')))) STORED,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ck_food__owned_iff_custom
    CHECK ((source IN ('custom','recipe')) = (owner_user_id IS NOT NULL)),
  CONSTRAINT ck_food__macros_fit_in_100g CHECK (protein_g + carbs_g + fat_g <= 101)
);
CREATE UNIQUE INDEX ux_food__source_ref ON nutrition.food (source, source_ref)
  WHERE source_ref IS NOT NULL;
CREATE INDEX ix_food__owner ON nutrition.food (owner_user_id) WHERE owner_user_id IS NOT NULL;
CREATE INDEX ix_food__search_trgm ON nutrition.food USING gin (search_name gin_trgm_ops)
  WHERE owner_user_id IS NULL AND archived_at IS NULL AND source <> 'off';
CREATE INDEX ix_food__off_search_trgm ON nutrition.food USING gin (search_name gin_trgm_ops)
  WHERE source = 'off' AND archived_at IS NULL;
CREATE TRIGGER trg_food_touch BEFORE UPDATE ON nutrition.food
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE nutrition.food_barcode (
  gtin       text PRIMARY KEY CHECK (gtin ~ '^[0-9]{14}$'),
  food_id    uuid NOT NULL REFERENCES nutrition.food(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_food_barcode__food ON nutrition.food_barcode (food_id);

CREATE TABLE nutrition.label_food_map (
  label_key       text NOT NULL REFERENCES ml.label(key),
  cooking_method  text NOT NULL DEFAULT 'none' CHECK (cooking_method IN
                    ('none','raw','grilled','fried','baked','boiled','steamed','roasted','sauteed')),
  food_id         uuid NOT NULL REFERENCES nutrition.food(id),
  mapped_by       text NOT NULL CHECK (mapped_by IN ('curated','usda_search','llm')),
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (label_key, cooking_method)
);
CREATE INDEX ix_label_food_map__food ON nutrition.label_food_map (food_id);
CREATE TRIGGER trg_label_food_map_touch BEFORE UPDATE ON nutrition.label_food_map
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE nutrition.meal (
  user_id      uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id           uuid NOT NULL,
  occurred_at  timestamptz NOT NULL,
  local_date   date NOT NULL,
  meal_type    text NOT NULL CHECK (meal_type IN ('breakfast','lunch','dinner','snack')),
  source       text NOT NULL CHECK (source IN ('photo','barcode','search','manual','quick_add',
                                               'recipe')),
  note         text CHECK (char_length(note) <= 500),
  kcal         numeric(7,1) NOT NULL DEFAULT 0 CHECK (kcal >= 0),
  protein_g    numeric(6,1) NOT NULL DEFAULT 0 CHECK (protein_g >= 0),
  carbs_g      numeric(6,1) NOT NULL DEFAULT 0 CHECK (carbs_g >= 0),
  fat_g        numeric(6,1) NOT NULL DEFAULT 0 CHECK (fat_g >= 0),
  fiber_g      numeric(6,1) NOT NULL DEFAULT 0 CHECK (fiber_g >= 0),
  item_count   smallint NOT NULL DEFAULT 0 CHECK (item_count BETWEEN 0 AND 50),
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  row_version  integer NOT NULL DEFAULT 1,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_meal__user_day_time ON nutrition.meal
  (user_id, local_date DESC, occurred_at DESC, id DESC);
CREATE INDEX ix_meal__user_updated  ON nutrition.meal (user_id, updated_at);
CREATE TRIGGER trg_meal_touch BEFORE UPDATE ON nutrition.meal
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE nutrition.meal_item (
  user_id        uuid NOT NULL,
  id             uuid NOT NULL,
  meal_id        uuid NOT NULL,
  -- NO ACTION, checked at commit (Resolved questions, 2026-11-02): an account deletion
  -- cascades to the user's custom foods and to their meal items as separate nested
  -- statements, so an immediate check would see the items still referencing the food.
  food_id        uuid NOT NULL REFERENCES nutrition.food(id) DEFERRABLE INITIALLY DEFERRED,
  display_name   text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 80),
  quantity_g     numeric(6,1) NOT NULL CHECK (quantity_g > 0 AND quantity_g <= 5000),
  cooking_method text NOT NULL DEFAULT 'none',
  kcal           numeric(7,1) NOT NULL CHECK (kcal >= 0),
  protein_g      numeric(6,1) NOT NULL CHECK (protein_g >= 0),
  carbs_g        numeric(6,1) NOT NULL CHECK (carbs_g >= 0),
  fat_g          numeric(6,1) NOT NULL CHECK (fat_g >= 0),
  fiber_g        numeric(6,1) CHECK (fiber_g >= 0),
  recognition_id uuid,
  position       smallint NOT NULL DEFAULT 0,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, meal_id) REFERENCES nutrition.meal (user_id, id) ON DELETE CASCADE
);
CREATE INDEX ix_meal_item__meal ON nutrition.meal_item (user_id, meal_id, position);
CREATE INDEX ix_meal_item__food ON nutrition.meal_item (food_id);
CREATE TRIGGER trg_meal_item_touch BEFORE UPDATE ON nutrition.meal_item
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE nutrition.daily_summary (
  user_id          uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  local_date       date NOT NULL,
  kcal             numeric(7,1) NOT NULL DEFAULT 0,
  protein_g        numeric(6,1) NOT NULL DEFAULT 0,
  carbs_g          numeric(6,1) NOT NULL DEFAULT 0,
  fat_g            numeric(6,1) NOT NULL DEFAULT 0,
  fiber_g          numeric(6,1) NOT NULL DEFAULT 0,
  meal_count       smallint NOT NULL DEFAULT 0,
  target_kcal      numeric(6,0),
  target_protein_g numeric(5,0),
  target_carbs_g   numeric(5,0),
  target_fat_g     numeric(5,0),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, local_date)
);
-- Updated several times a day: free page space and no index on the totals keep these
-- updates HOT (prd/01 §5.5).
ALTER TABLE nutrition.daily_summary SET (fillfactor = 80,
  autovacuum_vacuum_scale_factor = 0.02, autovacuum_analyze_scale_factor = 0.02);

-- The FK from plan_id to training.plan is added with the training tables (prd/01 §5.6).
CREATE TABLE nutrition.target (
  user_id        uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  effective_from date NOT NULL,
  kcal           numeric(6,0) NOT NULL CHECK (kcal BETWEEN 1000 AND 6000),
  protein_g      numeric(5,0) NOT NULL CHECK (protein_g BETWEEN 20 AND 400),
  carbs_g        numeric(5,0) NOT NULL CHECK (carbs_g BETWEEN 0 AND 900),
  fat_g          numeric(5,0) NOT NULL CHECK (fat_g BETWEEN 15 AND 300),
  method         text NOT NULL CHECK (method IN ('mifflin_st_jeor','katch_mcardle','adaptive',
                                                 'manual')),
  inputs         jsonb NOT NULL,
  plan_id        uuid,
  created_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, effective_from)
);

CREATE TABLE nutrition.user_food_recent (
  user_id          uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  food_id          uuid NOT NULL REFERENCES nutrition.food(id) ON DELETE CASCADE,
  last_used_at     timestamptz NOT NULL,
  use_count        integer NOT NULL DEFAULT 1 CHECK (use_count > 0),
  last_quantity_g  numeric(6,1),
  PRIMARY KEY (user_id, food_id)
);
ALTER TABLE nutrition.user_food_recent SET (fillfactor = 85);
CREATE INDEX ix_user_food_recent__user_last ON nutrition.user_food_recent
  (user_id, last_used_at DESC);

CREATE TABLE nutrition.recipe_ingredient (
  recipe_food_id  uuid NOT NULL REFERENCES nutrition.food(id) ON DELETE CASCADE,
  position        smallint NOT NULL,
  food_id         uuid NOT NULL REFERENCES nutrition.food(id) DEFERRABLE INITIALLY DEFERRED,
  quantity_g      numeric(6,1) NOT NULL CHECK (quantity_g > 0),
  PRIMARY KEY (recipe_food_id, position)
);
CREATE INDEX ix_recipe_ingredient__food ON nutrition.recipe_ingredient (food_id);

-- Row-level security (prd/01 §16.2).
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['meal','meal_item','daily_summary','target','user_food_recent'] LOOP
    EXECUTE format('ALTER TABLE nutrition.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON nutrition.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Shared foods are visible to everyone; custom foods and recipes only to their owner, and
-- the API can only create or change its own.
ALTER TABLE nutrition.food ENABLE ROW LEVEL SECURITY;
CREATE POLICY p_shared_or_owner ON nutrition.food
  USING (owner_user_id IS NULL
         OR owner_user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  WITH CHECK (owner_user_id = nullif(current_setting('app.user_id', true), '')::uuid);

-- Search over shared foods (Q20). Under row-level security the planner may push a condition
-- into an index scan only if its operator is leakproof, and pg_trgm's <% isn't, so the
-- trigram indexes went unused and every search scanned the whole table (found by DB-12).
-- Shared foods are public, so this owner-run function searches them outside the policy
-- and returns only shared rows (owner_user_id IS NULL). The user's own foods are still
-- searched under the policy.
CREATE FUNCTION nutrition.search_shared_foods(p_query text, p_branded boolean, p_limit integer)
  RETURNS TABLE (id uuid, name text, brand text, kcal numeric, protein_g numeric,
                 carbs_g numeric, fat_g numeric, fiber_g numeric, is_liquid boolean,
                 default_serving_g numeric, source text, quality text, score real)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT * FROM (
    SELECT f.id, f.name, f.brand, f.kcal, f.protein_g, f.carbs_g, f.fat_g, f.fiber_g,
           f.is_liquid, f.default_serving_g, f.source, f.quality,
           public.word_similarity(p_query, f.search_name)
      FROM nutrition.food f
     WHERE NOT p_branded AND f.owner_user_id IS NULL AND f.archived_at IS NULL
       AND f.source <> 'off' AND p_query OPERATOR(public.<%) f.search_name
     ORDER BY 13 DESC, f.id
     LIMIT p_limit) generic
  UNION ALL
  SELECT * FROM (
    SELECT f.id, f.name, f.brand, f.kcal, f.protein_g, f.carbs_g, f.fat_g, f.fiber_g,
           f.is_liquid, f.default_serving_g, f.source, f.quality,
           public.word_similarity(p_query, f.search_name)
      FROM nutrition.food f
     WHERE p_branded AND f.source = 'off' AND f.archived_at IS NULL
       AND p_query OPERATOR(public.<%) f.search_name
     ORDER BY 13 DESC, f.id
     LIMIT p_limit) branded
$$;
REVOKE EXECUTE ON FUNCTION nutrition.search_shared_foods(text, boolean, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION nutrition.search_shared_foods(text, boolean, integer)
  TO app_api, app_worker;

-- Every recipe is a custom food, so its ingredients follow the recipe's owner.
ALTER TABLE nutrition.recipe_ingredient ENABLE ROW LEVEL SECURITY;
CREATE POLICY p_recipe_owner ON nutrition.recipe_ingredient
  USING (EXISTS (SELECT 1 FROM nutrition.food f WHERE f.id = recipe_food_id
                   AND f.owner_user_id = nullif(current_setting('app.user_id', true), '')::uuid))
  WITH CHECK (EXISTS (SELECT 1 FROM nutrition.food f WHERE f.id = recipe_food_id
                   AND f.owner_user_id = nullif(current_setting('app.user_id', true), '')::uuid));

-- Grants (prd/01 §16.1). Catalogues are read-only to the API and are never deleted from by
-- it: a used custom food is archived instead. The importers run as app_worker.
GRANT SELECT, INSERT, UPDATE, DELETE ON nutrition.meal, nutrition.meal_item,
  nutrition.daily_summary, nutrition.target, nutrition.user_food_recent,
  nutrition.recipe_ingredient TO app_api, app_worker;
GRANT SELECT, INSERT, UPDATE ON nutrition.food TO app_api;
GRANT SELECT ON nutrition.food_barcode, nutrition.label_food_map TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON nutrition.food, nutrition.food_barcode,
  nutrition.label_food_map TO app_worker;
GRANT SELECT ON ALL TABLES IN SCHEMA nutrition TO app_readonly;
