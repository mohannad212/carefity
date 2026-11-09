"""M7 S5: PR-6, no body photo ever reaches a language model (prd/07 B9, D16, prd/14 PR-6).

Two defences, both tested: every Anthropic client refuses a marked body image before it sends
anything, and nothing in `app/body/checkins` can import an Anthropic client at all."""

from __future__ import annotations

import ast
import io
from pathlib import Path

import pytest
from PIL import Image

from app.body.checkins import service as checkins
from app.body.inbody.extract import ClaudeInBodyModel
from app.coach import llm
from app.core import body_images
from app.core.body_images import BodyImageRefused
from app.recognition.fallback_llm import FallbackClient, Hint

APP = Path(__file__).resolve().parents[2] / "app"
FORBIDDEN = ("anthropic", "app.coach.llm", "app.recognition.fallback_llm",
             "app.body.inbody.extract")  # fmt: skip


class NeverCalled:
    """An Anthropic client stand-in that fails the test if anything reaches it."""

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        raise AssertionError(f"the client was used ({name}): a body photo got through")


def body_photo() -> tuple[Image.Image, bytes]:
    raw = io.BytesIO()
    Image.new("RGB", (1200, 1600), (130, 130, 130)).save(raw, "JPEG")
    image = checkins.prepare(raw.getvalue())  # exactly what the check-in pipeline makes
    return image, checkins.encode(image)


# ---- the mark --------------------------------------------------------------------------------


def test_the_pipeline_marks_what_it_makes_and_the_mark_survives_image_work() -> None:
    image, data = body_photo()
    assert body_images.is_body_image(image) and body_images.is_body_image(data)
    for derived in (image.copy(), image.convert("L"), image.resize((300, 400))):
        assert body_images.is_body_image(derived)
    thumb = image.copy()
    thumb.thumbnail((512, 512))
    assert body_images.is_body_image(thumb)
    assert body_images.is_body_image("u/123/checkins/456/front-x.jpg")
    assert not body_images.is_body_image("u/123/food/789.jpg")
    assert not body_images.is_body_image(Image.new("RGB", (10, 10)))
    assert b"carefity" not in data  # the mark lives in Python, never in the file


# ---- every client refuses, before any network call ---------------------------------------


def test_the_recognition_fallback_refuses_a_body_photo() -> None:
    image, _ = body_photo()
    client = FallbackClient(NeverCalled(), "claude-haiku-5-5")
    with pytest.raises(BodyImageRefused, match="recognition fallback"):
        client.identify(image, [Hint(1, (0.0, 0.0, 1.0, 1.0), [])], "whole_plate")


def test_the_inbody_reader_refuses_a_body_photo() -> None:
    _, data = body_photo()
    with pytest.raises(BodyImageRefused, match="InBody reader"):
        ClaudeInBodyModel(client=NeverCalled(), model="claude-sonnet-5-5").extract("image", data)


def test_the_coach_refuses_a_body_photo_and_any_image_at_all() -> None:
    _, data = body_photo()
    r = llm.route(next(iter(llm.ROUTES)))
    system = [{"type": "text", "text": "You are a coach."}]

    def params(content):  # type: ignore[no-untyped-def]
        return llm.request_params(r, system=system, messages=[{"role": "user",
                                                               "content": content}])  # fmt: skip

    assert params("hi")["messages"][0]["content"] == "hi"
    assert params("my photo is at u/42/checkins/9/front.jpg")  # text that mentions a key: fine
    refused = [
        [{"type": "text", "text": "look"}, {"data": data}],  # the marked bytes, anywhere
        [{"type": "text", "text": "u/42/checkins/9/front-1.jpg"}],  # a check-in object key
        [{"type": "image", "source": {"type": "base64", "data": "AAAA"}}],  # any image
        [{"type": "document", "source": {"type": "base64", "data": "AAAA"}}],  # any document
    ]
    for content in refused:
        with pytest.raises(BodyImageRefused, match="coach"):
            params(content)


# ---- the static check ------------------------------------------------------------------------


def _module_file(name: str) -> Path | None:
    if not name.startswith("app"):
        return None
    base = APP.parent / Path(*name.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.exists():
            return path
    return None


def _imports(path: Path, module: str) -> set[str]:
    found: set[str] = set()
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1] + ([base] if base else []))
            found.add(base)
            found |= {f"{base}.{alias.name}" for alias in node.names}  # `from x import mod`
    return found


def import_closure(roots: list[str]) -> dict[str, str]:
    """Every module reachable from `roots` (inside `app`, plus the names `app` imports), each
    with the module that first imported it."""
    seen: dict[str, str] = {r: "" for r in roots}
    queue = list(roots)
    while queue:
        module = queue.pop()
        path = _module_file(module)
        if path is None:
            continue
        for name in _imports(path, module):
            if name not in seen:
                seen[name] = module
                queue.append(name)
    return seen


def test_nothing_in_body_checkins_can_import_an_anthropic_client() -> None:
    roots = sorted(f"app.body.checkins.{p.stem}" for p in (APP / "body" / "checkins").glob("*.py"))
    closure = import_closure(roots + ["app.api.v1.checkins", "app.media"])
    assert "app.body.checkins.service" in closure and "app.core.body_images" in closure
    leaks = {name: closure[name] for name in closure
             if any(name == f or name.startswith(f + ".") for f in FORBIDDEN)}  # fmt: skip
    assert leaks == {}, f"an import path from body/checkins reaches {leaks}"


def test_the_static_check_would_see_a_leak() -> None:
    """The negative control: the same walk from a module that does import a client."""
    closure = import_closure(["app.recognition.fallback_llm"])
    assert "anthropic" in closure
