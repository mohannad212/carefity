-- coach: profile, health screening, constraints, chat and memory (prd/01 §4, §8.4, §8.5).
-- Runs as app_owner.

CREATE TABLE coach.profile (
  user_id                 uuid PRIMARY KEY REFERENCES identity.app_user(id) ON DELETE CASCADE,
  goal                    text NOT NULL CHECK (goal IN ('lose_fat','build_muscle','recomp',
                                                        'get_fit','maintain')),
  target_weight_kg        numeric(5,1) CHECK (target_weight_kg BETWEEN 30 AND 300),
  target_date             date,
  experience              text NOT NULL CHECK (experience IN ('none','beginner','intermediate',
                                                              'advanced')),
  training_days_per_week  smallint NOT NULL CHECK (training_days_per_week BETWEEN 1 AND 7),
  training_weekdays       smallint[] CHECK (training_weekdays <@ ARRAY[1,2,3,4,5,6,7]::smallint[]),
  session_minutes         smallint NOT NULL CHECK (session_minutes BETWEEN 15 AND 180),
  training_location       text NOT NULL CHECK (training_location IN ('gym','home','both')),
  equipment               text[] NOT NULL DEFAULT '{}',
  activity_level          text NOT NULL CHECK (activity_level IN ('sedentary','light',
                                                 'moderate','active','very_active')),
  diet_pattern            text CHECK (diet_pattern IN ('omnivore','vegetarian','vegan',
                                        'pescatarian','halal','kosher','other')),
  coaching_style          text NOT NULL DEFAULT 'balanced'
                          CHECK (coaching_style IN ('gentle','balanced','direct')),
  safety_restrictions     text[] NOT NULL DEFAULT '{}',
  onboarding_completed_at timestamptz,
  created_at              timestamptz NOT NULL DEFAULT now(),
  updated_at              timestamptz NOT NULL DEFAULT now(),
  row_version             integer NOT NULL DEFAULT 1
);
CREATE TRIGGER trg_profile_touch BEFORE UPDATE ON coach.profile
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- The answers are evidence: kept exactly as given and never queried.
CREATE TABLE coach.health_screening (
  user_id            uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                 uuid NOT NULL,
  instrument         text NOT NULL CHECK (instrument IN ('parq_plus','ed_screen')),
  instrument_version text NOT NULL,
  answers            jsonb NOT NULL,
  result             text NOT NULL CHECK (result IN ('clear','restricted','refer')),
  flags              text[] NOT NULL DEFAULT '{}',
  created_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_health_screening__latest ON coach.health_screening
  (user_id, instrument, created_at DESC);

CREATE TABLE coach.injury (
  user_id      uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id           uuid NOT NULL,
  body_region  text NOT NULL CHECK (body_region IN ('neck','shoulder','elbow','wrist',
                 'upper_back','lower_back','hip','knee','ankle','other')),
  side         text CHECK (side IN ('left','right','both')),
  severity     text NOT NULL CHECK (severity IN ('mild','moderate','severe')),
  note         text CHECK (char_length(note) <= 500),
  started_on   date,
  resolved_on  date,
  source       text NOT NULL CHECK (source IN ('onboarding','coach_chat','settings')),
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ck_injury__resolved_after_start
    CHECK (resolved_on IS NULL OR started_on IS NULL OR resolved_on >= started_on)
);
CREATE TRIGGER trg_injury_touch BEFORE UPDATE ON coach.injury
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE coach.food_exclusion (
  user_id    uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id         uuid NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('allergy','intolerance','religious','dislike')),
  item       text NOT NULL CHECK (char_length(item) BETWEEN 1 AND 80),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_food_exclusion__item UNIQUE (user_id, kind, item)
);

-- The chat the user sees. The context query always has a time bound, so only recent
-- partitions are read; retried sends are caught by ops.idempotency_key.
CREATE TABLE coach.message (
  user_id              uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  created_at           timestamptz NOT NULL,
  id                   uuid NOT NULL,
  role                 text NOT NULL CHECK (role IN ('user','assistant','event')),
  content              text NOT NULL CHECK (char_length(content) <= 8000),
  model                text,
  input_tokens         integer,
  cached_input_tokens  integer,
  output_tokens        integer,
  cost_micro_usd       integer CHECK (cost_micro_usd >= 0),
  tool_calls           jsonb,
  safety_category      text,
  status               text NOT NULL DEFAULT 'complete' CHECK (status IN ('complete','failed')),
  PRIMARY KEY (user_id, created_at, id)
) PARTITION BY RANGE (created_at);
SELECT ops.ensure_partitions('coach.message');

