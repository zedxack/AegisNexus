"""Shrink e2e screenshots that exceed the pre-commit large-file limit (500 KiB).

The V2 materials (linen, steel, paper grain) make full-colour PNGs of 0.5-1.8 MB. A file over the limit is
re-encoded with a 256-colour palette: fast octree + Floyd-Steinberg dither. Median cut was tried first and
dropped: it lost the rare reds (badge, stamp ink, gauge needle), and red is a state colour here.
Files under the limit stay lossless. Exit code 1 if any file is still over the limit.

Usage (host, Pillow from the backend env): cd backend && uv run python -I ../scripts/shrink-screenshots.py DIR
"""

import sys
from pathlib import Path

from PIL import Image

LIMIT = 500 * 1024  # pre-commit check-added-large-files default (--maxkb=500)


def shrink(path: Path) -> tuple[int, int]:
    before = path.stat().st_size
    if before <= LIMIT:
        return before, before
    with Image.open(path) as im:
        q = im.convert("RGB").quantize(
            colors=256,
            method=Image.Quantize.FASTOCTREE,
            dither=Image.Dither.FLOYDSTEINBERG,
        )
    q.save(path, optimize=True)
    return before, path.stat().st_size


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    over = []
    for p in sorted(Path(sys.argv[1]).glob("*.png")):
        before, after = shrink(p)
        if after != before:
            print(f"{p.name}: {before} -> {after} B")
        if after > LIMIT:
            over.append(p.name)
    if over:
        print(f"still over {LIMIT} B: {', '.join(over)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
