-- training: exercises, templates, plans, workouts (prd/01 §7). Runs as app_owner.

-- About 500 to 1,000 rows, loaded into memory by the plan engine: no array indexes.
CREATE TABLE training.exercise (
  id                       uuid PRIMARY KEY,
  slug                     text NOT NULL CHECK (slug ~ '^[a-z0-9_]+$'),
  name                     text NOT NULL,
  pattern                  text NOT NULL,
  progression_next         text,
  regression_prev          text,
  primary_muscle           text NOT NULL,
  secondary_muscles        text[] NOT NULL DEFAULT '{}',
  equipment                text[] NOT NULL DEFAULT '{}',
  mechanic                 text NOT NULL CHECK (mechanic IN ('compound','isolation')),
  level                    text NOT NULL CHECK (level IN ('beginner','intermediate','advanced')),
  contraindicated_regions  text[] NOT NULL DEFAULT '{}',
  is_bodyweight            boolean NOT NULL,
  instructions             text NOT NULL,
  media_key                text,
  source                   text NOT NULL,
  licence                  text NOT NULL,
  is_active                boolean NOT NULL DEFAULT true,
  created_at               timestamptz NOT NULL DEFAULT now(),
  updated_at               timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ux_exercise__slug UNIQUE (slug)
);
CREATE TRIGGER trg_exercise_touch BEFORE UPDATE ON training.exercise
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- A published template never changes; a new version is a new row.
CREATE TABLE training.program_template (
  id             uuid PRIMARY KEY,
  slug           text NOT NULL,
  version        integer NOT NULL CHECK (version >= 1),
  goal           text NOT NULL,
  level          text NOT NULL,
  days_per_week  smallint NOT NULL CHECK (days_per_week BETWEEN 1 AND 7),
  location       text NOT NULL CHECK (location IN ('gym','home','both')),
  weeks          smallint NOT NULL CHECK (weeks BETWEEN 1 AND 16),
  author         text NOT NULL,
  reviewed_by    text,
  status         text NOT NULL CHECK (status IN ('draft','published','retired')),
  body           jsonb NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  published_at   timestamptz,
  CONSTRAINT ux_program_template__slug_version UNIQUE (slug, version)
);

CREATE TABLE training.plan (
  user_id        uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id             uuid NOT NULL,
  status         text NOT NULL CHECK (status IN ('draft','active','superseded','completed',
                                                 'abandoned')),
  kind           text NOT NULL CHECK (kind IN ('starter','personalised')),
  template_id    uuid NOT NULL REFERENCES training.program_template(id),
  starts_on      date NOT NULL,
  ends_on        date NOT NULL,
  generated_by   text NOT NULL,
  engine_version text NOT NULL,
  rationale      text,
  snapshot       jsonb NOT NULL,
  supersedes_id  uuid,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  row_version    integer NOT NULL DEFAULT 1,
  PRIMARY KEY (user_id, id),
  CONSTRAINT ck_plan__ends_after_start CHECK (ends_on >= starts_on),
  FOREIGN KEY (user_id, supersedes_id) REFERENCES training.plan (user_id, id)
    ON DELETE SET NULL (supersedes_id)
);
-- A user can never have two active plans (prd/01 §7.3).
CREATE UNIQUE INDEX ux_plan__one_active ON training.plan (user_id) WHERE status = 'active';
CREATE TRIGGER trg_plan_touch BEFORE UPDATE ON training.plan
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- The FK nutrition.target waited for (prd/01 §5.6): the only nutrition -> training reference.
ALTER TABLE nutrition.target
  ADD CONSTRAINT fk_target__user_id_plan_id FOREIGN KEY (user_id, plan_id)
  REFERENCES training.plan (user_id, id) ON DELETE SET NULL (plan_id);

-- The unique slot constraints begin with the FK columns, so they also serve the cascade.
CREATE TABLE training.plan_session (
  user_id       uuid NOT NULL,
  id            uuid NOT NULL,
  plan_id       uuid NOT NULL,
  week_no       smallint NOT NULL CHECK (week_no >= 1),
  day_no        smallint NOT NULL CHECK (day_no BETWEEN 1 AND 7),
  scheduled_on  date,
  title         text NOT NULL,
  is_deload     boolean NOT NULL DEFAULT false,
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, plan_id) REFERENCES training.plan (user_id, id) ON DELETE CASCADE,
  CONSTRAINT ux_plan_session__slot UNIQUE (user_id, plan_id, week_no, day_no)
);
CREATE INDEX ix_plan_session__user_date ON training.plan_session (user_id, scheduled_on)
  WHERE scheduled_on IS NOT NULL;

