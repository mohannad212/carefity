-- identity: accounts, logins, devices, consent (prd/01 §3). Runs as app_owner.

CREATE TABLE identity.app_user (
  id                  uuid PRIMARY KEY,
  email               citext NOT NULL,
  email_verified_at   timestamptz,
  password_hash       text,
  display_name        text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 60),
  birth_date          date NOT NULL CHECK (birth_date > DATE '1900-01-01'),
  sex                 text CHECK (sex IN ('female','male')),
  height_cm           numeric(4,1) CHECK (height_cm BETWEEN 100 AND 250),
  timezone            text NOT NULL DEFAULT 'UTC',
  quota_timezone      text NOT NULL DEFAULT 'UTC',
  quota_tz_changed_at timestamptz,
  locale              text NOT NULL DEFAULT 'en',
  unit_system         text NOT NULL DEFAULT 'metric' CHECK (unit_system IN ('metric','imperial')),
  status              text NOT NULL DEFAULT 'active' CHECK (status IN ('active','deletion_pending')),
  failed_login_count  smallint NOT NULL DEFAULT 0 CHECK (failed_login_count BETWEEN 0 AND 1000),
  locked_until        timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  row_version         integer NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX ux_app_user__email ON identity.app_user (email);
CREATE TRIGGER trg_app_user_touch BEFORE UPDATE ON identity.app_user
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

CREATE TABLE identity.auth_identity (
  user_id          uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id               uuid NOT NULL,
  provider         text NOT NULL CHECK (provider IN ('apple','google')),
  provider_subject text NOT NULL,
  email_at_link    citext,
  provider_refresh_token_enc bytea,
  created_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_auth_identity__provider_subject UNIQUE (provider, provider_subject)
);

CREATE TABLE identity.device (
  user_id               uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id                    uuid NOT NULL,
  platform              text NOT NULL CHECK (platform IN ('ios','android','web')),
  model                 text,
  os_version            text,
  app_version           text NOT NULL,
  push_token            text,
  push_token_updated_at timestamptz,
  has_lidar             boolean NOT NULL DEFAULT false,
  has_arcore_depth      boolean NOT NULL DEFAULT false,
  last_seen_at          timestamptz NOT NULL DEFAULT now(),
  created_at            timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id)
);
CREATE UNIQUE INDEX ux_device__push_token ON identity.device (push_token)
  WHERE push_token IS NOT NULL;

CREATE TABLE identity.refresh_token (
  user_id     uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id          uuid NOT NULL,
  family_id   uuid NOT NULL,
  token_hash  bytea NOT NULL,
  device_id   uuid,
  issued_at   timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL,
  used_at     timestamptz,
  revoked_at  timestamptz,
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_refresh_token__hash UNIQUE (token_hash),
  FOREIGN KEY (user_id, device_id) REFERENCES identity.device (user_id, id)
    ON DELETE SET NULL (device_id)
);
CREATE INDEX ix_refresh_token__family  ON identity.refresh_token (user_id, family_id);
CREATE INDEX ix_refresh_token__expires ON identity.refresh_token (expires_at);

CREATE TABLE identity.one_time_token (
  user_id    uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id         uuid NOT NULL,
  purpose    text NOT NULL CHECK (purpose IN ('verify_email','reset_password','reauth')),
  token_hash bytea NOT NULL,
  expires_at timestamptz NOT NULL,
  used_at    timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id),
  CONSTRAINT ux_one_time_token__hash UNIQUE (token_hash)
);

CREATE TABLE identity.consent_event (
  user_id          uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id               uuid NOT NULL,
  purpose          text NOT NULL CHECK (purpose IN (
                     'terms','privacy','health_data','body_photos_store','images_train',
                     'ads_personalised','analytics','push_coach','push_reminders',
                     'push_marketing')),
  document_version text NOT NULL,
  granted          boolean NOT NULL,
  source           text NOT NULL CHECK (source IN ('onboarding','settings','prompt')),
  created_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_consent_event__user_purpose_time
  ON identity.consent_event (user_id, purpose, created_at DESC);

CREATE TABLE identity.staff_role (
  user_id     uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  role        text NOT NULL CHECK (role IN ('data_collector','support_readonly')),
  granted_by  text NOT NULL,
  granted_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, role)
);

