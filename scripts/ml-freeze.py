#!/usr/bin/env python3
"""Write the parameters chosen by `python -m app.experiments ml-tune` into deploy/rules/ml.yml.

Usage: scripts/ml-freeze.py <selection.json> [deploy/rules/ml.yml]
Text edit of the known keys only (comments are kept); fails if a key is missing.
"""

import json
import re
import sys
from pathlib import Path


def set_key(text: str, section: str, key: str, value: str) -> str:
    sec = re.search(rf"^  {section}:\n(?P<body>(?:    .*\n|\n)+)", text, re.MULTILINE)
    if not sec:
        raise SystemExit(f"section {section} not found")
    body = sec["body"]
    pat = re.compile(rf"^(    {key}:)\s*\S.*$", re.MULTILINE)
    if pat.search(body):
        new = pat.sub(rf"\1 {value}", body, count=1)
    elif key in ("threshold_quantile", "quiet_after_seconds"):
        new = body.replace(
            "    explain_top:", f"    {key}: {value}\n    explain_top:", 1
        )
    else:
        raise SystemExit(f"key {section}.{key} not found")
    return text[: sec.start("body")] + new + text[sec.end("body") :]


def main() -> int:
    sel = json.loads(Path(sys.argv[1]).read_text())
    path = Path(sys.argv[2] if len(sys.argv) > 2 else "deploy/rules/ml.yml")
    text = path.read_text()
    a, f = sel["anomaly"]["chosen"]["p"], sel["forecast"]["chosen"]["p"]
    text = set_key(text, "anomaly", "for_seconds", str(a["for_seconds"]))
    text = set_key(text, "anomaly", "threshold_quantile", str(a["q"]))
    text = set_key(text, "anomaly", "quiet_after_seconds", str(a["quiet"]))
    text = set_key(text, "forecast", "window_seconds", str(f["window"]))
    text = set_key(text, "forecast", "min_positive_fraction", str(f["gate"]))
    path.write_text(text)
    print(f"froze anomaly={a} forecast={f} into {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
