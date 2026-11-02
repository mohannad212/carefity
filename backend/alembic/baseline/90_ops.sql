-- ops (P1 part): notifications, prompt caps, AI usage, audit, sync tombstones, and the
-- partition upkeep functions (prd/01 §10.3-§10.8, §11.2, §14). Runs as app_owner.

CREATE TABLE ops.notification (
  user_id         uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id              uuid NOT NULL,
  category        text NOT NULL CHECK (category IN ('coach_checkin','workout_reminder',
                    'log_reminder','weekly_review','trial','billing','system')),
  template_key    text NOT NULL,
  is_ai           boolean NOT NULL DEFAULT false,
  scheduled_for   timestamptz NOT NULL,
  local_date      date NOT NULL,
  status          text NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled','sent',
                                                                      'skipped','failed','canceled')),
  skip_reason     text,
  sent_at         timestamptz,
  opened_at       timestamptz,
  provider_ticket text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_notification__due  ON ops.notification (scheduled_for) WHERE status = 'scheduled';
CREATE INDEX ix_notification__sent ON ops.notification (user_id, local_date) WHERE status = 'sent';

CREATE TABLE ops.prompt_impression (
  user_id     uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  id          uuid NOT NULL,
  shown_at    timestamptz NOT NULL DEFAULT now(),
  prompt_key  text NOT NULL,
  surface     text NOT NULL CHECK (surface IN ('paywall_full','sheet','banner','inline_lock')),
  outcome     text CHECK (outcome IN ('dismissed','trial_started','purchased','ad_watched')),
  PRIMARY KEY (user_id, id)
);
CREATE INDEX ix_prompt_impression__recent ON ops.prompt_impression (user_id, shown_at DESC)
  INCLUDE (surface);

-- When to send. Whether to send at all is a consent (identity.consent_event).
CREATE TABLE ops.notification_preference (
  user_id                uuid PRIMARY KEY REFERENCES identity.app_user(id) ON DELETE CASCADE,
  quiet_start            time NOT NULL DEFAULT '21:00',
  quiet_end              time NOT NULL DEFAULT '08:00',
  workout_reminder_time  time,
  log_reminder_time      time,
  updated_at             timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER trg_notification_preference_touch BEFORE UPDATE ON ops.notification_preference
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- The cost guard's data. user_id is cleared by the account-deletion job, so totals survive
-- anonymised; there is deliberately no FK.
CREATE TABLE ops.ai_usage_event (
  created_at           timestamptz NOT NULL,
  id                   uuid NOT NULL,
  user_id              uuid,
  tier                 text NOT NULL,
  feature              text NOT NULL,
  model                text NOT NULL,
  input_tokens         integer NOT NULL,
  cached_input_tokens  integer NOT NULL DEFAULT 0,
  cache_write_tokens   integer NOT NULL DEFAULT 0,
  output_tokens        integer NOT NULL,
  cost_micro_usd       integer NOT NULL CHECK (cost_micro_usd >= 0),
  latency_ms           integer NOT NULL,
  outcome              text NOT NULL CHECK (outcome IN ('ok','refusal','error','timeout')),
  PRIMARY KEY (created_at, id)
) PARTITION BY RANGE (created_at);
CREATE INDEX ix_ai_usage_event__user ON ops.ai_usage_event (user_id, created_at DESC)
  WHERE user_id IS NOT NULL;
SELECT ops.ensure_partitions('ops.ai_usage_event');

-- Append-only, and it must outlive the account it records, so there is no FK. BRIN suits a
-- table that only grows in time order and is read by time range.
CREATE TABLE ops.audit_log (
  id              uuid PRIMARY KEY,
  created_at      timestamptz NOT NULL DEFAULT now(),
  actor           text NOT NULL,
  action          text NOT NULL,
  target_user_id  uuid,
  reason          text NOT NULL,
  details         jsonb
);
CREATE INDEX ix_audit_log__created_brin ON ops.audit_log USING brin (created_at);
CREATE INDEX ix_audit_log__target ON ops.audit_log (target_user_id)
  WHERE target_user_id IS NOT NULL;

CREATE TABLE ops.sync_tombstone (
  user_id     uuid NOT NULL REFERENCES identity.app_user(id) ON DELETE CASCADE,
  entity      text NOT NULL CHECK (entity IN ('meal','workout','weight_entry')),
  entity_id   uuid NOT NULL,
  deleted_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, entity, entity_id)
);
CREATE INDEX ix_sync_tombstone__user_time ON ops.sync_tombstone (user_id, deleted_at);