-- Row-level security (prd/01 §16.2). app_user is keyed by id; the rest by user_id.
-- An unset app.user_id becomes NULL and matches nothing, so the policy fails closed.
ALTER TABLE identity.app_user ENABLE ROW LEVEL SECURITY;
CREATE POLICY p_owner ON identity.app_user
  USING      (id = nullif(current_setting('app.user_id', true), '')::uuid)
  WITH CHECK (id = nullif(current_setting('app.user_id', true), '')::uuid);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['auth_identity','device','refresh_token','one_time_token',
                           'consent_event','staff_role'] LOOP
    EXECUTE format('ALTER TABLE identity.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON identity.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Pre-sign-in lookups (Resolved questions, 2026-11-02). Login, refresh, the emailed links
-- and Apple/Google sign-in must find a user before app.user_id can be set. Each function
-- returns only a user id. The API then sets app.user_id and reads everything else under
-- the policies above. SECURITY DEFINER runs them as app_owner, with a fixed search_path.
CREATE FUNCTION identity.user_id_for_email(p_email citext) RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
  RETURN (SELECT id FROM identity.app_user WHERE email = p_email);

CREATE FUNCTION identity.user_id_for_refresh_token(p_hash bytea) RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
  RETURN (SELECT user_id FROM identity.refresh_token WHERE token_hash = p_hash);

CREATE FUNCTION identity.user_id_for_one_time_token(p_hash bytea) RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
  RETURN (SELECT user_id FROM identity.one_time_token WHERE token_hash = p_hash);

CREATE FUNCTION identity.user_id_for_provider(p_provider text, p_subject text) RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
  RETURN (SELECT user_id FROM identity.auth_identity
           WHERE provider = p_provider AND provider_subject = p_subject);

-- A push token belongs to whoever signed in last on that phone (prd/01 §3.4). The API can't
-- see another user's device row, so this owner-run function clears the token from any other
-- user's device before the caller's own upsert claims it. It changes nothing else.
CREATE FUNCTION identity.release_push_token(p_token text, p_user uuid) RETURNS integer
  LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
  WITH released AS (
    UPDATE identity.device SET push_token = NULL, push_token_updated_at = now()
     WHERE push_token = p_token AND user_id <> p_user
    RETURNING 1)
  SELECT count(*)::integer FROM released
$$;
REVOKE EXECUTE ON FUNCTION identity.release_push_token(text, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION identity.release_push_token(text, uuid) TO app_api, app_worker;

REVOKE EXECUTE ON FUNCTION identity.user_id_for_email(citext),
                           identity.user_id_for_refresh_token(bytea),
                           identity.user_id_for_one_time_token(bytea),
                           identity.user_id_for_provider(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION identity.user_id_for_email(citext),
                          identity.user_id_for_refresh_token(bytea),
                          identity.user_id_for_one_time_token(bytea),
                          identity.user_id_for_provider(text, text) TO app_api, app_worker;

-- Grants (prd/01 §16.1). consent_event is append-only, so the API can't change or remove
-- a row. staff_role is granted only by the audited admin procedure (prd/12 §9).
GRANT SELECT, INSERT, UPDATE, DELETE ON identity.app_user, identity.auth_identity,
  identity.device, identity.refresh_token, identity.one_time_token TO app_api, app_worker;
GRANT SELECT, INSERT ON identity.consent_event TO app_api, app_worker;
GRANT SELECT ON identity.staff_role TO app_api, app_worker;
GRANT SELECT ON ALL TABLES IN SCHEMA identity TO app_readonly;
