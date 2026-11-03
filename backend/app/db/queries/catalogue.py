"""
app/db/queries/catalogue.py
===========================

WHY THIS FILE EXISTS
--------------------
prd/01 §12.2 numbers every hot query Q1-Q35, and §13 says each one must be proven fast on a
realistic volume of data. This is the list the EXPLAIN harness (M1 S9) walks. A query that
isn't listed here hasn't been proven.

HOW IT WORKS
------------
Each entry maps a catalogue number to the statements that implement it. Most numbers are one
statement; a keyset-paginated read has a first-page and a next-page statement, and Q14 loads
sessions and their exercises in two flat queries.
"""

from __future__ import annotations

from sqlalchemy import TextClause

from app.db.queries import billing, coach, identity, jobs, meals, training

CATALOGUE: dict[str, tuple[TextClause, ...]] = {
    "Q1": (meals.Q1_DAY_TOTALS,),
    "Q2": (meals.Q2_WEEK,),
    "Q3": (meals.Q3_DAY_MEALS,),
    "Q4": (meals.Q4_HISTORY_FIRST_PAGE, meals.Q4_HISTORY_NEXT_PAGE),
    "Q5": (meals.Q5_ITEMS_FOR_MEALS,),
    "Q6": (billing.Q6_IS_PRO,),
    "Q7": (billing.USE_UNIT,),
    "Q8": (identity.Q8_LOGIN_ROW,),
    "Q9": (identity.Q9_ROTATE_REFRESH_TOKEN,),
    "Q10": (coach.Q10_RECENT_MESSAGES,),
    "Q11": (coach.Q11_ACTIVE_FACTS,),
    "Q12": (training.Q12_ACTIVE_PLAN,),
    "Q13": (training.Q13_SESSION_ON_DAY,),
    "Q14": (training.Q14_PLAN_SESSIONS, training.Q14_PLAN_EXERCISES),
    "Q15": (training.Q15_LAST_SETS,),
    "Q16": (training.Q16_PROGRESS,),
    "Q17": (training.Q17_WORKOUTS_FIRST_PAGE, training.Q17_WORKOUTS_NEXT_PAGE),
    "Q25": (jobs.TAKE_READY_JOBS,),
}
