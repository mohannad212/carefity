"""
M7 S2 without a database: the validator's rules I1-I10 (prd/07 §2.3), sanitising uploads (PR-2,
prd/02 §11) and the Claude request shape (prd/07 §2.2).
"""

from __future__ import annotations

import io
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from app.body.inbody import extract
from app.body.inbody.service import sanitise
from app.body.inbody.validate import check, normalise
from app.core.problems import ApiError
from tests.body.inbody_fixtures import sheet

TODAY = date(2026, 11, 8)


def _report(extraction, *, recent=None, test_date=TODAY):  # type: ignore[no-untyped-def]
    n = normalise(extraction)
    return check(
        n.values,
        low_confidence=n.low_confidence,
        earlier_flags=n.flags,
        test_date=test_date,
        today=TODAY,
        recent_weight_kg=recent,
    )


def test_a_consistent_sheet_has_no_flags() -> None:
    r = _report(sheet())
    assert r.flags == [] and r.fields_needing_review == [] and not r.weight_mismatch
    assert r.values["weight_kg"] == 80.0 and r.values["bmr_kcal"] == 1752


@pytest.mark.parametrize(
    ("overrides", "flags"),
    [
        # I1: lean + fat 0.4 kg off the weight (within the DB's 0.5, so both are kept)
        (
            {"body_fat_mass": (16.4, "kg"), "percent_body_fat": (20.5, "%")},
            {"I1:weight_kg", "I1:lean_body_mass_kg", "I1:body_fat_mass_kg"},
        ),
        # I2: 16 / 80 = 20 %, printed 21 %
        ({"percent_body_fat": (21.0, "%")}, {"I2:percent_body_fat", "I2:body_fat_mass_kg"}),
        # I3: SMM above lean mass, and SMM / weight outside 0.25-0.60
        ({"skeletal_muscle_mass": (65.0, "kg")}, {"I3:skeletal_muscle_mass_kg"}),
        ({"skeletal_muscle_mass": (18.0, "kg")}, {"I3:skeletal_muscle_mass_kg"}),
        # I4: BMR 1752 expected, ±2 % is ±35
        ({"bmr": (1800, "kcal")}, {"I4:bmr_kcal", "I4:lean_body_mass_kg"}),
        # I5: water 46.7 expected, ±6 %
        ({"total_body_water": (52.0, "l")}, {"I5:total_body_water_l"}),
        # I6 / I7: outside the column ranges, kept out of the column
        ({"ecw_tbw_ratio": (0.5, "ratio")}, {"I6:ecw_tbw_ratio"}),
        ({"visceral_fat_level": (31, "level")}, {"I7:visceral_fat_level"}),
        ({"inbody_score": (101, "score")}, {"I7:inbody_score"}),
        # the wrong kind of unit
        ({"bmr": (1752, "kg")}, {"unit:bmr_kcal"}),
    ],
)
def test_each_rule_flags_its_fields(overrides, flags) -> None:  # type: ignore[no-untyped-def]
    r = _report(sheet(**overrides))
    assert set(r.flags) == flags
    assert set(r.fields_needing_review) == {f.split(":")[1] for f in flags}


def test_i1_beyond_half_a_kilo_keeps_lean_and_fat_out_of_the_row() -> None:
    """The database refuses lean + fat more than 0.5 kg off the weight, so they wait for the
    user (the model's numbers stay in `extracted`)."""
    r = _report(sheet(body_fat_mass=(18.0, "kg"), percent_body_fat=(22.5, "%")))
    assert {"I1:weight_kg", "I1:lean_body_mass_kg", "I1:body_fat_mass_kg"} <= set(r.flags)
    assert r.values["lean_body_mass_kg"] is None and r.values["body_fat_mass_kg"] is None


def test_i6_typical_band_is_a_note_not_a_flag() -> None:
    r = _report(sheet(ecw_tbw_ratio=(0.41, "ratio")))
    assert r.flags == [] and r.notes == ["ecw_tbw_outside_typical"]


def test_i8_dates_in_the_future_or_over_two_years_old() -> None:
    assert _report(sheet(), test_date=date(2026, 11, 9)).flags == ["I8:measured_at"]
    assert _report(sheet(), test_date=date(2024, 11, 1)).flags == ["I8:measured_at"]
    assert _report(sheet(), test_date=date(2025, 1, 1)).flags == []


