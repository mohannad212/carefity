"""
app/engine/release.py
=====================

WHY THIS FILE EXISTS
--------------------
Releasing training content into the database (prd/06 §4.4, §11): the exercise catalogue into
`training.exercise`, and templates into `training.program_template`. Both run as `app_worker`,
the only role allowed to write those tables (prd/01 §16.1). The scripts in `scripts/` are thin
wrappers around `seed_exercises()` and `publish_templates()`.

HOW IT WORKS
------------
- **Exercises** are upserted by slug with stable ids (UUIDv5 of the slug), so seeding twice
  changes nothing. An exercise that disappears from the content is **deactivated, never
  deleted**: old plans and workouts still point at it.
- **Templates** never change once published (prd/01 §7.2): each `(slug, version)` is inserted
  once. Re-publishing an identical body is a no-op; a different body under the same version is
  refused (bump `version`). Existing plans keep their version.
- **E3:** a template without `reviewed_by` is refused. `allow_unreviewed=True`
  (`--dev-unreviewed`) publishes it anyway with `"dev_unreviewed": true` in its body, for local
  and staging work before the coach's review, and is itself refused when `APP_ENV=production`.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Connection, text

from app.engine.content import Content, Exercise, Template

UPSERT_EXERCISE = text("""
    INSERT INTO training.exercise (
        id, slug, name, pattern, progression_next, regression_prev, primary_muscle,
        secondary_muscles, equipment, mechanic, level, contraindicated_regions, is_bodyweight,
        instructions, media_key, source, licence, is_active)
    VALUES (
        :id, :slug, :name, :pattern, :progression_next, :regression_prev, :primary_muscle,
        :secondary_muscles, :equipment, :mechanic, :level, :contraindicated_regions,
        :is_bodyweight, :instructions, :media_key, :source, :licence, true)
    ON CONFLICT (slug) DO UPDATE SET
        name = EXCLUDED.name, pattern = EXCLUDED.pattern,
        progression_next = EXCLUDED.progression_next, regression_prev = EXCLUDED.regression_prev,
        primary_muscle = EXCLUDED.primary_muscle, secondary_muscles = EXCLUDED.secondary_muscles,
        equipment = EXCLUDED.equipment, mechanic = EXCLUDED.mechanic, level = EXCLUDED.level,
        contraindicated_regions = EXCLUDED.contraindicated_regions,
        is_bodyweight = EXCLUDED.is_bodyweight, instructions = EXCLUDED.instructions,
        media_key = EXCLUDED.media_key, source = EXCLUDED.source, licence = EXCLUDED.licence,
        is_active = true
    WHERE (training.exercise.name, training.exercise.pattern, training.exercise.progression_next,
           training.exercise.regression_prev, training.exercise.primary_muscle,
           training.exercise.secondary_muscles, training.exercise.equipment,
           training.exercise.mechanic, training.exercise.level,
           training.exercise.contraindicated_regions, training.exercise.is_bodyweight,
           training.exercise.instructions, training.exercise.media_key, training.exercise.source,
           training.exercise.licence, training.exercise.is_active)
      IS DISTINCT FROM
          (EXCLUDED.name, EXCLUDED.pattern, EXCLUDED.progression_next, EXCLUDED.regression_prev,
           EXCLUDED.primary_muscle, EXCLUDED.secondary_muscles, EXCLUDED.equipment,
           EXCLUDED.mechanic, EXCLUDED.level, EXCLUDED.contraindicated_regions,
           EXCLUDED.is_bodyweight, EXCLUDED.instructions, EXCLUDED.media_key, EXCLUDED.source,
           EXCLUDED.licence, true)
    RETURNING (xmax = 0) AS inserted
    """)

DEACTIVATE_MISSING = text("""
    UPDATE training.exercise SET is_active = false
     WHERE is_active AND NOT (slug = ANY(:slugs))
    RETURNING slug
    """)

FIND_TEMPLATE = text("""
    SELECT body FROM training.program_template WHERE slug = :slug AND version = :version
    """)

INSERT_TEMPLATE = text("""
    INSERT INTO training.program_template (
        id, slug, version, goal, level, days_per_week, location, weeks, author, reviewed_by,
        status, body, published_at)
    VALUES (
        :id, :slug, :version, :goal, :level, :days_per_week, :location, :weeks, :author,
        :reviewed_by, 'published', CAST(:body AS jsonb), now())
    """)


class ReleaseRefused(ValueError):
    """Content that must not be released as asked."""


def _exercise_params(e: Exercise) -> dict[str, Any]:
    return {
        "id": e.id,
        "slug": e.slug,
        "name": e.name,
        "pattern": e.pattern,
        "progression_next": e.progression_next,
        "regression_prev": e.regression_prev,
        "primary_muscle": e.primary_muscle,
        "secondary_muscles": list(e.secondary_muscles),
        "equipment": list(e.equipment),
        "mechanic": e.mechanic,
        "level": e.level,
        "contraindicated_regions": list(e.contraindicated_regions),
        "is_bodyweight": e.is_bodyweight,
        "instructions": "\n".join(e.instructions),
        "media_key": e.media_key,
        "source": e.source,
        "licence": e.licence,
    }


def seed_exercises(conn: Connection, content: Content) -> dict[str, Any]:
    inserted = updated = 0
    for e in content.exercises.values():
        row = conn.execute(UPSERT_EXERCISE, _exercise_params(e)).first()
        if row is None:
            continue  # unchanged
        if row.inserted:
            inserted += 1
        else:
            updated += 1
    deactivated = [
        r.slug for r in conn.execute(DEACTIVATE_MISSING, {"slugs": list(content.exercises)})
    ]
    return {
        "inserted": inserted,
        "updated": updated,
        "unchanged": len(content.exercises) - inserted - updated,
        "deactivated": deactivated,
    }


def template_body(t: Template, dev_unreviewed: bool) -> dict[str, Any]:
    body = t.model_dump(mode="json")
    if dev_unreviewed:
        body["dev_unreviewed"] = True
    return body


def publish_templates(
    conn: Connection, content: Content, *, allow_unreviewed: bool, app_env: str
) -> dict[str, Any]:
    if allow_unreviewed and app_env == "production":
        raise ReleaseRefused("--dev-unreviewed is refused in production (prd/06 E3)")

    published: list[str] = []
    unchanged: list[str] = []
    problems: list[str] = []
    for t in content.templates:
        name = f"{t.slug} v{t.version}"
        if t.reviewed_by is None and not allow_unreviewed:
            problems.append(f"{name}: reviewed_by is required to publish (prd/06 E3)")
            continue
        body = template_body(t, dev_unreviewed=t.reviewed_by is None)
        existing = conn.execute(FIND_TEMPLATE, {"slug": t.slug, "version": t.version}).first()
        if existing is not None:
            if existing.body == body:
                unchanged.append(name)
            else:
                problems.append(f"{name}: already published with a different body; bump version")
            continue
        conn.execute(
            INSERT_TEMPLATE,
            {
                "id": t.id,
                "slug": t.slug,
                "version": t.version,
                "goal": ",".join(t.goal),
                "level": t.level,
                "days_per_week": t.days_per_week,
                "location": t.location,
                "weeks": t.weeks,
                "author": t.author,
                "reviewed_by": t.reviewed_by,
                "body": json.dumps(body, sort_keys=True),
            },
        )
        published.append(name)
    return {"published": published, "unchanged": unchanged, "problems": problems}
