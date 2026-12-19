"""Persistent HTTP tool bridge running inside the UE editor.

The editor Python plugin (= this module) owns a local HTTP server. Network
threads enqueue commands; a Slate post-tick callback drains them on the game
thread. Nothing here launches UnrealEditor per request: the open editor is the
tool service.

HTTP contract (shared by every agentViewer application driver):
  GET  /health        -> {ok, application, version, capabilities?}
  GET  /capabilities  -> {ok, actions:[...]}
  GET  /state         -> {ok, state:{...}}
  POST /invoke        -> {ok, result}  body {action, arguments}
"""

from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import unreal
except Exception:  # allows unit tests / HTTP contract tests outside UE
    unreal = None

BRIDGE_VERSION = "0.1.0"
LABEL_PREFIX = "AV_"
ACTIONS = {
    "state.get": "Return current map and AgentViewer-created actors.",
    "scene.apply": "Clear AgentViewer actors, then apply scene IR to the current level.",
    "scene.clear": "Remove only actors created by AgentViewer (AV_ prefix).",
    "actor.spawn": "Spawn one primitive/light/camera and return its label.",
    "actor.set_transform": "Move/rotate/scale an AgentViewer actor.",
    "actor.set_material": "Apply material preset/color to an AgentViewer mesh actor.",
    "actor.set_physics": "Set dynamic physics properties on an AgentViewer mesh actor.",
    "actor.delete": "Delete one AgentViewer actor.",
    "world.save": "Save the current level.",
}


def _vec(values, default=(0.0, 0.0, 0.0)):
    values = list(values) if values else list(default)
    return float(values[0]), float(values[1]), float(values[2])


def _asset_path(source):
    if not source or not str(source).startswith("engine:"):
        return None
    raw = str(source)[len("engine:") :]
    leaf = raw.rsplit("/", 1)[-1]
    return raw if "." in leaf else f"{raw}.{leaf}"


def _shape_source(shape):
    name = str(shape or "cube").strip().lower()
    return {
        "cube": "/Engine/BasicShapes/Cube",
        "box": "/Engine/BasicShapes/Cube",
        "sphere": "/Engine/BasicShapes/Sphere",
        "cylinder": "/Engine/BasicShapes/Cylinder",
        "cone": "/Engine/BasicShapes/Cone",
        "plane": "/Engine/BasicShapes/Plane",
    }.get(name, "/Engine/BasicShapes/Cube")


def _label(name):
    name = str(name or "prim")
    return name if name.startswith(LABEL_PREFIX) else LABEL_PREFIX + name


def _subsystem():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def _find_actor(name):
    if unreal is None:
        return None
    target = _label(name)
    for actor in _subsystem().get_all_level_actors():
        try:
            if actor.get_actor_label() == target:
                return actor
        except Exception:
            continue
    return None


def _av_actors():
    if unreal is None:
        return []
    actors = []
    for actor in _subsystem().get_all_level_actors():
        try:
            if str(actor.get_actor_label()).startswith(LABEL_PREFIX):
                actors.append(actor)
        except Exception:
            continue
    return actors


def _clear_av():
    actors = _av_actors()
    subsystem = _subsystem()
    removed = 0
    for actor in actors:
        try:
            subsystem.destroy_actor(actor)
            removed += 1
        except Exception:
            pass
    return removed


def _world():
    try:
        return unreal.EditorLevelLibrary.get_editor_world()
    except Exception:
        return None


def _engine_version():
    try:
        return str(unreal.SystemLibrary.get_engine_version())
    except Exception:
        return "unknown"


def _project_dir():
    try:
        return str(unreal.Paths.project_dir())
    except Exception:
        return ""


def _actor_summary(actor):
    try:
        loc = actor.get_actor_location()
        rot = actor.get_actor_rotation()
        scale = actor.get_actor_scale3d()
        return {
            "label": actor.get_actor_label(),
            "class": actor.get_class().get_name(),
            "location": [round(loc.x, 2), round(loc.y, 2), round(loc.z, 2)],
            "rotation": [round(rot.pitch, 2), round(rot.yaw, 2), round(rot.roll, 2)],
            "scale": [round(scale.x, 3), round(scale.y, 3), round(scale.z, 3)],
        }
    except Exception:
        return {"label": "?", "class": "?", "error": True}


def _state():
    world = _world()
    actors = [_actor_summary(actor) for actor in _av_actors()[:150]]
    return {
        "application": "ue",
        "engine": _engine_version(),
        "projectDir": _project_dir(),
        "map": world.get_name() if world is not None else "",
        "actors": actors,
        "actorCount": len(actors),
        "actions": sorted(ACTIONS),
    }