def test_i9_is_a_prompt_not_a_field_to_review() -> None:
    r = _report(sheet(), recent=70.0)  # 80 vs 70: 14 % off
    assert r.flags == ["I9:weight_kg"] and r.weight_mismatch and r.fields_needing_review == []
    assert _report(sheet(), recent=75.0).flags == []  # 6.7 %


def test_i10_low_confidence_always_flags() -> None:
    r = _report(sheet(low=["bmr", "weight"]))
    assert set(r.flags) == {"I10:bmr_kcal", "I10:weight_kg"}


def test_pounds_become_kilograms() -> None:
    lb = sheet(
        weight=(176.4, "lb"), skeletal_muscle_mass=(77.6, "lb"), body_fat_mass=(35.3, "lb"),
        lean_body_mass=(141.1, "lb"),
    )  # fmt: skip
    r = _report(lb)
    assert r.values["weight_kg"] == 80.01 and r.values["lean_body_mass_kg"] == 64.0
    assert r.flags == []


# ---- sanitising the upload (PR-2) ----


def _jpeg_with_gps(size=(1200, 1600), orientation: int = 1) -> bytes:  # type: ignore[no-untyped-def]
    image = Image.new("RGB", size, (200, 180, 160))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x0110] = "Model X"  # Model
    exif[0x0112] = orientation
    exif[0x8825] = {1: "N", 2: (31.0, 57.0, 0.0), 3: "E", 4: (35.0, 55.0, 0.0)}  # GPS
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


def test_a_photo_is_stored_without_exif_gps_or_maker_and_upright() -> None:
    raw = _jpeg_with_gps(orientation=6)  # "rotate 90° clockwise to view"
    assert b"PhoneMaker" in raw and Image.open(io.BytesIO(raw)).getexif()
    kind, data = sanitise(raw)
    assert kind == "image"
    stored = Image.open(io.BytesIO(data))
    assert stored.format == "JPEG"
    assert len(stored.getexif()) == 0 and "exif" not in stored.info
    assert b"PhoneMaker" not in data and b"Model X" not in data
    assert stored.size == (1600, 1200)  # 1200 × 1600 turned upright (orientation 6)
    big = Image.open(io.BytesIO(sanitise(_jpeg_with_gps(size=(3000, 4000)))[1]))
    assert big.size == (1536, 2048)  # the long edge capped at 2,048 px


def test_png_becomes_jpeg_and_other_files_are_refused() -> None:
    out = io.BytesIO()
    Image.new("RGB", (800, 600)).save(out, "PNG")
    assert sanitise(out.getvalue())[0] == "image"
    gif = io.BytesIO()
    Image.new("RGB", (50, 50)).save(gif, "GIF")
    for bad in (b"", b"not an image", gif.getvalue()):
        with pytest.raises(ApiError) as e:
            sanitise(bad)
        assert e.value.code == "IMAGE_BAD_FORMAT"


def test_too_big_files_and_decompression_bombs() -> None:
    with pytest.raises(ApiError) as e:
        sanitise(b"\xff\xd8" + b"0" * (10 * 1024 * 1024 + 1))
    assert e.value.code == "IMAGE_TOO_LARGE"
    bomb = io.BytesIO()
    Image.new("1", (10_000, 10_000)).save(bomb, "PNG")  # 100 megapixels, a few KB
    with pytest.raises(ApiError) as e:
        sanitise(bomb.getvalue())
    assert e.value.code == "IMAGE_TOO_LARGE"


def _pdf(pages: int, title: str | None = None) -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    if title:
        writer.add_metadata({"/Title": title, "/Author": "Jane Example", "/Producer": "Scanner"})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_a_pdf_is_rewritten_without_its_metadata_and_capped_at_5_pages() -> None:
    from pypdf import PdfReader

    raw = _pdf(2, title="InBody - Jane Example")
    assert b"Jane Example" in raw
    kind, data = sanitise(raw)
    assert kind == "pdf" and b"Jane Example" not in data
    assert len(PdfReader(io.BytesIO(data)).pages) == 2
    with pytest.raises(ApiError) as e:
        sanitise(_pdf(6))
    assert e.value.code == "VALIDATION_ERROR"


