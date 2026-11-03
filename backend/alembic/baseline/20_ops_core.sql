-- ops (P0 part): the job queue, file clean-up, idempotency and global rate limits
-- (prd/01 §10.1, §10.2, §10.5, §10.9). Runs as app_owner.

CREATE TABLE ops.job (
  id            uuid PRIMARY KEY,
  kind          text NOT NULL,
  payload       jsonb NOT NULL,
  user_id       uuid REFERENCES identity.app_user(id) ON DELETE CASCADE,
  run_at        timestamptz NOT NULL DEFAULT now(),
  status        text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','succeeded','failed','dead')),
  attempts      smallint NOT NULL DEFAULT 0,
  max_attempts  smallint NOT NULL DEFAULT 8,
  locked_by     text,
  locked_at     timestamptz,
  last_error    text,
  dedupe_key    text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz
);
CREATE INDEX ix_job__ready   ON ops.job (run_at) WHERE status = 'queued';
CREATE INDEX ix_job__running ON ops.job (locked_at) WHERE status = 'running';
CREATE UNIQUE INDEX ux_job__dedupe ON ops.job (dedupe_key)
  WHERE dedupe_key IS NOT NULL AND status IN ('queued','running');
ALTER TABLE ops.job SET (autovacuum_vacuum_scale_factor = 0.01,
                         autovacuum_analyze_scale_factor = 0.02);

CREATE TABLE ops.object_gc (
  object_key   text PRIMARY KEY,
  enqueued_at  timestamptz NOT NULL DEFAULT now(),
  attempts     smallint NOT NULL DEFAULT 0,
  done_at      timestamptz
);
CREATE INDEX ix_object_gc__pending ON ops.object_gc (enqueued_at) WHERE done_at IS NULL;

-- Queues the old object key whenever a row holding one is deleted (cascades included) or
-- its key changes, in the same transaction. The trigger arguments name the key columns.
-- SECURITY DEFINER, so the API role needs no grant on ops.object_gc itself. The
-- per-table triggers are attached with those tables (body.photo, ml.recognition_event, ...).
CREATE FUNCTION ops.enqueue_object_gc() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE col text; old_k text; new_k text;
BEGIN
  FOREACH col IN ARRAY TG_ARGV LOOP
    old_k := to_jsonb(OLD) ->> col;
    new_k := CASE WHEN TG_OP = 'UPDATE' THEN to_jsonb(NEW) ->> col END;
    IF old_k IS NOT NULL AND old_k IS DISTINCT FROM new_k THEN
      INSERT INTO ops.object_gc (object_key) VALUES (old_k) ON CONFLICT DO NOTHING;
    END IF;
  END LOOP;
  RETURN NULL;
END $$;
REVOKE EXECUTE ON FUNCTION ops.enqueue_object_gc() FROM PUBLIC;

CREATE TABLE ops.idempotency_key (
  user_id              uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  key                  uuid NOT NULL,
  request_fingerprint  bytea NOT NULL,
  status               text NOT NULL CHECK (status IN ('in_progress','done')),
  response_status      smallint,
  response_body        jsonb,
  created_at           timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, key)
);
CREATE INDEX ix_idempotency_key__created ON ops.idempotency_key (created_at);
ALTER TABLE ops.idempotency_key ENABLE ROW LEVEL SECURITY;
CREATE POLICY p_owner ON ops.idempotency_key
  USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid);

-- Fixed-window counters for login, signup, password reset and email resend, shared by
-- every API instance. Emails are hashed in bucket names, so no address is stored.
CREATE TABLE ops.rate_limit (
  bucket        text NOT NULL,
  window_start  timestamptz NOT NULL,
  hits          integer NOT NULL DEFAULT 1,
  PRIMARY KEY (bucket, window_start)
);
ALTER TABLE ops.rate_limit SET (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02);

-- Grants (prd/01 §16.1). The API only enqueues jobs; the worker runs and cleans them up.
GRANT SELECT, INSERT, UPDATE, DELETE ON ops.idempotency_key TO app_api, app_worker;
GRANT SELECT, INSERT, UPDATE ON ops.rate_limit TO app_api;
GRANT INSERT ON ops.job TO app_api;
-- Enqueueing with ON CONFLICT on ux_job__dedupe needs SELECT on the index's columns and its
-- predicate; the API still can't read payloads or results.
GRANT SELECT (dedupe_key, status) ON ops.job TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON ops.job, ops.object_gc, ops.rate_limit TO app_worker;
GRANT SELECT ON ops.job, ops.object_gc, ops.idempotency_key, ops.rate_limit TO app_readonly;
