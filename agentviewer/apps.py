"""Generic external-application drivers.

Every application (Unreal Engine today, an editor/creative app tomorrow)
implements the same small HTTP contract:

    GET  /health         -> {ok, application, version, ...}
    GET  /capabilities   -> {ok, actions: [...]}
    GET  /state          -> {ok, state: {...}}
    POST /invoke         -> {ok, result}  body {action, arguments}

agentViewer owns scene IR and works; driver processes only execute actions.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .ir import base_dir

ROOT = base_dir()
APP_ID = re.compile(r"^[a-z0-9_-]{1,32}$")


class AppError(RuntimeError):
    def __init__(self, message: str, *, code: str = "E_APP", status: int = 502):
        super().__init__(message)
        self.code = code
        self.status = status


def _default_configs() -> list[dict[str, Any]]:
    ue_url = os.environ.get("AGENTVIEWER_UE_BRIDGE_URL") or "http://127.0.0.1:8765"
    capcut_url = os.environ.get("AGENTVIEWER_CAPCUT_BRIDGE_URL") or "http://127.0.0.1:8766"
    return [
        {
            "id": "ue",
            "label": "Unreal Engine",
            "kind": "unreal",
            "description": "UE Editor 持久化工具服务（场景编辑/状态/预览）；视频渲染继续走异步 UE 渲染队列。",
            "url": ue_url,
            "enabled": True,
            "tokenEnv": "AGENTVIEWER_UE_BRIDGE_TOKEN",
        },
        {
            "id": "jianying",
            "label": "剪映专业版",
            "kind": "capcut",
            "description": "预留同一驱动协议（media.import / timeline.add_text / project.export）；需单独实现剪映桥。",
            "url": capcut_url,
            "enabled": bool(os.environ.get("AGENTVIEWER_CAPCUT_BRIDGE_URL")),
            "tokenEnv": "AGENTVIEWER_CAPCUT_BRIDGE_TOKEN",
        },
    ]


def load_configs() -> list[dict[str, Any]]:
    config_path = Path(os.environ.get("AGENTVIEWER_APPS_CONFIG") or (ROOT / "apps.json"))
    entries: list[dict[str, Any]] = []
    if config_path.is_file():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            candidate = raw.get("apps") if isinstance(raw, dict) else raw
            if isinstance(candidate, list):
                entries = [item for item in candidate if isinstance(item, dict) and APP_ID.match(str(item.get("id") or ""))]
        except (OSError, json.JSONDecodeError):
            entries = []
    if not entries:
        entries = _default_configs()
    # Environment variables remain useful for per-machine URL overrides.
    for item in entries:
        if item.get("id") == "ue" and os.environ.get("AGENTVIEWER_UE_BRIDGE_URL"):
            item["url"] = os.environ["AGENTVIEWER_UE_BRIDGE_URL"]
        if item.get("id") == "jianying" and os.environ.get("AGENTVIEWER_CAPCUT_BRIDGE_URL"):
            item["url"] = os.environ["AGENTVIEWER_CAPCUT_BRIDGE_URL"]
            item["enabled"] = True
    return entries


def get_config(app_id: str) -> dict[str, Any] | None:
    for item in load_configs():
        if item.get("id") == app_id:
            return item
    return None


def _token(item: dict[str, Any]) -> str:
    token_env = str(item.get("tokenEnv") or "")
    return str(item.get("token") or (os.environ.get(token_env) if token_env else "") or "")


def _request(
    item: dict[str, Any],
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 2.0,
) -> tuple[int, dict[str, Any]]:
    url = str(item.get("url") or "").rstrip("/")
    if not url:
        raise AppError("application bridge URL is not configured", code="E_APP_URL", status=503)
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    token = _token(item)
    if token:
        headers["X-AgentViewer-Token"] = token
    request = urllib.request.Request(url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw or "{}")
        except json.JSONDecodeError:
            body = {"ok": False, "error": raw[:400]}
        raise AppError(str(body.get("error") or f"application returned HTTP {exc.code}"), code="E_APP_HTTP", status=502)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AppError(f"application bridge is offline: {exc}", code="E_APP_OFFLINE", status=503)


def list_apps(timeout: float = 0.8) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in load_configs():
        entry = {
            "id": item.get("id"),
            "label": item.get("label") or item.get("id"),
            "kind": item.get("kind") or "",
            "description": item.get("description") or "",
            "enabled": bool(item.get("enabled", True)),
            "online": False,
            "status": "disabled",
            "capabilities": [],
            "health": {},
        }
        if entry["enabled"]:
            try:
                _, health = _request(item, "/health", timeout=timeout)
                _, capabilities = _request(item, "/capabilities", timeout=timeout)
                entry["online"] = True
                entry["status"] = "online"
                entry["health"] = health if isinstance(health, dict) else {}
                actions = capabilities.get("actions") if isinstance(capabilities, dict) else []
                entry["capabilities"] = [str(action) for action in actions] if isinstance(actions, list) else []
            except AppError as exc:
                entry["status"] = "offline"
                entry["error"] = str(exc)
        result.append(entry)
    return result


def get_state(app_id: str, timeout: float = 10.0) -> dict[str, Any]:
    item = get_config(app_id)
    if item is None:
        raise AppError(f"unknown application {app_id}", code="E_APP_UNKNOWN", status=404)
    if not item.get("enabled", True):
        raise AppError(f"application {app_id} is disabled", code="E_APP_DISABLED", status=409)
    _, body = _request(item, "/state", timeout=timeout)
    if not body.get("ok", True):
        raise AppError(str(body.get("error") or "state failed"), code="E_APP_STATE", status=502)
    return body.get("state") if isinstance(body.get("state"), dict) else body


def invoke(app_id: str, action: str, arguments: dict[str, Any] | None = None, timeout: float = 60.0) -> Any:
    item = get_config(app_id)
    if item is None:
        raise AppError(f"unknown application {app_id}", code="E_APP_UNKNOWN", status=404)
    if not item.get("enabled", True):
        raise AppError(f"application {app_id} is disabled", code="E_APP_DISABLED", status=409)
    action = str(action or "").strip()
    if not action:
        raise AppError("action is required", code="E_APP_ACTION", status=400)
    _, body = _request(
        item,
        "/invoke",
        method="POST",
        payload={"action": action, "arguments": arguments if isinstance(arguments, dict) else {}},
        timeout=timeout,
    )
    if not body.get("ok", False):
        raise AppError(str(body.get("error") or f"application action {action} failed"), code="E_APP_ACTION", status=502)
    return body.get("result")
