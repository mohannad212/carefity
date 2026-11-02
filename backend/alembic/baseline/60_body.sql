-- body: weight, InBody, check-ins and photos (prd/01 §8.1-§8.3). Runs as app_owner.

CREATE TABLE body.weight_entry (
  user_id      uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id           uuid NOT NULL,
  measured_at  timestamptz NOT NULL,
  local_date   date NOT NULL,
  weight_kg    numeric(5,2) NOT NULL CHECK (weight_kg BETWEEN 25 AND 350),
  source       text NOT NULL CHECK (source IN ('manual','inbody','healthkit','health_connect')),
  external_id  text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_weight_entry__user_time ON body.weight_entry (user_id, measured_at DESC)
  INCLUDE (weight_kg);
CREATE INDEX ix_weight_entry__user_updated ON body.weight_entry (user_id, updated_at);
-- A Health app import can be retried without duplicates (ON CONFLICT DO NOTHING).
CREATE UNIQUE INDEX ux_weight_entry__external ON body.weight_entry (user_id, source, external_id)
  WHERE external_id IS NOT NULL;
CREATE TRIGGER trg_weight_entry_touch BEFORE UPDATE ON body.weight_entry
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- Written nightly by the adaptive engine (prd/06).
CREATE TABLE body.trend_daily (
  user_id            uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  local_date         date NOT NULL,
  trend_weight_kg    numeric(5,2),
  tdee_estimate_kcal numeric(6,0),
  tdee_confidence    real CHECK (tdee_confidence BETWEEN 0 AND 1),
  intake_days        smallint NOT NULL,
  PRIMARY KEY (user_id, local_date)
);

-- The CHECKs are the last line of defence against a misread sheet; the extraction
-- validator in prd/07 is the first.
CREATE TABLE body.inbody_result (
  user_id                  uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                       uuid NOT NULL,
  measured_at              timestamptz NOT NULL,
  local_date               date NOT NULL,
  source                   text NOT NULL CHECK (source IN ('photo_extract','pdf_extract',
                                                           'manual')),
  device_model             text,
  weight_kg                numeric(5,2) NOT NULL CHECK (weight_kg BETWEEN 25 AND 350),
  skeletal_muscle_mass_kg  numeric(5,2) CHECK (skeletal_muscle_mass_kg BETWEEN 5 AND 120),
  body_fat_mass_kg         numeric(5,2) CHECK (body_fat_mass_kg BETWEEN 0.5 AND 250),
  lean_body_mass_kg        numeric(5,2) CHECK (lean_body_mass_kg BETWEEN 10 AND 200),
  percent_body_fat         numeric(4,1) CHECK (percent_body_fat BETWEEN 2 AND 75),
  total_body_water_l       numeric(5,2) CHECK (total_body_water_l BETWEEN 10 AND 150),
  ecw_tbw_ratio            numeric(4,3) CHECK (ecw_tbw_ratio BETWEEN 0.300 AND 0.450),
  visceral_fat_level       smallint CHECK (visceral_fat_level BETWEEN 1 AND 30),
  bmr_kcal                 smallint CHECK (bmr_kcal BETWEEN 500 AND 4000),
  inbody_score             smallint CHECK (inbody_score BETWEEN 0 AND 100),
  segmental                jsonb,
  extraction_model         text,
  extraction_confidence    real CHECK (extraction_confidence BETWEEN 0 AND 1),
  raw_extraction           jsonb,
  validation_flags         text[] NOT NULL DEFAULT '{}',
  source_object_key        text,
  confirmed_at             timestamptz,
  created_at               timestamptz NOT NULL DEFAULT now(),
  updated_at               timestamptz NOT NULL DEFAULT now(),
  row_version              integer NOT NULL DEFAULT 1,
  PRIMARY KEY (user_id, id),
  CONSTRAINT ck_inbody_result__fat_below_weight
    CHECK (body_fat_mass_kg IS NULL OR body_fat_mass_kg < weight_kg),
  CONSTRAINT ck_inbody_result__lean_plus_fat_is_weight
    CHECK (lean_body_mass_kg IS NULL OR body_fat_mass_kg IS NULL
           OR abs(lean_body_mass_kg + body_fat_mass_kg - weight_kg) <= 0.5)
);
CREATE INDEX ix_inbody_result__user_time ON body.inbody_result (user_id, measured_at DESC)
  WHERE confirmed_at IS NOT NULL;
CREATE TRIGGER trg_inbody_result_touch BEFORE UPDATE ON body.inbody_result
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();
CREATE TRIGGER trg_inbody_gc AFTER DELETE OR UPDATE OF source_object_key ON body.inbody_result
  FOR EACH ROW EXECUTE FUNCTION ops.enqueue_object_gc('source_object_key');

CREATE TABLE body.checkin (
  user_id           uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                uuid NOT NULL,
  taken_at          timestamptz NOT NULL,
  local_date        date NOT NULL,
  sequence_no       integer NOT NULL CHECK (sequence_no >= 1),
  weight_entry_id   uuid,
  inbody_result_id  uuid,
  status            text NOT NULL CHECK (status IN ('capturing','complete','rejected')),
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_checkin__sequence UNIQUE (user_id, sequence_no),
  FOREIGN KEY (user_id, weight_entry_id) REFERENCES body.weight_entry (user_id, id)
    ON DELETE SET NULL (weight_entry_id),
  FOREIGN KEY (user_id, inbody_result_id) REFERENCES body.inbody_result (user_id, id)
    ON DELETE SET NULL (inbody_result_id)
);
CREATE TRIGGER trg_checkin_touch BEFORE UPDATE ON body.checkin
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- Photos rejected by the nudity check never become rows (FR-B4).
CREATE TABLE body.photo (
  user_id           uuid NOT NULL,
  id                uuid NOT NULL,
  checkin_id        uuid NOT NULL,
  view              text NOT NULL CHECK (view IN ('front','side','back')),
  object_key        text NOT NULL,
  thumb_object_key  text NOT NULL,
  width             smallint NOT NULL CHECK (width > 0),
  height            smallint NOT NULL CHECK (height > 0),
  capture_meta      jsonb NOT NULL,
  nudity_score      real NOT NULL CHECK (nudity_score BETWEEN 0 AND 1),
  face_redacted     boolean NOT NULL,
  created_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, checkin_id) REFERENCES body.checkin (user_id, id) ON DELETE CASCADE,
  CONSTRAINT ux_photo__view UNIQUE (user_id, checkin_id, view)
);
CREATE TRIGGER trg_photo_gc AFTER DELETE OR UPDATE OF object_key, thumb_object_key ON body.photo
  FOR EACH ROW EXECUTE FUNCTION ops.enqueue_object_gc('object_key','thumb_object_key');

-- Row-level security (prd/01 §16.2).
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['weight_entry','trend_daily','inbody_result','checkin','photo'] LOOP
    EXECUTE format('ALTER TABLE body.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON body.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Grants (prd/01 §16.1). The trend is written only by the engine (app_worker). The
-- read-only role never sees body photos, nor the raw InBody extraction.
GRANT SELECT, INSERT, UPDATE, DELETE ON body.weight_entry, body.inbody_result, body.checkin,
  body.photo TO app_api, app_worker;
GRANT SELECT ON body.trend_daily TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON body.trend_daily TO app_worker;
GRANT SELECT ON body.weight_entry, body.trend_daily, body.checkin TO app_readonly;
GRANT SELECT (user_id, id, measured_at, local_date, source, device_model, weight_kg,
              skeletal_muscle_mass_kg, body_fat_mass_kg, lean_body_mass_kg, percent_body_fat,
              total_body_water_l, ecw_tbw_ratio, visceral_fat_level, bmr_kcal, inbody_score,
              segmental, extraction_model, extraction_confidence, validation_flags,
              source_object_key, confirmed_at, created_at, updated_at, row_version)
  ON body.inbody_result TO app_readonly;
