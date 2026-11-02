-- ml: model registry, labels, recognition feedback, training data (prd/01 §6).
-- Runs as app_owner. Before nutrition, because label_food_map refers to ml.label.

CREATE TABLE ml.model_version (
  id                      uuid PRIMARY KEY,
  task                    text NOT NULL CHECK (task IN ('food_gate','food_classifier','container',
                            'segmenter','reference_detector','depth_volume','body_measure')),
  version                 text NOT NULL,
  artifact_uri            text NOT NULL,
  artifact_sha256         bytea NOT NULL,
  taxonomy                text,
  metrics                 jsonb NOT NULL,
  training_data_manifest  text NOT NULL,
  status                  text NOT NULL CHECK (status IN ('candidate','serving','retired')),
  created_at              timestamptz NOT NULL DEFAULT now(),
  promoted_at             timestamptz,
  retired_at              timestamptz,
  CONSTRAINT ux_model_version__task_version UNIQUE (task, version)
);
-- Exactly one model in service per task; a rollback is one transaction.
CREATE UNIQUE INDEX ux_model_version__one_serving ON ml.model_version (task)
  WHERE status = 'serving';

CREATE TABLE ml.label (
  key           text PRIMARY KEY CHECK (key ~ '^[a-z0-9_]+/[a-z0-9_]+$'),
  taxonomy      text NOT NULL,
  display_name  text NOT NULL,
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- One row per detected food item in one photo; partitioned by month and dropped after
-- 24 months (prd/01 §11, §14). meal_item.recognition_id links here softly, with no FK.
CREATE TABLE ml.recognition_event (
  user_id               uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  created_at            timestamptz NOT NULL,
  id                    uuid NOT NULL,
  photo_id              uuid NOT NULL,
  segment_no            smallint NOT NULL DEFAULT 0,
  classifier_version_id uuid NOT NULL REFERENCES ml.model_version(id),
  depth_source          text NOT NULL CHECK (depth_source IN ('lidar','arcore_depth','monocular')),
  depth_confidence      real CHECK (depth_confidence BETWEEN 0 AND 1),
  gate_food_prob        real NOT NULL,
  top_k                 jsonb NOT NULL,
  llm_used              boolean NOT NULL DEFAULT false,
  llm_model             text,
  predicted_label       text REFERENCES ml.label(key),
  chosen_label          text REFERENCES ml.label(key),
  was_corrected         boolean GENERATED ALWAYS AS
                          (chosen_label IS DISTINCT FROM predicted_label) STORED,
  portion_point_g       numeric(6,1),
  portion_min_g         numeric(6,1),
  portion_max_g         numeric(6,1),
  portion_method        text,
  confirmed_g           numeric(6,1),
  latency_ms            integer NOT NULL CHECK (latency_ms >= 0),
  image_object_key      text,
  PRIMARY KEY (user_id, created_at, id)
) PARTITION BY RANGE (created_at);
CREATE INDEX ix_recognition_event__photo ON ml.recognition_event (user_id, photo_id);
CREATE INDEX ix_recognition_event__eval  ON ml.recognition_event (classifier_version_id, created_at);
SELECT ops.ensure_partitions('ml.recognition_event');
CREATE TRIGGER trg_recog_gc AFTER DELETE OR UPDATE OF image_object_key ON ml.recognition_event
  FOR EACH ROW EXECUTE FUNCTION ops.enqueue_object_gc('image_object_key');

CREATE TABLE ml.training_sample (
  id                uuid PRIMARY KEY,
  user_id           uuid REFERENCES identity.app_user(id) ON DELETE CASCADE,
  source            text NOT NULL CHECK (source IN ('in_house','user_contributed','licensed')),
  licence           text NOT NULL,
  object_key        text NOT NULL,
  label_key         text NOT NULL REFERENCES ml.label(key),
  label_status      text NOT NULL CHECK (label_status IN ('model','llm','user_confirmed',
                                                          'expert_verified')),
  weighed_g         numeric(6,1) CHECK (weighed_g > 0),
  depth_object_key  text,
  depth_source      text CHECK (depth_source IN ('lidar','arcore_depth','monocular')),
  split             text CHECK (split IN ('train','val','test')),
  created_at        timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ux_training_sample__object_key UNIQUE (object_key),
  CHECK ((source = 'user_contributed') = (user_id IS NOT NULL))
);
CREATE INDEX ix_training_sample__label ON ml.training_sample (label_key, split);
CREATE INDEX ix_training_sample__user  ON ml.training_sample (user_id) WHERE user_id IS NOT NULL;
CREATE TRIGGER trg_sample_gc AFTER DELETE OR UPDATE OF object_key, depth_object_key
  ON ml.training_sample
  FOR EACH ROW EXECUTE FUNCTION ops.enqueue_object_gc('object_key','depth_object_key');

-- Row-level security (prd/01 §16.2). In-house and licensed samples have no user, so the
-- API never sees them; the training pipeline reads them as app_worker.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['recognition_event','training_sample'] LOOP
    EXECUTE format('ALTER TABLE ml.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON ml.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Grants (prd/01 §16.1). The registry and the vocabulary are catalogues: read-only to the
-- API. Promotions and new labels are released by the model pipeline as app_worker.
GRANT SELECT ON ml.model_version, ml.label TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON ml.recognition_event, ml.training_sample
  TO app_api, app_worker;
GRANT SELECT, INSERT, UPDATE ON ml.model_version, ml.label TO app_worker;
GRANT SELECT ON ALL TABLES IN SCHEMA ml TO app_readonly;
