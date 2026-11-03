-- billing: limits, entitlements, subscriptions, webhooks, quotas, ad rewards (prd/01 §9).
-- Runs as app_owner.

-- Every limit is data: change a row to change the product, with no app release.
CREATE TABLE billing.plan_limit (
  tier         text NOT NULL CHECK (tier IN ('free','pro')),
  feature      text NOT NULL CHECK (feature IN ('coach_message','ai_food_scan','inbody_extract',
                                                'rewarded_bonus','plan_regen',
                                                'onboarding_message')),
  period       text NOT NULL CHECK (period IN ('day','month')),
  limit_value  integer NOT NULL CHECK (limit_value >= 0),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tier, feature, period)
);
CREATE TRIGGER trg_plan_limit_touch BEFORE UPDATE ON billing.plan_limit
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();
-- The launch limits (prd/00 §5, D6; prd/01 §9.1).
INSERT INTO billing.plan_limit (tier, feature, period, limit_value) VALUES
  ('free', 'coach_message',      'day',   5),
  ('free', 'rewarded_bonus',     'day',   3),
  ('free', 'ai_food_scan',       'day',   5),
  ('free', 'inbody_extract',     'month', 1),
  ('free', 'plan_regen',         'month', 2),
  ('free', 'onboarding_message', 'month', 60),
  ('pro',  'coach_message',      'day',   100),
  ('pro',  'ai_food_scan',       'day',   60),
  ('pro',  'inbody_extract',     'month', 20),
  ('pro',  'plan_regen',         'day',   3),
  ('pro',  'onboarding_message', 'month', 60);

-- The one row every request reads. The trial is tier 'pro' with status 'trialing'.
CREATE TABLE billing.entitlement (
  user_id        uuid PRIMARY KEY REFERENCES identity.app_user(id) ON DELETE CASCADE,
  tier           text NOT NULL DEFAULT 'free' CHECK (tier IN ('free','pro')),
  status         text NOT NULL DEFAULT 'none' CHECK (status IN
                   ('none','trialing','active','grace','billing_retry','expired','refunded')),
  source         text CHECK (source IN ('app_store','play_store','paddle','promo')),
  expires_at     timestamptz,
  will_renew     boolean,
  last_event_at  timestamptz,
  updated_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ck_entitlement__pro_iff_paid_status
    CHECK ((tier = 'pro') = (status IN ('trialing','active','grace')))
);
ALTER TABLE billing.entitlement SET (fillfactor = 70);
CREATE TRIGGER trg_entitlement_touch BEFORE UPDATE ON billing.entitlement
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE billing.subscription (
  user_id                   uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                        uuid NOT NULL,
  provider                  text NOT NULL CHECK (provider IN ('app_store','play_store','paddle')),
  provider_subscription_id  text NOT NULL,
  product_id                text NOT NULL,
  billing_period            text NOT NULL CHECK (billing_period IN ('month','year')),
  status                    text NOT NULL,
  is_trial                  boolean NOT NULL,
  started_at                timestamptz NOT NULL,
  current_period_end        timestamptz,
  canceled_at               timestamptz,
  ended_at                  timestamptz,
  price_minor               bigint CHECK (price_minor >= 0),
  currency                  text CHECK (currency ~ '^[A-Z]{3}$'),
  storefront_country        text CHECK (storefront_country ~ '^[A-Z]{2}$'),
  updated_at                timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_subscription__provider_id UNIQUE (provider, provider_subscription_id)
);
CREATE TRIGGER trg_subscription_touch BEFORE UPDATE ON billing.subscription
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- The webhook inbox: the endpoint inserts and returns 200 at once; a worker processes the
-- pending rows. app_user_id has no FK so the event outlives the account, for audit.
CREATE TABLE billing.provider_event (
  provider      text NOT NULL CHECK (provider IN ('revenuecat','paddle','admob')),
  event_id      text NOT NULL,
  received_at   timestamptz NOT NULL DEFAULT now(),
  event_type    text NOT NULL,
  event_at      timestamptz NOT NULL,
  app_user_id   uuid,
  payload       jsonb,
  processed_at  timestamptz,
  attempts      smallint NOT NULL DEFAULT 0,
  last_error    text,
  PRIMARY KEY (provider, event_id)
);
CREATE INDEX ix_provider_event__pending ON billing.provider_event (received_at)
  WHERE processed_at IS NULL;

CREATE TABLE billing.usage_counter (
  user_id       uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  feature       text NOT NULL,
  period_start  date NOT NULL,
  used          integer NOT NULL DEFAULT 0 CHECK (used >= 0),
  bonus         integer NOT NULL DEFAULT 0 CHECK (bonus >= 0),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, feature, period_start)
);
ALTER TABLE billing.usage_counter SET (fillfactor = 70,
  autovacuum_vacuum_scale_factor = 0.02, autovacuum_analyze_scale_factor = 0.02);

-- A bonus exists only after Google's signed callback; a replayed callback is rejected.
CREATE TABLE billing.ad_reward (
  user_id             uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                  uuid NOT NULL,
  network             text NOT NULL CHECK (network IN ('admob')),
  ssv_transaction_id  text NOT NULL,
  ad_unit             text NOT NULL,
  reward_feature      text NOT NULL CHECK (reward_feature IN ('coach_message','ai_food_scan')),
  local_date          date NOT NULL,
  granted_at          timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_ad_reward__ssv UNIQUE (network, ssv_transaction_id)
);

-- Row-level security (prd/01 §16.2).
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['entitlement','subscription','usage_counter','ad_reward'] LOOP
    EXECUTE format('ALTER TABLE billing.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON billing.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Grants (prd/01 §16.1). Only the worker changes what a user is entitled to (webhooks,
-- reconciliation, promo grants). The API may create a user's entitlement row, but only
-- with its defaults (free, none), through a column-level grant on user_id alone.
GRANT SELECT ON billing.plan_limit, billing.entitlement, billing.subscription TO app_api;
GRANT INSERT (user_id) ON billing.entitlement TO app_api;
GRANT INSERT ON billing.provider_event TO app_api;
-- ON CONFLICT (provider, event_id) needs SELECT on the conflict columns; nothing else.
GRANT SELECT (provider, event_id) ON billing.provider_event TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON billing.usage_counter TO app_api;
GRANT SELECT, INSERT ON billing.ad_reward TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON billing.entitlement, billing.subscription,
  billing.provider_event, billing.usage_counter, billing.ad_reward TO app_worker;
GRANT SELECT, UPDATE ON billing.plan_limit TO app_worker;
-- The read-only role never sees webhook payloads.
GRANT SELECT ON billing.plan_limit, billing.entitlement, billing.subscription,
  billing.usage_counter, billing.ad_reward TO app_readonly;
GRANT SELECT (provider, event_id, received_at, event_type, event_at, app_user_id,
              processed_at, attempts, last_error) ON billing.provider_event TO app_readonly;
