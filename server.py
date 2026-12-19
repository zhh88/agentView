#!/usr/bin/env python
"""agentViewer local server: serves the graph editor and the framework API.

Standard library only. Bind to 127.0.0.1 by default: the API can write project
files, so it must not be exposed on a public interface without auth.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from agentviewer import __version__, apps as app_hub, douyin, persistent_ue, works
from agentviewer.env import load_dotenv
from agentviewer.backends import ue_adapter
from agentviewer.generator import GenerationError, generate_project, llm_status
from agentviewer.ir import base_dir, empty_project
from agentviewer.registry import Registry
from agentviewer.runner import run
from agentviewer.ue_export import build_scene_script, export_project, unsupported_nodes
from agentviewer.usd_export import export_usd
from agentviewer.validate import validate
from agentviewer.video import find_ffmpeg

ROOT = base_dir()
WEB_DIR = ROOT / "web"
PROJECTS_DIR = ROOT / "projects"
EXAMPLES_DIR = ROOT / "ir" / "examples"
EXPORT_DIR = PROJECTS_DIR / "export"
WORKS_DIR = ROOT / "works"
HISTORY_DIR = PROJECTS_DIR / ".history"

PROJECT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_BODY = 8 * 1024 * 1024


def send_file_with_range(handler, target: Path, content_type: str) -> None:
    body = target.read_bytes()
    total = len(body)
    status = 200
    start = 0
    end = total - 1
    range_header = handler.headers.get("Range") or ""
    if range_header.startswith("bytes="):
        spec = range_header[6:].split(",", 1)[0].strip()
        try:
            raw_start, raw_end = spec.split("-", 1)
            if raw_start == "":
                length = int(raw_end)
                start = max(0, total - length)
                end = total - 1
            else:
                start = int(raw_start)
                end = int(raw_end) if raw_end else total - 1
            end = min(end, total - 1)
            start = max(0, min(start, total - 1))
            if start > end or total == 0:
                raise ValueError("invalid range")
            status = 206
        except (ValueError, TypeError):
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{total}")
            handler.end_headers()
            return
    chunk = body[start : end + 1] if status == 206 else body
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Accept-Ranges", "bytes")
    if status == 206:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{total}")
    handler.send_header("Content-Length", str(len(chunk)))
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    handler.wfile.write(chunk)
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()


def seed_projects() -> None:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    marker = PROJECTS_DIR / ".examples-seeded"
    if marker.exists() or any(PROJECTS_DIR.glob("*.json")):
        # Never resurrect examples the user deleted: only seed an empty store.
        if not marker.exists():
            try:
                marker.write_text("seeded\n", encoding="utf-8")
            except OSError:
                pass
        return
    for example in sorted(EXAMPLES_DIR.glob("*.json")):
        target = PROJECTS_DIR / example.name
        if not target.exists():
            shutil.copyfile(example, target)
    try:
        marker.write_text("seeded\n", encoding="utf-8")
    except OSError:
        pass


def project_path(project_id: str) -> Path:
    return PROJECTS_DIR / f"{project_id}.json"


def stamp_project_version(project: dict) -> dict:
    meta = project.setdefault("meta", {})
    project_id = str(meta.get("id") or "")
    previous = 0
    if project_id and project_path(project_id).is_file():
        try:
            previous = int((json.loads(project_path(project_id).read_text(encoding="utf-8")).get("meta") or {}).get("version") or 0)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            previous = 0
    meta["version"] = previous + 1
    meta["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    return project


def backup_project(project_id: str, keep: int = 20) -> str | None:
    """Snapshot the current project JSON before overwriting it."""
    target = project_path(project_id)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        version = int((data.get("meta") or {}).get("version") or 0)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        version = 0
    directory = HISTORY_DIR / project_id
    try:
        directory.mkdir(parents=True, exist_ok=True)
        name = f"v{version:06d}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}.json"
        shutil.copyfile(target, directory / name)
        backups = sorted(directory.glob("v*.json"), key=lambda path: path.name, reverse=True)
        for old in backups[keep:]:
            old.unlink(missing_ok=True)
        return name
    except OSError:
        return None


def list_project_backups(project_id: str) -> list[dict]:
    directory = HISTORY_DIR / project_id
    if not directory.is_dir():
        return []
    items = []
    for path in sorted(directory.glob("v*.json"), key=lambda item: item.name, reverse=True):
        match = re.match(r"^v(\d+)-", path.name)
        version = int(match.group(1)) if match else 0
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "backupId": path.name,
                "version": version,
                "size": stat.st_size,
                "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
            }
        )
    return items


def cleanup_runs(keep: int = 8, project_id: str | None = None, export_root: Path | None = None) -> dict:
    root = export_root or EXPORT_DIR
    keep = max(1, int(keep))
    deleted = 0
    freed = 0
    projects = [project_id] if project_id else [p.name for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    for name in projects:
        runs_dir = root / name / "runs"
        if not runs_dir.is_dir():
            continue
        try:
            runs = sorted((entry for entry in runs_dir.iterdir() if entry.is_dir()), key=lambda entry: entry.name, reverse=True)
        except OSError:
            continue
        for run in runs[keep:]:
            try:
                freed += sum(file.stat().st_size for file in run.rglob("*") if file.is_file())
                shutil.rmtree(run, ignore_errors=True)
                deleted += 1
            except OSError:
                continue
    return {"deleted": deleted, "freedBytes": freed}


def list_projects() -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for path in sorted(PROJECTS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        meta = data.get("meta") or {}
        project_id = meta.get("id") or path.stem
        has_video = latest_report_for(str(project_id), require_video=True) is not None
        items.append(
            {
                "id": project_id,
                "name": meta.get("name") or path.stem,
                "file": path.name,
                "hasVideo": has_video,
            }
        )
    return items


def latest_report_for(project_id: str, require_video: bool = False) -> dict | None:
    runs_dir = EXPORT_DIR / project_id / "runs"
    if not runs_dir.is_dir():
        return None
    for run in sorted((d for d in runs_dir.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True):
        report_file = run / "report.json"
        if not report_file.is_file():
            continue
        try:
            report = json.loads(report_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if require_video and not (report.get("artifacts") or {}).get("video"):
            continue
        return report
    return None


def _run_ue_scenario(
    project: dict,
    *,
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
    timeout: float | None = None,
    cancel_cb=None,
) -> dict:
    if mode in ("play", "mrq"):
        persistent = persistent_ue.run_scenario_persistent(
            project,
            seed=seed,
            capture=capture,
            mode=mode,
            video=video,
            quality=quality,
            fps=fps,
            aspect=aspect,
            watermark=watermark,
            audio=audio,
            webm=webm,
            duration=duration,
            timeout=float(timeout or 900.0),
            cancel_cb=cancel_cb,
        )
        if persistent is not None:
            return persistent
    return ue_adapter.run_scenario(
        project,
        seed=seed,
        capture=capture,
        mode=mode,
        video=video,
        quality=quality,
        fps=fps,
        aspect=aspect,
        watermark=watermark,
        audio=audio,
        webm=webm,
        duration=duration,
        timeout=timeout,
    )


def execute_workflow(body: dict, phase_cb=None, cancel_cb=None) -> dict:
    description = str(body.get("description") or "").strip()
    if phase_cb:
        phase_cb("解析需求并生成场景（LLM/规则）")
    template = body.get("template")
    generated, info = generate_project(
        description,
        template=template if template not in (None, "", "auto") else None,
        planner=str(body.get("planner") or "auto"),
    )
    generated.setdefault("meta", {})["generatorInfo"] = info
    if body.get("lighting"):
        generated.setdefault("lighting", {})["preset"] = str(body["lighting"])
    if isinstance(body.get("postprocess"), dict):
        generated["postprocess"] = {**(generated.get("postprocess") or {}), **body["postprocess"]}
    generated["renderSettings"] = {
        "quality": str(body.get("quality") or "high"),
        "fps": int(body.get("fps") or 30),
        "aspect": str(body.get("aspect") or "16:9"),
        "lighting": (generated.get("lighting") or {}).get("preset") or "outdoor",
        "watermark": str(body.get("watermark") or ""),
        "audio": str(body.get("audio") or "none"),
        "webm": bool(body.get("webm")),
        "duration": float(body.get("duration") or 4.0),
        "renderMode": str(body.get("renderMode") or "pie"),
        "template": str(body.get("template") or "auto"),
        "postprocess": generated.get("postprocess") or {},
    }
    stamp_project_version(generated)
    project_id = generated["meta"]["id"]
    backup_project(project_id)
    project_path(project_id).write_text(
        json.dumps(generated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    registry = Registry.load()
    config = ue_adapter.UEConfig.from_env()
    if cancel_cb and cancel_cb():
        return {
            "ok": True,
            "project": generated,
            "info": info,
            "report": {
                "ok": False,
                "diagnostics": [{"severity": "warning", "code": "E_CANCELLED", "message": "task cancelled"}],
            },
        }
    if config is not None and config.available()[0]:
        if phase_cb:
            phase_cb(f"UE 模拟与录制（画质 {body.get('quality') or 'high'}，约 20–60 秒）")
        report = _run_ue_scenario(
            generated,
            cancel_cb=cancel_cb,
            mode="mrq" if str(body.get("renderMode") or "").lower() == "mrq" else "play",
            quality=str(body.get("quality") or "high"),
            video=bool(body.get("video", True)),
            fps=int(body.get("fps") or 30),
            aspect=str(body.get("aspect") or "16:9"),
            watermark=str(body.get("watermark") or ""),
            audio=str(body.get("audio") or "none"),
            webm=bool(body.get("webm")),
            duration=float(body.get("duration") or 4.0),
        )
    else:
        report = run(generated, registry=registry, seed=1, backend="mock")
        report.setdefault("diagnostics", []).append(
            {"severity": "warning", "code": "W_UE_CONFIG", "message": "Unreal Engine 不可用，已用 mock 后端运行（无视频）"}
        )
    return {"ok": True, "project": generated, "info": info, "report": report}


def execute_run(body: dict, cancel_cb=None) -> dict:
    project = body.get("project")
    if not isinstance(project, dict):
        raise ValueError("body.project is required")
    if body.get("lighting"):
        project = {**project, "lighting": {**(project.get("lighting") or {}), "preset": str(body["lighting"])}}
    if isinstance(body.get("postprocess"), dict):
        project = {
            **project,
            "postprocess": {**(project.get("postprocess") or {}), **body["postprocess"]},
        }
    seed = int(body.get("seed") or 1)
    backend = body.get("backend") or "ue"
    mode = body.get("mode") or "play"
    if str(body.get("renderMode") or "").lower() == "mrq":
        mode = "mrq"
    if cancel_cb and cancel_cb():
        return {
            "ok": True,
            "report": {
                "ok": False,
                "diagnostics": [{"severity": "warning", "code": "E_CANCELLED", "message": "task cancelled"}],
            },
        }
    registry = Registry.load()
    if backend == "ue":
        report = _run_ue_scenario(
            project,
            cancel_cb=cancel_cb,
            seed=seed,
            capture=bool(body.get("capture")),
            mode=mode,
            video=bool(body.get("video", True)),
            quality=str(body.get("quality") or "high"),
            fps=int(body.get("fps") or 30),
            aspect=str(body.get("aspect") or "16:9"),
            watermark=str(body.get("watermark") or ""),
            audio=str(body.get("audio") or "none"),
            webm=bool(body.get("webm")),
            duration=float(body.get("duration") or 4.0),
        )
    else:
        report = run(project, registry=registry, seed=seed, backend="mock")
    report["adapterNotes"] = unsupported_nodes(project, registry.capabilities())
    return {"ok": True, "report": report}


def _vertical_run_matches(
    project: dict,
    report: dict,
    *,
    fps: int,
    duration: float,
    quality: str,
    render_mode: str,
) -> bool:
    if not report or not report.get("ok") or str(report.get("aspect") or "") != "9:16":
        return False
    artifacts = report.get("artifacts") or {}
    if not artifacts.get("video") or not artifacts.get("runDir"):
        return False
    try:
        request = json.loads((Path(artifacts["runDir"]) / "request.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    request_project = request.get("project") if isinstance(request.get("project"), dict) else {}
    if (request_project.get("meta") or {}).get("version") != (project.get("meta") or {}).get("version"):
        return False
    if str(request.get("aspect") or "") != "9:16":
        return False
    try:
        if int(request.get("fps") or 30) != int(fps):
            return False
        if abs(float(request.get("duration") or 0) - float(duration)) > 0.02:
            return False
    except (TypeError, ValueError):
        return False
    if str(request.get("quality") or "high") != quality:
        return False
    request_mode = str(request.get("mode") or "play").lower()
    if request_mode == "play":
        request_mode = "pie"
    return request_mode == render_mode


def execute_douyin(body: dict, phase_cb=None, cancel_cb=None) -> dict:
    project = body.get("project")
    if not isinstance(project, dict):
        raise ValueError("body.project is required")
    meta = project.get("meta") or {}
    project_id = str(meta.get("id") or "")
    if cancel_cb and cancel_cb():
        return {"ok": True, "cancelled": True}
    quality = str(body.get("quality") or "high")
    try:
        fps = int(body.get("fps") or 30)
    except (TypeError, ValueError):
        fps = 30
    try:
        duration = min(max(float(body.get("duration") or meta.get("duration") or 4.0), 1.0), 15.0)
    except (TypeError, ValueError):
        duration = 4.0
    render_mode = str(body.get("renderMode") or "pie").lower()
    if render_mode not in ("pie", "mrq"):
        render_mode = "pie"
    report = None
    if body.get("reuse", True) and project_id:
        try:
            latest = latest_report_for(project_id, require_video=True)
        except Exception:
            latest = None
        if latest and _vertical_run_matches(
            project, latest, fps=fps, duration=duration, quality=quality, render_mode=render_mode
        ):
            report = latest
    if report is None:
        if phase_cb:
            phase_cb("渲染 9:16 竖屏视频（约 20–60 秒）")
        run_result = execute_run(
            {
                "project": project,
                "backend": "ue",
                "mode": "play",
                "renderMode": render_mode,
                "quality": quality,
                "fps": fps,
                "aspect": "9:16",
                "duration": duration,
                "watermark": str(body.get("watermark") or ""),
                "audio": str(body.get("audio") or "none"),
                "webm": False,
                "video": True,
            },
            cancel_cb=cancel_cb,
        )
        report = run_result.get("report") or {}
    if cancel_cb and cancel_cb():
        return {"ok": True, "cancelled": True}
    if not report.get("ok") or not ((report.get("artifacts") or {}).get("video")):
        details = "; ".join(
            str(item.get("message") or item.get("code"))
            for item in (report.get("diagnostics") or [])[:3]
        )
        raise RuntimeError("9:16 竖屏渲染失败，未得到视频：" + (details or "unknown error"))
    if phase_cb:
        phase_cb("发布作品并生成封面/文案/分享包")
    title = str(body.get("title") or meta.get("name") or "未命名作品")
    work = works.publish_work(
        project,
        report["artifacts"]["runDir"],
        title=title,
        description=str(meta.get("description") or ""),
        template=str(body.get("template") or meta.get("template") or ""),
        works_dir=WORKS_DIR,
        projects_dir=PROJECTS_DIR,
    )
    base_url = str(
        body.get("baseUrl")
        or os.environ.get("AGENTVIEWER_PUBLIC_URL")
        or "http://127.0.0.1:8777"
    )
    try:
        info = douyin.build_douyin_package(project, report, work, base_url=base_url)
    except Exception as exc:
        raise RuntimeError(f"抖音分享包生成失败：{exc}") from exc
    works.attach_douyin(work["id"], info, WORKS_DIR)
    return {"ok": True, "work": work, "douyin": info}


def start_job(kind: str, body: dict) -> dict:
    job_id = uuid.uuid4().hex[:10]
    job: dict = {
        "id": job_id,
        "kind": kind,
        "status": "running",
        "phase": "准备中",
        "startedAt": time.time(),
        "finishedAt": None,
        "result": None,
        "error": None,
        "cancelled": False,
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
        for stale in list(JOBS)[:-20]:
            JOBS.pop(stale, None)

    def worker() -> None:
        try:
            if kind == "workflow":
                job["result"] = execute_workflow(
                    body,
                    phase_cb=lambda text: job.__setitem__("phase", text),
                    cancel_cb=lambda: bool(job.get("cancelled")),
                )
            elif kind == "douyin":
                job["result"] = execute_douyin(
                    body,
                    phase_cb=lambda text: job.__setitem__("phase", text),
                    cancel_cb=lambda: bool(job.get("cancelled")),
                )
            else:
                job["phase"] = "UE 模拟与录制（约 20–60 秒）" if (body.get("backend") or "ue") == "ue" else "运行中"
                job["result"] = execute_run(body, cancel_cb=lambda: bool(job.get("cancelled")))
            job["status"] = "cancelled" if job.get("cancelled") else "done"
        except GenerationError as exc:
            job["status"] = "error"
            job["error"] = str(exc)
        except Exception as exc:  # keep the job pollable
            job["status"] = "error"
            job["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            job["finishedAt"] = time.time()
            try:
                cleanup_runs(keep=int(os.environ.get("AGENTVIEWER_KEEP_RUNS") or 8))
            except (OSError, TypeError, ValueError):
                pass

    threading.Thread(target=worker, daemon=True).start()
    return job


def template_project() -> dict:
    project = empty_project("untitled")
    project["meta"]["name"] = "New Project"
    project["graphs"] = [
        {
            "id": "graph-main",
            "name": "Main",
            "variables": [],
            "nodes": [
                {"id": "n-start", "type": "event.begin_play", "pos": {"x": 80, "y": 120}, "args": {}}
            ],
            "edges": [],
        }
    ]
    return project


class Handler(BaseHTTPRequestHandler):
    server_version = f"agentViewer/{__version__}"

    # -- helpers --------------------------------------------------------

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, code: int, message: str, **extra) -> None:
        self._json(code, {"ok": False, "error": message, **extra})

    def _read_json(self) -> dict | None:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._error(413, "request body is empty or too large")
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(400, f"invalid JSON: {exc}")
            return None

    def _file(self, rel: str) -> None:
        target = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
            self._error(403, "forbidden")
            return
        if not target.is_file():
            self._error(404, "not found")
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    # -- routes ---------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path == "/api/health":
            self._json(200, {"ok": True, "version": __version__})
            return
        if path == "/api/registry":
            registry = Registry.load()
            self._json(
                200,
                {
                    "ok": True,
                    "version": registry.data.get("version"),
                    "pins": registry.pins,
                    "nodes": registry.nodes,
                    "capabilities": registry.capabilities(),
                },
            )
            return
        if path == "/api/capabilities":
            self._json(200, {"ok": True, **Registry.load().capabilities()})
            return
        if path == "/api/config":
            config = ue_adapter.UEConfig.from_env()
            ue = config.describe() if config else {
                "available": False,
                "reason": "no Unreal Engine installation found; set AGENTVIEWER_UE_ENGINE",
            }
            self._json(
                200,
                {"ok": True, "ue": ue, "ffmpeg": find_ffmpeg(), "llm": llm_status(), "version": __version__},
            )
            return
        if path == "/api/template":
            self._json(200, {"ok": True, "project": template_project()})
            return
        if path == "/api/projects":
            self._json(200, {"ok": True, "projects": list_projects()})
            return
        if path == "/api/project":
            project_id = (query.get("id") or [""])[0]
            if not PROJECT_ID.match(project_id):
                self._error(400, "invalid project id")
                return
            target = project_path(project_id)
            if not target.is_file():
                self._error(404, f"project {project_id!r} not found")
                return
            try:
                project = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                self._error(500, f"cannot read project: {exc}")
                return
            project.setdefault("meta", {}).setdefault("version", 0)
            self._json(200, {"ok": True, "project": project})
            return
        if path == "/api/project/history":
            project_id = (query.get("id") or [""])[0]
            if not PROJECT_ID.match(project_id):
                self._error(400, "invalid project id")
                return
            current_version = 0
            target = project_path(project_id)
            if target.is_file():
                try:
                    current_version = int(
                        (json.loads(target.read_text(encoding="utf-8")).get("meta") or {}).get("version") or 0
                    )
                except (OSError, json.JSONDecodeError, TypeError, ValueError):
                    current_version = 0
            self._json(
                200,
                {
                    "ok": True,
                    "id": project_id,
                    "currentVersion": current_version,
                    "backups": list_project_backups(project_id),
                },
            )
            return
        if path == "/api/example":
            name = (query.get("id") or [""])[0]
            target = EXAMPLES_DIR / f"{name}.json"
            if not PROJECT_ID.match(name) or not target.is_file():
                self._error(404, "example not found")
                return
            self._json(200, {"ok": True, "project": json.loads(target.read_text(encoding="utf-8"))})
            return
        if path == "/api/latest":
            project_id = (query.get("project") or [""])[0]
            if not PROJECT_ID.match(project_id):
                self._error(400, "invalid project id")
                return
            require_video = (query.get("video") or ["0"])[0].lower() in ("1", "true", "yes")
            self._json(200, {"ok": True, "report": latest_report_for(project_id, require_video=require_video)})
            return
        if path == "/api/works":
            self._json(200, {"ok": True, "works": works.list_works(WORKS_DIR)})
            return
        if path == "/api/apps":
            app_list = app_hub.list_apps()
            config = ue_adapter.UEConfig.from_env()
            if config is not None:
                available, reason = config.available()
            else:
                available, reason = False, "Unreal Engine not configured"
            for entry in app_list:
                if entry.get("id") == "ue":
                    entry["batchRender"] = {"available": bool(available), "reason": reason}
            self._json(200, {"ok": True, "apps": app_list})
            return
        app_state_match = re.match(r"^/api/apps/([a-z0-9_-]{1,32})/state$", path)
        if app_state_match:
            try:
                state = app_hub.get_state(app_state_match.group(1))
            except app_hub.AppError as exc:
                self._json(exc.status, {"ok": False, "code": exc.code, "error": str(exc)})
                return
            self._json(200, {"ok": True, "app": app_state_match.group(1), "state": state})
            return
        if path == "/api/work":
            work_id = (query.get("id") or [""])[0]
            manifest = works.get_work(work_id, WORKS_DIR)
            if manifest is None:
                self._error(404, "work not found")
                return
            self._json(200, {"ok": True, "work": manifest})
            return
        if path == "/api/work-project":
            work_id = (query.get("id") or [""])[0]
            target = works.work_file(work_id, "project.json", WORKS_DIR)
            if target is None:
                self._error(404, "work project not found")
                return
            self._json(200, {"ok": True, "project": json.loads(target.read_text(encoding="utf-8"))})
            return
        if path == "/api/douyin/artifact":
            work_id = (query.get("id") or [""])[0]
            name = (query.get("file") or [""])[0]
            target = douyin.douyin_file(work_id, name)
            if target is None:
                self._error(404, "douyin artifact not found")
                return
            send_file_with_range(self, target, douyin.DOUYIN_FILES.get(name, "application/octet-stream"))
            return
        if path == "/api/work-artifact":
            work_id = (query.get("work") or [""])[0]
            name = (query.get("file") or [""])[0]
            target = works.work_file(work_id, name, WORKS_DIR)
            if target is None:
                self._error(404, "artifact not found")
                return
            send_file_with_range(self, target, works.MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream"))
            return
        if path == "/api/work/share":
            work_id = (query.get("id") or [""])[0]
            data = works.build_share_zip(work_id, WORKS_DIR)
            if data is None:
                self._error(404, "work not found")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{work_id}.zip"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path.startswith("/s/"):
            work_id = path[3:].strip("/")
            manifest = works.get_work(work_id, WORKS_DIR)
            if manifest is None:
                self._error(404, "work not found")
                return
            page = works.render_share_html(
                manifest,
                media_base=f"/api/work-artifact?work={work_id}&file=",
                zip_url=f"/api/work/share?id={work_id}",
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(page)
            return
        if path == "/api/job":
            job_id = (query.get("id") or [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if not job:
                self._error(404, "job not found")
                return
            self._json(200, {"ok": True, "job": job})
            return
        if path == "/api/artifact":
            raw = (query.get("path") or [""])[0]
            if not raw:
                self._error(400, "path is required")
                return
            target = Path(raw).resolve()
            root = PROJECTS_DIR.resolve()
            suffixes = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".gif": "image/gif",
                ".mp4": "video/mp4",
                ".webm": "video/webm",
            }
            if root not in target.parents or target.suffix.lower() not in suffixes:
                self._error(403, "artifact not allowed")
                return
            if not target.is_file():
                self._error(404, "artifact not found")
                return
            body = target.read_bytes()
            content_type = suffixes[target.suffix.lower()]
            total = len(body)
            status = 200
            start = 0
            end = total - 1
            range_header = self.headers.get("Range") or ""
            if range_header.startswith("bytes="):
                spec = range_header[6:].split(",", 1)[0].strip()
                try:
                    raw_start, raw_end = spec.split("-", 1)
                    if raw_start == "":
                        length = int(raw_end)
                        start = max(0, total - length)
                        end = total - 1
                    else:
                        start = int(raw_start)
                        end = int(raw_end) if raw_end else total - 1
                    end = min(end, total - 1)
                    start = max(0, min(start, total - 1))
                    if start > end or total == 0:
                        raise ValueError("invalid range")
                    status = 206
                except (ValueError, TypeError):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.end_headers()
                    return
            chunk = body[start : end + 1] if status == 206 else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(chunk)
            return
        if path.startswith("/api/"):
            self._error(404, "unknown endpoint")
            return
        self._file("index.html" if path in ("", "/") else path.lstrip("/"))

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/project":
            self._error(404, "unknown endpoint")
            return
        query = parse_qs(parsed.query)
        body = self._read_json()
        if body is None:
            return
        project = body.get("project") if isinstance(body.get("project"), dict) else body
        meta_id = (project.get("meta") or {}).get("id") or (query.get("id") or [""])[0]
        if not PROJECT_ID.match(str(meta_id)):
            self._error(400, "meta.id must match [A-Za-z0-9_-]{1,64}")
            return
        project.setdefault("meta", {})["id"] = meta_id
        target = project_path(str(meta_id))
        current_version = 0
        if target.is_file():
            try:
                current_version = int(
                    (json.loads(target.read_text(encoding="utf-8")).get("meta") or {}).get("version") or 0
                )
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                current_version = 0
        base_version = body.get("baseVersion")
        if base_version is not None:
            try:
                base_int = int(base_version)
            except (TypeError, ValueError):
                base_int = None
            if base_int is not None and base_int != current_version:
                self._json(
                    409,
                    {
                        "ok": False,
                        "error": f"project changed on server (v{current_version} vs page v{base_int}); reload the project",
                        "code": "E_PROJECT_CONFLICT",
                        "version": current_version,
                    },
                )
                return
        diagnostics = validate(project, Registry.load())
        errors = [d for d in diagnostics if d.get("severity") == "error"]
        if errors:
            self._json(400, {"ok": False, "error": "project has errors", "diagnostics": diagnostics})
            return
        project["meta"]["version"] = current_version + 1
        project["meta"]["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        backup_project(str(meta_id))
        project_path(str(meta_id)).write_text(
            json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self._json(
            200,
            {
                "ok": True,
                "id": meta_id,
                "version": project["meta"]["version"],
                "updatedAt": project["meta"]["updatedAt"],
                "diagnostics": diagnostics,
            },
        )

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/work":
            query = parse_qs(parsed.query)
            work_id = (query.get("id") or [""])[0]
            if not works.WORK_ID.match(work_id):
                self._error(400, "invalid work id")
                return
            if not works.delete_work(work_id, WORKS_DIR):
                self._error(404, "work not found")
                return
            shutil.rmtree(ROOT / "shares" / "douyin" / work_id, ignore_errors=True)
            self._json(200, {"ok": True, "id": work_id})
            return
        if parsed.path != "/api/project":
            self._error(404, "unknown endpoint")
            return
        query = parse_qs(parsed.query)
        project_id = (query.get("id") or [""])[0]
        if not PROJECT_ID.match(project_id):
            self._error(400, "invalid project id")
            return
        target = project_path(project_id)
        if not target.is_file():
            self._error(404, "project not found")
            return
        try:
            target.unlink()
            shutil.rmtree(EXPORT_DIR / project_id, ignore_errors=True)
            shutil.rmtree(PROJECTS_DIR / "baselines" / project_id, ignore_errors=True)
            shutil.rmtree(HISTORY_DIR / project_id, ignore_errors=True)
        except OSError as exc:
            self._error(500, f"delete failed: {exc}")
            return
        self._json(200, {"ok": True, "id": project_id})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        body = self._read_json()
        if body is None:
            return
        if parsed.path == "/api/publish":
            try:
                manifest = works.publish_work(
                    body.get("project") if isinstance(body.get("project"), dict) else None,
                    body.get("runDir"),
                    title=body.get("title"),
                    description=body.get("description"),
                    template=body.get("template"),
                    works_dir=WORKS_DIR,
                    projects_dir=PROJECTS_DIR,
                )
            except (ValueError, OSError, KeyError, json.JSONDecodeError) as exc:
                self._error(400, str(exc))
                return
            work_id = manifest["id"]
            self._json(
                200,
                {
                    "ok": True,
                    "work": manifest,
                    "shareUrl": f"/s/{work_id}",
                    "zipUrl": f"/api/work/share?id={work_id}",
                },
            )
            return
        if parsed.path == "/api/project/restore":
            project_id = str(body.get("id") or "")
            if not PROJECT_ID.match(project_id):
                self._error(400, "invalid project id")
                return
            directory = HISTORY_DIR / project_id
            backup_id = str(body.get("backupId") or "").strip()
            target_backup = None
            if backup_id:
                if "/" in backup_id or "\\" in backup_id or not backup_id.startswith("v") or not backup_id.endswith(".json"):
                    self._error(400, "invalid backup id")
                    return
                candidate = directory / backup_id
                if candidate.is_file():
                    target_backup = candidate
            elif body.get("version") is not None:
                try:
                    wanted = int(body.get("version"))
                except (TypeError, ValueError):
                    wanted = None
                for item in list_project_backups(project_id):
                    if item["version"] == wanted:
                        target_backup = directory / item["backupId"]
                        break
            else:
                items = list_project_backups(project_id)
                if items:
                    target_backup = directory / items[0]["backupId"]
            if target_backup is None or not target_backup.is_file():
                self._error(404, "project backup not found")
                return
            try:
                restored = json.loads(target_backup.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                self._error(500, f"cannot read project backup: {exc}")
                return
            if not isinstance(restored, dict):
                self._error(500, "project backup is not an object")
                return
            restored.setdefault("meta", {})["id"] = project_id
            current_version = 0
            target = project_path(project_id)
            if target.is_file():
                try:
                    current_version = int(
                        (json.loads(target.read_text(encoding="utf-8")).get("meta") or {}).get("version") or 0
                    )
                except (OSError, json.JSONDecodeError, TypeError, ValueError):
                    current_version = 0
            backup_project(project_id)
            restored["meta"]["version"] = current_version + 1
            restored["meta"]["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            target.write_text(json.dumps(restored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self._json(
                200,
                {
                    "ok": True,
                    "id": project_id,
                    "version": restored["meta"]["version"],
                    "restoredFrom": target_backup.name,
                    "project": restored,
                },
            )
            return
        app_action_match = re.match(r"^/api/apps/([a-z0-9_-]{1,32})/(invoke|apply_scene)$", parsed.path)
        if app_action_match:
            app_id, action_name = app_action_match.group(1), app_action_match.group(2)
            if action_name == "invoke":
                action = str(body.get("action") or "").strip()
                arguments = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
                try:
                    result = app_hub.invoke(app_id, action, arguments)
                except app_hub.AppError as exc:
                    self._json(exc.status, {"ok": False, "code": exc.code, "error": str(exc)})
                    return
                self._json(200, {"ok": True, "app": app_id, "action": action, "result": result})
                return
            has_project_payload = isinstance(body.get("project"), dict)
            project = body.get("project") if has_project_payload else None
            project_id = str(body.get("projectId") or ((project or {}).get("meta") or {}).get("id") or "")
            if project is None and project_id:
                if not PROJECT_ID.match(project_id):
                    self._error(400, "invalid project id")
                    return
                target = project_path(project_id)
                if not target.is_file():
                    self._error(404, f"project {project_id!r} not found")
                    return
                try:
                    project = json.loads(target.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    self._error(500, f"cannot read project: {exc}")
                    return
            if not isinstance(project, dict):
                self._error(400, "project or projectId is required")
                return
            project_id = str(project_id or ((project.get("meta") or {}).get("id") or ""))
            if not PROJECT_ID.match(project_id):
                self._error(400, "meta.id must match [A-Za-z0-9_-]{1,64}")
                return
            project.setdefault("meta", {})["id"] = project_id
            diagnostics = validate(project, Registry.load())
            errors = [item for item in diagnostics if item.get("severity") == "error"]
            if errors:
                self._json(400, {"ok": False, "error": "project has errors", "diagnostics": diagnostics})
                return
            save = bool(body.get("save", has_project_payload))
            version = (project.get("meta") or {}).get("version")
            if save:
                target = project_path(project_id)
                previous = 0
                if target.is_file():
                    try:
                        previous = int((json.loads(target.read_text(encoding="utf-8")).get("meta") or {}).get("version") or 0)
                    except (OSError, json.JSONDecodeError, TypeError, ValueError):
                        previous = 0
                project["meta"]["version"] = previous + 1
                project["meta"]["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                backup_project(project_id)
                target.write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                version = project["meta"]["version"]
            try:
                result = app_hub.invoke(app_id, "scene.apply", {"project": project})
            except app_hub.AppError as exc:
                self._json(
                    exc.status,
                    {
                        "ok": False,
                        "code": exc.code,
                        "error": str(exc),
                        "projectId": project_id,
                        "version": version,
                    },
                )
                return
            self._json(
                200,
                {
                    "ok": True,
                    "app": app_id,
                    "projectId": project_id,
                    "version": version,
                    "diagnostics": diagnostics,
                    "result": result,
                },
            )
            return
        if parsed.path == "/api/jobs":
            kind = str(body.get("kind") or "")
            if kind not in ("workflow", "run", "douyin"):
                self._error(400, "kind must be workflow, run or douyin")
                return
            self._json(200, {"ok": True, "job": start_job(kind, body)})
            return
        if parsed.path == "/api/job/cancel":
            job_id = str(body.get("id") or "")
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if not job:
                    self._error(404, "job not found")
                    return
                if job.get("status") not in ("running", "cancelling"):
                    self._error(400, "job is not running")
                    return
                job["cancelled"] = True
                job["status"] = "cancelling"
                job["phase"] = "正在取消…"
            killed = ue_adapter.cancel_active_processes()
            self._json(200, {"ok": True, "id": job_id, "killedProcesses": killed})
            return
        if parsed.path == "/api/cleanup":
            try:
                keep = int(body.get("keep") or os.environ.get("AGENTVIEWER_KEEP_RUNS") or 8)
            except (TypeError, ValueError):
                keep = 8
            project_id = body.get("project") if isinstance(body.get("project"), str) else None
            try:
                result = cleanup_runs(keep=keep, project_id=project_id)
            except OSError as exc:
                self._error(500, f"cleanup failed: {exc}")
                return
            self._json(200, {"ok": True, "keep": keep, **result})
            return
        if parsed.path in ("/api/generate", "/api/workflow"):
            if parsed.path == "/api/workflow":
                try:
                    self._json(200, execute_workflow(body))
                except GenerationError as exc:
                    self._error(400, str(exc))
                return
            description = str(body.get("description") or "").strip()
            try:
                template = body.get("template")
                generated, info = generate_project(
                    description,
                    template=template if template not in (None, "", "auto") else None,
                    planner=str(body.get("planner") or "auto"),
                )
                generated.setdefault("meta", {})["generatorInfo"] = info
                stamp_project_version(generated)
            except GenerationError as exc:
                self._error(400, str(exc))
                return
            project_id = generated["meta"]["id"]
            backup_project(project_id)
            project_path(project_id).write_text(
                json.dumps(generated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            self._json(200, {"ok": True, "project": generated, "info": info})
            return
        project = body.get("project")
        if not isinstance(project, dict):
            self._error(400, "body.project is required")
            return
        registry = Registry.load()

        if parsed.path == "/api/validate":
            diagnostics = validate(project, registry)
            ok = not any(d.get("severity") == "error" for d in diagnostics)
            self._json(200, {"ok": ok, "diagnostics": diagnostics})
            return
        if parsed.path == "/api/run":
            try:
                result = execute_run({**body, "backend": body.get("backend") or "mock", "mode": body.get("mode") or "edit"})
            except ValueError as exc:
                self._error(400, str(exc))
                return
            self._json(200, result)
            return
        if parsed.path == "/api/export/ue":
            project_id = (project.get("meta") or {}).get("id") or "untitled"
            if not PROJECT_ID.match(str(project_id)):
                self._error(400, "invalid project id")
                return
            try:
                paths = export_project(project, str(EXPORT_DIR / str(project_id)))
            except OSError as exc:
                self._error(500, f"export failed: {exc}")
                return
            script_text = Path(paths["script"]).read_text(encoding="utf-8")
            self._json(
                200,
                {
                    "ok": True,
                    "scriptPath": paths["script"],
                    "manifestPath": paths["manifest"],
                    "scriptPreview": script_text,
                    "warnings": unsupported_nodes(project, registry.capabilities()),
                },
            )
            return
        if parsed.path == "/api/export/usd":
            project_id = (project.get("meta") or {}).get("id") or "untitled"
            if not PROJECT_ID.match(str(project_id)):
                self._error(400, "invalid project id")
                return
            try:
                paths = export_usd(project, str(EXPORT_DIR / str(project_id) / "usd"))
            except OSError as exc:
                self._error(500, f"USD export failed: {exc}")
                return
            usda = Path(paths["usda"]).read_text(encoding="utf-8")
            self._json(
                200,
                {
                    "ok": True,
                    "usdaPath": paths["usda"],
                    "manifestPath": paths["manifest"],
                    "preview": usda[:4000],
                },
            )
            return
        self._error(404, "unknown endpoint")

    def log_message(self, fmt: str, *args) -> None:  # quieter default logging
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


class AgentViewerServer(ThreadingHTTPServer):
    """Refuse silent double-binding: two servers on one port serve stale code."""

    allow_reuse_address = False
    daemon_threads = True


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="agentViewer local server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8777)
    parser.add_argument("--open", action="store_true", help="open the editor in a browser")
    args = parser.parse_args()

    seed_projects()
    server = AgentViewerServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"agentViewer {__version__} running at {url}")
    print("Press Ctrl+C to stop.")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
