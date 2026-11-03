"""Weekly: how recognition did in production (prd/03 §11), and its two alerts.

    python -m scripts.recognition_weekly_report

From `ml.recognition_event` over the last 7 days, against the 7 before: the correction rate by
label and by model version, the share of photos needing the fallback, the share of fallback
suggestions accepted, the portion gap (`confirmed_g / portion_point_g`), and latency p50/p95.

Alerts (logged as errors, so Sentry and the log alerting pick them up):
- the fallback share went above 35% on any day (the model may be broken, or the cost is about
  to jump);
- the correction rate of any of the 20 most frequent labels rose 10 points week on week.

Photos the gate rejected write no recognition event, so their share isn't measured here yet.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from app.config import settings
from app.db.session import WORKER_ROLE, Database
from app.ops.cron import run_cron

logger = logging.getLogger(__name__)

FALLBACK_DAILY_LIMIT = 0.35
CORRECTION_RISE = 0.10
TOP_LABELS = 20

DAILY = text("""
    SELECT date_trunc('day', created_at) AS day, count(DISTINCT photo_id) AS photos,
           count(DISTINCT photo_id) FILTER (WHERE llm_used) AS fallback_photos
      FROM ml.recognition_event WHERE created_at >= :since AND created_at < :until
     GROUP BY 1 ORDER BY 1
    """)
WEEK = text("""
    SELECT count(*) AS items,
           avg((chosen_label IS DISTINCT FROM predicted_label)::int)
             FILTER (WHERE chosen_label IS NOT NULL) AS correction_rate,
           avg((chosen_label = predicted_label)::int)
             FILTER (WHERE llm_used AND chosen_label IS NOT NULL) AS fallback_accepted,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY confirmed_g / portion_point_g)
             FILTER (WHERE confirmed_g > 0 AND portion_point_g > 0) AS portion_gap_median,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS latency_p50,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS latency_p95
      FROM ml.recognition_event WHERE created_at >= :since AND created_at < :until
    """)
BY_LABEL = text("""
    SELECT predicted_label AS label, count(*) AS items,
           avg((chosen_label IS DISTINCT FROM predicted_label)::int) AS correction_rate
      FROM ml.recognition_event
     WHERE created_at >= :since AND created_at < :until AND chosen_label IS NOT NULL
     GROUP BY predicted_label
    """)
BY_VERSION = text("""
    SELECT v.version, count(*) AS items,
           avg((e.chosen_label IS DISTINCT FROM e.predicted_label)::int) AS correction_rate
      FROM ml.recognition_event e JOIN ml.model_version v ON v.id = e.classifier_version_id
     WHERE e.created_at >= :since AND e.created_at < :until AND e.chosen_label IS NOT NULL
     GROUP BY v.version
    """)


def _num(value: Any) -> float | None:
    return None if value is None else round(float(value), 4)


def build(conn: Connection, now: datetime) -> dict[str, Any]:
    this_week = {"since": now - timedelta(days=7), "until": now}
    last_week = {"since": now - timedelta(days=14), "until": now - timedelta(days=7)}
    week = conn.execute(WEEK, this_week).one()
    daily = [
        {"day": r.day.date().isoformat(), "photos": r.photos,
         "fallback_share": round(r.fallback_photos / r.photos, 4) if r.photos else 0.0}
        for r in conn.execute(DAILY, this_week)
    ]  # fmt: skip
    labels_now = {r.label: r for r in conn.execute(BY_LABEL, this_week)}
    labels_before = {r.label: r for r in conn.execute(BY_LABEL, last_week)}
    top = sorted(labels_now.values(), key=lambda r: -r.items)[:TOP_LABELS]
    alerts = [
        f"fallback share {d['fallback_share']:.0%} on {d['day']} (limit {FALLBACK_DAILY_LIMIT:.0%})"
        for d in daily
        if d["fallback_share"] > FALLBACK_DAILY_LIMIT
    ]
    for row in top:
        before = labels_before.get(row.label)
        if (
            before is not None
            and float(row.correction_rate) - float(before.correction_rate) >= CORRECTION_RISE
        ):
            alerts.append(
                f"{row.label}: correction rate {float(before.correction_rate):.0%} -> "
                f"{float(row.correction_rate):.0%} week on week"
            )
    for alert in alerts:
        logger.error("recognition alert: %s", alert)
    return {
        "week_ending": now.date().isoformat(),
        "items": week.items,
        "correction_rate": _num(week.correction_rate),
        "fallback_accepted": _num(week.fallback_accepted),
        "portion_gap_median": _num(week.portion_gap_median),
        "latency_p50_ms": _num(week.latency_p50),
        "latency_p95_ms": _num(week.latency_p95),
        "daily": daily,
        "correction_by_label": {r.label: _num(r.correction_rate) for r in top},
        "correction_by_version": {
            r.version: _num(r.correction_rate) for r in conn.execute(BY_VERSION, this_week)
        },
        "alerts": alerts,
    }


def run(db: Database, now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now().astimezone()
    return run_cron(db, "recognition_weekly_report", lambda conn: build(conn, moment))


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(run(Database.from_url(settings.database_url, WORKER_ROLE)), indent=2))
