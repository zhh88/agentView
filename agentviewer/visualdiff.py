"""Visual regression: baseline storage and pixel diff."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .pngutil import decode_png, encode_png


def diff_ratio(a: dict[str, Any], b: dict[str, Any], pixel_threshold: int = 16) -> float:
    if (a["width"], a["height"]) != (b["width"], b["height"]):
        return 1.0
    left, right = a["rgba"], b["rgba"]
    changed = 0
    for i in range(0, len(left), 4):
        if (
            abs(left[i] - right[i]) > pixel_threshold
            or abs(left[i + 1] - right[i + 1]) > pixel_threshold
            or abs(left[i + 2] - right[i + 2]) > pixel_threshold
        ):
            changed += 1
    return changed / (a["width"] * a["height"])


def make_diff_image(a: dict[str, Any], b: dict[str, Any], pixel_threshold: int = 16) -> bytes:
    width, height = a["width"], a["height"]
    out = bytearray(width * height * 4)
    left, right = a["rgba"], b["rgba"]
    for i in range(0, len(left), 4):
        changed = (
            abs(left[i] - right[i]) > pixel_threshold
            or abs(left[i + 1] - right[i + 1]) > pixel_threshold
            or abs(left[i + 2] - right[i + 2]) > pixel_threshold
        )
        if changed:
            out[i:i + 4] = bytes((255, 40, 40, 255))
        else:
            grey = (left[i] + left[i + 1] + left[i + 2]) // 6
            out[i:i + 4] = bytes((grey, grey, grey, 255))
    return encode_png(width, height, bytes(out))


def compare_with_baseline(
    screenshot: Path,
    baseline: Path,
    diff_path: Path,
    tolerance: float = 0.01,
    pixel_threshold: int = 16,
) -> dict[str, Any]:
    shot = decode_png(screenshot.read_bytes())
    if not baseline.exists():
        baseline.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(screenshot, baseline)
        meta = {"width": shot["width"], "height": shot["height"], "threshold": pixel_threshold}
        baseline.with_suffix(".json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return {"status": "created", "ratio": 0.0, "passed": True, "skipped": True, "baseline": str(baseline)}

    base = decode_png(baseline.read_bytes())
    ratio = diff_ratio(shot, base, pixel_threshold)
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    diff_path.write_bytes(make_diff_image(shot, base, pixel_threshold))
    return {
        "status": "compared",
        "ratio": ratio,
        "passed": ratio <= tolerance,
        "skipped": False,
        "baseline": str(baseline),
        "diff": str(diff_path),
        "tolerance": tolerance,
    }
