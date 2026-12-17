"""Deterministic mock backend.

Purpose: give agents and CI a fast, fully observable execution target before a
heavyweight engine is in the loop. Execution semantics live in
``agentviewer.execution``; this module only supplies the recording runtime.
"""

from __future__ import annotations

from typing import Any

from ..execution import TICK_DELTA, MAX_STEPS, ExecutionError, GraphExecutor
from ..ir import prim_by_name

__all__ = ["MockRuntime", "TICK_DELTA", "MAX_STEPS", "ExecutionError"]


class MockRuntime:
    """Records scene actions instead of touching an engine."""

    def __init__(self, project: dict[str, Any]) -> None:
        self.project = project
        self.scene_actions: list[dict[str, Any]] = []

    def spawn(self, prim: dict[str, Any]) -> None:
        transform = prim.get("transform") or {}
        self.scene_actions.append(
            {
                "op": "spawn",
                "prim": prim.get("name"),
                "kind": prim.get("kind"),
                "source": prim.get("source"),
                "location": transform.get("location", [0, 0, 0]),
            }
        )

    def set_transform(self, prim_name: str, location: str, rotation: str, scale: str) -> None:
        if prim_by_name(self.project, prim_name or "") is None:
            raise ExecutionError(f"scene has no prim {prim_name!r}")
        self.scene_actions.append(
            {
                "op": "set_transform",
                "prim": prim_name,
                "location": location,
                "rotation": rotation,
                "scale": scale,
            }
        )

    def print(self, text: str) -> None:
        return None


def run_graph(project: dict[str, Any], graph: dict[str, Any]) -> tuple[MockRuntime, GraphExecutor]:
    runtime = MockRuntime(project)
    executor = GraphExecutor(project, graph, runtime)
    executor.run()
    return runtime, executor