# ---- the Claude request (prd/07 §2.2) ----


class _FakeMessages:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.kwargs: dict[str, Any] = {}

    def parse(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.response


class _FakeClient:
    def __init__(self, response: Any) -> None:
        self.messages = _FakeMessages(response)
        self.beta = SimpleNamespace(messages=self.messages)
        self.options: dict[str, Any] = {}

    def with_options(self, **options: Any) -> _FakeClient:
        self.options = options
        return self


def _response(parsed: Any, stop: str = "end_turn") -> Any:
    usage = SimpleNamespace(
        input_tokens=1800, output_tokens=420, cache_read_input_tokens=1200,
        cache_creation_input_tokens=0,
    )  # fmt: skip
    return SimpleNamespace(parsed_output=parsed, stop_reason=stop, usage=usage, content=[])


def test_the_request_reads_an_image_with_structured_output() -> None:
    client = _FakeClient(_response(sheet()))
    call = extract.ClaudeInBodyModel(client=client).extract("image", b"\xff\xd8jpeg")
    kw = client.messages.kwargs
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["output_format"].__name__ == "InBodyExtraction"
    assert kw["output_config"] == {"effort": "medium"} and kw["fallbacks"] == "default"
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    block = kw["messages"][0]["content"][0]
    assert block["type"] == "image" and block["source"]["media_type"] == "image/jpeg"
    assert client.options == {"timeout": 60.0, "max_retries": 0}
    assert call.outcome == "ok" and call.extraction is not None
    assert call.usage.input_tokens == 1800 and call.usage.cache_read_tokens == 1200


def test_a_pdf_goes_as_a_document_and_a_refusal_is_reported() -> None:
    client = _FakeClient(_response(None, stop="refusal"))
    call = extract.ClaudeInBodyModel(client=client).extract("pdf", b"%PDF-1.7")
    block = client.messages.kwargs["messages"][0]["content"][0]
    assert block["type"] == "document" and block["source"]["media_type"] == "application/pdf"
    assert call.outcome == "refusal" and call.extraction is None


def test_the_prompt_forbids_identifiers_and_guessing() -> None:
    p = extract.SYSTEM_PROMPT.lower()
    assert "ignore personal identifiers" in p and "never guess" in p and "never compute" in p
    assert "is_inbody_report" in extract.SYSTEM_PROMPT


# ---- the printed test date (app/body/inbody/dates.py) ----


@pytest.mark.parametrize(
    ("printed", "expected", "sure"),
    [
        # The owner's own InBody 370S sheets print both orders.
        ("2026.09.26. 14:06", "2026-09-26T14:06", True),
        ("2023.08.20. 19:08", "2023-08-20T19:08", True),
        ("27.09.2023. 17:08", "2023-09-27T17:08", True),  # 27 can only be the day
        ("11.07.2023. 18:51", "2023-07-11T18:51", False),  # 11 July or 7 November
        ("04.09.2023. 17:39", "2023-09-04T17:39", False),
        ("12/25/2025 09:30", "2025-12-25T09:30", True),  # US order, 25 can't be a month
        ("05.05.2024", "2024-05-05T12:00", True),  # no time printed: noon
        ("2026-10-31T14:12:00", "2026-10-31T14:12", True),
    ],
)
def test_printed_dates_in_every_order(printed, expected, sure) -> None:  # type: ignore[no-untyped-def]
    from app.body.inbody.dates import read_printed

    got = read_printed(printed, "Asia/Amman")
    assert got.at is not None and got.at.strftime("%Y-%m-%dT%H:%M") == expected
    assert str(got.at.tzinfo) == "Asia/Amman" and got.sure is sure


@pytest.mark.parametrize("printed", [None, "", "   ", "Test date", "31.02.2026", "2026.13.01"])
def test_an_unreadable_date_is_never_guessed(printed) -> None:  # type: ignore[no-untyped-def]
    from app.body.inbody.dates import read_printed

    assert read_printed(printed, "UTC") == read_printed(None, "UTC")
    assert read_printed(printed, "UTC").at is None and not read_printed(printed, "UTC").sure
