"""
scripts/fetch_exercise_media.py
===============================

Downloads the two demo frames (start and end position) for every exercise whose `media_key`
starts with `fedb/`, from free-exercise-db (github.com/yuhonas/free-exercise-db, released into
the public domain under the Unlicense; prd/06 §11 allows copying media whose licence permits
it). The frames land in `content/media/exercises/<id>/{0,1}.jpg` and are committed, so the
backend serves them itself and never hotlinks GitHub. Frames are shrunk to 600 px wide (JPEG
quality 75): plenty for a phone card, and about a third of the original size.

    python scripts/fetch_exercise_media.py           # fetch what's missing
    python scripts/fetch_exercise_media.py --force   # fetch everything again
"""

from __future__ import annotations

import argparse
import io
import sys
import urllib.request
from pathlib import Path

import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
EXERCISES = ROOT / "content" / "exercises"
MEDIA = ROOT / "content" / "media" / "exercises"
SOURCE = "https://raw.githubusercontent.com/yuhonas/free-exercise-db/main/exercises/{id}/{n}.jpg"
FRAMES = (0, 1)
MAX_WIDTH = 600
QUALITY = 75


def shrink(data: bytes) -> bytes:
    """The frame at most MAX_WIDTH wide, re-encoded; unchanged when it's already small enough."""
    image = Image.open(io.BytesIO(data))
    if image.width <= MAX_WIDTH:
        return data
    height = round(image.height * MAX_WIDTH / image.width)
    out = io.BytesIO()
    image.convert("RGB").resize((MAX_WIDTH, height), Image.Resampling.LANCZOS).save(
        out, "JPEG", quality=QUALITY, optimize=True, progressive=True
    )
    return out.getvalue()


def media_ids() -> list[str]:
    ids: set[str] = set()
    for path in sorted(EXERCISES.glob("*.yaml")):
        for e in (yaml.safe_load(path.read_text()) or {}).get("exercises") or []:
            key = e.get("media_key") or ""
            if key.startswith("fedb/"):
                ids.add(key.removeprefix("fedb/"))
    return sorted(ids)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("--force", action="store_true", help="fetch frames that already exist")
    args = parser.parse_args()
    fetched = 0
    for media_id in media_ids():
        for n in FRAMES:
            dest = MEDIA / media_id / f"{n}.jpg"
            if dest.exists() and not args.force:
                small = shrink(dest.read_bytes())
                if len(small) != dest.stat().st_size:
                    dest.write_bytes(small)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(SOURCE.format(id=media_id, n=n), timeout=30) as res:
                data = res.read()
            if not data.startswith(b"\xff\xd8"):
                print(f"not a JPEG: {media_id}/{n}.jpg", file=sys.stderr)
                return 1
            dest.write_bytes(shrink(data))
            fetched += 1
    print(f"{fetched} frame(s) fetched into {MEDIA.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
