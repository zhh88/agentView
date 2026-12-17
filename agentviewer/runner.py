"""Scenario runner: validate -> execute -> assert -> report."""

from __future__ import annotations

import time
from typing import Any

from .backends.mock import run_graph
from .checks import run_checks
from .execution import ExecutionError
from .registry import Registry
from .validate import validate


def run(
    project: dict[str, Any],
    registry: Registry | None = None,
    seed: int = 1,
    backend: str = "mock",
) -> dict[str, Any]:
    registry = registry or Registry.load()
    started = time.perf_counter()
    diagnostics = validate(project, registry)
    errors = [d for d in diagnostics if d.get("severity") == "error"]

    report: dict[str, Any] = {
        "ok": False,
        "backend": backend,
        "seed": seed,
        "durationMs": 0,
        "diagnostics": diagnostics,
        "trace": [],
        "variables": {},
        "sceneActions": [],
        "checks": [],
    }
    if backend != "mock":
        report["diagnostics"].append(
            {
                "severity": "error",
                "code": "E_BACKEND",
                "message": f"backend {backend!r} is not available in phase 1; use 'mock'",
            }
        )
        report["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
        return report
    if errors:
        report["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
        return report

    trace: list[dict[str, Any]] = []
    scene_actions: list[dict[str, Any]] = []
    variables: dict[str, Any] = {}
    runtime_errors: list[dict[str, Any]] = []
    graphs = project.get("graphs", [])

    for graph in graphs:
        try:
            runtime, executor = run_graph(project, graph)
        except ExecutionError as exc:
            runtime_errors.append(
                {
                    "severity": "error",
                    "code": "E_RUNTIME",
                    "message": str(exc),
                    "graph": graph.get("id"),
                }
            )
            continue
        trace.extend(executor.trace)
        scene_actions.extend(runtime.scene_actions)
        variables.update(executor.variables)

    checks = run_checks(project.get("tests", []), variables, trace, scene_actions)
    diagnostics.extend(runtime_errors)
    report.update(
        {
            "ok": not runtime_errors and all(c["passed"] for c in checks),
            "diagnostics": diagnostics,
            "trace": trace,
            "variables": variables,
            "sceneActions": scene_actions,
            "checks": checks,
        }
    )
    report["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
    return report