CREATE TABLE coach.context_state (
  user_id               uuid PRIMARY KEY REFERENCES identity.app_user(id) ON DELETE CASCADE,
  epoch_no              integer NOT NULL DEFAULT 0,
  epoch_started_at      timestamptz,
  epoch_prompt_version  text,
  epoch_next_seq        integer NOT NULL DEFAULT 0,
  epoch_prompt_tokens   integer NOT NULL DEFAULT 0,
  context_hashes        jsonb NOT NULL DEFAULT '{}',
  busy_until            timestamptz,
  summary               text NOT NULL DEFAULT '',
  summary_through       timestamptz,
  summary_model         text,
  updated_at            timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_context_state_touch BEFORE UPDATE ON coach.context_state
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- The transcript the model sees, replayed unchanged (prd/05 §4.2). content is text, not
-- jsonb, because jsonb would reorder keys and rewrite whitespace, and any change to an
-- earlier turn makes the API reject the request.
CREATE TABLE coach.api_turn (
  user_id     uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  created_at  timestamptz NOT NULL,
  id          uuid NOT NULL,
  epoch_no    integer NOT NULL,
  seq         integer NOT NULL,
  role        text NOT NULL CHECK (role IN ('user','assistant','system')),
  content     text NOT NULL,
  message_id  uuid,
  PRIMARY KEY (user_id, created_at, id)
) PARTITION BY RANGE (created_at);
CREATE INDEX ix_api_turn__epoch ON coach.api_turn (user_id, epoch_no, seq);
SELECT ops.ensure_partitions('coach.api_turn');

CREATE TABLE coach.memory_fact (
  user_id            uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                 uuid NOT NULL,
  kind               text NOT NULL CHECK (kind IN ('preference','schedule','constraint','goal',
                                                   'history','other')),
  content            text NOT NULL CHECK (char_length(content) <= 500),
  source_message_at  timestamptz,
  created_at         timestamptz NOT NULL DEFAULT now(),
  superseded_at      timestamptz,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_memory_fact__active ON coach.memory_fact (user_id, kind)
  WHERE superseded_at IS NULL;

CREATE TABLE coach.safety_event (
  user_id      uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id           uuid NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  category     text NOT NULL CHECK (category IN ('medical_red_flag','self_harm',
                 'disordered_eating','pregnancy','suspected_minor','abuse','other')),
  action       text NOT NULL CHECK (action IN ('resources_shown','coaching_paused',
                                               'account_review')),
  detector     text NOT NULL,
  message_at   timestamptz,
  resolved_at  timestamptz,
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_safety_event__open ON coach.safety_event (created_at) WHERE resolved_at IS NULL;

CREATE TABLE coach.message_feedback (
  user_id             uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                  uuid NOT NULL,
  message_created_at  timestamptz NOT NULL,
  message_id          uuid NOT NULL,
  kind                text NOT NULL CHECK (kind IN ('helpful','not_helpful','report')),
  reason              text CHECK (reason IN ('harmful','incorrect','inappropriate','other')),
  note                text CHECK (char_length(note) <= 500),
  reviewed_at         timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_message_feedback__one UNIQUE (user_id, message_id, kind)
);
CREATE INDEX ix_message_feedback__open_reports ON coach.message_feedback (created_at)
  WHERE kind = 'report' AND reviewed_at IS NULL;

-- The primary key makes the weekly review job idempotent: a second run inserts nothing.
CREATE TABLE coach.weekly_review (
  user_id      uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  week_start   date NOT NULL,
  kind         text NOT NULL CHECK (kind IN ('template','ai')),
  metrics      jsonb NOT NULL,
  body_text    text NOT NULL,
  changes      jsonb,
  model        text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, week_start)
);

-- Row-level security (prd/01 §16.2).
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['profile','health_screening','injury','food_exclusion','message',
                           'context_state','api_turn','memory_fact','safety_event',
                           'message_feedback','weekly_review'] LOOP
    EXECUTE format('ALTER TABLE coach.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON coach.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Grants (prd/01 §16.1). Screenings and safety events are evidence: the API can add them
-- but not change or remove them. Weekly reviews are written by the job (app_worker).
GRANT SELECT, INSERT, UPDATE, DELETE ON coach.profile, coach.injury, coach.food_exclusion,
  coach.message, coach.context_state, coach.api_turn, coach.memory_fact,
  coach.message_feedback TO app_api, app_worker;
GRANT SELECT, INSERT ON coach.health_screening, coach.safety_event TO app_api;
GRANT SELECT ON coach.weekly_review TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON coach.health_screening, coach.safety_event,
  coach.weekly_review TO app_worker;
-- The read-only role never sees the chat (message, and api_turn, which holds the same
-- text) or the screening answers.
GRANT SELECT ON coach.profile, coach.injury, coach.food_exclusion, coach.context_state,
  coach.memory_fact, coach.safety_event, coach.message_feedback, coach.weekly_review
  TO app_readonly;
