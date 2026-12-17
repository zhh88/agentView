#!/usr/bin/env python
"""Check local environment before running agentViewer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentviewer.backends.ue_adapter import UEConfig  # noqa: E402
from agentviewer.env import load_dotenv  # noqa: E402
from agentviewer.generator import llm_status  # noqa: E402
from agentviewer.video import find_ffmpeg  # noqa: E402


def run_checks(require_ue: bool = False, require_ffmpeg: bool = False) -> dict:
    loaded = load_dotenv(ROOT)
    checks: list[dict] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    py_ok = sys.version_info >= (3, 10)
    add("python", "ok" if py_ok else "fail", sys.version.replace("\n", " "))
    for name, rel in (
        ("web", "web/index.html"),
        ("web", "web/app.js"),
        ("web", "web/style.css"),
        ("registry", "registry/nodes.json"),
        ("registry", "registry/capabilities.json"),
    ):
        exists = (ROOT / rel).is_file()
        add(f"{name}:{rel}", "ok" if exists else "fail", str(ROOT / rel))

    try:
        config = UEConfig.from_env()
        if config is None:
            status = "fail" if require_ue else "warn"
            add("unreal", status, "no Unreal Engine installation found; set AGENTVIEWER_UE_ENGINE")
        else:
            available, reason = config.available()
            add("unreal", "ok" if available else ("fail" if require_ue else "warn"), reason if not available else str(config.engine_root))
    except Exception as exc:
        add("unreal", "fail" if require_ue else "warn", f"configuration error: {exc}")

    ffmpeg = find_ffmpeg()
    add("ffmpeg", "ok" if ffmpeg else ("fail" if require_ffmpeg else "warn"), ffmpeg or "not found; MP4/GIF/WebM will be skipped")

    try:
        llm = llm_status()
        if llm.get("available"):
            add("llm", "ok", f"{llm.get('provider')}:{llm.get('model')}")
        else:
            add("llm", "warn", "no LLM configured; built-in Chinese rules/templates only")
    except Exception as exc:
        add("llm", "warn", f"LLM detection failed: {exc}")

    try:
        import PIL  # type: ignore

        add("pillow", "ok", f"Pillow {getattr(PIL, '__version__', '')}")
    except Exception:
        add("pillow", "warn", "Pillow not installed; watermark uses ffmpeg drawtext or is skipped")

    for name, rel in (("projects", "projects"), ("works", "works")):
        path = ROOT / rel
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            add(name, "ok", str(path))
        except OSError as exc:
            add(name, "fail", f"not writable: {exc}")

    failures = [item for item in checks if item["status"] == "fail"]
    warnings = [item for item in checks if item["status"] == "warn"]
    return {
        "ok": not failures,
        "root": str(ROOT),
        "loadedEnv": loaded,
        "checks": checks,
        "failures": len(failures),
        "warnings": len(warnings),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="agentViewer preflight checks")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--require-ue", action="store_true", help="treat missing Unreal Engine as failure")
    parser.add_argument("--require-ffmpeg", action="store_true", help="treat missing ffmpeg as failure")
    args = parser.parse_args()
    result = run_checks(require_ue=args.require_ue, require_ffmpeg=args.require_ffmpeg)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"agentViewer preflight: {result['root']}")
        for item in result["checks"]:
            print(f"  [{item['status'].upper():4}] {item['name']}: {item['detail']}")
        print(f"failures={result['failures']} warnings={result['warnings']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
