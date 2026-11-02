"""M0 gate G1: the seed holds exactly the files GP2 tracks, byte for byte.

GP2 is read from GP2_DIR (default: ../project_2_prd). The comparison covers
backend/, training/ and mobile/ plus the root .gitignore and .env.example.
"""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GP2 = Path(os.environ.get("GP2_DIR", ROOT.parent / "project_2_prd"))
PATHS = ["backend", "training", "mobile", ".gitignore", ".env.example"]


def tracked(repo: Path) -> set[str]:
    out = subprocess.run(
        ["git", "ls-files", "--", *PATHS], cwd=repo, check=True, capture_output=True, text=True
    )
    return set(out.stdout.split("\n")) - {""}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    want = tracked(GP2)
    have = {
        str(p.relative_to(ROOT))
        for top in PATHS
        for p in ([ROOT / top] if (ROOT / top).is_file() else (ROOT / top).rglob("*"))
        if p.is_file()
        and not any(part in {".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
                    or part.endswith(".egg-info") for part in p.parts)
    }
    missing, extra = sorted(want - have), sorted(have - want)
    changed = sorted(f for f in want & have if digest(GP2 / f) != digest(ROOT / f))
    for label, files in (("missing", missing), ("extra", extra), ("changed", changed)):
        for f in files:
            print(f"{label}: {f}")
    if missing or extra or changed or not want:
        print("SEED MISMATCH")
        return 1
    print(f"SEED OK ({len(want)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
