#!/usr/bin/env python
"""Run one or more example projects through the Unreal Engine adapter."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentviewer.backends.ue_adapter import UEConfig, run_scenario  # noqa: E402
from agentviewer.ir import load_json  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="agentViewer UE smoke runner")
    parser.add_argument("projects", nargs="*", default=["demo-slope"], help="example ids under ir/examples")
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()

    config = UEConfig.from_env()
    if config is None:
        print("no engine found: set AGENTVIEWER_UE_ENGINE to an engine root", file=sys.stderr)
        return 2
    print(f"engine={config.engine_root}")
    print(f"project={config.project}")

    failed = 0
    for name in args.projects:
        project = load_json(ROOT / "ir" / "examples" / f"{name}.json")
        report = run_scenario(project, timeout=args.timeout, capture=args.capture, config=config)
        summary = {
            "project": name,
            "ok": report["ok"],
            "engine": (report.get("engine") or {}).get("version"),
            "wallMs": report.get("wallMs"),
            "checks": [check["passed"] for check in report["checks"]],
            "actions": len(report["sceneActions"]),
            "diagnostics": report["diagnostics"],
            "runDir": (report.get("artifacts") or {}).get("runDir"),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if not report["ok"]:
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