-- Partition runway (prd/01 §14): how far ahead each partitioned table is covered. The daily
-- job alerts when any table has fewer than 60 days left.
CREATE FUNCTION ops.partition_runway()
  RETURNS TABLE (parent regclass, covered_until timestamptz, days_left numeric)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
  SELECT p.partrelid::regclass,
         max(upper_bound),
         round((extract(epoch FROM max(upper_bound) - now()) / 86400)::numeric, 1)
    FROM pg_partitioned_table p
    LEFT JOIN LATERAL (
      SELECT (regexp_match(pg_get_expr(c.relpartbound, c.oid), 'TO \(''([^'']+)''\)'))[1]
               ::timestamptz AS upper_bound
        FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
       WHERE i.inhparent = p.partrelid) bounds ON true
   GROUP BY p.partrelid
$$;

-- Retention by dropping whole partitions (prd/01 §11.2): drops partitions of `parent` that
-- end at or before now() - keep. `protect_from` keeps any partition that ends after it,
-- which is how the api_turn job keeps the current epoch's partitions. Returns the names.
CREATE FUNCTION ops.drop_partitions_older_than(parent regclass, keep interval,
                                               protect_from timestamptz DEFAULT NULL)
  RETURNS SETOF text LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, pg_temp AS $$
DECLARE part record; cutoff timestamptz := now() - keep;
BEGIN
  IF protect_from IS NOT NULL AND protect_from < cutoff THEN
    cutoff := protect_from;
  END IF;
  FOR part IN
    SELECT c.oid::regclass AS rel, c.relname,
           (regexp_match(pg_get_expr(c.relpartbound, c.oid), 'TO \(''([^'']+)''\)'))[1]
             ::timestamptz AS upper_bound
      FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
     WHERE i.inhparent = parent
  LOOP
    IF part.upper_bound <= cutoff THEN
      EXECUTE format('DROP TABLE %s', part.rel);
      RETURN NEXT part.relname;
    END IF;
  END LOOP;
END $$;
REVOKE EXECUTE ON FUNCTION ops.partition_runway(),
  ops.drop_partitions_older_than(regclass, interval, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.partition_runway(),
  ops.drop_partitions_older_than(regclass, interval, timestamptz) TO app_worker;

-- Row-level security (prd/01 §16.2).
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['notification','prompt_impression','notification_preference',
                           'sync_tombstone'] LOOP
    EXECUTE format('ALTER TABLE ops.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY p_owner ON ops.%I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- Grants (prd/01 §16.1). The API may only add audit entries and AI usage rows; it can't
-- read, change or remove them. Notifications are scheduled and sent by the worker; the
-- API records that one was opened.
GRANT SELECT, INSERT, UPDATE, DELETE ON ops.prompt_impression, ops.notification_preference,
  ops.sync_tombstone TO app_api, app_worker;
GRANT SELECT ON ops.notification TO app_api;
GRANT UPDATE (opened_at) ON ops.notification TO app_api;
GRANT INSERT ON ops.ai_usage_event, ops.audit_log TO app_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON ops.notification, ops.ai_usage_event TO app_worker;
GRANT SELECT, INSERT ON ops.audit_log TO app_worker;
GRANT SELECT ON ops.notification, ops.prompt_impression, ops.notification_preference,
  ops.ai_usage_event, ops.audit_log, ops.sync_tombstone TO app_readonly;
