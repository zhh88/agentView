"""In-engine bridge (runs inside Unreal Engine via -ExecutePythonScript).

Reads AGENTVIEWER_REQUEST, applies the scene to the current level, executes the
graph IR through the shared executor, runs the project tests, writes a report,
and quits the editor.

Kept import-light and defensive: a missing report is worse than a partial one,
so every failure path still writes a report with a diagnostic.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import traceback


def _write_report(path: str, report: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _keep_editor_open(request: dict | None) -> bool:
    if isinstance(request, dict) and request.get("keepEditorOpen"):
        return True
    return os.environ.get("AGENTVIEWER_KEEP_EDITOR_OPEN", "").lower() in ("1", "true", "yes")


def _actor_label_set(unreal) -> set[str]:
    try:
        eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        return {str(actor.get_actor_label()) for actor in eas.get_all_level_actors()}
    except Exception:
        return set()


def _cleanup_new_actors(unreal, before_labels: set[str]) -> int:
    """Remove actors spawned by this in-editor render, preserving existing ones."""
    removed = 0
    try:
        eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        for actor in list(eas.get_all_level_actors()):
            try:
                if str(actor.get_actor_label()) not in before_labels:
                    eas.destroy_actor(actor)
                    removed += 1
            except Exception:
                continue
    except Exception:
        pass
    return removed


def _package_path(path: str | None) -> str:
    text = str(path or "")
    return text.split(".")[0] if text else ""


def _editor_world_package(unreal) -> str:
    try:
        world = unreal.EditorLevelLibrary.get_editor_world()
        return _package_path(world.get_path_name()) if world is not None else ""
    except Exception:
        return ""


def _load_editor_map(unreal, path: str) -> bool:
    package = _package_path(path)
    if not package:
        return False
    try:
        unreal.EditorLoadingAndSavingUtils.load_map(package)
        return True
    except Exception:
        pass
    try:
        return bool(unreal.EditorLevelLibrary.load_level(package))
    except Exception:
        return False


def _cleanup_stale_mrq_assets(unreal, keep_paths: set[str]) -> list[str]:
    """Delete temporary MRQ maps/sequences from earlier agentViewer runs."""
    removed: list[str] = []
    try:
        assets = unreal.EditorAssetLibrary.list_assets("/Game/AgentViewer", recursive=True, include_folder=False)
    except Exception:
        return removed
    for raw in assets:
        package = _package_path(raw)
        if not package or package in keep_paths:
            continue
        if "/Maps/AVMRQ" not in package and "/AVSeq_" not in package:
            continue
        try:
            if unreal.EditorAssetLibrary.delete_asset(package):
                removed.append(package)
        except Exception:
            continue
    return removed


def _asset_path(source: str | None) -> str | None:
    if not source:
        return None
    if not source.startswith("engine:"):
        return None
    raw = source[len("engine:"):]
    leaf = raw.rsplit("/", 1)[-1]
    return raw if "." in leaf else f"{raw}.{leaf}"


def _vec(values, default=(0.0, 0.0, 0.0)):
    values = list(values) if values else list(default)
    return float(values[0]), float(values[1]), float(values[2])


def _triplet(text, default=(0.0, 0.0, 0.0)):
    try:
        parts = [float(part) for part in str(text).split(",")]
        if len(parts) != 3:
            return default
        return parts[0], parts[1], parts[2]
    except (TypeError, ValueError):
        return default


def _engine_version(unreal) -> str:
    try:
        return str(unreal.SystemLibrary.get_engine_version())
    except Exception:
        return "unknown"


def _capture_screenshot(unreal, project: dict, run_dir: str, run_id: str, diagnostics: list[dict]) -> dict:
    """Render the level through SceneCapture2D and write a PNG.

    Uses a synchronous render target export instead of the deferred
    ``take_high_res_screenshot`` path: ``-ExecutePythonScript`` ends the editor
    as soon as the script returns, so deferred capture never gets a frame.
    """
    artifacts: dict = {}
    try:
        eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        prims = (project.get("scene") or {}).get("prims", [])
        points = []
        radii = []
        for prim in prims:
            transform = prim.get("transform") or {}
            location = transform.get("location") or [0, 0, 0]
            points.append([float(v) for v in location])
            scale = transform.get("scale") or [1, 1, 1]
            radii.append(max(float(v) for v in scale) * 50.0)
        if points:
            center = [sum(p[i] for p in points) / len(points) for i in range(3)]
            extent = max(math.dist(point, center) + radius for point, radius in zip(points, radii))
            spread = max(800.0, extent * 1.5)
        else:
            center = [0.0, 0.0, 0.0]
            spread = 800.0

        # Capture rig: a predictable sun + sky makes screenshots comparable even
        # when the authored scene has no (or only weak) lighting.
        try:
            sun = eas.spawn_actor_from_class(
                unreal.DirectionalLight,
                unreal.Vector(center[0] + spread, center[1] - spread, center[2] + spread * 2),
                unreal.Rotator(0.0, -40.0, 30.0),
            )
            sun.get_editor_property("light_component").set_editor_property("intensity", 10.0)
        except Exception:
            pass
        try:
            sky = eas.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(*center))
            try:
                sky.get_editor_property("light_component").set_editor_property("intensity", 1.5)
            except Exception:
                pass
            eas.spawn_actor_from_class(unreal.SkyAtmosphere, unreal.Vector(*center))
        except Exception:
            pass

        camera_loc = unreal.Vector(center[0] + spread * 0.7, center[1] - spread * 0.7, center[2] + spread * 0.35)
        delta = [center[i] - (camera_loc.x if i == 0 else camera_loc.y if i == 1 else camera_loc.z) for i in range(3)]
        horizontal = math.hypot(delta[0], delta[1]) or 1.0
        yaw = math.degrees(math.atan2(delta[1], delta[0]))
        pitch = math.degrees(math.atan2(delta[2], horizontal))
        # unreal.Rotator takes (roll, pitch, yaw).
        camera = eas.spawn_actor_from_class(unreal.SceneCapture2D, camera_loc, unreal.Rotator(0.0, pitch, yaw))
        component = camera.get_editor_property("capture_component2d")
        component.set_editor_property("fov_angle", 60.0)
        component.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)

        safe_id = re.sub(r"[^A-Za-z0-9_]", "_", run_id or "run")
        asset_path = f"/Game/AgentViewer/RT_{safe_id}"
        tools = unreal.AssetToolsHelpers.get_asset_tools()
        render_target = tools.create_asset(
            f"RT_{safe_id}", "/Game/AgentViewer", unreal.TextureRenderTarget2D, unreal.TextureRenderTargetFactoryNew()
        )
        render_target.set_editor_property("size_x", 1280)
        render_target.set_editor_property("size_y", 720)
        render_target.set_editor_property("render_target_format", unreal.TextureRenderTargetFormat.RTF_RGBA8)
        component.set_editor_property("texture_target", render_target)
        component.capture_scene()

        options = unreal.ImageWriteOptions()
        options.set_editor_property("format", unreal.DesiredImageFormat.PNG)
        options.set_editor_property("async_", False)
        options.set_editor_property("overwrite_file", True)
        screenshot = os.path.join(run_dir or ".", "screenshot.png")
        render_target.export_to_disk(screenshot, options)
        if os.path.exists(screenshot) and os.path.getsize(screenshot) > 0:
            artifacts["screenshot"] = screenshot
        else:
            diagnostics.append(
                {"severity": "warning", "code": "W_UE_CAPTURE", "message": "screenshot export produced no file"}
            )
        try:
            unreal.EditorAssetLibrary.delete_asset(asset_path)
        except Exception:
            pass
    except Exception as exc:
        diagnostics.append(
            {"severity": "warning", "code": "W_UE_CAPTURE", "message": f"screenshot failed: {exc}"}
        )
    return artifacts


class UERuntime:
    def __init__(self, unreal, project: dict, simulate_dynamic: bool = False) -> None:
        self.unreal = unreal
        self.project = project
        self.simulate_dynamic = simulate_dynamic
        self.scene_actions: list[dict] = []
        self.subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        self.warnings: list[str] = []

    def _find(self, label: str):
        for actor in self.subsystem.get_all_level_actors():
            try:
                if actor.get_actor_label() == label:
                    return actor
            except Exception:
                continue
        return None

    def _spawn(self, prim: dict):
        unreal = self.unreal
        name = str(prim.get("name") or prim.get("id") or "prim")
        existing = self._find(name)
        if existing is not None:
            return existing

        transform = prim.get("transform") or {}
        location = _vec(transform.get("location"))
        rotation = _vec(transform.get("rotation"), (0.0, 0.0, 0.0))
        kind = prim.get("kind")
        loc = unreal.Vector(*location)
        if kind == "light":
            light_cfg = prim.get("light") if isinstance(prim.get("light"), dict) else {}
            light_type = str(light_cfg.get("type") or "point").lower()
            if light_type == "spot":
                actor = self.subsystem.spawn_actor_from_class(unreal.SpotLight, loc)
                component = actor.get_editor_property("spot_light_component")
            elif light_type == "directional":
                actor = self.subsystem.spawn_actor_from_class(unreal.DirectionalLight, loc)
                component = actor.get_editor_property("light_component")
            else:
                actor = self.subsystem.spawn_actor_from_class(unreal.PointLight, loc)
                component = actor.get_editor_property("point_light_component")
            try:
                default_intensity = 1500.0 if light_type == "point" else (3000.0 if light_type == "spot" else 5.0)
                component.set_editor_property("intensity", float(light_cfg.get("intensity", default_intensity)))
                color = light_cfg.get("color") or [1.0, 0.95, 0.9]
                try:
                    component.set_editor_property(
                        "light_color",
                        unreal.Color(
                            int(max(0.0, min(1.0, float(color[0]))) * 255),
                            int(max(0.0, min(1.0, float(color[1]))) * 255),
                            int(max(0.0, min(1.0, float(color[2]))) * 255),
                            255,
                        ),
                    )
                except Exception:
                    component.set_editor_property(
                        "light_color",
                        unreal.LinearColor(float(color[0]), float(color[1]), float(color[2]), 1.0),
                    )
                if light_type in ("point", "spot"):
                    component.set_editor_property("attenuation_radius", float(light_cfg.get("radius", 1200)))
                if light_type == "spot":
                    component.set_editor_property("inner_cone_angle", float(light_cfg.get("innerCone", 25)))
                    component.set_editor_property("outer_cone_angle", float(light_cfg.get("outerCone", 45)))
            except Exception as exc:
                self.warnings.append(f"light config failed: {exc}")
        elif kind == "camera":
            actor = self.subsystem.spawn_actor_from_class(unreal.CameraActor, loc)
        elif kind in {"mesh", "points", "pointcloud"}:
            actor = self.subsystem.spawn_actor_from_class(unreal.StaticMeshActor, loc)
            asset_path = _asset_path(prim.get("source"))
            if asset_path:
                mesh = unreal.load_asset(asset_path)
                if mesh is None:
                    self.warnings.append(f"missing asset {asset_path} for prim {name}")
                else:
                    component = actor.static_mesh_component
                    component.set_editor_property("static_mesh", mesh)
                    component.set_mobility(unreal.ComponentMobility.MOVABLE)
                    if self.simulate_dynamic and (prim.get("physics") or {}).get("body") == "dynamic":
                        component.set_collision_profile_name("BlockAll")
                        component.set_simulate_physics(True)
                    if isinstance(prim.get("material"), dict):
                        self._apply_material(actor, prim["material"])
                    if prim.get("visualOnly") or prim.get("collision") == "none":
                        try:
                            component.set_collision_profile_name("NoCollision")
                        except Exception:
                            pass
                    physics_cfg = prim.get("physics") or {}
                    if physics_cfg.get("friction") is not None or physics_cfg.get("restitution") is not None:
                        self._apply_physics_material(component, physics_cfg)
        else:
            actor = self.subsystem.spawn_actor_from_class(unreal.TargetPoint, loc)

        actor.set_actor_label(name)
        # IR rotation is [pitch, yaw, roll]; unreal.Rotator takes (roll, pitch, yaw).
        actor.set_actor_rotation(unreal.Rotator(rotation[2], rotation[0], rotation[1]), False)
        scale = _vec(transform.get("scale"), (1.0, 1.0, 1.0))
        actor.set_actor_scale3d(unreal.Vector(*scale))
        return actor

    def _apply_material(self, actor, material) -> None:
        unreal = self.unreal
        preset = str(material.get("preset") or "").lower()
        colors = {
            "red": (1.0, 0.06, 0.06),
            "blue": (0.05, 0.2, 1.0),
            "green": (0.05, 0.8, 0.2),
            "gold": (0.95, 0.7, 0.1),
            "white": (0.95, 0.95, 0.95),
            "dark": (0.08, 0.08, 0.08),
            "wood": (0.55, 0.35, 0.15),
        }
        color = material.get("color") or colors.get(preset)
        if not color and not any(key in material for key in ("metallic", "roughness", "emissive")):
            return
        try:
            base = unreal.EditorAssetLibrary.load_asset("/Engine/BasicShapes/BasicShapeMaterial")
            if base is None:
                self.warnings.append("material preset failed: BasicShapeMaterial missing")
                return
            component = actor.static_mesh_component
            mid = None
            create_fn = getattr(component, "create_dynamic_material_instance", None)
            if callable(create_fn):
                try:
                    mid = create_fn(0, base)
                except Exception:
                    mid = None
            if mid is None:
                try:
                    mid = unreal.MaterialLibrary.create_dynamic_material_instance(actor, base)
                except Exception:
                    mid = None
            if mid is None:
                self.warnings.append("material preset failed: could not create material instance")
                return
            if color:
                mid.set_vector_parameter_value(
                    "Color", unreal.LinearColor(float(color[0]), float(color[1]), float(color[2]), 1.0)
                )
            for param_name, key in (("Metallic", "metallic"), ("Roughness", "roughness")):
                if key in material:
                    try:
                        mid.set_scalar_parameter_value(param_name, float(material[key]))
                    except Exception:
                        pass
            if material.get("emissive"):
                emissive = material["emissive"]
                if isinstance(emissive, (int, float)):
                    emissive = [emissive, emissive, emissive]
                try:
                    mid.set_vector_parameter_value(
                        "EmissiveColor",
                        unreal.LinearColor(float(emissive[0]), float(emissive[1]), float(emissive[2]), 1.0),
                    )
                except Exception:
                    pass
            component.set_material(0, mid)
        except Exception as exc:
            self.warnings.append(f"material preset failed: {exc}")

    def _apply_physics_material(self, component, physics) -> None:
        unreal = self.unreal
        friction = physics.get("friction")
        restitution = physics.get("restitution")
        safe = re.sub(r"[^A-Za-z0-9_]", "_", f"PM_{friction}_{restitution}")
        asset_path = f"/Game/AgentViewer/{safe}"
        try:
            phys_material = unreal.EditorAssetLibrary.load_asset(asset_path)
            if phys_material is None:
                for base_asset in (
                    "/Engine/PhysicalMaterials/DefaultPhysicalMaterial",
                    "/Engine/EngineMaterials/DefaultPhysicalMaterial",
                    "/Engine/PhysicsMaterials/DefaultPhysicalMaterial",
                ):
                    base = unreal.EditorAssetLibrary.load_asset(base_asset)
                    if base is not None:
                        phys_material = unreal.EditorAssetLibrary.duplicate_asset(base_asset, asset_path)
                        break
            if phys_material is None:
                try:
                    phys_material = unreal.PhysicalMaterial()
                except Exception:
                    phys_material = None
            if phys_material is None:
                self.warnings.append("physics material failed: base asset missing")
                return
            if friction is not None:
                phys_material.set_editor_property("friction", float(friction))
            if restitution is not None:
                phys_material.set_editor_property("restitution", float(restitution))
            applied = False
            override_method = getattr(component, "set_phys_material_override", None)
            if callable(override_method):
                try:
                    override_method(phys_material)
                    applied = True
                except Exception:
                    applied = False
            if not applied:
                try:
                    body = component.get_editor_property("body_instance")
                    body.set_editor_property("phys_material_override", phys_material)
                    component.set_editor_property("body_instance", body)
                    applied = True
                except Exception:
                    pass
            for prop in ("physics_material_override", "phys_material_override"):
                if applied:
                    break
                try:
                    component.set_editor_property(prop, phys_material)
                    applied = True
                    break
                except Exception:
                    continue
            if not applied:
                self.warnings.append("physics material failed: no override property")
        except Exception as exc:
            self.warnings.append(f"physics material failed: {exc}")

    def apply_scene(self) -> None:
        for prim in (self.project.get("scene") or {}).get("prims", []):
            try:
                self._spawn(prim)
            except Exception as exc:  # keep going; a missing prop must not kill the run
                self.warnings.append(f"scene prim {prim.get('name')} failed: {exc}")
        for constraint_cfg in self.project.get("constraints", []) or []:
            try:
                self._apply_constraint(constraint_cfg)
            except Exception as exc:
                self.warnings.append(f"constraint failed: {exc}")

    def _apply_constraint(self, cfg: dict) -> None:
        unreal = self.unreal
        actor1 = self._find(str(cfg.get("actor1") or ""))
        actor2 = self._find(str(cfg.get("actor2") or ""))
        if actor1 is None or actor2 is None:
            self.warnings.append("constraint failed: missing actor")
            return
        location = _vec(cfg.get("location"), (0.0, 0.0, 0.0))
        constraint_actor = self.subsystem.spawn_actor_from_class(
            unreal.PhysicsConstraintActor, unreal.Vector(*location)
        )
        try:
            constraint_actor.set_actor_label("AVConstraint_" + str(cfg.get("actor1") or "") + "_" + str(cfg.get("actor2") or ""))
        except Exception:
            pass
        component = None
        getter = getattr(constraint_actor, "get_constraint_comp", None)
        if callable(getter):
            component = getter()
        if component is None:
            try:
                component = constraint_actor.get_editor_property("constraint_comp")
            except Exception:
                component = None
        if component is None:
            self.warnings.append("constraint failed: no constraint component")
            return
        component.set_constrained_components(
            actor1.static_mesh_component, "", actor2.static_mesh_component, ""
        )
        linear_cls = getattr(unreal, "LinearConstraintMotion", None)
        angular_cls = getattr(unreal, "AngularConstraintMotion", None)
        locked = None
        for name in ("LOCKED", "LCM_LOCKED", "LOCKED_MOTION"):
            if linear_cls is not None:
                locked = getattr(linear_cls, name, None)
            if locked is not None:
                break
        limited = None
        for name in ("LIMITED", "ACM_LIMITED", "LIMITED_MOTION"):
            if angular_cls is not None:
                limited = getattr(angular_cls, name, None)
            if limited is not None:
                break
        if locked is not None:
            for method_name in ("set_linear_x_limit", "set_linear_y_limit", "set_linear_z_limit"):
                getattr(component, method_name)(locked, 0.0)
        if limited is not None:
            component.set_angular_swing1_limit(limited, float(cfg.get("swingLimit", 60.0)))
            component.set_angular_swing2_limit(limited, 10.0)
            component.set_angular_twist_limit(limited, 10.0)
        if locked is None:
            try:
                names = [name for name in dir(linear_cls) if not name.startswith("_")] if linear_cls else []
            except Exception:
                names = []
            self.warnings.append("constraint linear enum missing: " + ",".join(names)[:200])
        if limited is None:
            try:
                names = [name for name in dir(angular_cls) if not name.startswith("_")] if angular_cls else []
            except Exception:
                names = []
            self.warnings.append("constraint angular enum missing: " + ",".join(names)[:200])

    def spawn(self, prim: dict) -> None:
        self._spawn(prim)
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
        actor = self._find(prim_name)
        if actor is None:
            raise RuntimeError(f"actor {prim_name!r} is not in the level")
        unreal = self.unreal
        loc = _triplet(location)
        rot = _triplet(rotation)
        scl = _triplet(scale, (1.0, 1.0, 1.0))
        actor.set_actor_location(unreal.Vector(*loc), False, False)
        # IR rotation is [pitch, yaw, roll]; unreal.Rotator takes (roll, pitch, yaw).
        actor.set_actor_rotation(unreal.Rotator(rot[2], rot[0], rot[1]), False)
        actor.set_actor_scale3d(unreal.Vector(*scl))
        self.scene_actions.append(
            {"op": "set_transform", "prim": prim_name, "location": location, "rotation": rotation, "scale": scale}
        )

    def print(self, text: str) -> None:
        self.unreal.log("[agentViewer] " + text)


def _dynamic_prims(project: dict) -> list[dict]:
    return [
        prim
        for prim in (project.get("scene") or {}).get("prims", [])
        if (prim.get("physics") or {}).get("body") == "dynamic"
    ]


def _game_actor(unreal, ues, label: str):
    world = ues.get_game_world()
    if world is None:
        return None
    for actor in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.StaticMeshActor):
        try:
            if actor.get_actor_label() == label:
                return actor
        except Exception:
            continue
    return None


def _actor_location(unreal, ues, label: str):
    actor = _game_actor(unreal, ues, label)
    if actor is None:
        return None
    loc = actor.get_actor_location()
    return (loc.x, loc.y, loc.z)


def _update_ropes(unreal, ues, project) -> None:
    if ues.get_game_world() is None:
        return
    for prim in (project.get("scene") or {}).get("prims", []) or []:
        follow = prim.get("follow")
        if not isinstance(follow, dict) or follow.get("type") != "rope":
            continue
        rope_actor = _game_actor(unreal, ues, str(prim.get("name")))
        if rope_actor is None:
            continue
        start = _actor_location(unreal, ues, str(follow.get("from") or ""))
        end = _actor_location(unreal, ues, str(follow.get("to") or ""))
        if start is None or end is None:
            continue
        direction = [start[i] - end[i] for i in range(3)]
        length = math.sqrt(sum(value * value for value in direction))
        if length < 1e-3:
            continue
        midpoint = [(start[i] + end[i]) / 2.0 for i in range(3)]
        try:
            rope_actor.set_actor_location(unreal.Vector(*midpoint), False, False)
            rotation = unreal.MathLibrary.make_rot_from_z(
                unreal.Vector(direction[0], direction[1], direction[2])
            )
            rope_actor.set_actor_rotation(rotation, False)
            thickness = float(follow.get("thickness") or 0.08)
            rope_actor.set_actor_scale3d(unreal.Vector(thickness, thickness, length / 100.0))
        except Exception:
            pass


def _run_play(unreal, request: dict, report: dict, report_path: str, started: float) -> None:
    """PIE simulation: gravity runs, the graph's dynamic bodies actually move.

    The editor must stay alive between frames, so the adapter launches the
    bridge through -ExecCmds and this function drives a tick state machine.
    """
    project = request["project"]
    from agentviewer.checks import run_checks
    from agentviewer.execution import ExecutionError, GraphExecutor
    run_dir = os.environ.get("AGENTVIEWER_RUN_DIR", "")
    quality = str(request.get("quality") or "high").lower()
    profiles = {
        "high": {"size": (1280, 720), "screen": 100, "aa": 4, "lumen": True, "vsm": True, "low": False, "dilation": 0.5},
        "balanced": {"size": (960, 540), "screen": 75, "aa": 4, "lumen": False, "vsm": True, "low": False, "dilation": 0.55},
        "draft": {"size": (640, 360), "screen": 50, "aa": 0, "lumen": False, "vsm": False, "low": True, "dilation": 0.65},
    }
    profile = profiles.get(quality, profiles["high"])
    target_fps = int(request.get("fps") or 30)
    if target_fps not in (30, 60):
        target_fps = 30
    target_dt = 1.0 / float(target_fps)
    requested_duration = request.get("duration")
    fixed_duration = requested_duration is not None
    try:
        if fixed_duration:
            max_duration = max(0.5, min(30.0, float(requested_duration)))
        else:
            max_duration = max(0.5, min(8.0, float((project.get("meta") or {}).get("duration") or 6.0)))
    except (TypeError, ValueError):
        fixed_duration = False
        max_duration = 6.0
    aspect = str(request.get("aspect") or "16:9")
    render_size = profile["size"]
    if aspect.lower() in ("9:16", "vertical", "portrait"):
        render_size = (profile["size"][1], profile["size"][0])
        aspect = "9:16"
    lighting_cfg = project.get("lighting") if isinstance(project.get("lighting"), dict) else {}
    lighting_name = str(lighting_cfg.get("preset") or "outdoor").lower()
    lighting_presets = {
        "outdoor": {"sun": 10.0, "sky": 1.5, "pitch": -40.0, "yaw": 30.0, "color": (1.0, 0.98, 0.94), "bias": 1.5},
        "studio": {"sun": 14.0, "sky": 1.0, "pitch": -55.0, "yaw": 45.0, "color": (1.0, 1.0, 1.0), "bias": 1.6},
        "night": {"sun": 1.5, "sky": 0.5, "pitch": -30.0, "yaw": 20.0, "color": (0.55, 0.65, 1.0), "bias": 2.6},
        "sunset": {"sun": 9.0, "sky": 1.0, "pitch": -12.0, "yaw": 25.0, "color": (1.0, 0.55, 0.3), "bias": 1.4},
    }
    lighting = lighting_presets.get(lighting_name, lighting_presets["outdoor"])
    postprocess_cfg = project.get("postprocess") if isinstance(project.get("postprocess"), dict) else {}
    before_path = os.path.join(run_dir or ".", "screenshot_before.png")
    after_path = os.path.join(run_dir or ".", "screenshot_after.png")
    frames_dir = os.path.join(run_dir or ".", "frames")
    try:
        os.makedirs(frames_dir, exist_ok=True)
    except OSError:
        pass
    ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    runtime = UERuntime(unreal, project, simulate_dynamic=True)

    dynamic = _dynamic_prims(project)
    tracked = next(
        (
            prim
            for prim in dynamic
            if "sphere" in str(prim.get("source", "")).lower()
            or "球" in str(prim.get("name", ""))
            or "ball" in str(prim.get("name", "")).lower()
        ),
        dynamic[0] if dynamic else None,
    )
    camera_cfg = project.get("camera") if isinstance(project.get("camera"), dict) else {}
    camera_mode = str(camera_cfg.get("mode") or "fixed").lower()
    try:
        camera_fov = max(20.0, min(120.0, float(camera_cfg.get("fov") or 60)))
    except (TypeError, ValueError):
        camera_fov = 60.0
    camera_target = str(camera_cfg.get("target") or "")
    if not camera_target and dynamic:
        camera_target = str(tracked.get("name") or "")
    shots: list[dict] = []
    for raw_shot in camera_cfg.get("shots") or []:
        if not isinstance(raw_shot, dict):
            continue
        try:
            shot_at = float(raw_shot.get("at") or 0)
        except (TypeError, ValueError):
            shot_at = 0.0
        shots.append({**raw_shot, "at": shot_at})
    shots.sort(key=lambda item: item["at"])
    state = {
        "frame": 0,
        "pre_labels": _actor_label_set(unreal),
        "cancel_file": os.environ.get("AGENTVIEWER_CANCEL_FILE", ""),
        "t0": None,
        "play_requested": False,
        "initial": None,
        "after": None,
        "done": False,
        "trace": [],
        "variables": {},
        "errors": [],
        "warnings": [],
        "handle": None,
        "frame_index": 0,
        "last_capture": 0.0,
        "grounded_since": None,
        "rt": None,
        "capture_label": "AgentViewerCapture",
        "target_fps": target_fps,
        "target_dt": target_dt,
        "last_tick": None,
        "sim_elapsed": 0.0,
        "dilation": profile["dilation"],
        "pie_capture": None,
        "camera_offset": None,
        "shots": shots,
        "wide_loc": None,
        "wide_rot": None,
    }

    def log(message: str) -> None:
        unreal.log("[agentViewer] " + message)

    def setup_scene() -> None:
        runtime.apply_scene()
        prims = (project.get("scene") or {}).get("prims", [])
        points = []
        radii = []
        for prim in prims:
            transform = prim.get("transform") or {}
            location = transform.get("location") or [0, 0, 0]
            points.append([float(v) for v in location])
            scale = transform.get("scale") or [1, 1, 1]
            radii.append(max(float(v) for v in scale) * 50.0)
        if points:
            center = [sum(p[i] for p in points) / len(points) for i in range(3)]
            extent = max(math.dist(point, center) + radius for point, radius in zip(points, radii))
            spread = max(800.0, extent * 1.5)
        else:
            center = [0.0, 0.0, 0.0]
            spread = 800.0
        try:
            sun = eas.spawn_actor_from_class(
                unreal.DirectionalLight,
                unreal.Vector(center[0] + spread, center[1] - spread, center[2] + spread * 2),
                unreal.Rotator(0.0, lighting["pitch"], lighting["yaw"]),
            )
            sun_component = sun.get_editor_property("light_component")
            sun_component.set_editor_property("intensity", lighting["sun"])
            try:
                sun_component.set_editor_property(
                    "light_color", unreal.LinearColor(lighting["color"][0], lighting["color"][1], lighting["color"][2], 1.0)
                )
            except Exception:
                pass
        except Exception:
            pass
        try:
            sky = eas.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(*center))
            try:
                sky.get_editor_property("light_component").set_editor_property("intensity", lighting["sky"])
            except Exception:
                pass
            eas.spawn_actor_from_class(unreal.SkyAtmosphere, unreal.Vector(*center))
        except Exception:
            pass
        commands = [
            f"t.MaxFPS {max(30, target_fps)}",
            "r.DefaultFeature.AutoExposure 0",
            f"r.DefaultFeature.AutoExposure.Bias {lighting['bias']}",
            f"r.ScreenPercentage {profile['screen']}",
            f"r.AntiAliasingMethod {profile['aa']}",
            "r.MotionBlurQuality 0",
            f"r.BloomQuality {5 if float(postprocess_cfg.get('bloom') or 0) > 0 else 0}",
            f"r.DepthOfFieldQuality {4 if postprocess_cfg.get('dof') else 0}",
        ]
        if not profile["lumen"]:
            commands += ["r.Lumen.DiffuseIndirect.Allow 0", "r.Lumen.Reflections.Allow 0"]
        if not profile["vsm"]:
            commands += ["r.Shadow.Virtual.Enable 0"]
        for command in commands:
            try:
                unreal.SystemLibrary.execute_console_command(None, command)
            except Exception:
                pass
        ues.set_level_viewport_camera_info(
            unreal.Vector(center[0] + spread * 1.2, center[1] - spread * 1.2, center[2] + spread * 0.9),
            unreal.Rotator(0.0, -25.0, 135.0),
        )
        # A scene-capture actor duplicated into PIE lets us export frames
        # synchronously; the deferred automation screenshot stalls the world.
        try:
            if profile["low"]:
                try:
                    unreal.AutomationLibrary.set_scalability_quality_to_low()
                except Exception:
                    pass
            camera_loc = unreal.Vector(center[0] + spread * 1.2, center[1] - spread * 1.2, center[2] + spread * 0.9)
            delta = [center[i] - (camera_loc.x if i == 0 else camera_loc.y if i == 1 else camera_loc.z) for i in range(3)]
            horizontal = math.hypot(delta[0], delta[1]) or 1.0
            yaw = math.degrees(math.atan2(delta[1], delta[0]))
            pitch = math.degrees(math.atan2(delta[2], horizontal))
            state["wide_loc"] = [camera_loc.x, camera_loc.y, camera_loc.z]
            state["wide_rot"] = [pitch, yaw, 0.0]
            capture = eas.spawn_actor_from_class(
                unreal.SceneCapture2D, camera_loc, unreal.Rotator(0.0, pitch, yaw)
            )
            capture.set_actor_label(state["capture_label"])
            try:
                raw_offset = camera_cfg.get("offset")
                if (
                    isinstance(raw_offset, (list, tuple))
                    and len(raw_offset) == 3
                    and sum(abs(float(v)) for v in raw_offset) > 1e-6
                ):
                    state["camera_offset"] = [float(v) for v in raw_offset]
                else:
                    state["camera_offset"] = [spread * 0.9, -spread * 0.9, spread * 0.6]
            except Exception:
                state["camera_offset"] = [spread * 0.9, -spread * 0.9, spread * 0.6]
            if camera_mode == "fixed":
                try:
                    raw_location = camera_cfg.get("location")
                    if isinstance(raw_location, (list, tuple)) and len(raw_location) == 3:
                        capture.set_actor_location(unreal.Vector(*[float(v) for v in raw_location]), False, False)
                    raw_rotation = camera_cfg.get("rotation")
                    if isinstance(raw_rotation, (list, tuple)) and len(raw_rotation) == 3:
                        r = [float(v) for v in raw_rotation]
                        capture.set_actor_rotation(unreal.Rotator(r[2], r[0], r[1]), False)
                except Exception:
                    pass
            component = capture.get_editor_property("capture_component2d")
            component.set_editor_property("fov_angle", camera_fov)
            component.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
            safe_id = re.sub(r"[^A-Za-z0-9_]", "_", request.get("runId", "run"))
            render_target = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
                f"RT_Frames_{safe_id}", "/Game/AgentViewer", unreal.TextureRenderTarget2D,
                unreal.TextureRenderTargetFactoryNew(),
            )
            render_target.set_editor_property("size_x", render_size[0])
            render_target.set_editor_property("size_y", render_size[1])
            render_target.set_editor_property("render_target_format", unreal.TextureRenderTargetFormat.RTF_RGBA8)
            component.set_editor_property("texture_target", render_target)
            try:
                pp_bloom = float(postprocess_cfg.get("bloom") or 0.0)
                pp_dof = bool(postprocess_cfg.get("dof"))
                pp_settings = component.get_editor_property("post_process_settings")
                if pp_bloom > 0:
                    pp_settings.set_editor_property("override_bloom_intensity", True)
                    pp_settings.set_editor_property("bloom_intensity", max(0.01, min(8.0, pp_bloom)))
                if pp_dof:
                    pp_settings.set_editor_property("override_depth_of_field_focal_distance", True)
                    pp_settings.set_editor_property(
                        "depth_of_field_focal_distance", float(postprocess_cfg.get("focalDistance") or 600)
                    )
                    pp_settings.set_editor_property("override_depth_of_field_fstop", True)
                    pp_settings.set_editor_property("depth_of_field_fstop", float(postprocess_cfg.get("fstop") or 2.8))
                component.set_editor_property("post_process_settings", pp_settings)
            except Exception as exc:
                state["warnings"].append(f"post process setup failed: {exc}")
            state["rt"] = render_target
            state["rt_asset"] = f"/Game/AgentViewer/RT_Frames_{safe_id}"
            log("capture actor ready")
        except Exception as exc:
            state["warnings"].append(f"scene capture setup failed: {exc}")
        for graph in project.get("graphs", []):
            try:
                executor = GraphExecutor(project, graph, runtime)
                executor.run()
                state["trace"].extend(executor.trace)
                state["variables"].update(executor.variables)
            except ExecutionError as exc:
                state["errors"].append(
                    {"severity": "error", "code": "E_RUNTIME", "message": str(exc), "graph": graph.get("id")}
                )
        setup_audio()
        log("scene ready for PIE")

    def sample() -> dict:
        result = {}
        for prim in dynamic:
            name = prim.get("name")
            loc = _actor_location(unreal, ues, name)
            if loc is not None:
                result[name] = loc
        return result

    def request_shot(path: str) -> None:
        try:
            unreal.AutomationLibrary.take_high_res_screenshot(1280, 720, path)
            log("screenshot requested: " + path)
        except Exception as exc:
            state["warnings"].append(f"screenshot request failed: {exc}")

    def capture_frame(path: str) -> bool:
        if state.get("rt") is None:
            request_shot(path)
            return False
        try:
            world = ues.get_game_world()
            if world is None:
                return False
            capture = None
            for actor in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.SceneCapture2D):
                if actor.get_actor_label() == state["capture_label"]:
                    capture = actor
                    break
            if capture is None:
                return False
            component = capture.get_editor_property("capture_component2d")
            started_frame = time.perf_counter()
            component.capture_scene()
            after_capture = time.perf_counter()
            options = unreal.ImageWriteOptions()
            options.set_editor_property("format", unreal.DesiredImageFormat.PNG)
            # Async write keeps the game thread free so the capture can keep up
            # with the simulation; files are collected after the run settles.
            options.set_editor_property("async_", True)
            options.set_editor_property("overwrite_file", True)
            state["rt"].export_to_disk(path, options)
            state.setdefault("capture_times", []).append(
                (after_capture - started_frame, time.perf_counter() - after_capture)
            )
            return True
        except Exception as exc:
            state["warnings"].append(f"frame capture failed: {exc}")
            return False

    def setup_audio() -> None:
        audio_dir = os.environ.get("AGENTVIEWER_AUDIO_DIR", "")
        if not audio_dir:
            return
        try:
            tools = unreal.AssetToolsHelpers.get_asset_tools()
            for name in ("ambient", "impact"):
                path = os.path.join(audio_dir, name + ".wav")
                if not os.path.exists(path):
                    continue
                task = unreal.AssetImportTask()
                task.set_editor_property("filename", path)
                task.set_editor_property("destination_path", "/Game/AgentViewer/Audio")
                task.set_editor_property("destination_name", name)
                task.set_editor_property("automated", True)
                task.set_editor_property("replace_existing", True)
                task.set_editor_property("save", True)
                tools.import_asset_tasks([task])
                sound = unreal.EditorAssetLibrary.load_asset(f"/Game/AgentViewer/Audio/{name}")
                if sound is not None:
                    state.setdefault("sounds", {})[name] = sound
        except Exception as exc:
            state["warnings"].append(f"audio import failed: {exc}")

    def audio_events() -> list:
        cfg = project.get("audio") if isinstance(project.get("audio"), dict) else {}
        events = cfg.get("events")
        if isinstance(events, list) and events:
            return events
        if os.environ.get("AGENTVIEWER_AUDIO_DIR"):
            return [
                {"at": 0.0, "sound": "ambient", "volume": 0.25},
                {"at": 1.0, "sound": "impact", "volume": 0.6},
            ]
        return []

    def update_camera(world, sim_elapsed=0.0) -> None:
        """Apply the active camera shot (fixed/follow) to the capture actor."""
        actor = state.get("pie_capture")
        if actor is None:
            try:
                for candidate in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.SceneCapture2D):
                    if candidate.get_actor_label() == state["capture_label"]:
                        actor = candidate
                        state["pie_capture"] = actor
                        break
            except Exception:
                return
        if actor is None:
            return
        shot = None
        for candidate in state.get("shots") or []:
            if candidate.get("at", 0.0) <= sim_elapsed + 1e-6:
                shot = candidate
            else:
                break
        cfg = shot if shot is not None else camera_cfg
        mode = str(cfg.get("mode") or camera_mode).lower()
        try:
            fov = max(20.0, min(120.0, float(cfg.get("fov") or camera_fov)))
        except (TypeError, ValueError):
            fov = camera_fov
        try:
            if mode == "fixed":
                loc = cfg.get("location")
                if not (isinstance(loc, (list, tuple)) and len(loc) == 3):
                    loc = state.get("wide_loc") or [0.0, 0.0, 0.0]
                rot = cfg.get("rotation")
                if not (isinstance(rot, (list, tuple)) and len(rot) == 3):
                    rot = state.get("wide_rot") or [-25.0, 135.0, 0.0]
                actor.set_actor_location(
                    unreal.Vector(float(loc[0]), float(loc[1]), float(loc[2])), False, False
                )
                actor.set_actor_rotation(
                    unreal.Rotator(float(rot[2]), float(rot[0]), float(rot[1])), False
                )
            else:
                target_name = str(cfg.get("target") or camera_target)
                target_loc = _actor_location(unreal, ues, target_name) if target_name else None
                if target_loc is None:
                    return
                offset = cfg.get("offset")
                if not (
                    isinstance(offset, (list, tuple))
                    and len(offset) == 3
                    and sum(abs(float(v)) for v in offset) > 1e-6
                ):
                    offset = state.get("camera_offset") or [0.0, 0.0, 0.0]
                desired = unreal.Vector(
                    target_loc[0] + float(offset[0]),
                    target_loc[1] + float(offset[1]),
                    target_loc[2] + float(offset[2]),
                )
                actor.set_actor_location(desired, False, False)
                delta = [
                    target_loc[0] - desired.x,
                    target_loc[1] - desired.y,
                    target_loc[2] - desired.z,
                ]
                horizontal = math.hypot(delta[0], delta[1]) or 1.0
                yaw = math.degrees(math.atan2(delta[1], delta[0]))
                pitch = math.degrees(math.atan2(delta[2], horizontal))
                actor.set_actor_rotation(unreal.Rotator(0.0, pitch, yaw), False)
            component = actor.get_editor_property("capture_component2d")
            component.set_editor_property("fov_angle", fov)
        except Exception:
            pass

    def apply_initial_velocities(world) -> None:
        for prim in project.get("scene", {}).get("prims", []) or []:
            physics = prim.get("physics") or {}
            velocity = physics.get("initialVelocity")
            if physics.get("body") != "dynamic" or not (isinstance(velocity, (list, tuple)) and len(velocity) == 3):
                continue
            name = prim.get("name")
            actor = _game_actor(unreal, ues, name)
            if actor is None:
                continue
            try:
                component = actor.static_mesh_component
                vector = unreal.Vector(float(velocity[0]), float(velocity[1]), float(velocity[2]))
                applied = False
                setter = getattr(component, "set_physics_linear_velocity", None)
                if callable(setter):
                    try:
                        setter(vector, False)
                        applied = True
                    except Exception:
                        applied = False
                if not applied:
                    impulse = getattr(component, "add_impulse", None)
                    if callable(impulse):
                        try:
                            impulse(vector, unreal.Vector(0.0, 0.0, 0.0), False)
                            applied = True
                        except Exception:
                            pass
                if not applied:
                    state["warnings"].append(f"initial velocity failed for {name}")
            except Exception as exc:
                state["warnings"].append(f"initial velocity failed for {name}: {exc}")

    def apply_runtime_constraints(world) -> None:
        for cfg in project.get("constraints", []) or []:
            try:
                label = "AVConstraint_" + str(cfg.get("actor1") or "") + "_" + str(cfg.get("actor2") or "")
                constraint_actor = None
                for candidate in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.PhysicsConstraintActor):
                    if candidate.get_actor_label() == label:
                        constraint_actor = candidate
                        break
                if constraint_actor is None:
                    continue
                component = None
                getter = getattr(constraint_actor, "get_constraint_comp", None)
                if callable(getter):
                    component = getter()
                if component is None:
                    try:
                        component = constraint_actor.get_editor_property("constraint_comp")
                    except Exception:
                        component = None
                if component is None:
                    continue
                actor1 = _game_actor(unreal, ues, str(cfg.get("actor1") or ""))
                actor2 = _game_actor(unreal, ues, str(cfg.get("actor2") or ""))
                if actor1 is None or actor2 is None:
                    continue
                component.set_constrained_components(
                    actor1.static_mesh_component, "", actor2.static_mesh_component, ""
                )
                linear_cls = getattr(unreal, "LinearConstraintMotion", None)
                angular_cls = getattr(unreal, "AngularConstraintMotion", None)
                locked = None
                for name in ("LOCKED", "LCM_LOCKED"):
                    if linear_cls is not None:
                        locked = getattr(linear_cls, name, None)
                    if locked is not None:
                        break
                limited = None
                for name in ("LIMITED", "ACM_LIMITED"):
                    if angular_cls is not None:
                        limited = getattr(angular_cls, name, None)
                    if limited is not None:
                        break
                if locked is not None:
                    for method_name in ("set_linear_x_limit", "set_linear_y_limit", "set_linear_z_limit"):
                        getattr(component, method_name)(locked, 0.0)
                if limited is not None:
                    component.set_angular_swing1_limit(limited, float(cfg.get("swingLimit", 60.0)))
                    component.set_angular_swing2_limit(limited, 10.0)
                    component.set_angular_twist_limit(limited, 10.0)
            except Exception as exc:
                state["warnings"].append(f"runtime constraint failed: {exc}")

    def finish() -> None:
        try:
            les.editor_request_end_play()
        except Exception:
            pass
        time.sleep(0.6)  # let async image writes land before counting frames
        motions = {}
        initial = state["initial"] or {}
        after = state["after"] or {}
        for name, start in initial.items():
            end = after.get(name)
            if end is not None:
                motions[name] = math.dist(start, end)
        artifacts: dict = {}
        frames = []
        try:
            frames = sorted(
                os.path.join(frames_dir, name)
                for name in os.listdir(frames_dir)
                if name.endswith(".png") and os.path.getsize(os.path.join(frames_dir, name)) > 0
            )
        except OSError:
            frames = []
        if frames:
            artifacts["frames"] = frames
            artifacts["frameCount"] = len(frames)
            artifacts["screenshotBefore"] = frames[0]
            artifacts["screenshot"] = frames[-1]
        elif os.path.exists(after_path) and os.path.getsize(after_path) > 0:
            artifacts["screenshot"] = after_path
        if "screenshot" not in artifacts:
            state["warnings"].append("PIE screenshot was not produced")
        diagnostics = state["errors"] + [
            {"severity": "warning", "code": "W_UE_SCENE", "message": message} for message in runtime.warnings
        ] + [
            {"severity": "warning", "code": "W_UE_PLAY", "message": message} for message in state["warnings"]
        ]
        try:
            checks = run_checks(
                project.get("tests", []), state["variables"], state["trace"], runtime.scene_actions, artifacts, motions
            )
        except Exception as exc:
            checks = []
            diagnostics.append({"severity": "error", "code": "E_UE_CHECKS", "message": str(exc)})
        report.update(
            {
                "ok": not state["errors"] and all(check["passed"] for check in checks),
                "seed": request.get("seed", 1),
                "trace": state["trace"],
                "variables": state["variables"],
                "sceneActions": runtime.scene_actions,
                "checks": checks,
                "diagnostics": diagnostics,
                "artifacts": artifacts,
                "engine": {"name": "Unreal Engine", "version": _engine_version(unreal)},
                "mode": "play",
                "motions": motions,
                "recordSeconds": round(state.get("finish_elapsed", 0.0), 2),
                "recordFps": round(len(frames) / state["finish_elapsed"], 1) if state.get("finish_elapsed") else 0,
                "wallRecordSeconds": round(time.time() - state["t0"], 2) if state.get("t0") else 0,
                "fps": target_fps,
                "aspect": aspect,
                "lighting": lighting_name,
                "videoSeconds": round(len(frames) / float(target_fps), 2),
                "measuredFps": round(len(frames) / max(0.001, time.time() - state["t0"]), 1) if state.get("t0") else 0,
                "timeDilation": state.get("dilation"),
                "ueAudio": sorted((state.get("sounds") or {}).keys()),
            }
        )
        timings = state.get("capture_times", [])
        if timings:
            report["captureTiming"] = {
                "captureMs": round(sum(item[0] for item in timings) / len(timings) * 1000, 1),
                "exportMs": round(sum(item[1] for item in timings) / len(timings) * 1000, 1),
            }
        keep_open = _keep_editor_open(request)
        if keep_open:
            _cleanup_new_actors(unreal, state.get("pre_labels") or set())
            original_map = state.get("original_map_path") or ""
            current_map = _editor_world_package(unreal)
            if original_map and original_map != current_map:
                if _load_editor_map(unreal, original_map):
                    state.setdefault("warnings", []).append("restored original map after MRQ: " + original_map)
                else:
                    report.setdefault("diagnostics", []).append(
                        {
                            "severity": "warning",
                            "code": "W_UE_MRQ_MAP_RESTORE",
                            "message": "could not reload original map after MRQ: " + original_map,
                        }
                    )
            current_map = _editor_world_package(unreal)
            for asset in (state.get("sequence_asset"), state.get("temp_map_path")):
                package = _package_path(asset)
                if package and package not in {original_map, current_map}:
                    try:
                        unreal.EditorAssetLibrary.delete_asset(package)
                    except Exception:
                        pass
            try:
                _cleanup_stale_mrq_assets(
                    unreal,
                    {path for path in (original_map, current_map) if path},
                )
            except Exception:
                pass
        report["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
        _write_report(report_path, report)
        if state.get("rt_asset"):
            try:
                unreal.EditorAssetLibrary.delete_asset(state["rt_asset"])
            except Exception:
                pass
        try:
            unreal.unregister_slate_post_tick_callback(state["handle"])
        except Exception:
            pass
        if not keep_open:
            try:
                unreal.SystemLibrary.quit_editor()
            except Exception:
                pass

    def tick(_dt) -> None:
        state["frame"] += 1
        frame = state["frame"]
        try:
            cancel_file = state.get("cancel_file") or os.environ.get("AGENTVIEWER_CANCEL_FILE", "")
            if cancel_file and os.path.exists(cancel_file) and state.get("t0") is not None:
                state["errors"].append({"severity": "error", "code": "E_UE_CANCELLED", "message": "render cancelled"})
                state["finish_elapsed"] = max(0.0, time.time() - state["t0"])
                state["after"] = state.get("last") or state.get("initial")
                state["done"] = True
                finish()
                return
            if frame == 3:
                setup_scene()
            elif frame == 5:
                les.editor_play_simulate()
                state["play_requested"] = True
                log("PIE requested")
            if state["play_requested"] and state["t0"] is None:
                if les.is_in_play_in_editor() and ues.get_game_world() is not None:
                    state["t0"] = time.time()
                    log("PIE world ready")
                    late_commands = [
                        f"t.MaxFPS {max(30, target_fps)}",
                        f"r.ScreenPercentage {profile['screen']}",
                        f"r.AntiAliasingMethod {profile['aa']}",
                    ]
                    if not profile["lumen"]:
                        late_commands += ["r.Lumen.DiffuseIndirect.Allow 0", "r.Lumen.Reflections.Allow 0"]
                    if not profile["vsm"]:
                        late_commands += ["r.Shadow.Virtual.Enable 0"]
                    for command in late_commands:
                        try:
                            unreal.SystemLibrary.execute_console_command(None, command)
                        except Exception:
                            pass
                    # The editor loop renders slower than 30 fps here. Slow the
                    # simulation down so ~30 captured frames represent one
                    # second of simulated time and the 30 fps video plays at a
                    # natural speed.
                    try:
                        world = ues.get_game_world()
                        unreal.GameplayStatics.set_global_time_dilation(world, profile["dilation"])
                        log(f"time dilation {profile['dilation']} ({quality})")
                        apply_initial_velocities(world)
                        apply_runtime_constraints(world)
                    except Exception as exc:
                        log("time dilation failed: " + str(exc))
            if state["t0"] is None:
                return
            # Fixed-step recording: one rendered tick == one target-fps frame.
            # We steer the simulation's time dilation each tick so the world
            # advances exactly 1/target_fps per captured frame, independent of
            # how slowly the editor renders. Captured frames therefore stay
            # unique and the encoded video duration matches simulation time.
            now = time.time()
            last_tick = state.get("last_tick")
            state["last_tick"] = now
            if last_tick is None:
                return
            wall_dt = max(0.001, min(0.5, now - last_tick))
            world = ues.get_game_world()
            try:
                if world is not None:
                    dilation = min(1.0, max(0.05, target_dt / wall_dt))
                    unreal.GameplayStatics.set_global_time_dilation(world, dilation)
                    state["dilation"] = round(dilation, 3)
                    state["fps_checked"] = round(1.0 / wall_dt, 1)
            except Exception:
                pass
            state["sim_elapsed"] = state.get("sim_elapsed", 0.0) + target_dt
            sim_elapsed = state["sim_elapsed"]
            if state.get("audio_serialized") is None:
                state["audio_serialized"] = audio_events()
                state["audio_played"] = set()
            for audio_index, audio_event in enumerate(state.get("audio_serialized") or []):
                if audio_index in state["audio_played"]:
                    continue
                if sim_elapsed >= float(audio_event.get("at", 0.0)):
                    sound = (state.get("sounds") or {}).get(str(audio_event.get("sound", "ambient")))
                    if sound is not None and world is not None:
                        played = False
                        for method_name in ("play_sound_2d", "play_sound2d", "spawn_sound_2d", "spawn_sound2d"):
                            method = getattr(unreal.GameplayStatics, method_name, None)
                            if callable(method):
                                try:
                                    method(world, sound, float(audio_event.get("volume", 0.5)), 1.0)
                                    played = True
                                    break
                                except Exception:
                                    continue
                        if not played:
                            method = getattr(unreal.GameplayStatics, "play_sound_at_location", None)
                            if callable(method):
                                try:
                                    method(
                                        world,
                                        sound,
                                        unreal.Vector(0.0, 0.0, 0.0),
                                        float(audio_event.get("volume", 0.5)),
                                        1.0,
                                    )
                                    played = True
                                except Exception:
                                    pass
                        if not played:
                            state["warnings"].append("audio play failed: no compatible play_sound API")
                    state["audio_played"].add(audio_index)
            if state["initial"] is None and sim_elapsed >= 0.35:
                state["initial"] = sample()
            if world is not None:
                update_camera(world, sim_elapsed)
                _update_ropes(unreal, ues, project)
            if state["frame_index"] < target_fps * max_duration:
                frame_path = os.path.join(frames_dir, f"frame_{state['frame_index']:03d}.png")
                capture_frame(frame_path)
                state["frame_index"] += 1
            current = sample()
            if current:
                if state.get("settle_ref") is None:
                    state["settle_ref"] = current
                    state["settle_ref_time"] = sim_elapsed
                elif sim_elapsed - state.get("settle_ref_time", 0.0) >= 0.25:
                    reference = state.get("settle_ref") or {}
                    moved = max(
                        (math.dist(reference[name], current[name]) for name in current if name in reference),
                        default=999.0,
                    )
                    if moved < 0.8:
                        if state.get("settle_since") is None:
                            state["settle_since"] = sim_elapsed
                    else:
                        state["settle_since"] = None
                    state["settle_ref"] = current
                    state["settle_ref_time"] = sim_elapsed
            if (
                not fixed_duration
                and
                sim_elapsed >= 0.9
                and state.get("settle_since") is not None
                and sim_elapsed - state["settle_since"] >= 0.5
            ):
                state["after"] = current
                state["finish_elapsed"] = sim_elapsed
                state["done"] = True
                finish()
            elif sim_elapsed >= max_duration or state["frame_index"] >= target_fps * max_duration:
                state["after"] = current
                state["finish_elapsed"] = sim_elapsed
                state["done"] = True
                finish()
        except Exception as exc:
            state["errors"].append({"severity": "error", "code": "E_UE_PLAY", "message": str(exc)})
            try:
                finish()
            except Exception:
                pass

    state["handle"] = unreal.register_slate_post_tick_callback(tick)
    log("play mode registered")


def _run_mrq(unreal, request: dict, report: dict, report_path: str, started: float) -> None:
    """Offline render path: Level Sequence + Camera Cut + Movie Render Queue PIE."""
    import glob
    import shutil
    import traceback

    from agentviewer.checks import run_checks
    from agentviewer.execution import ExecutionError, GraphExecutor

    project = request["project"]
    run_dir = os.environ.get("AGENTVIEWER_RUN_DIR", "")
    quality = str(request.get("quality") or "high").lower()
    profiles = {
        "high": (1280, 720),
        "balanced": (960, 540),
        "draft": (640, 360),
    }
    width, height = profiles.get(quality, profiles["high"])
    aspect = str(request.get("aspect") or "16:9")
    if aspect.lower() in ("9:16", "vertical", "portrait"):
        width, height = height, width
        aspect = "9:16"
    target_fps = int(request.get("fps") or 30)
    if target_fps not in (30, 60):
        target_fps = 30
    duration = max(0.5, min(20.0, float(request.get("duration") or 4.0)))
    frame_count = max(2, int(round(target_fps * duration)))
    safe_id = re.sub(r"[^A-Za-z0-9_]", "_", str(request.get("runId", "run")))
    frames_dir = os.path.join(run_dir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    output_dir = os.path.join(run_dir, "mrq")
    os.makedirs(output_dir, exist_ok=True)

    ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    runtime = UERuntime(unreal, project, simulate_dynamic=True)

    state = {
        "frame": 0,
        "pre_labels": _actor_label_set(unreal),
        "started": False,
        "start_time": 0.0,
        "initial": None,
        "last": None,
        "done": False,
        "errors": [],
        "warnings": [],
        "sequence": None,
        "sequence_asset": "",
        "original_map_path": "",
        "temp_map_path": "",
        "job": None,
        "executor": None,
        "frames": [],
        "trace": [],
        "variables": {},
    }

    def log(message: str) -> None:
        unreal.log("[agentViewer-mrq] " + message)

    def finish() -> None:
        if state["done"]:
            return
        state["done"] = True
        try:
            frames = sorted(glob.glob(os.path.join(output_dir, "**", "*.png"), recursive=True))
            frames = [path for path in frames if os.path.getsize(path) > 0]
            copied = []
            for index, source in enumerate(frames):
                target = os.path.join(frames_dir, f"frame_{index:03d}.png")
                shutil.copyfile(source, target)
                copied.append(target)
            artifacts: dict = {"runDir": run_dir, "frames": copied, "frameCount": len(copied)}
            if copied:
                artifacts["screenshotBefore"] = copied[0]
                artifacts["screenshot"] = copied[-1]
            motions = {}
            initial = state.get("initial") or {}
            last = state.get("last") or {}
            for name, start_loc in initial.items():
                end_loc = last.get(name)
                if end_loc:
                    motions[name] = math.dist(start_loc, end_loc)
            diagnostics = state["errors"] + [
                {"severity": "warning", "code": "W_UE_SCENE", "message": msg} for msg in runtime.warnings
            ] + [
                {"severity": "warning", "code": "W_UE_MRQ", "message": msg} for msg in state["warnings"]
            ]
            checks = run_checks(
                project.get("tests", []),
                state["variables"],
                state["trace"],
                runtime.scene_actions,
                artifacts,
                motions,
            )
            ok = (
                not state["errors"]
                and bool(copied)
                and all(check["passed"] for check in checks)
            )
            report.update(
                {
                    "ok": ok,
                    "seed": request.get("seed", 1),
                    "trace": state["trace"],
                    "variables": state["variables"],
                    "sceneActions": runtime.scene_actions,
                    "checks": checks,
                    "diagnostics": diagnostics,
                    "artifacts": artifacts,
                    "engine": {"name": "Unreal Engine", "version": _engine_version(unreal)},
                    "mode": "mrq",
                    "motions": motions,
                    "fps": target_fps,
                    "aspect": aspect,
                    "lighting": str((project.get("lighting") or {}).get("preset") or "outdoor"),
                    "videoSeconds": round(len(copied) / float(target_fps), 2),
                    "recordSeconds": round(len(copied) / float(target_fps), 2),
                    "wallRecordSeconds": round(time.time() - state["start_time"], 2) if state["start_time"] else 0,
                    "mrq": {
                        "sequence": state["sequence"],
                        "outputDir": output_dir,
                        "frames": len(copied),
                        "requestedFrames": frame_count,
                        "resolution": [width, height],
                    },
                }
            )
        except Exception:
            report["diagnostics"].append(
                {"severity": "error", "code": "E_UE_MRQ_REPORT", "message": traceback.format_exc(limit=4)}
            )
            report["ok"] = False
        keep_open = _keep_editor_open(request)
        if keep_open:
            _cleanup_new_actors(unreal, state.get("pre_labels") or set())
        report["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
        _write_report(report_path, report)
        try:
            unreal.unregister_slate_post_tick_callback(state["handle"])
        except Exception:
            pass
        if not keep_open:
            try:
                unreal.SystemLibrary.quit_editor()
            except Exception:
                pass

    def setup_mrq() -> None:
        persistent_mode = _keep_editor_open(request)
        original_map = _editor_world_package(unreal)
        state["original_map_path"] = original_map
        if persistent_mode and original_map:
            try:
                unreal.EditorLoadingAndSavingUtils.save_current_level()
            except Exception:
                pass
        temp_map = (
            f"/Game/AgentViewer/Maps/AVMRQ_{safe_id}"
            if persistent_mode
            else "/Game/AgentViewer/Maps/AVMRQMap"
        )
        state["temp_map_path"] = temp_map
        if persistent_mode:
            try:
                _cleanup_stale_mrq_assets(
                    unreal,
                    {path for path in (original_map, _editor_world_package(unreal)) if path},
                )
            except Exception:
                pass
        runtime.apply_scene()
        prims = (project.get("scene") or {}).get("prims", [])
        points = [((p.get("transform") or {}).get("location") or [0, 0, 0]) for p in prims]
        if points:
            center = [sum(float(p[i]) for p in points) / len(points) for i in range(3)]
            spread = max(800.0, max(math.dist([float(v) for v in p], center) for p in points) * 1.5 + 500.0)
        else:
            center = [0.0, 0.0, 0.0]
            spread = 800.0
        camera_loc = unreal.Vector(center[0] + spread * 1.2, center[1] - spread * 1.2, center[2] + spread * 0.9)
        delta = [center[i] - (camera_loc.x if i == 0 else camera_loc.y if i == 1 else camera_loc.z) for i in range(3)]
        horizontal = math.hypot(delta[0], delta[1]) or 1.0
        yaw = math.degrees(math.atan2(delta[1], delta[0]))
        pitch = math.degrees(math.atan2(delta[2], horizontal))
        camera_cfg = project.get("camera") if isinstance(project.get("camera"), dict) else {}
        camera_rotation = unreal.Rotator(0.0, pitch, yaw)
        camera_fov_value = 60.0
        if str(camera_cfg.get("mode") or "").lower() == "fixed":
            raw_location = camera_cfg.get("location")
            if isinstance(raw_location, (list, tuple)) and len(raw_location) == 3:
                camera_loc = unreal.Vector(
                    float(raw_location[0]), float(raw_location[1]), float(raw_location[2])
                )
            raw_rotation = camera_cfg.get("rotation")
            if isinstance(raw_rotation, (list, tuple)) and len(raw_rotation) == 3:
                camera_rotation = unreal.Rotator(
                    float(raw_rotation[2]), float(raw_rotation[0]), float(raw_rotation[1])
                )
            try:
                camera_fov_value = float(camera_cfg.get("fov") or 60.0)
            except (TypeError, ValueError):
                camera_fov_value = 60.0
        camera = eas.spawn_actor_from_class(unreal.CameraActor, camera_loc, camera_rotation)
        camera.set_actor_label("AVMRQCamera")
        try:
            camera.get_editor_property("camera_component").set_editor_property("field_of_view", camera_fov_value)
        except Exception:
            pass
        # Lighting rig (same presets as the realtime play path).
        light_presets = {
            "outdoor": {"sun": 10.0, "sky": 1.5, "pitch": -40.0, "yaw": 30.0, "color": (1.0, 0.98, 0.94)},
            "studio": {"sun": 14.0, "sky": 1.0, "pitch": -55.0, "yaw": 45.0, "color": (1.0, 1.0, 1.0)},
            "night": {"sun": 1.5, "sky": 0.5, "pitch": -30.0, "yaw": 20.0, "color": (0.55, 0.65, 1.0)},
            "sunset": {"sun": 9.0, "sky": 1.0, "pitch": -12.0, "yaw": 25.0, "color": (1.0, 0.55, 0.3)},
        }
        light_name = str((project.get("lighting") or {}).get("preset") or "outdoor").lower()
        light = light_presets.get(light_name, light_presets["outdoor"])
        try:
            sun = eas.spawn_actor_from_class(
                unreal.DirectionalLight,
                unreal.Vector(center[0] + spread, center[1] - spread, center[2] + spread * 2),
                unreal.Rotator(0.0, light["pitch"], light["yaw"]),
            )
            sun_component = sun.get_editor_property("light_component")
            sun_component.set_editor_property("intensity", light["sun"])
            try:
                sun_component.set_editor_property(
                    "light_color",
                    unreal.Color(
                        int(light["color"][0] * 255), int(light["color"][1] * 255), int(light["color"][2] * 255), 255
                    ),
                )
            except Exception:
                pass
        except Exception:
            pass
        try:
            sky = eas.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(*center))
            try:
                sky.get_editor_property("light_component").set_editor_property("intensity", light["sky"])
            except Exception:
                pass
            eas.spawn_actor_from_class(unreal.SkyAtmosphere, unreal.Vector(*center))
        except Exception:
            pass
        # Save the authored map before creating sequence bindings for MRQ.
        early_world = ues.get_editor_world() if hasattr(ues, "get_editor_world") else None
        if early_world is None:
            early_world = unreal.EditorLevelLibrary.get_editor_world()
        state["early_map_saved"] = False
        try:
            state["early_map_saved"] = bool(
                unreal.EditorLoadingAndSavingUtils.save_map(early_world, temp_map)
            )
        except Exception:
            pass
        tools = unreal.AssetToolsHelpers.get_asset_tools()
        sequence = tools.create_asset(
            f"AVSeq_{safe_id}", "/Game/AgentViewer", unreal.LevelSequence, unreal.LevelSequenceFactoryNew()
        )
        if sequence is None:
            raise RuntimeError("could not create LevelSequence")
        sequence.set_display_rate(unreal.FrameRate(target_fps, 1))
        sequence.set_playback_start(0)
        sequence.set_playback_end(frame_count)
        try:
            binding = sequence.add_spawnable_from_instance(camera)
        except Exception:
            binding = sequence.add_possessable(camera)
        binding_id = sequence.get_binding_id(binding)
        cut_track = sequence.add_track(unreal.MovieSceneCameraCutTrack)
        cut_section = None
        add_cut = getattr(cut_track, "add_new_camera_cut", None)
        if callable(add_cut):
            cut_section = add_cut(binding_id, unreal.FrameNumber(0))
        if cut_section is None:
            cut_section = cut_track.add_section()
            try:
                cut_section.set_editor_property("camera_binding_id", binding_id)
            except Exception:
                try:
                    cut_section.set_camera_binding_id(binding_id)
                except Exception:
                    pass
        try:
            cut_section.set_range(0, frame_count)
        except Exception:
            try:
                cut_section.set_range(unreal.FrameNumber(0), unreal.FrameNumber(frame_count))
            except Exception:
                pass
        state["sequence"] = sequence.get_path_name()
        state["sequence_asset"] = _package_path(sequence.get_path_name())
        try:
            unreal.EditorAssetLibrary.save_loaded_asset(sequence)
        except Exception:
            pass
        map_path = temp_map
        map_saved = False
        try:
            if state.get("early_map_saved") or unreal.EditorAssetLibrary.does_asset_exist(map_path):
                map_saved = True
            else:
                world = ues.get_editor_world() if hasattr(ues, "get_editor_world") else None
                if world is None:
                    world = unreal.EditorLevelLibrary.get_editor_world()
                world_package = _package_path(world.get_path_name())
                if world_package == _package_path(map_path):
                    map_saved = bool(unreal.EditorLoadingAndSavingUtils.save_current_level())
                else:
                    map_saved = bool(unreal.EditorLoadingAndSavingUtils.save_map(world, map_path))
                    if not map_saved:
                        try:
                            map_saved = bool(unreal.EditorLoadingAndSavingUtils.save_current_level())
                        except Exception:
                            map_saved = False
        except Exception:
            try:
                map_saved = bool(unreal.EditorLoadingAndSavingUtils.save_current_level())
                if map_saved:
                    map_path = unreal.EditorLevelLibrary.get_editor_world().get_path_name()
            except Exception:
                map_saved = False
        if not map_saved:
            raise RuntimeError("could not save current map for MRQ")
        subsystem = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
        queue = subsystem.get_queue()
        job = queue.allocate_new_job(unreal.MoviePipelineExecutorJob)
        job.set_editor_property("job_name", f"AgentViewer_{safe_id}")
        job.set_editor_property("sequence", unreal.SoftObjectPath(sequence.get_path_name()))
        job.set_editor_property("map", unreal.SoftObjectPath(map_path))
        config = job.get_configuration()
        output = config.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
        output.set_editor_property("output_directory", unreal.DirectoryPath(output_dir))
        output.set_editor_property("file_name_format", "frame_{frame_number}")
        output.set_editor_property("output_resolution", unreal.IntPoint(width, height))
        output.set_editor_property("use_custom_frame_rate", True)
        output.set_editor_property("output_frame_rate", unreal.FrameRate(target_fps, 1))
        output.set_editor_property("override_existing_output", True)
        output.set_editor_property("zero_pad_frame_numbers", 4)
        png_cls = getattr(unreal, "MoviePipelineImageSequenceOutput_PNG", None)
        if png_cls is not None:
            config.find_or_add_setting_by_class(png_cls)
        pass_cls = getattr(unreal, "MoviePipelineDeferredPassBase", None)
        if pass_cls is not None:
            config.find_or_add_setting_by_class(pass_cls)
        else:
            state["warnings"].append("MoviePipelineDeferredPassBase unavailable")
        executor_cls = getattr(unreal, "MoviePipelinePIEExecutor", None)
        if executor_cls is None:
            raise RuntimeError("MoviePipelinePIEExecutor unavailable")
        state["executor"] = subsystem.render_queue_with_executor(executor_cls)
        if state["executor"] is None:
            raise RuntimeError("MRQ executor did not start")
        state["started"] = True
        state["start_time"] = time.time()
        log("MRQ started")

        # Execute the graph for trace/scene assertions (physics runs in MRQ PIE).
        for graph in project.get("graphs", []):
            try:
                executor = GraphExecutor(project, graph, runtime)
                executor.run()
                state["trace"].extend(executor.trace)
                state["variables"].update(executor.variables)
            except ExecutionError as exc:
                state["errors"].append(
                    {"severity": "error", "code": "E_RUNTIME", "message": str(exc), "graph": graph.get("id")}
                )

    def tick(_dt) -> None:
        state["frame"] += 1
        try:
            cancel_file = os.environ.get("AGENTVIEWER_CANCEL_FILE", "")
            if cancel_file and os.path.exists(cancel_file):
                state["warnings"].append("render cancelled")
                finish()
                return
            if state["frame"] == 3:
                try:
                    setup_mrq()
                except Exception as exc:
                    state["errors"].append(
                        {"severity": "error", "code": "E_UE_MRQ", "message": f"{type(exc).__name__}: {exc}"}
                    )
                    finish()
                return
            if not state["started"] or state["done"]:
                return
            world = ues.get_game_world()
            if world is not None and not state.get("physics_ready"):
                state["physics_ready"] = True
                try:
                    for prim in project.get("scene", {}).get("prims", []) or []:
                        physics = prim.get("physics") or {}
                        velocity = physics.get("initialVelocity")
                        if physics.get("body") != "dynamic" or not (
                            isinstance(velocity, (list, tuple)) and len(velocity) == 3
                        ):
                            continue
                        actor = _game_actor(unreal, ues, str(prim.get("name")))
                        if actor is None:
                            continue
                        component = actor.static_mesh_component
                        vector = unreal.Vector(float(velocity[0]), float(velocity[1]), float(velocity[2]))
                        applied = False
                        setter = getattr(component, "set_physics_linear_velocity", None)
                        if callable(setter):
                            try:
                                setter(vector, False)
                                applied = True
                            except Exception:
                                applied = False
                        if not applied:
                            impulse = getattr(component, "add_impulse", None)
                            if callable(impulse):
                                try:
                                    impulse(vector, unreal.Vector(0.0, 0.0, 0.0), False)
                                    applied = True
                                except Exception:
                                    pass
                        if not applied:
                            state["warnings"].append(f"initial velocity failed for {prim.get('name')}")
                    for cfg in project.get("constraints", []) or []:
                        label = (
                            "AVConstraint_" + str(cfg.get("actor1") or "") + "_" + str(cfg.get("actor2") or "")
                        )
                        constraint_actor = None
                        for candidate in unreal.GameplayStatics.get_all_actors_of_class(
                            world, unreal.PhysicsConstraintActor
                        ):
                            if candidate.get_actor_label() == label:
                                constraint_actor = candidate
                                break
                        if constraint_actor is None:
                            continue
                        component = None
                        getter = getattr(constraint_actor, "get_constraint_comp", None)
                        if callable(getter):
                            component = getter()
                        if component is None:
                            continue
                        actor1 = _game_actor(unreal, ues, str(cfg.get("actor1") or ""))
                        actor2 = _game_actor(unreal, ues, str(cfg.get("actor2") or ""))
                        if actor1 is None or actor2 is None:
                            continue
                        component.set_constrained_components(
                            actor1.static_mesh_component, "", actor2.static_mesh_component, ""
                        )
                        linear_cls = getattr(unreal, "LinearConstraintMotion", None)
                        angular_cls = getattr(unreal, "AngularConstraintMotion", None)
                        locked = None
                        for name in ("LOCKED", "LCM_LOCKED"):
                            if linear_cls is not None:
                                locked = getattr(linear_cls, name, None)
                            if locked is not None:
                                break
                        limited = None
                        for name in ("LIMITED", "ACM_LIMITED"):
                            if angular_cls is not None:
                                limited = getattr(angular_cls, name, None)
                            if limited is not None:
                                break
                        if locked is not None:
                            for method_name in ("set_linear_x_limit", "set_linear_y_limit", "set_linear_z_limit"):
                                getattr(component, method_name)(locked, 0.0)
                        if limited is not None:
                            component.set_angular_swing1_limit(limited, float(cfg.get("swingLimit", 60.0)))
                            component.set_angular_swing2_limit(limited, 10.0)
                            component.set_angular_twist_limit(limited, 10.0)
                except Exception as exc:
                    state["warnings"].append(f"MRQ physics setup failed: {exc}")
            if world is not None:
                _update_ropes(unreal, ues, project)
                current = {}
                for prim in _dynamic_prims(project):
                    prim_name = str(prim.get("name") or "")
                    loc = _actor_location(unreal, ues, prim_name) if prim_name else None
                    if loc is not None:
                        current[prim_name] = loc
                if current:
                    if state["initial"] is None:
                        state["initial"] = current
                    state["last"] = current
            files = [p for p in glob.glob(os.path.join(output_dir, "**", "*.png"), recursive=True) if os.path.getsize(p) > 0]
            active = None
            try:
                subsystem = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)
                active = subsystem.get_active_executor()
            except Exception:
                active = None
            elapsed = time.time() - state["start_time"]
            if (
                len(files) >= frame_count
                or (active is None and elapsed > 3.0)
                or elapsed > 240.0
            ):
                if elapsed > 240.0:
                    state["warnings"].append("MRQ timed out while waiting for frames")
                finish()
        except Exception as exc:
            state["errors"].append({"severity": "error", "code": "E_UE_MRQ_TICK", "message": str(exc)})
            try:
                finish()
            except Exception:
                pass

    state["handle"] = unreal.register_slate_post_tick_callback(tick)
    log("mrq mode registered")


def main() -> int:
    request_path = os.environ.get("AGENTVIEWER_REQUEST")
    report_path = os.environ.get("AGENTVIEWER_REPORT")
    root = os.environ.get("AGENTVIEWER_ROOT")
    if not request_path or not report_path or not root:
        return 2
    started = time.perf_counter()
    deferred = False
    keep_open = os.environ.get("AGENTVIEWER_KEEP_EDITOR_OPEN", "").lower() in ("1", "true", "yes")
    request = None
    report = {
        "ok": False,
        "backend": "ue",
        "seed": 1,
        "durationMs": 0,
        "diagnostics": [],
        "trace": [],
        "variables": {},
        "sceneActions": [],
        "checks": [],
        "artifacts": {},
    }
    try:
        import unreal  # noqa: F401  (only importable inside the engine)
        sys.path.insert(0, root)
        from agentviewer.checks import run_checks
        from agentviewer.execution import ExecutionError, GraphExecutor

        with open(request_path, encoding="utf-8") as handle:
            request = json.load(handle)
        keep_open = keep_open or _keep_editor_open(request)
        if request.get("mode") in ("play", "mrq"):
            if request.get("mode") == "mrq":
                _run_mrq(unreal, request, report, report_path, started)
            else:
                _run_play(unreal, request, report, report_path, started)
            deferred = True
            return 0
        project = request["project"]
        run_dir = os.environ.get("AGENTVIEWER_RUN_DIR", "")
        runtime = UERuntime(unreal, project)
        runtime.apply_scene()

        trace: list[dict] = []
        variables: dict = {}
        errors: list[dict] = []
        for graph in project.get("graphs", []):
            try:
                executor = GraphExecutor(project, graph, runtime)
                executor.run()
                trace.extend(executor.trace)
                variables.update(executor.variables)
            except ExecutionError as exc:
                errors.append(
                    {"severity": "error", "code": "E_RUNTIME", "message": str(exc), "graph": graph.get("id")}
                )

        diagnostics = errors + [
            {"severity": "warning", "code": "W_UE_SCENE", "message": message} for message in runtime.warnings
        ]
        artifacts: dict = {}
        if request.get("capture"):
            artifacts = _capture_screenshot(unreal, project, run_dir, request.get("runId", ""), diagnostics)

        checks = run_checks(project.get("tests", []), variables, trace, runtime.scene_actions, artifacts)

        report.update(
            {
                "ok": not errors and all(check["passed"] for check in checks),
                "seed": request.get("seed", 1),
                "trace": trace,
                "variables": variables,
                "sceneActions": runtime.scene_actions,
                "checks": checks,
                "diagnostics": diagnostics,
                "artifacts": artifacts,
                "engine": {"name": "Unreal Engine", "version": _engine_version(unreal)},
            }
        )
    except Exception:
        report["diagnostics"].append(
            {
                "severity": "error",
                "code": "E_UE_BRIDGE",
                "message": "bridge crashed: " + traceback.format_exc(limit=4),
            }
        )
    finally:
        if not deferred:
            report["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
            try:
                _write_report(report_path, report)
            except Exception:
                pass
            if not keep_open:
                try:
                    import unreal

                    unreal.SystemLibrary.quit_editor()
                except Exception:
                    pass
    return 0


if os.environ.get("AGENTVIEWER_BRIDGE_NO_AUTORUN", "").lower() not in ("1", "true", "yes"):
    main()
