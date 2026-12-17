"""Scene IR -> USDA (ASCII USD) export.

Stage 2 of the USD scene hub: the framework owns the scene IR, USD is the
exchange format. Engine assets are not resolvable outside UE, so built-in
shapes are emitted as real geometry and everything else is preserved as a
custom-data reference for the importer to resolve.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

SHAPE_SOURCES = {
    "plane": "Plane",
    "cube": "Cube",
    "sphere": "Sphere",
    "cylinder": "Cylinder",
    "cone": "Cone",
}


def _ident(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name or "prim")
    if not cleaned or cleaned[0].isdigit():
        cleaned = "p_" + cleaned
    return cleaned


def _fmt(value: float) -> str:
    return f"{float(value):.4f}".rstrip("0").rstrip(".") or "0"


def _vec3(values, default=(0.0, 0.0, 0.0)) -> str:
    values = list(values) if values else list(default)
    return "(" + ", ".join(_fmt(v) for v in values) + ")"


def _shape_of(source: str | None) -> str | None:
    if not source:
        return None
    leaf = source.rsplit("/", 1)[-1].split(".")[0].lower()
    return SHAPE_SOURCES.get(leaf)


def _mesh_geometry(shape: str) -> tuple[list[tuple[float, float, float]], list[int], list[int]]:
    if shape == "Plane":
        size = 50.0
        points = [(-size, -size, 0), (size, -size, 0), (size, size, 0), (-size, size, 0)]
        return points, [4], [0, 1, 2, 3]
    if shape == "Cube":
        s = 50.0
        points = [
            (-s, -s, -s), (s, -s, -s), (s, s, -s), (-s, s, -s),
            (-s, -s, s), (s, -s, s), (s, s, s), (-s, s, s),
        ]
        counts = [4, 4, 4, 4, 4, 4]
        indices = [
            0, 1, 2, 3,
            4, 7, 6, 5,
            0, 4, 5, 1,
            1, 5, 6, 2,
            2, 6, 7, 3,
            3, 7, 4, 0,
        ]
        return points, counts, indices
    if shape in {"Sphere", "Cylinder", "Cone"}:
        segments = 16
        if shape == "Sphere":
            rings = 8
            points = []
            for i in range(rings + 1):
                theta = math.pi * i / rings
                for j in range(segments):
                    phi = 2 * math.pi * j / segments
                    points.append(
                        (
                            math.sin(theta) * math.cos(phi),
                            math.sin(theta) * math.sin(phi),
                            math.cos(theta),
                        )
                    )
            counts: list[int] = []
            indices: list[int] = []
            for i in range(rings):
                for j in range(segments):
                    a = i * segments + j
                    b = i * segments + (j + 1) % segments
                    c = (i + 1) * segments + (j + 1) % segments
                    d = (i + 1) * segments + j
                    if i == 0:
                        counts.append(3)
                        indices.extend([a, b, c])
                    elif i == rings - 1:
                        counts.append(3)
                        indices.extend([a, b, c])
                    else:
                        counts.append(4)
                        indices.extend([a, b, c, d])
            return points, counts, indices

        radius = 50.0
        height = 100.0
        if shape == "Cylinder":
            points = []
            for z in (-height / 2, height / 2):
                for j in range(segments):
                    phi = 2 * math.pi * j / segments
                    points.append((radius * math.cos(phi), radius * math.sin(phi), z))
            counts = [4] * segments + [segments, segments]
            indices = []
            for j in range(segments):
                a = j
                b = (j + 1) % segments
                c = segments + (j + 1) % segments
                d = segments + j
                indices.extend([a, b, c, d])
            indices.extend(range(segments))
            indices.extend(range(segments, 2 * segments))
            return points, counts, indices

        points = []
        for j in range(segments):
            phi = 2 * math.pi * j / segments
            points.append((radius * math.cos(phi), radius * math.sin(phi), 0.0))
        points.append((0.0, 0.0, height))
        counts = [3] * segments + [segments]
        indices = []
        for j in range(segments):
            indices.extend([j, (j + 1) % segments, segments])
        indices.extend(range(segments))
        return points, counts, indices
    return [], [], []


def _prim_body(prim: dict[str, Any]) -> list[str]:
    ident = _ident(str(prim.get("name") or prim.get("id") or "prim"))
    kind = prim.get("kind")
    transform = prim.get("transform") or {}
    location = transform.get("location") or [0, 0, 0]
    rotation = transform.get("rotation") or [0, 0, 0]
    scale = transform.get("scale") or [1, 1, 1]
    source = prim.get("source")

    lines: list[str] = []
    api = ""
    if (prim.get("physics") or {}).get("body") == "dynamic":
        api = '(\n        prepend apiSchemas = ["PhysicsRigidBodyAPI"]\n    )'

    if kind == "mesh":
        shape = _shape_of(source)
        points, counts, indices = _mesh_geometry(shape) if shape else ([], [], [])
        lines.append(f'    def Mesh "{ident}"{api}')
        lines.append("    {")
        if source and not shape:
            lines.append(f'        custom string agentviewer:source = "{source}"')
        if shape:
            lines.append(
                "        point3f[] points = ["
                + ", ".join("(" + ", ".join(_fmt(c) for c in p) + ")" for p in points)
                + "]"
            )
            lines.append("        int[] faceVertexCounts = [" + ", ".join(str(c) for c in counts) + "]")
            lines.append("        int[] faceVertexIndices = [" + ", ".join(str(i) for i in indices) + "]")
        else:
            lines.append("        point3f[] points = []")
            lines.append("        int[] faceVertexCounts = []")
            lines.append("        int[] faceVertexIndices = []")
    elif kind in {"points", "pointcloud"}:
        lines.append(f'    def Points "{ident}"')
        lines.append("    {")
        lines.append("        point3f[] points = []")
        if source:
            lines.append(f'        custom string agentviewer:source = "{source}"')
        meta = prim.get("meta") or {}
        if meta.get("crs"):
            lines.append(f'        custom string agentviewer:crs = "{meta["crs"]}"')
        if meta.get("pointCount") is not None:
            lines.append(f"        custom int agentviewer:pointCount = {int(meta['pointCount'])}")
        if meta.get("lod"):
            lods = ", ".join(f'"{item}"' for item in meta["lod"])
            lines.append(f"        custom string[] agentviewer:lod = [{lods}]")
    elif kind == "light":
        lines.append(f'    def PointLight "{ident}"')
        lines.append("    {")
        lines.append("        float inputs:intensity = 3000")
        lines.append("        color3f inputs:color = (1, 1, 1)")
    elif kind == "camera":
        lines.append(f'    def Camera "{ident}"')
        lines.append("    {")
        lines.append("        float focalLength = 50")
        lines.append("        float clippingRange = (10, 100000)")
    else:
        lines.append(f'    def Xform "{ident}"')
        lines.append("    {")
        if source:
            lines.append(f'        custom string agentviewer:source = "{source}"')

    physics = prim.get("physics") or {}
    if physics.get("body") == "dynamic":
        lines.append("        bool physics:rigidBodyEnabled = 1")
        lines.append(f"        float physics:mass = {_fmt(float(physics.get('mass', 1.0)))}")

    lines.append(f"        double3 xformOp:translate = {_vec3(location)}")
    lines.append(f"        double3 xformOp:rotateXYZ = {_vec3(rotation)}")
    lines.append(f"        double3 xformOp:scale = {_vec3(scale)}")
    lines.append('        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:rotateXYZ", "xformOp:scale"]')
    lines.append("    }")
    return lines


def build_usda(project: dict[str, Any]) -> str:
    meta = project.get("meta") or {}
    lines = [
        "#usda 1.0",
        "(",
        '    defaultPrim = "AgentViewer"',
        "    metersPerUnit = 1",
        '    upAxis = "Z"',
        f'    customData = {{ string agentviewerProject = "{meta.get("id", "untitled")}" }}',
        ")",
        "",
        'def Xform "AgentViewer"',
        "{",
    ]
    for prim in (project.get("scene") or {}).get("prims", []):
        lines.extend(_prim_body(prim))
        lines.append("")
    lines.extend(["}", ""])
    return "\n".join(lines)


def validate_usda(text: str) -> list[str]:
    """Structural checks that catch the mistakes a text generator makes."""
    problems: list[str] = []
    if not text.startswith("#usda 1.0"):
        problems.append("missing #usda 1.0 header")
    if text.count("{") != text.count("}"):
        problems.append("unbalanced braces")
    if text.count("(") != text.count(")"):
        problems.append("unbalanced parentheses")
    if text.count("[") != text.count("]"):
        problems.append("unbalanced brackets")
    if 'def Xform "AgentViewer"' not in text:
        problems.append("missing default prim")
    return problems


def export_usd(project: dict[str, Any], output_dir: str) -> dict[str, str]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    usda = build_usda(project)
    manifest = {
        "format": "agentviewer.usd.manifest",
        "version": 1,
        "projectId": (project.get("meta") or {}).get("id"),
        "prims": len((project.get("scene") or {}).get("prims", [])),
        "upAxis": "Z",
        "metersPerUnit": 1,
    }
    usda_path = target / "scene.usda"
    manifest_path = target / "manifest.json"
    usda_path.write_text(usda, encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"usda": str(usda_path), "manifest": str(manifest_path)}
