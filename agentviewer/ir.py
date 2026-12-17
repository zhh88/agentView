"""Project / scene / graph IR helpers.

The IR is the single source of truth: the editor renders it, the compiler and
runner consume it, and adapters translate it. Nothing in the framework mutates
IR shapes without bumping `version` and adding a migration note in docs/IR-SPEC.md.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROJECT_FORMAT = "agentviewer.project"
SCENE_FORMAT = "agentviewer.scene"
REGISTRY_FORMAT = "agentviewer.registry"
CAPABILITIES_FORMAT = "agentviewer.capabilities"
IR_VERSION = 1

SCENE_KINDS = {"mesh", "points", "pointcloud", "light", "camera", "empty"}


def base_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def empty_scene() -> dict[str, Any]:
    return {"format": SCENE_FORMAT, "version": IR_VERSION, "upAxis": "Z", "prims": []}


def empty_project(project_id: str = "untitled") -> dict[str, Any]:
    return {
        "format": PROJECT_FORMAT,
        "version": IR_VERSION,
        "meta": {
            "id": project_id,
            "name": "Untitled",
            "description": "",
            "createdBy": "human",
        },
        "scene": empty_scene(),
        "graphs": [],
        "tests": [],
    }


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path: str | Path, data: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def graph_by_id(project: dict[str, Any], graph_id: str) -> dict[str, Any] | None:
    for graph in project.get("graphs", []):
        if graph.get("id") == graph_id:
            return graph
    return None


def prim_by_name(project: dict[str, Any], name: str) -> dict[str, Any] | None:
    for prim in project.get("scene", {}).get("prims", []):
        if prim.get("name") == name or prim.get("id") == name:
            return prim
    return None


def node_by_id(graph: dict[str, Any], node_id: str) -> dict[str, Any] | None:
    for node in graph.get("nodes", []):
        if node.get("id") == node_id:
            return node
    return None


def next_id(prefix: str, existing: set[str]) -> str:
    index = 1
    while f"{prefix}{index}" in existing:
        index += 1
    return f"{prefix}{index}"