def _apply_material(actor, material, warnings):
    if not isinstance(material, dict):
        return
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
    if not color:
        return
    try:
        base = unreal.EditorAssetLibrary.load_asset("/Engine/BasicShapes/BasicShapeMaterial")
        component = actor.static_mesh_component
        create_fn = getattr(component, "create_dynamic_material_instance", None)
        mid = create_fn(0, base) if callable(create_fn) else None
        if mid is None:
            mid = unreal.MaterialLibrary.create_dynamic_material_instance(actor, base)
        mid.set_vector_parameter_value("Color", unreal.LinearColor(float(color[0]), float(color[1]), float(color[2]), 1.0))
        for param, key in (("Metallic", "metallic"), ("Roughness", "roughness")):
            if key in material:
                try:
                    mid.set_scalar_parameter_value(param, float(material[key]))
                except Exception:
                    pass
        component.set_material(0, mid)
    except Exception as exc:
        warnings.append(f"material failed: {exc}")


def _set_physics(component, physics, warnings):
    if not isinstance(physics, dict):
        return
    try:
        component.set_mobility(unreal.ComponentMobility.MOVABLE)
        if str(physics.get("body") or "").lower() == "dynamic":
            component.set_collision_profile_name("BlockAll")
            component.set_simulate_physics(True)
            for key in ("mass",):
                if key in physics:
                    try:
                        component.set_editor_property("mass_override", float(physics[key]))
                    except Exception:
                        try:
                            component.set_mass_override(float(physics[key]))
                        except Exception:
                            pass
    except Exception as exc:
        warnings.append(f"physics failed: {exc}")


def _spawn_transform(actor, transform):
    rotation = _vec((transform or {}).get("rotation"), (0.0, 0.0, 0.0))
    scale = _vec((transform or {}).get("scale"), (1.0, 1.0, 1.0))
    actor.set_actor_rotation(unreal.Rotator(rotation[2], rotation[0], rotation[1]), False)
    actor.set_actor_scale3d(unreal.Vector(*scale))


def _spawn_prim(prim, warnings):
    name = str(prim.get("name") or prim.get("id") or "prim")
    transform = prim.get("transform") or {}
    location = _vec(transform.get("location"))
    kind = str(prim.get("kind") or "mesh")
    subsystem = _subsystem()
    if kind == "light":
        light_cfg = prim.get("light") if isinstance(prim.get("light"), dict) else {}
        light_type = str(light_cfg.get("type") or "point").lower()
        if light_type == "spot":
            actor = subsystem.spawn_actor_from_class(
                unreal.SpotLight, unreal.Vector(*location), unreal.Rotator(0.0, 0.0, 0.0)
            )
            component = actor.get_editor_property("spot_light_component")
        elif light_type == "directional":
            actor = subsystem.spawn_actor_from_class(
                unreal.DirectionalLight, unreal.Vector(*location), unreal.Rotator(0.0, 0.0, 0.0)
            )
            component = actor.get_editor_property("light_component")
        else:
            actor = subsystem.spawn_actor_from_class(
                unreal.PointLight, unreal.Vector(*location), unreal.Rotator(0.0, 0.0, 0.0)
            )
            component = actor.get_editor_property("point_light_component")
        try:
            default_intensity = 1500.0 if light_type == "point" else (3000.0 if light_type == "spot" else 5.0)
            component.set_editor_property("intensity", float(light_cfg.get("intensity", default_intensity)))
            if light_type in ("point", "spot"):
                component.set_editor_property("attenuation_radius", float(light_cfg.get("radius", 1200)))
        except Exception as exc:
            warnings.append(f"light config failed: {exc}")
        actor.set_actor_label(_label(name))
        _spawn_transform(actor, transform)
        return actor
    if kind == "camera":
        actor = subsystem.spawn_actor_from_class(
            unreal.CameraActor, unreal.Vector(*location), unreal.Rotator(0.0, 0.0, 0.0)
        )
        try:
            fov = float((prim.get("camera") or {}).get("fov") or 60.0)
            actor.get_editor_property("camera_component").set_editor_property("field_of_view", fov)
        except Exception:
            pass
        actor.set_actor_label(_label(name))
        _spawn_transform(actor, transform)
        return actor
    actor = subsystem.spawn_actor_from_class(
        unreal.StaticMeshActor, unreal.Vector(*location), unreal.Rotator(0.0, 0.0, 0.0)
    )
    asset_path = _asset_path(prim.get("source"))
    if asset_path:
        mesh = unreal.load_asset(asset_path)
        if mesh is None:
            warnings.append(f"missing asset {asset_path} for prim {name}")
        else:
            component = actor.static_mesh_component
            component.set_editor_property("static_mesh", mesh)
            component.set_mobility(unreal.ComponentMobility.MOVABLE)
            if str((prim.get("physics") or {}).get("body") or "").lower() == "dynamic":
                _set_physics(component, prim.get("physics") or {}, warnings)
            _apply_material(actor, prim.get("material") or {}, warnings)
            if prim.get("visualOnly") or prim.get("collision") == "none":
                try:
                    component.set_collision_profile_name("NoCollision")
                except Exception:
                    pass
    actor.set_actor_label(_label(name))
    _spawn_transform(actor, transform)
    return actor


