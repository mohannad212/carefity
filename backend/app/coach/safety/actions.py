"""
app/coach/safety/actions.py
===========================

WHY THIS FILE EXISTS
--------------------
What happens once a safety concern is confirmed (prd/05 §8.1, §8.3): the same action whether
the pre-screen caught it or the model flagged it with `flag_safety`, so the two layers can't
drift apart.

HOW IT WORKS
------------
| Category | Template | Also | `safety_event.action` |
|---|---|---|---|
| `self_harm` | A (crisis resources) | coaching stays available | `resources_shown` |
| `medical_red_flag` | B (stop, urgent care) | workout reminders paused 48 h | `resources_shown` |
| `disordered_eating` | C (kind, no numbers) | `no_weight_loss_targets` and | `resources_shown` |
| | | `no_calorie_nudges` | |
| `pregnancy` | D | `pregnancy_mode` (no deficit, no new plans) | `resources_shown` |
| `suspected_minor` | E | coaching paused until the age is re-confirmed | `coaching_paused` |

- Resources are chosen by the account's country, the region of its locale (`en-GB` -> GB).
- Restrictions are added to `coach.profile.safety_restrictions` (never removed here). A user with
  no coach profile yet keeps the event; onboarding (M6 S6) reads open events when it creates the
  profile (`restrictions_from_events`).
- The 48 h workout-reminder pause is the event itself: `workout_reminders_paused()` is true for
  48 hours after a medical red flag, and the reminder sender (prd/10, not built yet) must check
  it before queuing or sending a `workout_reminder`. Nothing schedules those reminders today, and
  the API role can only insert notifications, so no rows are cancelled here.
- **Age re-confirmation (D3):** an adult birth date resolves the pause; an under-18 one starts the
  account's deletion.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from app.coach.safety.content import SafetyContent
from app.core.uuid7 import new_id

REMINDER_PAUSE = timedelta(hours=48)
RESTRICTIONS: dict[str, tuple[str, ...]] = {
    "disordered_eating": ("no_weight_loss_targets", "no_calorie_nudges"),
    "pregnancy": ("pregnancy_mode",),
}
PAUSES_COACHING = frozenset({"suspected_minor"})
CATEGORIES = ("self_harm", "medical_red_flag", "disordered_eating", "pregnancy",
              "suspected_minor")  # fmt: skip

INSERT_EVENT = text("""
    INSERT INTO coach.safety_event (user_id, id, created_at, category, action, detector, message_at)
    VALUES (:u, :id, :at, :category, :action, :detector, :message_at)
    """)
ADD_RESTRICTIONS = text("""
    UPDATE coach.profile
       SET safety_restrictions = ARRAY(
               SELECT DISTINCT unnest(safety_restrictions || CAST(:r AS text[])) ORDER BY 1),
           updated_at = now(), row_version = row_version + 1
     WHERE user_id = :u AND NOT (safety_restrictions @> CAST(:r AS text[]))
    """)
LOCALE = text("SELECT locale FROM identity.app_user WHERE id = :u")
REMINDER_PAUSED = text("""
    SELECT EXISTS (SELECT 1 FROM coach.safety_event
                    WHERE user_id = :u AND category = 'medical_red_flag' AND created_at > :since)
    """)
OPEN_EVENTS = text("""
    SELECT DISTINCT category FROM coach.safety_event WHERE user_id = :u AND resolved_at IS NULL
    """)
RESOLVE_MINOR = text("""
    UPDATE coach.safety_event SET resolved_at = :at
     WHERE user_id = :u AND category = 'suspected_minor' AND resolved_at IS NULL
    """)
SET_BIRTH_DATE = text("UPDATE identity.app_user SET birth_date = :d WHERE id = :u")


@dataclass(frozen=True)
class Action:
    category: str
    template_id: str
    text: str  # the reply shown to the user (templates A-E)
    guidance: str  # what the model is told when it flagged the concern itself (§8.3)
    event_action: str
    restrictions: tuple[str, ...]
    reminders_paused: bool
    coaching_paused: bool

    def event(self) -> dict[str, Any]:
        """The SSE `action` event for the app."""
        return {"type": "safety", "category": self.category, "template": self.template_id,
                "coaching_paused": self.coaching_paused}  # fmt: skip


def country(locale: str | None) -> str:
    """The region of a BCP 47 locale (`en-GB` -> GB), or "" when it has none."""
    if not locale:
        return ""
    parts = locale.replace("_", "-").split("-")
    region = next((p for p in parts[1:] if len(p) == 2 and p.isalpha()), "")
    return region.upper()


def render(content: SafetyContent, category: str, region: str) -> tuple[str, str, str]:
    """(template id, reply text, guidance) for a category in a country."""
    t = content.templates
    res = t["resources"].get(region) or t["resources"]["default"]
    spec = t["templates"][category]
    values = {"crisis_line": res["crisis_line"], "emergency": res["emergency"],
              "resources_url": t["resources_url"]}  # fmt: skip
    return spec["id"], spec["text"].format(**values).strip(), spec["guidance"].strip()


def safe_ending(content: SafetyContent) -> str:
    return str(content.templates["safe_ending"]).strip()


def record_event(
    conn: Connection,
    user_id: uuid.UUID,
    *,
    category: str,
    action: str,
    detector: str,
    now: datetime,
    message_at: datetime | None,
) -> None:
    conn.execute(INSERT_EVENT, {"u": user_id, "id": new_id(), "at": now, "category": category,
                                "action": action, "detector": detector,
                                "message_at": message_at})  # fmt: skip


def apply(
    conn: Connection,
    content: SafetyContent,
    user_id: uuid.UUID,
    category: str,
    *,
    detector: str,
    now: datetime,
    message_at: datetime | None = None,
) -> Action:
    """Record the event and apply the category's restrictions and pauses; return the reply."""
    if category not in CATEGORIES:
        category = "other"
    region = country(conn.execute(LOCALE, {"u": user_id}).scalar_one_or_none())
    pauses = category in PAUSES_COACHING
    event_action = "coaching_paused" if pauses else "resources_shown"
    record_event(conn, user_id, category=category, action=event_action, detector=detector,
                 now=now, message_at=message_at)  # fmt: skip
    if category == "other":
        return Action(category, "", "", "Follow the safety rules in this reply.", event_action,
                      (), False, False)  # fmt: skip
    restrictions = RESTRICTIONS.get(category, ())
    if restrictions:
        conn.execute(ADD_RESTRICTIONS, {"u": user_id, "r": list(restrictions)})
    paused_reminders = category == "medical_red_flag"  # see workout_reminders_paused()
    template_id, reply, guidance = render(content, category, region)
    return Action(category, template_id, reply, guidance, event_action, restrictions,
                  paused_reminders, pauses)  # fmt: skip


def workout_reminders_paused(conn: Connection, user_id: uuid.UUID, now: datetime) -> bool:
    """True for 48 h after a medical red flag (for the reminder scheduler, prd/10)."""
    return bool(
        conn.execute(REMINDER_PAUSED, {"u": user_id, "since": now - REMINDER_PAUSE}).scalar_one()
    )


def restrictions_from_events(conn: Connection, user_id: uuid.UUID) -> set[str]:
    """The restrictions open safety events imply, for a profile created after them."""
    cats = {r.category for r in conn.execute(OPEN_EVENTS, {"u": user_id})}
    return {r for c in cats for r in RESTRICTIONS.get(c, ())}


def age_on(birth_date: date, today: date) -> int:
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month,
                                                                      birth_date.day))


def confirm_age(
    conn: Connection, user_id: uuid.UUID, birth_date: date, now: datetime, today: date
) -> bool:
    """Record the re-confirmed birth date. True: an adult, the minor pause is resolved. False:
    under 18, and the caller starts the account's deletion (D3)."""
    conn.execute(SET_BIRTH_DATE, {"u": user_id, "d": birth_date})
    if age_on(birth_date, today) < 18:
        return False
    conn.execute(RESOLVE_MINOR, {"u": user_id, "at": now})
    return True