CREATE TABLE training.plan_exercise (
  user_id            uuid NOT NULL,
  id                 uuid NOT NULL,
  plan_session_id    uuid NOT NULL,
  position           smallint NOT NULL,
  exercise_id        uuid NOT NULL REFERENCES training.exercise(id),
  sets               smallint NOT NULL CHECK (sets BETWEEN 1 AND 10),
  rep_min            smallint NOT NULL CHECK (rep_min BETWEEN 1 AND 50),
  rep_max            smallint NOT NULL CHECK (rep_max BETWEEN 1 AND 50),
  target_rir         smallint CHECK (target_rir BETWEEN 0 AND 5),
  rest_seconds       smallint CHECK (rest_seconds BETWEEN 15 AND 600),
  load_kg_suggested  numeric(5,1) CHECK (load_kg_suggested BETWEEN 0 AND 600),
  notes              text,
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, plan_session_id) REFERENCES training.plan_session (user_id, id)
    ON DELETE CASCADE,
  CONSTRAINT ux_plan_exercise__slot UNIQUE (user_id, plan_session_id, position),
  CONSTRAINT ck_plan_exercise__rep_range CHECK (rep_max >= rep_min)
);

CREATE TABLE training.workout (
  user_id           uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                uuid NOT NULL,
  plan_session_id   uuid,
  started_at        timestamptz NOT NULL,
  ended_at          timestamptz,
  local_date        date NOT NULL,
  perceived_effort  smallint CHECK (perceived_effort BETWEEN 1 AND 10),
  notes             text CHECK (char_length(notes) <= 1000),
  source            text NOT NULL CHECK (source IN ('app','healthkit','health_connect')),
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  row_version       integer NOT NULL DEFAULT 1,
  PRIMARY KEY (user_id, id),
  CONSTRAINT ck_workout__ends_after_start CHECK (ended_at IS NULL OR ended_at >= started_at),
  FOREIGN KEY (user_id, plan_session_id) REFERENCES training.plan_session (user_id, id)
    ON DELETE SET NULL (plan_session_id)
);
CREATE INDEX ix_workout__user_day     ON training.workout (user_id, local_date DESC, started_at DESC);
CREATE INDEX ix_workout__user_updated ON training.workout (user_id, updated_at);
CREATE INDEX ix_workout__plan_session ON training.workout (user_id, plan_session_id)
  WHERE plan_session_id IS NOT NULL;
CREATE TRIGGER trg_workout_touch BEFORE UPDATE ON training.workout
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE training.workout_set (
  user_id       uuid NOT NULL,
  id            uuid NOT NULL,
  workout_id    uuid NOT NULL,
  exercise_id   uuid NOT NULL REFERENCES training.exercise(id),
  set_no        smallint NOT NULL CHECK (set_no BETWEEN 1 AND 50),
  reps          smallint NOT NULL CHECK (reps BETWEEN 0 AND 200),
  load_kg       numeric(5,1) CHECK (load_kg BETWEEN 0 AND 600),
  rir           smallint CHECK (rir BETWEEN 0 AND 10),
  is_warmup     boolean NOT NULL DEFAULT false,
  completed_at  timestamptz NOT NULL,
  PRIMARY KEY (user_id, id),
  FOREIGN KEY (user_id, workout_id) REFERENCES training.workout (user_id, id) ON DELETE CASCADE
);
CREATE INDEX ix_workout_set__workout ON training.workout_set (user_id, workout_id, set_no);
-- "What did I do last time on this exercise?" is answered from the index alone.
CREATE INDEX ix_workout_set__progression ON training.workout_set
  (user_id, exercise_id, completed_at DESC) INCLUDE (reps, load_kg, rir) WHERE NOT is_warmup;

-- Updated when a workout completes, locking rows in exercise_id order (prd/01 §15.5).
CREATE TABLE training.exercise_progress (
  user_id            uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  exercise_id        uuid NOT NULL REFERENCES training.exercise(id),
  last_performed_at  timestamptz NOT NULL,
  last_top_load_kg   numeric(5,1),
  last_top_reps      smallint,
  best_e1rm_kg       numeric(6,1),
  sessions_count     integer NOT NULL DEFAULT 0,
  updated_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, exercise_id)
);
ALTER TABLE training.exercise_progress SET (fillfactor = 80);
CREATE TRIGGER trg_exercise_progress_touch BEFORE UPDATE ON training.exercise_progress
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- Row-level security (prd/01 §16.2).
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['plan','plan_session','plan_exercise','workout','workout_set',
                           'exercise_progress'] LOOP
    EXECUTE format('ALTER TABLE training.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON training.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Grants (prd/01 §16.1). The exercise catalogue and templates are released by scripts that
-- run as app_worker, and are never deleted.
GRANT SELECT, INSERT, UPDATE, DELETE ON training.plan, training.plan_session,
  training.plan_exercise, training.workout, training.workout_set, training.exercise_progress
  TO app_api, app_worker;
GRANT SELECT ON training.exercise, training.program_template TO app_api;
GRANT SELECT, INSERT, UPDATE ON training.exercise, training.program_template TO app_worker;
GRANT SELECT ON ALL TABLES IN SCHEMA training TO app_readonly;
