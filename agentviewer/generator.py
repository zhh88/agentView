"""Chinese requirement description -> project IR.

Two paths:
  1. Optional LLM (OpenAI-compatible), enabled by AGENTVIEWER_LLM_API_KEY /
     AGENTVIEWER_LLM_BASE_URL / AGENTVIEWER_LLM_MODEL.
  2. Deterministic built-in Chinese rules for the demo scenario family
     (slope + ball + gravity + ground). Always available, no network.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.request
from typing import Any

from .ir import IR_VERSION, PROJECT_FORMAT, SCENE_FORMAT, empty_project
from .registry import Registry
from .validate import validate


class GenerationError(RuntimeError):
    pass


def _base_project(description: str) -> dict[str, Any]:
    digest = hashlib.sha1(description.encode("utf-8")).hexdigest()[:8]
    project = empty_project(f"gen-{digest}")
    project["meta"]["name"] = description[:24]
    project["meta"]["description"] = description
    project["meta"]["createdBy"] = "agent"
    return project


def _find_angle(description: str) -> int:
    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:°|度)", description)
    if match:
        return max(5, min(45, int(round(float(match.group(1))))))
    return 20


def _rules(description: str, notes: list[str]) -> dict[str, Any]:
    angle = _find_angle(description)
    notes.append(f"内置中文规则生成，斜坡角度 {angle}°")
    if not re.search(r"球", description):
        notes.append("未检测到“球”，仍按默认小球场景生成")
    if not re.search(r"斜坡|斜面|坡道|坡|滑梯|倾斜", description):
        notes.append("未检测到斜坡关键词，使用默认斜面")
    if not re.search(r"地面|地板|地上|平地", description):
        notes.append("未检测到地面关键词，仍添加默认地面")

    rad = math.radians(angle)
    local_y = 430.0
    ball_y = round(local_y * math.cos(rad), 1)
    surface_z = 200.0 + local_y * math.sin(rad)
    # Keep the initial drop modest: large drops at the editor's ~15 fps tick
    # rate can tunnel through the thin slope plane.
    ball_z = round(surface_z + 50.0 + 60.0, 1)
    project = _base_project(description)
    project["meta"]["generator"] = "rules"
    project["scene"] = {
        "format": SCENE_FORMAT,
        "version": IR_VERSION,
        "upAxis": "Z",
        "prims": [
            {
                "id": "p-ground",
                "name": "Ground",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Plane",
                "transform": {"location": [0, 0, 0], "rotation": [0, 0, 0], "scale": [12, 12, 1]},
            },
            {
                "id": "p-slope",
                "name": "Slope",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Plane",
                "transform": {"location": [0, 0, 200], "rotation": [0, 0, -angle], "scale": [10, 10, 1]},
            },
            {
                "id": "p-ball",
                "name": "Ball",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Sphere",
                "transform": {"location": [0, ball_y, ball_z], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                "physics": {"body": "dynamic", "mass": 1.0},
            },
        ],
    }
    project["graphs"] = [
        {
            "id": "graph-main",
            "name": "场景生成",
            "variables": [],
            "nodes": [
                {"id": "n-start", "type": "event.begin_play", "pos": {"x": 40, "y": 120}, "args": {}},
                {"id": "n-spawn", "type": "scene.spawn_prim", "pos": {"x": 280, "y": 120}, "args": {"prim": "Ball"}},
                {"id": "n-print", "type": "flow.print", "pos": {"x": 540, "y": 120}, "args": {}},
                {
                    "id": "n-msg",
                    "type": "literal.string",
                    "pos": {"x": 280, "y": 260},
                    "args": {"value": "场景已生成：" + description[:40]},
                },
            ],
            "edges": [
                {"id": "e1", "from": {"node": "n-start", "pin": "exec"}, "to": {"node": "n-spawn", "pin": "exec"}},
                {"id": "e2", "from": {"node": "n-spawn", "pin": "exec"}, "to": {"node": "n-print", "pin": "exec"}},
                {"id": "e3", "from": {"node": "n-msg", "pin": "value"}, "to": {"node": "n-print", "pin": "text"}},
            ],
        }
    ]
    project["tests"] = [
        {
            "id": "t-main",
            "name": "球体滚动",
            "steps": [
                {"kind": "assert_scene", "op": "contains", "value": "Ball"},
                {"kind": "assert_motion", "name": "Ball", "min": 50},
                {"kind": "assert_artifact", "name": "screenshot"},
            ],
        }
    ]
    if re.search(r"夜晚|夜景|夜间|黑夜", description):
        preset = "night"
    elif re.search(r"日落|夕阳|黄昏", description):
        preset = "sunset"
    elif re.search(r"摄影棚|棚拍|studio", description, re.I):
        preset = "studio"
    else:
        preset = "outdoor"
    project.setdefault("lighting", {})["preset"] = preset
    color_map = {"红": "red", "蓝": "blue", "绿": "green", "金": "gold", "黄": "gold", "白": "white", "黑": "dark"}
    for keyword, material_preset in color_map.items():
        if keyword in description:
            for prim in project["scene"]["prims"]:
                if prim.get("name") == "Ball":
                    prim["material"] = {"preset": material_preset}
            break
    for keyword, shape in (("方块", "Cube"), ("立方体", "Cube"), ("圆柱", "Cylinder"), ("圆锥", "Cone")):
        if keyword not in description:
            continue
        if any(str(p.get("name", "")).startswith(shape) for p in project["scene"]["prims"]):
            break
        index = sum(1 for p in project["scene"]["prims"] if str(p.get("name", "")).startswith(shape)) + 1
        project["scene"]["prims"].append(
            {
                "id": f"{shape.lower()}{index}",
                "name": f"{shape}{index}",
                "kind": "mesh",
                "source": f"engine:/Engine/BasicShapes/{shape}",
                "transform": {"location": [250, -250, 100], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
            }
        )
        break
    project["flow"] = derive_flow(project, description)
    ensure_camera(project)
    project["graphs"] = [build_stage_graph(project, description)]
    return project


def _split_spans(description: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"[，。；,.;！!？?\n]+", description) if part.strip()]
    return parts or [description]


def _span_for(spans: list[str], keywords: list[str], default: str) -> str:
    for span in spans:
        if any(keyword in span for keyword in keywords):
            return span
    return default


def derive_flow(project: dict[str, Any], description: str = "") -> dict[str, Any]:
    """Build a human-readable stage flow linked to scene/test IR references."""
    prims = project.get("scene", {}).get("prims", []) or []
    description = description or (project.get("meta") or {}).get("description") or ""

    def is_ball(prim: dict) -> bool:
        text = (str(prim.get("source", "")) + " " + str(prim.get("name", ""))).lower()
        return "sphere" in text or "ball" in text or "球" in text

    def is_slope(prim: dict) -> bool:
        text = (str(prim.get("name", "")) + " " + str(prim.get("id", ""))).lower()
        rotation = (prim.get("transform") or {}).get("rotation") or [0, 0, 0]
        tilted = any(abs(float(v)) > 0.01 for v in rotation)
        return "slope" in text or "斜坡" in text or "斜面" in text or "坡" in text or tilted

    def is_ground(prim: dict) -> bool:
        text = (str(prim.get("name", "")) + " " + str(prim.get("id", ""))).lower()
        return "ground" in text or "地面" in text or "地板" in text

    ball = next((p for p in prims if is_ball(p)), None)
    slope = next((p for p in prims if is_slope(p) and p is not ball), None)
    ground = next((p for p in prims if is_ground(p) and p is not ball and p is not slope), None)
    if ground is None:
        ground = next((p for p in prims if p not in (ball, slope) and p.get("kind") == "mesh"), None)
    if slope is None:
        slope = next((p for p in prims if p is not ball and p is not ground), None)
    if ball is None:
        ball = prims[0] if prims else None

    def prim_name(prim: dict | None, fallback: str) -> str:
        return str(prim.get("name") or prim.get("id")) if prim else fallback

    def ref_prim(prim: dict | None, field: str, axis: int, factor: float = 1.0) -> dict[str, Any] | None:
        if not prim:
            return None
        item: dict[str, Any] = {"scope": "scene", "prim": prim.get("id"), "field": field, "axis": axis}
        if factor != 1.0:
            item["factor"] = factor
        return item

    def prim_value(prim: dict | None, field: str, axis: int) -> float:
        if not prim:
            return 0.0
        values = (prim.get("transform") or {}).get(field) or [0, 0, 0]
        try:
            return float(values[axis])
        except (IndexError, TypeError, ValueError):
            return 0.0

    spans = _split_spans(description)
    ball_name = prim_name(ball, "球体")
    slope_name = prim_name(slope, "斜面")
    ground_name = prim_name(ground, "地面")
    ball_scale = prim_value(ball, "scale", 0)
    slope_rot = prim_value(slope, "rotation", 2)
    slope_len = prim_value(slope, "scale", 1) * 100.0
    slope_width = prim_value(slope, "scale", 0) * 100.0
    ground_z = prim_value(ground, "location", 2)
    ball_z = prim_value(ball, "location", 2)

    motion_step = None
    motion_index = -1
    motion_test_id = ""
    for test in project.get("tests", []):
        for index, step in enumerate(test.get("steps", [])):
            if step.get("kind") == "assert_motion":
                motion_step = step
                motion_index = index
                motion_test_id = str(test.get("id") or "t1")
                break
        if motion_step:
            break
    motion_ref = (
        {"scope": "test", "test": motion_test_id, "step": motion_index, "field": "min"} if motion_step else None
    )

    stages = [
        {
            "id": "drop",
            "title": "重力下落",
            "description": _span_for(spans, ["下落", "落下", "掉落", "掉下", "坠落"], "球从高处下落到斜面"),
            "verb": "rigidbody.drop",
            "targets": [ball_name, slope_name],
            "parameters": [
                {"label": "起始高度 Z", "value": round(ball_z, 1), "unit": "cm", "ref": ref_prim(ball, "location", 2)},
                {"label": "球体半径", "value": round(ball_scale * 50.0, 1), "unit": "cm", "ref": ref_prim(ball, "scale", 0, 50.0)},
                {"label": "重力加速度 Z", "value": -980, "unit": "cm/s²", "editable": False},
            ],
            "ir": {"prim": ball_name, "physics.body": (ball or {}).get("physics", {}).get("body", "dynamic")},
        },
        {
            "id": "roll",
            "title": "斜面滚动",
            "description": _span_for(spans, ["滚动", "滚下", "滚", "斜面", "斜坡", "滑下"], "沿斜面滚动"),
            "verb": "rigidbody.roll",
            "targets": [ball_name, slope_name],
            "parameters": [
                {"label": "倾斜角", "value": round(slope_rot, 1), "unit": "°", "ref": ref_prim(slope, "rotation", 2)},
                {"label": "斜坡长度", "value": round(slope_len, 0), "unit": "cm", "ref": ref_prim(slope, "scale", 1, 100.0)},
                {"label": "斜坡宽度", "value": round(slope_width, 0), "unit": "cm", "ref": ref_prim(slope, "scale", 0, 100.0)},
            ],
            "ir": {"prim": slope_name, "rotation.roll": slope_rot, "scale.y": prim_value(slope, "scale", 1)},
        },
        {
            "id": "land",
            "title": "落到地面",
            "description": _span_for(spans, ["地面", "落地", "地板", "地上"], "滚落到地面"),
            "verb": "contact.ground",
            "targets": [ball_name, ground_name],
            "parameters": [
                {"label": "地面高度 Z", "value": round(ground_z, 1), "unit": "cm", "ref": ref_prim(ground, "location", 2)},
                {"label": "落地判定 Z", "value": round(ball_scale * 50.0 + 5.0, 1), "unit": "cm", "editable": False},
            ],
            "ir": {"prim": ground_name, "contact": "dynamic ball on ground"},
        },
        {
            "id": "verify",
            "title": "运动校验与录制",
            "description": _span_for(spans, ["截图", "验证", "视频", "2秒", "两秒"], "录制 30fps 过程并验证球体滚动"),
            "verb": "assert.motion",
            "targets": [ball_name],
            "parameters": [
                {
                    "label": "最小位移",
                    "value": float(motion_step.get("min", 50)) if motion_step else 50,
                    "unit": "units",
                    "ref": motion_ref,
                },
                {"label": "录制帧率", "value": 30, "unit": "fps", "editable": False},
            ],
            "ir": {"test": motion_test_id or "t1", "assert_motion": True},
        },
    ]
    return {"format": "agentviewer.flow", "version": 1, "stages": stages}


def ensure_camera(project: dict[str, Any]) -> dict[str, Any]:
    project.setdefault("lighting", {"preset": "outdoor"})
    project.setdefault("postprocess", {"bloom": 0.0, "dof": False, "focalDistance": 600, "fstop": 2.8})
    camera = project.get("camera")
    if isinstance(camera, dict) and camera.get("mode"):
        return camera
    prims = project.get("scene", {}).get("prims", []) or []
    ball = next((p for p in prims if (p.get("physics") or {}).get("body") == "dynamic"), None)
    if ball is None:
        ball = next(
            (p for p in prims if "sphere" in str(p.get("source", "")).lower() or "球" in str(p.get("name", ""))),
            prims[0] if prims else None,
        )
    camera = {
        "mode": "follow",
        "target": str(ball.get("name") or ball.get("id")) if ball else "",
        "fov": 60,
    }
    project["camera"] = camera
    return camera


def _template_scene(template: str, description: str) -> dict[str, Any]:
    project = _base_project(description)
    project["meta"]["template"] = template
    project["meta"]["generator"] = f"template:{template}"
    prims: list[dict[str, Any]] = [
        {
            "id": "p-ground",
            "name": "Ground",
            "kind": "mesh",
            "source": "engine:/Engine/BasicShapes/Plane",
            "transform": {"location": [0, 0, 0], "rotation": [0, 0, 0], "scale": [12, 12, 1]},
        }
    ]
    if template == "domino":
        project["meta"]["name"] = "多米诺骨牌"
        for index in range(8):
            prims.append(
                {
                    "id": f"domino-{index + 1}",
                    "name": f"Domino{index + 1}",
                    "kind": "mesh",
                    "source": "engine:/Engine/BasicShapes/Cube",
                    "transform": {
                        "location": [-350 + index * 110, 0, 100],
                        "rotation": [0, 0, 0],
                        "scale": [0.3, 1.2, 2.0],
                    },
                    "physics": {"body": "dynamic", "mass": 2.0},
                    "material": {"preset": "wood"},
                }
            )
        prims.append(
            {
                "id": "p-ball",
                "name": "Ball",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Sphere",
                "transform": {"location": [-430, 0, 330], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                "physics": {"body": "dynamic", "mass": 4.0, "initialVelocity": [200, 0, 0]},
                "material": {"preset": "red"},
            }
        )
        steps = [
            {"kind": "assert_motion", "name": "Ball", "min": 20},
            {"kind": "assert_artifact", "name": "screenshot"},
        ]
    elif template == "track":
        project["meta"]["name"] = "轨道滑球"
        project["meta"]["duration"] = 2.5
        prims.append(
            {
                "id": "ramp-1",
                "name": "Ramp1",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Cube",
                "transform": {"location": [0, 0, 300], "rotation": [0, 0, -20], "scale": [2, 6, 0.2]},
                "material": {"preset": "gold"},
            }
        )
        prims.append(
            {
                "id": "ramp-2",
                "name": "Ramp2",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Cube",
                "transform": {"location": [0, -500, 150], "rotation": [0, 0, -12], "scale": [2, 5, 0.2]},
                "material": {"preset": "gold"},
            }
        )
        prims.append(
            {
                "id": "p-ball",
                "name": "Ball",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Sphere",
                "transform": {"location": [0, 263, 495], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                "physics": {"body": "dynamic", "mass": 1.0, "friction": 0.5, "restitution": 0.3},
                "material": {"preset": "red"},
            }
        )
        steps = [
            {"kind": "assert_motion", "name": "Ball", "min": 20},
            {"kind": "assert_artifact", "name": "screenshot"},
        ]
    elif template == "pendulum":
        project["meta"]["name"] = "摆锤"
        prims.append(
            {
                "id": "anchor",
                "name": "Anchor",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Cube",
                "transform": {"location": [0, 0, 650], "rotation": [0, 0, 0], "scale": [0.8, 0.8, 0.4]},
                "material": {"preset": "blue"},
            }
        )
        prims.append(
            {
                "id": "p-ball",
                "name": "Ball",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Sphere",
                "transform": {"location": [280, 0, 380], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                "physics": {"body": "dynamic", "mass": 2.0, "friction": 0.2, "restitution": 0.1},
                "material": {"preset": "gold"},
            }
        )
        prims.append(
            {
                "id": "support",
                "name": "Support",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Cube",
                "transform": {"location": [0, 0, 710], "rotation": [0, 0, 0], "scale": [4, 0.6, 0.2]},
                "material": {"preset": "dark"},
                "visualOnly": True,
            }
        )
        prims.append(
            {
                "id": "rope",
                "name": "Rope",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Cylinder",
                "transform": {"location": [140, 0, 515], "rotation": [0, 0, 0], "scale": [0.08, 0.08, 3.9]},
                "material": {"preset": "white"},
                "visualOnly": True,
                "follow": {"type": "rope", "from": "Anchor", "to": "Ball"},
            }
        )
        project["constraints"] = [
            {"type": "pendulum", "actor1": "Anchor", "actor2": "Ball", "location": [0, 0, 650], "swingLimit": 70}
        ]
        steps = [
            {"kind": "assert_motion", "name": "Ball", "min": 20},
            {"kind": "assert_artifact", "name": "screenshot"},
        ]
    else:
        project["meta"]["name"] = "碰撞堆叠"
        for index in range(3):
            prims.append(
                {
                    "id": f"box-{index + 1}",
                    "name": f"Box{index + 1}",
                    "kind": "mesh",
                    "source": "engine:/Engine/BasicShapes/Cube",
                    "transform": {"location": [index * 6, 0, 70 + index * 140], "rotation": [0, 0, 0], "scale": [0.4, 1.0, 1.4]},
                    "physics": {"body": "dynamic", "mass": 0.8},
                    "material": {"preset": "blue" if index % 2 == 0 else "gold"},
                }
            )
        prims.append(
            {
                "id": "p-ball",
                "name": "Ball",
                "kind": "mesh",
                "source": "engine:/Engine/BasicShapes/Sphere",
                "transform": {"location": [-320, 0, 55], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                "physics": {"body": "dynamic", "mass": 5.0, "friction": 0.2, "restitution": 0.2, "initialVelocity": [550, 0, 0]},
                "material": {"preset": "red"},
            }
        )
        steps = [
            {"kind": "assert_motion", "name": "Ball", "min": 20},
            {"kind": "assert_artifact", "name": "screenshot"},
        ]
    project["scene"] = {"format": SCENE_FORMAT, "version": IR_VERSION, "upAxis": "Z", "prims": prims}
    project["tests"] = [{"id": "t1", "name": project["meta"]["name"], "steps": steps}]
    project["camera"] = {"mode": "fixed", "fov": 60}
    project["lighting"] = {"preset": "outdoor"}
    project["postprocess"] = {"bloom": 0.0, "dof": False, "focalDistance": 600, "fstop": 2.8}
    project["flow"] = derive_flow(project, description)
    if template == "domino":
        project["meta"]["duration"] = 3.0
        project["flow"]["stages"] = [
            {"id": "drop", "title": "小球下落", "description": "小球落向第一块骨牌", "verb": "rigidbody.drop", "targets": ["Ball", "Domino1"], "parameters": [], "ir": {"prim": "Ball"}},
            {"id": "impact", "title": "撞击骨牌", "description": "小球撞倒 Domino1", "verb": "collision.impact", "targets": ["Ball", "Domino1"], "parameters": [], "ir": {"contact": "Ball -> Domino1"}},
            {"id": "chain", "title": "骨牌连锁", "description": "骨牌依次向前倒下", "verb": "rigidbody.chain", "targets": ["Domino1", "Domino8"], "parameters": [], "ir": {"dominoes": 8}},
            {"id": "verify", "title": "运动校验与录制", "description": "录制并校验运动", "verb": "assert.motion", "targets": ["Ball"], "parameters": [], "ir": {"assert_motion": "Ball"}},
        ]
        project["graphs"] = [build_stage_graph(project, description)]
    if template == "stack":
        project["meta"]["duration"] = 2.5
        project["flow"]["stages"] = [
            {"id": "drop", "title": "小球下落", "description": "小球落到堆叠方块边缘", "verb": "rigidbody.drop", "targets": ["Ball", "Box3"], "parameters": [], "ir": {"prim": "Ball"}},
            {"id": "impact", "title": "撞击方块", "description": "方块被撞倒并相互碰撞", "verb": "collision.impact", "targets": ["Ball", "Box3"], "parameters": [], "ir": {"contact": "Ball -> Box3"}},
            {"id": "settle", "title": "方块散落", "description": "方块滚动落地后静止", "verb": "rigidbody.settle", "targets": ["Box1", "Box3"], "parameters": [], "ir": {"blocks": 3}},
            {"id": "verify", "title": "运动校验与录制", "description": "录制并校验运动", "verb": "assert.motion", "targets": ["Ball"], "parameters": [], "ir": {"assert_motion": "Ball"}},
        ]
        project["graphs"] = [build_stage_graph(project, description)]
    if template == "pendulum":
        project["meta"]["duration"] = 6.0
        project["camera"] = {
            "mode": "fixed",
            "location": [0, -800, 480],
            "rotation": [0, 90, 0],
            "fov": 65,
        }
        project["flow"]["stages"] = [
            {"id": "drop", "title": "释放摆球", "description": "摆球在锚点约束下释放", "verb": "rigidbody.release", "targets": ["Ball", "Anchor"], "parameters": [], "ir": {"constraint": "Anchor-Ball"}},
            {"id": "swing", "title": "约束摆动", "description": "摆球绕锚点做摆动", "verb": "constraint.pendulum", "targets": ["Anchor", "Ball"], "parameters": [], "ir": {"swingLimit": 70}},
            {"id": "verify", "title": "运动校验与录制", "description": "录制并校验运动", "verb": "assert.motion", "targets": ["Ball"], "parameters": [], "ir": {"assert_motion": "Ball"}},
        ]
        project["graphs"] = [build_stage_graph(project, description)]
    if template == "track":
        project["flow"]["stages"] = [
            {"id": "drop", "title": "进入轨道", "description": "小球从 Ramp1 高端释放", "verb": "rigidbody.drop", "targets": ["Ball", "Ramp1"], "parameters": [], "ir": {"prim": "Ball"}},
            {"id": "ramp1", "title": "第一段滑行", "description": "小球沿 Ramp1 向下滚动", "verb": "rigidbody.roll", "targets": ["Ball", "Ramp1"], "parameters": [], "ir": {"ramp": "Ramp1"}},
            {"id": "ramp2", "title": "第二段滑行", "description": "小球进入 Ramp2 继续滚下", "verb": "rigidbody.roll", "targets": ["Ball", "Ramp2"], "parameters": [], "ir": {"ramp": "Ramp2"}},
            {"id": "land", "title": "落到地面", "description": "小球落到地面并停止", "verb": "contact.ground", "targets": ["Ball", "Ground"], "parameters": [], "ir": {"contact": "Ball -> Ground"}},
            {"id": "verify", "title": "运动校验与录制", "description": "录制并校验运动", "verb": "assert.motion", "targets": ["Ball"], "parameters": [], "ir": {"assert_motion": "Ball"}},
        ]
        project["graphs"] = [build_stage_graph(project, description)]
    project["graphs"] = [build_stage_graph(project, description)]
    return project


def build_stage_graph(project: dict[str, Any], description: str = "") -> dict[str, Any]:
    """Build the executable/readable node graph: scene objects + verb actions."""
    prims = project.get("scene", {}).get("prims", []) or []
    flow = project.get("flow") or derive_flow(project, description)
    stages = flow.get("stages") or []

    def prim_text(prim: dict) -> str:
        return (str(prim.get("source", "")) + " " + str(prim.get("name", "")) + " " + str(prim.get("id", ""))).lower()

    ball = next((p for p in prims if (p.get("physics") or {}).get("body") == "dynamic"), None)
    if ball is None:
        ball = next((p for p in prims if "sphere" in prim_text(p) or "球" in prim_text(p) or "ball" in prim_text(p)), None)
    if ball is None and prims:
        ball = prims[0]
    prim_names = {str(p.get("name") or p.get("id")) for p in prims}

    def role_of(prim: dict) -> str:
        text = prim_text(prim)
        if "sphere" in text or "球" in text or "ball" in text:
            return "球体"
        if "slope" in text or "斜坡" in text or "斜面" in text or "坡" in text:
            return "斜面"
        if "ground" in text or "地面" in text or "地板" in text:
            return "地面"
        if prim.get("kind") == "light" or "light" in text:
            return "灯光"
        if prim.get("kind") == "camera" or "camera" in text:
            return "相机"
        return "物体"

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    nodes.append({"id": "n-start", "type": "event.begin_play", "pos": {"x": 40, "y": 140}, "args": {}})
    exec_chain = ["n-start"]
    if ball is not None:
        ball_name = str(ball.get("name") or ball.get("id"))
        nodes.append(
            {"id": "n-spawn", "type": "scene.spawn_prim", "pos": {"x": 250, "y": 140}, "args": {"prim": ball_name}}
        )
        exec_chain.append("n-spawn")

    action_nodes: list[tuple[str, list[str]]] = []
    for index, stage in enumerate(stages):
        targets = [str(t) for t in (stage.get("targets") or []) if str(t) in prim_names]
        ir_text = " · ".join(f"{k}={v}" for k, v in (stage.get("ir") or {}).items())
        node_id = f"n-act{index + 1}"
        nodes.append(
            {
                "id": node_id,
                "type": "action.verb",
                "pos": {"x": 470 + index * 240, "y": 140},
                "args": {
                    "verb": stage.get("verb", ""),
                    "label": stage.get("title", ""),
                    "description": stage.get("description", ""),
                    "prim": targets[0] if targets else "",
                    "other": targets[1] if len(targets) > 1 else "",
                    "ir": ir_text,
                },
            }
        )
        action_nodes.append((node_id, targets))
    assertion_ids: list[str] = []
    for test in project.get("tests", []):
        for step in test.get("steps", []):
            kind = step.get("kind")
            node_type = {"assert_motion": "assert.motion", "assert_artifact": "assert.artifact"}.get(str(kind))
            if node_type is None:
                continue
            args: dict[str, Any] = {}
            if node_type == "assert.motion":
                args = {"name": step.get("name", ""), "min": step.get("min", 20)}
            else:
                args = {"name": step.get("name", "screenshot")}
            node_id = f"n-{node_type.replace('.', '-')}"
            if node_id in assertion_ids:
                continue
            assertion_ids.append(node_id)
            nodes.append(
                {
                    "id": node_id,
                    "type": node_type,
                    "pos": {"x": 470 + (len(action_nodes) + len(assertion_ids) - 1) * 240, "y": 140},
                    "args": args,
                }
            )
    chain = exec_chain + [node_id for node_id, _ in action_nodes] + assertion_ids
    for index in range(len(chain) - 1):
        edges.append(
            {
                "id": f"e-exec{index + 1}",
                "from": {"node": chain[index], "pin": "exec"},
                "to": {"node": chain[index + 1], "pin": "exec"},
            }
        )

    object_nodes: dict[str, str] = {}
    for index, prim in enumerate(prims):
        if prim.get("visualOnly") or prim.get("hideInGraph"):
            continue
        name = str(prim.get("name") or prim.get("id"))
        node_id = f"obj-{index + 1}"
        nodes.append(
            {
                "id": node_id,
                "type": "scene.object",
                "pos": {"x": 260 + (index % 4) * 250, "y": 400 + (index // 4) * 360},
                "args": {"prim": name, "role": role_of(prim)},
            }
        )
        object_nodes[name] = node_id
    camera = ensure_camera(project)
    nodes.append(
        {
            "id": "n-camera",
            "type": "scene.camera",
            "pos": {"x": 40, "y": 380},
            "args": {
                "mode": camera.get("mode", "follow"),
                "target": camera.get("target", ""),
                "fov": camera.get("fov", 60),
                "offsetX": (camera.get("offset") or [0, 0, 0])[0],
                "offsetY": (camera.get("offset") or [0, 0, 0])[1],
                "offsetZ": (camera.get("offset") or [0, 0, 0])[2],
            },
        }
    )
    edge_index = 0
    for action_id, targets in action_nodes:
        if targets and targets[0] in object_nodes:
            edge_index += 1
            edges.append(
                {
                    "id": f"e-data{edge_index}",
                    "from": {"node": object_nodes[targets[0]], "pin": "prim"},
                    "to": {"node": action_id, "pin": "prim"},
                }
            )
    return {"id": "graph-main", "name": "场景生成", "variables": [], "nodes": nodes, "edges": edges}


def _http_json(url: str, payload: dict | None = None, headers: dict | None = None, timeout: float = 5.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url, data=data, headers=headers or {}, method="POST" if payload is not None else "GET"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def detect_llm() -> dict[str, Any] | None:
    """Prefer explicit OpenAI-compatible env config, else local Ollama if running."""
    key = os.environ.get("AGENTVIEWER_LLM_API_KEY")
    if key:
        return {
            "provider": "openai-compatible",
            "base_url": os.environ.get("AGENTVIEWER_LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"),
            "api_key": key,
            "model": os.environ.get("AGENTVIEWER_LLM_MODEL", "deepseek-chat"),
        }
    try:
        tags = _http_json("http://127.0.0.1:11434/api/tags", timeout=2.0)
        names = [m.get("name") for m in tags.get("models", []) if m.get("name")]
        if names:
            model = os.environ.get("AGENTVIEWER_OLLAMA_MODEL") or ("qwen3:14b" if "qwen3:14b" in names else names[0])
            return {
                "provider": "ollama",
                "base_url": "http://127.0.0.1:11434",
                "api_key": "ollama",
                "model": model,
            }
    except Exception:
        pass
    return None


def llm_status() -> dict[str, Any]:
    config = detect_llm()
    if not config:
        return {"available": False, "provider": None, "model": None}
    return {"available": True, "provider": config["provider"], "model": config["model"]}


def _sanitize_llm_scene(project: dict[str, Any], description: str) -> None:
    """Normalize LLM-produced scene scale and make drop-to-slope geometry sensible."""
    prims = project.get("scene", {}).get("prims", []) or []
    ball = None
    slope = None
    for prim in prims:
        src = str(prim.get("source", "")).lower()
        transform = prim.setdefault("transform", {})
        location = list(transform.get("location") or [0, 0, 0])
        rotation = list(transform.get("rotation") or [0, 0, 0])
        scale = list(transform.get("scale") or [1, 1, 1])
        try:
            fscale = [float(v) for v in scale]
        except (TypeError, ValueError):
            fscale = [1.0, 1.0, 1.0]
        if "sphere" in src:
            max_value = max(abs(v) for v in fscale) or 1.0
            if max_value > 2.0:
                fscale = [v / max_value for v in fscale]
            if max(abs(v) for v in fscale) < 0.3:
                fscale = [0.3, 0.3, 0.3]
        elif "plane" in src:
            fscale = [
                min(max(fscale[0], 1.0), 12.0),
                min(max(fscale[1], 1.0), 12.0),
                min(max(fscale[2], 0.1), 2.0),
            ]
        elif "cube" in src or "cylinder" in src or "cone" in src:
            fscale = [min(max(v, 0.2), 6.0) for v in fscale]
        transform["location"] = [float(v) for v in location]
        transform["rotation"] = [float(v) for v in rotation]
        transform["scale"] = fscale
        roll = float(rotation[2] or 0.0) if len(rotation) > 2 else 0.0
        if "sphere" in src and (prim.get("physics") or {}).get("body") == "dynamic" and ball is None:
            ball = prim
        if "plane" in src and abs(roll) > 1.0 and slope is None:
            slope = prim
    if slope is None:
        for prim in prims:
            rotation = (prim.get("transform") or {}).get("rotation") or [0, 0, 0]
            if abs(float(rotation[2] or 0.0)) > 1.0 and prim is not ball:
                slope = prim
                break
    if ball is not None and slope is not None and re.search(r"空中|下落|掉落|落到|斜面|斜坡|滚动|滑下", description):
        slope_t = slope["transform"]
        rotation = slope_t.get("rotation") or [0, 0, 0]
        roll = float(rotation[2] or 0.0)
        angle = abs(math.radians(roll))
        half_length = float(slope_t["scale"][1]) * 50.0
        vertical = half_length * math.sin(angle)
        low_z = float(slope_t["location"][2]) - vertical
        if low_z < 80.0:
            slope_t["location"][2] = float(slope_t["location"][2]) + (80.0 - low_z)
        direction = 1.0 if roll < 0 else -1.0
        local_y = direction * half_length * 0.65
        surface_z = float(slope_t["location"][2]) + abs(local_y) * math.sin(angle)
        ball_t = ball["transform"]
        ball_t["location"] = [
            float(slope_t["location"][0]),
            float(slope_t["location"][1]) + local_y * math.cos(angle),
            surface_z + 50.0 + 200.0,
        ]
    camera = project.get("camera")
    if isinstance(camera, dict) and ball is not None:
        names = {str(p.get("name") or p.get("id")) for p in prims}
        if str(camera.get("target") or "") not in names:
            camera["target"] = str(ball.get("name") or ball.get("id"))
        camera.setdefault("fov", 60)


def _llm_prompt(description: str) -> str:
    return (
        "你是 agentViewer 的场景生成器。把用户的中文需求转换成项目 IR JSON，只返回 JSON，不要解释。\n"
        "格式：agentviewer.project v1，含 meta/scene/graphs/tests。\n"
        "meta: {id:'gen-xxxx', name:中文短名, description:原文, createdBy:'agent'}。\n"
        "scene: {format:'agentviewer.scene', version:1, upAxis:'Z', prims:[...]}；\n"
        "prim: {id,name,kind:'mesh'|'light'|'camera'|'empty', source 如 engine:/Engine/BasicShapes/Plane|Cube|Sphere, "
        "transform:{location:[x,y,z],rotation:[pitch,yaw,roll],scale:[x,y,z]}, physics:{body:'dynamic',mass:1}}。\n"
        "坐标单位厘米、Z 向上；默认重力 -980。斜坡用 Plane 旋转实现：rotation=[0,0,-角度] 绕 X 轴倾斜，"
        "把球放在斜坡高端表面上方约 50-80cm 处（避免穿透），动态球需要 physics.body='dynamic'。\n"
        "节点可用：event.begin_play, event.tick, var.get(args.name), var.set(args.name), literal.float(args.value), "
        "literal.bool(args.value), literal.string(args.value), math.add/subtract/multiply/divide, compare.greater, "
        "flow.print, flow.branch, scene.spawn_prim(args.prim), scene.set_transform(args.prim,location,rotation,scale)；"
        "edges: {id, from:{node,pin}, to:{node,pin}}。\n"
        "tests 步骤：assert_scene{op:'contains',value}, assert_trace{op:'contains',value}, "
        "assert_motion{name,min}, assert_artifact{name:'screenshot'}。\n"
        "要求：至少包含地面、斜面、动态球；BeginPlay → spawn_prim → print；测试包含 assert_motion 与 assert_artifact。\n"
        "示例（简化）：{\"format\":\"agentviewer.project\",\"version\":1,\"meta\":{\"id\":\"gen-1\",\"name\":\"示例\",\"description\":\"...\",\"createdBy\":\"agent\"},"
        "\"scene\":{\"format\":\"agentviewer.scene\",\"version\":1,\"upAxis\":\"Z\",\"prims\":[{\"id\":\"ground\",\"name\":\"Ground\",\"kind\":\"mesh\","
        "\"source\":\"engine:/Engine/BasicShapes/Plane\",\"transform\":{\"location\":[0,0,0],\"rotation\":[0,0,0],\"scale\":[12,12,1]}}]},"
        "\"graphs\":[{\"id\":\"graph-main\",\"name\":\"场景生成\",\"variables\":[],\"nodes\":[{\"id\":\"n1\",\"type\":\"event.begin_play\",\"args\":{}}],"
        "\"edges\":[]}],\"tests\":[{\"id\":\"t1\",\"name\":\"测试\",\"steps\":[{\"kind\":\"assert_artifact\",\"name\":\"screenshot\"}]}]}。\n"
        "注意：graphs 必须是数组；node 用 type 字段；边引脚用 exec/prim/value/text 等真实引脚名；"
        "scene.set_transform 的 location/rotation/scale 必须是 \"x,y,z\" 字符串。\n"
        "可选丰富内容：prim.material={\"preset\":\"default|red|blue|green|gold|white|dark|wood\"}；"
        "prim.kind='light' 可带 light={\"intensity\":8000,\"color\":[1,0.9,0.8],\"radius\":1200}；"
        "project.lighting={\"preset\":\"outdoor|studio|sunset|night\"}；"
        "project.camera.shots=[{\"at\":0,\"mode\":\"fixed\",\"fov\":70}]。\n"
        "用户需求：" + description
    )


def _normalize_llm(project: dict[str, Any], description: str) -> dict[str, Any]:
    """Repair common LLM deviations from the IR schema."""
    digest = hashlib.sha1(description.encode("utf-8")).hexdigest()[:8]
    meta = project.setdefault("meta", {})
    meta["id"] = f"gen-{digest}"
    meta["description"] = description
    meta.setdefault("name", description[:24])
    meta["createdBy"] = "agent"
    meta["generator"] = "llm"
    project["format"] = PROJECT_FORMAT
    project["version"] = IR_VERSION
    scene = project.get("scene")
    if not isinstance(scene, dict):
        scene = {"format": SCENE_FORMAT, "version": IR_VERSION, "upAxis": "Z", "prims": []}
    prims = scene.get("prims")
    if isinstance(prims, dict):
        prims = list(prims.values())
    scene["format"] = SCENE_FORMAT
    scene["version"] = IR_VERSION
    scene.setdefault("upAxis", "Z")
    scene["prims"] = [p for p in (prims or []) if isinstance(p, dict)]
    prim_by_key: dict[str, str] = {}
    dynamic_names: list[str] = []
    for prim_index, prim in enumerate(scene["prims"]):
        prim.setdefault("id", f"p{prim_index + 1}")
        prim.setdefault("name", str(prim["id"]))
        prim.setdefault("kind", "mesh")
        if prim.get("kind") == "mesh" and not prim.get("source"):
            prim["source"] = "engine:/Engine/BasicShapes/Sphere"
        prim.setdefault("transform", {"location": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]})
        prim_by_key[str(prim["id"])] = str(prim["name"])
        prim_by_key[str(prim["name"])] = str(prim["name"])
        if (prim.get("physics") or {}).get("body") == "dynamic":
            dynamic_names.append(str(prim["name"]))
    project["scene"] = scene

    graphs = project.get("graphs")
    if isinstance(graphs, dict):
        graphs = [graphs] if "nodes" in graphs else [v for v in graphs.values() if isinstance(v, dict)]
    if not isinstance(graphs, list):
        graphs = []
    normalized_graphs = []
    for index, graph in enumerate(graphs):
        if not isinstance(graph, dict):
            continue
        nodes = graph.get("nodes")
        if isinstance(nodes, dict):
            nodes = list(nodes.values())
        node_types: dict[str, str] = {}
        out_nodes = []
        for node_index, node in enumerate(nodes or []):
            if not isinstance(node, dict):
                continue
            node_type = node.get("type") or node.get("kind") or node.get("node_type")
            args = dict(node.get("args") or {})
            if node_type == "flow.print" and "text" not in args and "value" in args:
                args["text"] = args.pop("value")
            if node_type == "scene.set_transform":
                for key in ("location", "rotation", "scale"):
                    if isinstance(args.get(key), (list, tuple)):
                        args[key] = ",".join(str(v) for v in args[key])
            node_id = str(node.get("id") or f"n{node_index + 1}")
            out_nodes.append(
                {
                    "id": node_id,
                    "type": node_type,
                    "pos": node.get("pos") or {"x": 80 + (node_index % 4) * 240, "y": 80 + (node_index // 4) * 160},
                    "args": args,
                }
            )
            node_types[node_id] = node_type
        edges = graph.get("edges")
        if isinstance(edges, dict):
            edges = list(edges.values())
        out_edges = []
        for edge_index, edge in enumerate(edges or []):
            if not isinstance(edge, dict):
                continue
            src = dict(edge.get("from") or {})
            dst = dict(edge.get("to") or {})
            src_pin = src.get("pin") or "exec"
            dst_pin = dst.get("pin") or "exec"
            if src_pin in {"output", "output_exec", "out"}:
                src_pin = "exec"
            if dst_pin in {"input", "input_exec", "in"}:
                dst_pin = "exec"
            if node_types.get(dst.get("node")) == "flow.print" and dst_pin in {"value", "text_input", "string"}:
                dst_pin = "text"
            out_edges.append(
                {
                    "id": str(edge.get("id") or f"e{edge_index + 1}"),
                    "from": {"node": src.get("node"), "pin": src_pin},
                    "to": {"node": dst.get("node"), "pin": dst_pin},
                }
            )
        normalized_graphs.append(
            {
                "id": graph.get("id") or f"graph-{index + 1}",
                "name": graph.get("name") or "场景生成",
                "variables": graph.get("variables") or [],
                "nodes": out_nodes,
                "edges": out_edges,
            }
        )
    project["graphs"] = normalized_graphs
    tests = project.get("tests")
    if isinstance(tests, dict):
        tests = [tests] if "steps" in tests else [v for v in tests.values() if isinstance(v, dict)]
    if not isinstance(tests, list):
        tests = []
    normalized_tests = []
    for index, test in enumerate(tests):
        if not isinstance(test, dict):
            continue
        steps = test.get("steps")
        if isinstance(steps, dict):
            steps = list(steps.values())
        out_steps = []
        for step in steps or []:
            if not isinstance(step, dict):
                continue
            kind = step.get("kind") or step.get("type")
            out = {"kind": kind}
            for key in ("name", "op", "value", "min", "baseline", "tolerance"):
                if key in step:
                    out[key] = step[key]
            if kind == "assert_artifact":
                out.setdefault("name", "screenshot")
            if kind == "assert_motion":
                out.setdefault("min", 50)
            out_steps.append(out)
        normalized_tests.append(
            {"id": test.get("id") or f"t{index + 1}", "name": test.get("name") or "测试", "steps": out_steps}
        )
    for graph in normalized_graphs:
        for node in graph.get("nodes", []):
            if node.get("type") in {"scene.spawn_prim", "scene.set_transform"}:
                args = node.setdefault("args", {})
                key = str(args.get("prim"))
                if key in prim_by_key:
                    args["prim"] = prim_by_key[key]
        incoming = {(edge["to"]["node"], edge["to"]["pin"]) for edge in graph.get("edges", [])}
        extra_nodes = []
        for node in list(graph.get("nodes", [])):
            if node.get("type") == "flow.print" and (node["id"], "text") not in incoming:
                literal_id = f"lit_{node['id']}"
                extra_nodes.append(
                    {
                        "id": literal_id,
                        "type": "literal.string",
                        "pos": {
                            "x": max(0, (node.get("pos") or {}).get("x", 80) - 240),
                            "y": (node.get("pos") or {}).get("y", 80) + 140,
                        },
                        "args": {"value": description[:40]},
                    }
                )
                graph.setdefault("edges", []).append(
                    {
                        "id": f"e_{literal_id}",
                        "from": {"node": literal_id, "pin": "value"},
                        "to": {"node": node["id"], "pin": "text"},
                    }
                )
        if extra_nodes:
            graph.setdefault("nodes", []).extend(extra_nodes)
    for test in normalized_tests:
        for step in test.get("steps", []):
            if step.get("kind") == "assert_motion":
                target = str(step.get("name"))
                step["name"] = prim_by_key.get(target, dynamic_names[0] if dynamic_names else target)
                try:
                    step["min"] = max(float(step.get("min", 50)), 20.0)
                except (TypeError, ValueError):
                    step["min"] = 50
            if step.get("kind") == "assert_scene" and step.get("op") == "contains":
                key = str(step.get("value"))
                if key in prim_by_key:
                    step["value"] = prim_by_key[key]
    if dynamic_names:
        if not normalized_tests:
            normalized_tests.append(
                {
                    "id": "t-llm",
                    "name": "运动校验",
                    "steps": [
                        {"kind": "assert_scene", "op": "contains", "value": dynamic_names[0]},
                        {"kind": "assert_motion", "name": dynamic_names[0], "min": 50},
                    ],
                }
            )
        elif not any(
            step.get("kind") == "assert_motion"
            for test in normalized_tests
            for step in test.get("steps", [])
        ):
            normalized_tests[0]["steps"].append({"kind": "assert_motion", "name": dynamic_names[0], "min": 50})
    if normalized_tests and not any(
        step.get("kind") == "assert_artifact" for test in normalized_tests for step in test.get("steps", [])
    ):
        normalized_tests[0]["steps"].append({"kind": "assert_artifact", "name": "screenshot"})
    project["tests"] = normalized_tests
    _sanitize_llm_scene(project, description)
    lighting = project.get("lighting") if isinstance(project.get("lighting"), dict) else {}
    lighting_preset = str(lighting.get("preset") or "outdoor").lower()
    if lighting_preset not in {"outdoor", "studio", "sunset", "night"}:
        lighting_preset = "outdoor"
    project["lighting"] = {"preset": lighting_preset}
    project["flow"] = derive_flow(project, description)
    ensure_camera(project)
    project["graphs"] = [build_stage_graph(project, description)]
    return project


def _llm_generate(description: str, config: dict[str, Any]) -> dict[str, Any]:
    messages = [
        {"role": "system", "content": "只输出合法 JSON。"},
        {"role": "user", "content": _llm_prompt(description)},
    ]
    if config["provider"] == "ollama":
        payload = {
            "model": config["model"],
            "messages": messages,
            "stream": False,
            "format": "json",
            "think": False,
            "options": {"temperature": 0.1},
        }
        response = _http_json(
            config["base_url"] + "/api/chat",
            payload=payload,
            headers={"Content-Type": "application/json"},
            timeout=240.0,
        )
        content = response["message"]["content"]
    else:
        payload = {
            "model": config["model"],
            "messages": messages,
            "temperature": 0.1,
            "stream": False,
        }
        response = _http_json(
            config["base_url"] + "/chat/completions",
            payload=payload,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + config["api_key"]},
            timeout=240.0,
        )
        content = response["choices"][0]["message"]["content"]
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content)
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        raise GenerationError("LLM 未返回 JSON")
    project = _normalize_llm(json.loads(content[start:end + 1]), description)
    errors = [d for d in validate(project, Registry.load()) if d.get("severity") == "error"]
    if errors:
        raise GenerationError("LLM 生成的 IR 校验失败：" + errors[0].get("message", ""))
    return project


def generate_project(
    description: str,
    template: str | None = None,
    planner: str = "auto",
) -> tuple[dict[str, Any], dict[str, Any]]:
    description = (description or "").strip()
    template_name = str(template or "").strip().lower()
    planner_name = str(planner or "auto").strip().lower()
    if template_name in ("domino", "stack", "track", "pendulum"):
        if not description:
            description = (
                "多米诺骨牌被小球撞倒"
                if template_name == "domino"
                else ("轨道滑球" if template_name == "track" else ("摆锤摆动" if template_name == "pendulum" else "小球落到堆叠方块上"))
            )
        project = _template_scene(template_name, description)
        errors = [d for d in validate(project, Registry.load()) if d.get("severity") == "error"]
        if errors:
            raise GenerationError("模板 IR 校验失败：" + errors[0].get("message", ""))
        return project, {"generator": f"template:{template_name}", "notes": [f"内置场景模板：{template_name}"]}
    if not description:
        raise GenerationError("需求描述不能为空")
    notes: list[str] = []
    project = None
    generator = "rules"
    config = detect_llm() if planner_name != "rules" else None
    if config:
        try:
            project = _llm_generate(description, config)
            generator = "llm"
            notes.append(f"LLM 解析（{config['provider']}:{config['model']}）")
        except Exception as exc:
            notes.append(f"LLM 解析失败，回退内置规则：{exc}")
    if project is None:
        project = _rules(description, notes)
        if planner_name == "rules":
            notes.append("planner=rules：跳过 LLM（由调用方 Agent 负责意图理解）")
    errors = [d for d in validate(project, Registry.load()) if d.get("severity") == "error"]
    if errors:
        raise GenerationError("生成的 IR 校验失败：" + errors[0].get("message", ""))
    return project, {"generator": generator, "notes": notes}
