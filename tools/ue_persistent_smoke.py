#!/usr/bin/env python
"""End-to-end smoke test for the persistent UE editor tool service.

Requires a Windows machine with Unreal Engine 5.4 and a local UE project (the
repo's ue_smoke project by default). It launches a headless UE editor, installs
the Python/content plugin if needed, exercises scene application and PIE/MRQ
renders through the persistent editor, verifies no extra UE process is started,
checks temporary MRQ assets are cleaned, and always tears down its processes.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentviewer.backends.ue_adapter import UEConfig  # noqa: E402


def http(method: str, url: str, body: dict | None = None, timeout: float = 15.0) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {url} -> HTTP {exc.code}: {raw[:600]}") from exc


def wait_until(description: str, probe, timeout: float, process: subprocess.Popen | None = None):
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"{description} failed: process exited with {process.returncode}")
        try:
            value = probe()
            if value:
                return value
        except Exception as exc:
            last_error = str(exc)
        time.sleep(1.0)
    raise RuntimeError(f"timed out waiting for {description}: {last_error}")


def ue_process_ids() -> set[int]:
    if sys.platform != "win32":
        return set()
    try:
        output = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq UnrealEditor-Cmd.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
    except Exception:
        return set()
    ids: set[int] = set()
    for line in output.splitlines():
        parts = [part.strip().strip('"') for part in line.split(",")]
        if len(parts) >= 2 and parts[0].lower() == "unrealeditor-cmd.exe":
            try:
                ids.add(int(parts[1]))
            except ValueError:
                pass
    return ids


def kill_tree(process: subprocess.Popen | None) -> None:
    if process is None:
        return
    if process.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=30)
        else:
            process.terminate()
    except Exception:
        try:
            process.kill()
        except Exception:
            pass
    try:
        process.wait(timeout=20)
    except Exception:
        pass


def wait_job(base: str, job_id: str, timeout: float = 240.0) -> dict:
    deadline = time.time() + timeout
    job = {}
    while time.time() < deadline:
        job = http("GET", f"{base}/api/job?id={job_id}", timeout=10)["job"]
        if job.get("status") in ("done", "error", "cancelled"):
            return job
        time.sleep(1.0)
    raise RuntimeError(f"job {job_id} did not finish within {timeout:.0f}s: {job.get('status')}")


def temp_asset_snapshot(project: Path) -> set[str]:
    asset_root = project.parent / "Content" / "AgentViewer"
    if not asset_root.is_dir():
        return set()
    names: set[str] = set()
    for path in asset_root.rglob("*"):
        if not path.is_file():
            continue
        name = path.name
        if name.startswith("AVMRQ") or name.startswith("AVSeq_"):
            names.add(name)
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=str(ROOT / "ue_smoke" / "AgentViewerSmoke.uproject"))
    parser.add_argument("--ue-engine", default="")
    parser.add_argument("--port", type=int, default=8799, help="agentViewer server port for the smoke run")
    parser.add_argument("--bridge-port", type=int, default=8766, help="persistent UE bridge port")
    parser.add_argument("--skip-install", action="store_true", help="Do not reinstall the Python/content plugin")
    parser.add_argument("--skip-cancel", action="store_true", help="Skip the mid-render cancel check")
    parser.add_argument("--keep-processes", action="store_true", help="Leave UE/server running for debugging")
    args = parser.parse_args()

    project = Path(args.project).resolve()
    if not project.is_file():
        print(f"UE project not found: {project}", file=sys.stderr)
        return 2
    if args.ue_engine:
        os.environ["AGENTVIEWER_UE_ENGINE"] = args.ue_engine
    config = UEConfig.from_env()
    if config is None:
        print("UE engine not found: set AGENTVIEWER_UE_ENGINE or pass --ue-engine", file=sys.stderr)
        return 2
    if not args.skip_install:
        subprocess.run(
            [sys.executable, str(ROOT / "tools" / "install_ue_plugin.py"), "--project", str(project)],
            check=True,
        )

    base = f"http://127.0.0.1:{args.port}"
    bridge_url = f"http://127.0.0.1:{args.bridge_port}"
    temp_dir = Path(tempfile.mkdtemp(prefix="agentviewer-ue-smoke-"))
    server_log = temp_dir / "server.log"
    ue_log = temp_dir / "ue.log"
    env = os.environ.copy()
    env.update(
        {
            "AGENTVIEWER_UE_BRIDGE_HOST": "127.0.0.1",
            "AGENTVIEWER_UE_BRIDGE_PORT": str(args.bridge_port),
            "AGENTVIEWER_UE_BRIDGE_URL": bridge_url,
            "AGENTVIEWER_UE_BRIDGE_DISABLE": "0",
            "AGENTVIEWER_UE_BRIDGE_TOKEN": "",
        }
    )
    server = None
    ue = None
    project_ids: list[str] = []
    summary: dict = {"ok": False, "project": str(project), "tests": []}
    try:
        server_handle = server_log.open("w", encoding="utf-8")
        server = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(args.port)],
            cwd=str(ROOT),
            env=env,
            stdout=server_handle,
            stderr=subprocess.STDOUT,
        )
        wait_until("agentViewer server", lambda: http("GET", f"{base}/api/health", timeout=3).get("ok"), 60, server)

        before_ue = ue_process_ids()
        ue_handle = ue_log.open("w", encoding="utf-8")
        ue = subprocess.Popen(
            [
                str(config.editor_cmd),
                str(project),
                "-unattended",
                "-nosplash",
                "-windowed",
                "-ResX=640",
                "-ResY=360",
            ],
            cwd=str(project.parent),
            env=env,
            stdout=ue_handle,
            stderr=subprocess.STDOUT,
        )
        wait_until("persistent UE bridge", lambda: http("GET", f"{bridge_url}/health", timeout=3).get("ok"), 180, ue)
        summary["ueEditorPid"] = ue.pid

        apps = http("GET", f"{base}/api/apps")["apps"]
        ue_app = next((item for item in apps if item["id"] == "ue"), None)
        if not ue_app or not ue_app.get("online") or "render.start" not in (ue_app.get("capabilities") or []):
            raise RuntimeError(f"persistent UE app is not ready: {ue_app}")
        summary["tests"].append("health+render capability")

        stamp = time.strftime("%Y%m%d%H%M%S")
        generated = http(
            "POST",
            f"{base}/api/generate",
            {"description": f"UE 持久化冒烟测试摆锤 {stamp}", "template": "pendulum", "planner": "rules"},
            60,
        )
        pendulum_project_id = generated["project"]["meta"]["id"]
        project_ids.append(pendulum_project_id)
        saved_map = f"/Game/AgentViewer/Maps/AVSmoke_{stamp}"
        http("POST", f"{base}/api/apps/ue/invoke", {"action": "world.save_as", "arguments": {"path": saved_map}}, 30)
        applied = http("POST", f"{base}/api/apps/ue/apply_scene", {"projectId": pendulum_project_id}, 90)
        if not applied.get("ok"):
            raise RuntimeError(f"scene apply failed: {applied}")
        labels = [actor.get("label", "") for actor in (applied.get("result", {}).get("state", {}).get("actors") or [])]
        required = ("AV_Constraint_", "AV_Rope", "AV_LightingSun")
        for prefix in required:
            if not any(label.startswith(prefix) for label in labels):
                raise RuntimeError(f"scene apply missing {prefix}: {labels}")
        summary["tests"].append("scene.apply constraints/lighting/rope")

        render_generated = http(
            "POST",
            f"{base}/api/generate",
            {"description": f"UE 持久化冒烟渲染 轨道滑球 {stamp}", "template": "track", "planner": "rules"},
            60,
        )
        project_ids.append(render_generated["project"]["meta"]["id"])

        temp_before = temp_asset_snapshot(project)
        for label, mode in (("PIE", "pie"), ("MRQ", "mrq")):
            job = http(
                "POST",
                f"{base}/api/jobs",
                {
                    "kind": "run",
                    "project": render_generated["project"],
                    "backend": "ue",
                    "mode": "play",
                    "renderMode": mode,
                    "quality": "draft",
                    "fps": 30,
                    "aspect": "16:9",
                    "duration": 1.0,
                    "video": True,
                },
            )["job"]
            done = wait_job(base, job["id"], 240)
            if done.get("status") != "done":
                raise RuntimeError(f"{label} job failed: {done.get('error')}")
            report = done["result"]["report"]
            if not report.get("ok") or not report.get("persistent"):
                raise RuntimeError(
                    f"{label} report not persistent/ok: ok={report.get('ok')} "
                    f"persistent={report.get('persistent')} mode={report.get('mode')} "
                    f"checks={report.get('checks')} diagnostics={report.get('diagnostics')}"
                )
            if mode == "mrq" and report.get("mrqFallback"):
                raise RuntimeError("MRQ fell back to PIE")
            after_ue = ue_process_ids()
            if not after_ue.issubset(before_ue | {ue.pid}):
                raise RuntimeError(f"{label} started a new UE process: {sorted(after_ue - before_ue - {ue.pid})}")
            summary["tests"].append(f"{label} persistent render ({report.get('artifacts', {}).get('frameCount')} frames)")

        time.sleep(3.0)
        state = http("GET", f"{base}/api/apps/ue/state")["state"]
        if state.get("map") != Path(saved_map).name:
            raise RuntimeError(f"original map not restored after MRQ: {state.get('map')} != {Path(saved_map).name}")
        temp_after = temp_asset_snapshot(project)
        leaked = temp_after - temp_before
        leaked = {name for name in leaked if name.startswith("AVMRQ") or name.startswith("AVSeq_")}
        if leaked:
            raise RuntimeError(f"temporary MRQ assets were not cleaned: {sorted(leaked)}")
        summary["tests"].append("MRQ map isolated + temp assets cleaned")

        if not args.skip_cancel:
            job = http(
                "POST",
                f"{base}/api/jobs",
                {
                    "kind": "run",
                    "project": render_generated["project"],
                    "backend": "ue",
                    "mode": "play",
                    "renderMode": "pie",
                    "quality": "high",
                    "fps": 30,
                    "aspect": "16:9",
                    "duration": 8.0,
                    "video": False,
                },
            )["job"]
            time.sleep(2.5)
            http("POST", f"{base}/api/job/cancel", {"id": job["id"]}, 10)
            done = wait_job(base, job["id"], 60)
            if done.get("status") != "cancelled":
                raise RuntimeError(f"cancel did not settle as cancelled: {done.get('status')}")
            summary["tests"].append("mid-render cancel")

        summary["ok"] = True
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        summary["error"] = str(exc)
        print(json.dumps(summary, ensure_ascii=False, indent=2), file=sys.stderr)
        for path in (server_log, ue_log):
            if path.is_file():
                try:
                    tail = path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
                    print(f"--- {path.name} tail ---", file=sys.stderr)
                    print("\n".join(tail), file=sys.stderr)
                except OSError:
                    pass
        return 1
    finally:
        try:
            for project_id in project_ids:
                try:
                    http("DELETE", f"{base}/api/project?id={project_id}", timeout=15)
                except Exception:
                    pass
        except Exception:
            pass
        if not args.keep_processes:
            kill_tree(ue)
            kill_tree(server)
        try:
            if not args.keep_processes:
                shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