def _apply_project(project):
    warnings = []
    prims = (project.get("scene") or {}).get("prims") or []
    if not isinstance(prims, list):
        raise ValueError("project.scene.prims must be a list")
    _clear_av()
    for prim in prims:
        if not isinstance(prim, dict):
            continue
        try:
            _spawn_prim(prim, warnings)
        except Exception as exc:
            warnings.append(f"spawn {prim.get('name') or prim.get('id')} failed: {exc}")
    constraints = project.get("constraints") or []
    if constraints:
        warnings.append("persistent bridge currently applies scene prims; constraint setup uses the render pipeline")
    return {
        "requested": len(prims),
        "spawned": len(_av_actors()),
        "warnings": warnings,
        "state": _state(),
    }


def _invoke_actor_transform(arguments):
    actor = _find_actor(arguments.get("name") or arguments.get("label") or "")
    if actor is None:
        raise ValueError("AgentViewer actor not found")
    location = arguments.get("location")
    rotation = arguments.get("rotation")
    scale = arguments.get("scale")
    if location is not None:
        actor.set_actor_location(unreal.Vector(*_vec(location)), False, False)
    if rotation is not None:
        rot = _vec(rotation, (0.0, 0.0, 0.0))
        actor.set_actor_rotation(unreal.Rotator(rot[2], rot[0], rot[1]), False)
    if scale is not None:
        actor.set_actor_scale3d(unreal.Vector(*_vec(scale, (1.0, 1.0, 1.0))))
    return _actor_summary(actor)


def dispatch(action, arguments):
    if unreal is None:
        raise RuntimeError("unreal module unavailable")
    arguments = arguments if isinstance(arguments, dict) else {}
    if action == "state.get":
        return _state()
    if action == "scene.clear":
        removed = _clear_av()
        return {"removed": removed, "state": _state()}
    if action == "scene.apply":
        project = arguments.get("project")
        if not isinstance(project, dict):
            raise ValueError("scene.apply requires project")
        return _apply_project(project)
    if action == "actor.spawn":
        warnings = []
        name = str(arguments.get("name") or "prim")
        prim = {
            "id": name,
            "name": name,
            "kind": arguments.get("kind") or "mesh",
            "source": arguments.get("source") or _shape_source(arguments.get("shape")),
            "transform": {
                "location": arguments.get("location") or [0, 0, 0],
                "rotation": arguments.get("rotation") or [0, 0, 0],
                "scale": arguments.get("scale") or [1, 1, 1],
            },
            "material": arguments.get("material") or {},
            "physics": arguments.get("physics") or {},
        }
        actor = _spawn_prim(prim, warnings)
        return {"actor": _actor_summary(actor), "warnings": warnings}
    if action == "actor.set_transform":
        return _invoke_actor_transform(arguments)
    if action == "actor.set_material":
        actor = _find_actor(arguments.get("name") or arguments.get("label") or "")
        if actor is None:
            raise ValueError("AgentViewer actor not found")
        warnings = []
        _apply_material(actor, arguments.get("material") or {}, warnings)
        return {"actor": _actor_summary(actor), "warnings": warnings}
    if action == "actor.set_physics":
        actor = _find_actor(arguments.get("name") or arguments.get("label") or "")
        if actor is None:
            raise ValueError("AgentViewer actor not found")
        warnings = []
        _set_physics(actor.static_mesh_component, arguments.get("physics") or {}, warnings)
        return {"actor": _actor_summary(actor), "warnings": warnings}
    if action == "actor.delete":
        actor = _find_actor(arguments.get("name") or arguments.get("label") or "")
        if actor is None:
            raise ValueError("AgentViewer actor not found")
        _subsystem().destroy_actor(actor)
        return {"deleted": True, "state": _state()}
    if action == "world.save":
        saved = False
        try:
            saved = bool(unreal.EditorLevelLibrary.save_current_level())
        except Exception:
            try:
                saved = bool(unreal.EditorLoadingAndSavingUtils.save_current_level())
            except Exception:
                saved = False
        return {"saved": saved, "state": _state()}
    raise ValueError(f"unknown action: {action}")


