"""Hand-built InBody extractions and a stub model, shared by the unit and API tests."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from app.body.inbody.extract import ExtractCall, Kind
from app.body.inbody.schema import InBodyExtraction
from app.coach.llm import Usage

# A consistent sheet: lean + fat = weight, fat % = 16/80, BMR = 370 + 21.6 × 64 = 1752.4,
# water = 0.73 × 64 = 46.7, SMM / weight = 0.44.
CLEAN: dict[str, tuple[float | None, str | None]] = {
    "weight": (80.0, "kg"),
    "skeletal_muscle_mass": (35.2, "kg"),
    "body_fat_mass": (16.0, "kg"),
    "lean_body_mass": (64.0, "kg"),
    "percent_body_fat": (20.0, "%"),
    "total_body_water": (46.7, "l"),
    "ecw_tbw_ratio": (0.38, "ratio"),
    "visceral_fat_level": (6, "level"),
    "bmr": (1752, "kcal"),
    "inbody_score": (82, "score"),
}


def sheet(
    *,
    is_report: bool = True,
    low: Iterable[str] = (),
    test_datetime: str | None = "today",
    **overrides: Any,
) -> InBodyExtraction:
    """A clean sheet; `name=(value, unit)` overrides a field, `low=[...]` marks low confidence."""
    if test_datetime == "today":  # printed the way an InBody 370S prints it
        test_datetime = datetime.now(UTC).strftime("%Y.%m.%d. %H:%M")
    data: dict[str, Any] = {
        "is_inbody_report": is_report,
        "device_model": "InBody 570",
        "test_datetime": test_datetime,
        "segmental_lean": {"right_arm": {"value": 3.2, "unit": "kg", "confidence": "high"}},
        "segmental_fat": None,
    }
    low = set(low)
    for name, (value, unit) in {**CLEAN, **overrides}.items():
        data[name] = {
            "value": value,
            "unit": unit,
            "confidence": "low" if name in low else "high",
        }
    return InBodyExtraction.model_validate(data)


class StubModel:
    """Replays `ExtractCall`s in order; records what it was sent."""

    model = "claude-sonnet-5-5"

    def __init__(self, *results: InBodyExtraction | str) -> None:
        self.results = list(results)
        self.seen: list[tuple[Kind, bytes]] = []

    def extract(self, kind: Kind, data: bytes) -> ExtractCall:
        self.seen.append((kind, data))
        r = self.results.pop(0)
        usage = Usage(input_tokens=1500, output_tokens=300)
        if isinstance(r, str):  # "error", "timeout", "refusal"
            return ExtractCall(r, None, self.model, usage, 900)  # type: ignore[arg-type]
        return ExtractCall("ok", r, self.model, usage, 1200)
