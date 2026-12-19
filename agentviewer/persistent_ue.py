"""Run UE PIE/MRQ renders inside the persistent editor bridge.

The batch adapter launches UnrealEditor per render. This module instead asks
the already-running AgentViewerUE editor plugin to run the existing in-engine
bridge (bridge.py) in-process, then encodes the resulting frames on the
agentViewer side. If the persistent bridge is offline the caller falls back to
the batch adapter.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import __version__, apps as app_hub
from .backends import ue_adapter
from .ir import base_dir

_RENDER_LOCK = threading.Lock()


def available(app_id: str = "ue", timeout: float = 0.6) -> bool:
    try:
        for item in app_hub.list_apps(timeout=timeout):
            if item.get("id") == app_id:
                return bool(item.get("enabled") and item.get("online") and "render.start" in (item.get("capabilities") or []))
    except Exception:
        return False
    return False


def run_scenario_persistent(
    project: dict[str, Any],
    **kwargs: Any,
) -> dict[str, Any] | None:
    """Serialize editor renders; wait for a prior job instead of failing busy."""
    mode = str(kwargs.get("mode") or "play")
    if mode not in ("play", "mrq"):
        return None
    if not available(str(kwargs.get("app_id") or "ue")):
        return None
    timeout = float(kwargs.get("timeout") or 900.0)
    if not _RENDER_LOCK.acquire(timeout=max(5.0, timeout)):
        return {
            "ok": False,
            "backend": "ue",
            "seed": 1,
            "durationMs": 0,
            "diagnostics": [{"severity": "error", "code": "E_UE_RENDER_BUSY", "message": "persistent UE render queue is busy"}],
            "trace": [],
            "variables": {},
            "sceneActions": [],
            "checks": [],
            "artifacts": {"transport": "persistent-ue"},
        }
    try:
        return _run_scenario_persistent_locked(project, **kwargs)
    finally:
        _RENDER_LOCK.release()


def _run_scenario_persistent_locked(
    project: dict[str, Any],
    *,
    app_id: str = "ue",
    seed: int = 1,
    capture: bool = False,
    mode: str = "play",
    video: bool = True,
    quality: str = "high",
    fps: int = 30,
    aspect: str = "16:9",
    watermark: str = "",
    audio: str = "none",
    webm: bool = False,
    duration: float = 4.0,
    timeout: float = 900.0,
    cancel_cb=None,
) -> dict[str, Any] | None:
    """Return a report, or None when no persistent render-capable bridge is online."""
    if mode not in ("play", "mrq"):
        return None
    if not available(app_id):
        return None
    started = time.perf_counter()
    project_id = str((project.get("meta") or {}).get("id") or "untitled")
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    run_dir = base_dir() / "projects" / "export" / project_id / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    request_path = run_dir / "request.json"
    report_path = run_dir / "report.json"
    cancel_file = run_dir / "cancel.flag"
    request_path.write_text(
        json.dumps(
            {
                "project": project,
                "seed": seed,
                "capture": capture,
                "mode": mode,
                "video": video,
                "quality": quality,
                "fps": int(fps),
                "aspect": aspect,
                "watermark": watermark,
                "audio": audio,
                "webm": bool(webm),
                "duration": float(duration),
                "runId": run_id,
                "framework": __version__,
                "keepEditorOpen": True,
                "persistent": True,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    audio_dir = ""
    if audio == "ue":
        try:
            audio_dir = str(ue_adapter._write_audio_assets(run_dir))
        except Exception:
            audio_dir = ""
    artifacts: dict[str, Any] = {
        "runDir": str(run_dir),
        "request": str(request_path),
        "report": str(report_path),
        "cancel": str(cancel_file),
        "transport": "persistent-ue",
    }

    def fail(code: str, message: str) -> dict[str, Any]:
        report = ue_adapter._failure(code, message, artifacts)
        report["artifacts"] = {**report.get("artifacts", {}), **artifacts}
        try:
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
        return report

    try:
        app_hub.invoke(
            app_id,
            "render.start",
            {
                "requestPath": str(request_path),
                "reportPath": str(report_path),
                "root": str(base_dir()),
                "runDir": str(run_dir),
                "runId": run_id,
                "audioDir": audio_dir,
                "cancelFile": str(cancel_file),
            },
            timeout=20.0,
        )
    except app_hub.AppError as exc:
        return fail("E_UE_PERSISTENT_START", f"persistent UE bridge did not start render: {exc}")

    deadline = time.time() + max(10.0, float(timeout))
    cancelled = False
    cancel_deadline = 0.0
    while time.time() < deadline:
        if report_path.is_file():
            break
        if cancel_cb and cancel_cb() and not cancelled:
            cancelled = True
            cancel_deadline = time.time() + 30.0
            try:
                cancel_file.write_text("cancelled by agentViewer\n", encoding="utf-8")
            except OSError:
                pass
        if cancelled and time.time() > cancel_deadline:
            break
        time.sleep(0.25)
    if not report_path.is_file():
        if cancelled:
            return fail("E_UE_CANCELLED", "persistent UE render did not produce a report after cancel")
        return fail("E_UE_PERSISTENT_TIMEOUT", f"persistent UE render did not finish within {timeout:.0f}s")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return fail("E_UE_REPORT", f"cannot read persistent render report: {exc}")
    report.setdefault("backend", "ue")
    report.setdefault("mode", mode)
    report.setdefault("seed", seed)
    report.setdefault("diagnostics", [])
    report.setdefault("trace", [])
    report.setdefault("variables", {})
    report.setdefault("sceneActions", [])
    report.setdefault("checks", [])
    report["artifacts"] = {**(report.get("artifacts") or {}), **artifacts}
    report["persistent"] = True
    report["durationMs"] = report.get("durationMs") or round((time.perf_counter() - started) * 1000, 2)
    report["wallMs"] = round((time.perf_counter() - started) * 1000, 2)
    screenshot = report["artifacts"].get("screenshot")
    if screenshot:
        info = ue_adapter._png_info(Path(screenshot))
        if info:
            report["artifacts"]["screenshotInfo"] = info
    before = report["artifacts"].get("screenshotBefore")
    if before:
        info = ue_adapter._png_info(Path(before))
        if info:
            report["artifacts"]["screenshotBeforeInfo"] = info
    ue_adapter._apply_visual_checks(project, report, Path(run_dir))
    ue_adapter._apply_video(
        project,
        report,
        Path(run_dir),
        enabled=video,
        fps=int(fps),
        watermark=watermark,
        audio=audio,
        webm=webm,
    )
    try:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    if mode == "mrq" and not (report.get("artifacts") or {}).get("frames"):
        fallback = _run_scenario_persistent_locked(
            project,
            app_id=app_id,
            seed=seed,
            capture=capture,
            mode="play",
            video=video,
            quality=quality,
            fps=fps,
            aspect=aspect,
            watermark=watermark,
            audio=audio,
            webm=webm,
            duration=duration,
            timeout=timeout,
            cancel_cb=cancel_cb,
        )
        if fallback is not None:
            fallback.setdefault("diagnostics", []).append(
                {
                    "severity": "warning",
                    "code": "W_UE_MRQ_FALLBACK",
                    "message": "MRQ did not produce frames; fell back to persistent PIE capture",
                }
            )
            fallback["mrqFallback"] = True
            return fallback
    return report
