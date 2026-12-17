"""Assertion helpers shared by every backend."""

from __future__ import annotations

import os
from typing import Any


def compare(actual: Any, op: str, expected: Any) -> bool:
    if op == "contains":
        return str(expected) in str(actual)
    if op == "count":
        return len(actual) == int(expected)
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        tolerance = 1e-6
        if op == "==":
            return abs(float(actual) - float(expected)) <= tolerance
        if op == "!=":
            return abs(float(actual) - float(expected)) > tolerance
        if op == ">":
            return actual > expected
        if op == "<":
            return actual < expected
        if op == ">=":
            return actual >= expected
        if op == "<=":
            return actual <= expected
    if op == "==":
        return actual == expected
    if op == "!=":
        return actual != expected
    return False


def run_checks(
    tests: list[dict[str, Any]],
    variables: dict[str, Any],
    trace: list[dict[str, Any]],
    scene_actions: list[dict[str, Any]],
    artifacts: dict[str, Any] | None = None,
    motions: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def record(test: str, step: dict[str, Any], passed: bool, detail: str, skipped: bool = False) -> None:
        checks.append(
            {
                "test": test,
                "kind": step.get("kind"),
                "op": step.get("op"),
                "passed": passed,
                "skipped": skipped,
                "detail": detail,
            }
        )

    for test in tests:
        test_id = test.get("id")
        for step in test.get("steps", []):
            kind = step.get("kind")
            op = step.get("op", "==")
            if kind == "assert_var":
                name = step.get("name")
                actual = variables.get(name)
                record(test_id, step, compare(actual, op, step.get("value")), f"{name}={actual!r} {op} {step.get('value')!r}")
            elif kind == "assert_trace":
                text = " | ".join(item.get("message", "") for item in trace)
                record(test_id, step, compare(text, op, step.get("value")), f"trace {op} {step.get('value')!r}")
            elif kind == "assert_scene":
                prim_names = [a.get("prim") for a in scene_actions]
                actual = prim_names if op == "contains" else scene_actions
                record(test_id, step, compare(actual, op, step.get("value")), f"scene {op} {step.get('value')!r}")
            elif kind == "assert_artifact":
                name = step.get("name") or "screenshot"
                if artifacts is None:
                    record(test_id, step, True, f"artifact {name!r} skipped (backend has no artifacts)", skipped=True)
                else:
                    path = artifacts.get(name)
                    ok = bool(path) and os.path.exists(str(path)) and os.path.getsize(str(path)) > 0
                    record(test_id, step, ok, f"artifact {name!r} {'present' if ok else 'missing'}")
            elif kind == "assert_motion":
                name = step.get("name")
                minimum = float(step.get("min", 10.0))
                if motions is None:
                    record(test_id, step, True, f"motion of {name!r} skipped (backend has no simulation)", skipped=True)
                else:
                    moved = float(motions.get(name, 0.0))
                    record(test_id, step, moved >= minimum, f"motion {name} Δ={moved:.1f} units (min {minimum:.1f})")
            elif kind == "assert_visual":
                record(test_id, step, True, "visual diff is evaluated by the adapter after the run", skipped=True)
    return checks