class UEEngine:
    """Runs commands on the UE game thread and returns their results."""

    def __init__(self):
        if unreal is None:
            raise RuntimeError("unreal module unavailable")
        self._queue = queue.Queue()
        self._tick_handle = unreal.register_slate_post_tick_callback(self._tick)
        self.started_at = time.time()

    def _tick(self, _delta_seconds):
        for _ in range(16):
            try:
                action, arguments, box, done = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                box["result"] = dispatch(action, arguments)
            except Exception as exc:
                box["error"] = f"{type(exc).__name__}: {exc}"
                try:
                    unreal.log_error(f"[AgentViewerUE] {action} failed: {exc}\n{traceback.format_exc()}")
                except Exception:
                    pass
            finally:
                done.set()

    def call(self, action, arguments, timeout=60.0):
        done = threading.Event()
        box = {}
        self._queue.put((action, arguments or {}, box, done))
        if not done.wait(timeout):
            raise TimeoutError(f"UE command {action} timed out")
        if "error" in box:
            raise RuntimeError(box["error"])
        return box.get("result")

    def health(self):
        return {
            "ok": True,
            "application": "ue",
            "bridgeVersion": BRIDGE_VERSION,
            "engine": _engine_version(),
            "projectDir": _project_dir(),
            "map": (_world().get_name() if _world() is not None else ""),
            "pid": os.getpid(),
            "actions": sorted(ACTIONS),
        }


class BridgeServer:
    def __init__(self, engine, host="127.0.0.1", port=8765, token=""):
        self.engine = engine
        self.token = str(token or "")
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _send(self, status, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self):
                if not bridge.token:
                    return True
                return self.headers.get("X-AgentViewer-Token", "") == bridge.token

            def do_GET(self):
                if not self._authorized():
                    self._send(401, {"ok": False, "error": "unauthorized"})
                    return
                path = self.path.split("?", 1)[0]
                if path == "/health":
                    self._send(200, bridge.engine.health())
                    return
                if path == "/capabilities":
                    self._send(200, {"ok": True, "application": "ue", "actions": sorted(ACTIONS)})
                    return
                if path == "/state":
                    try:
                        state = bridge.engine.call("state.get", {})
                    except Exception as exc:
                        self._send(500, {"ok": False, "error": str(exc)})
                        return
                    self._send(200, {"ok": True, "state": state})
                    return
                self._send(404, {"ok": False, "error": "not found"})

            def do_POST(self):
                if not self._authorized():
                    self._send(401, {"ok": False, "error": "unauthorized"})
                    return
                if self.path.split("?", 1)[0] != "/invoke":
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                except Exception as exc:
                    self._send(400, {"ok": False, "error": f"invalid JSON: {exc}"})
                    return
                action = str(payload.get("action") or "")
                arguments = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
                if action not in ACTIONS:
                    self._send(400, {"ok": False, "error": f"unknown action: {action}"})
                    return
                try:
                    result = bridge.engine.call(action, arguments)
                except TimeoutError as exc:
                    self._send(504, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send(500, {"ok": False, "error": str(exc)})
                    return
                self._send(200, {"ok": True, "result": result})

        self.httpd = ThreadingHTTPServer((host, int(port)), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="AgentViewerUEBridge", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


_SERVER = None


def start_from_environment():
    global _SERVER
    if _SERVER is not None:
        return _SERVER
    if unreal is None:
        raise RuntimeError("unreal module unavailable")
    host = os.environ.get("AGENTVIEWER_UE_BRIDGE_HOST", "127.0.0.1")
    port = int(os.environ.get("AGENTVIEWER_UE_BRIDGE_PORT", "8765"))
    token = os.environ.get("AGENTVIEWER_UE_BRIDGE_TOKEN", "")
    engine = UEEngine()
    _SERVER = BridgeServer(engine, host=host, port=port, token=token).start()
    try:
        unreal.log(f"[AgentViewerUE] persistent bridge listening on http://{host}:{port} ({len(ACTIONS)} actions)")
    except Exception:
        pass
    return _SERVER
