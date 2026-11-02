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

from app.db.queries import (
    billing,
    body,
    coach,
    foods,
    identity,
    jobs,
    meals,
    ml,
    ops,
    sync,
    training,
)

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
    "Q18": (body.Q18_WEIGHTS,),
    "Q19": (body.Q19_LATEST_INBODY,),
    "Q20": (foods.Q20_SEARCH, foods.Q20_SEARCH_BRANDED),
    "Q21": (foods.Q21_BARCODE,),
    "Q22": (foods.Q22_LABEL_FOOD,),
    "Q23": (foods.Q23_RECENT,),
    "Q24": (identity.Q24_CONSENTS,),
    "Q25": (jobs.TAKE_READY_JOBS,),
    "Q26": (ops.Q26_CLAIM_DUE,),
    "Q27": (ops.Q27_SENT_COUNTS,),
    "Q28": (ops.Q28_RECENT_PROMPTS,),
    "Q29": (billing.Q29_RECORD_EVENT, billing.Q29_CLAIM_PENDING),
    "Q30": (sync.Q30_MEALS, sync.Q30_WORKOUTS, sync.Q30_WEIGHTS, sync.Q30_TOMBSTONES),
    "Q31": (ml.Q31_SERVING_MODELS,),
    "Q32": (ml.Q32_EVALUATION,),
    "Q33": (ops.Q33_RATE_LIMIT_HIT,),
    "Q34": (ops.Q34_QUIET_HOURS,),
    "Q35": (coach.Q35_EPOCH_TRANSCRIPT,),
}
