"""Unreal Engine adapter (framework side).

Launches ``UnrealEditor-Cmd`` headless with the in-engine bridge script, passes
the project IR through a request file, and reads back a report with the same
schema the mock backend produces.

Configuration (highest priority first):
    AGENTVIEWER_UE_ENGINE   engine root, e.g. E:\\EpicUE\\UE\\UE_5.4
    AGENTVIEWER_UE_PROJECT  .uproject path
AGENTVIEWER_UE_TIMEOUT  seconds (default 900; cold shader/DDC compile can be slow)

The engine/project pair must match: a 5.4 project with a 5.9 binary triggers a
conversion prompt. ``ue_smoke`` ships a 5.4 project because that is what this
workstation has verified end to end.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .. import __version__
from ..ir import base_dir
from ..visualdiff import compare_with_baseline
from ..video import encode_all as encode_video

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
CREATE_NEW_PROCESS_GROUP = 0x00000200 if sys.platform == "win32" else 0

Launcher = Callable[[list[str], dict[str, str], Path, float], Any]


@dataclass
class UEConfig:
    engine_root: Path
    project: Path
    editor_cmd: Path
    bridge: Path
    timeout: float = 900.0

    @classmethod
    def from_env(cls) -> "UEConfig | None":
        engine_env = os.environ.get("AGENTVIEWER_UE_ENGINE")
        candidates: list[Path] = []
        if engine_env:
            candidates.append(Path(engine_env))
        else:
            candidates.extend([Path(r"E:\EpicUE\UE\UE_5.4"), Path(r"E:\EpicUE\UE\UE_5.9")])

        engine = next(
            (
                root
                for root in candidates
                if (root / "Engine" / "Binaries" / "Win64" / "UnrealEditor-Cmd.exe").is_file()
            ),
            None,
        )
        if engine is None:
            return None

        project = Path(os.environ.get("AGENTVIEWER_UE_PROJECT") or base_dir() / "ue_smoke" / "AgentViewerSmoke.uproject")
        timeout = float(os.environ.get("AGENTVIEWER_UE_TIMEOUT") or 900)
        return cls(
            engine_root=engine,
            project=project,
            editor_cmd=engine / "Engine" / "Binaries" / "Win64" / "UnrealEditor-Cmd.exe",
            bridge=Path(__file__).resolve().parent / "ue" / "bridge.py",
            timeout=timeout,
        )

    def available(self) -> tuple[bool, str]:
        if not self.editor_cmd.is_file():
            return False, f"editor not found: {self.editor_cmd}"
        if not self.project.is_file():
            return False, f"project not found: {self.project}"
        if not self.bridge.is_file():
            return False, f"bridge not found: {self.bridge}"
        return True, "ready"

    def describe(self) -> dict[str, Any]:
        ok, reason = self.available()
        return {
            "available": ok,
            "reason": reason,
            "engine": str(self.engine_root),
            "project": str(self.project),
            "timeout": self.timeout,
        }


def _failure(code: str, message: str, artifacts: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "backend": "ue",
        "seed": 1,
        "durationMs": 0,
        "diagnostics": [{"severity": "error", "code": code, "message": message}],
        "trace": [],
        "variables": {},
        "sceneActions": [],
        "checks": [],
        "artifacts": artifacts or {},
    }


_ACTIVE_LOCK = threading.Lock()
_ACTIVE_PROCESSES: dict[int, subprocess.Popen] = {}


def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                timeout=15,
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def cancel_active_processes() -> int:
    """Terminate currently running UE child processes (best effort)."""
    with _ACTIVE_LOCK:
        processes = list(_ACTIVE_PROCESSES.values())
    for proc in processes:
        _kill_process_tree(proc)
    return len(processes)


def _launch_default(args: list[str], env: dict[str, str], cwd: Path, timeout: float) -> Any:
    proc = subprocess.Popen(
        args,
        env=env,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        # A separate console group keeps the engine from signalling the host
        # server's console group when it exits.
        creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
    )
    with _ACTIVE_LOCK:
        _ACTIVE_PROCESSES[proc.pid] = proc
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            try:
                stdout, stderr = proc.communicate(timeout=10)
            except Exception:
                stdout, stderr = "", ""
            raise subprocess.TimeoutExpired(args, timeout, output=stdout, stderr=stderr)
        return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_PROCESSES.pop(proc.pid, None)


def _png_info(path: Path) -> dict[str, Any] | None:
    try:
        data = path.read_bytes()[:24]
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        return {
            "width": int.from_bytes(data[16:20], "big"),
            "height": int.from_bytes(data[20:24], "big"),
            "bytes": path.stat().st_size,
        }
    except OSError:
        return None


def run_scenario(
    project: dict[str, Any],
    seed: int = 1,
    capture: bool = False,
    mode: str = "edit",
    video: bool = True,
    quality: str = "high",
    fps: int = 30,
    aspect: str = "16:9",
    watermark: str = "",
    audio: str = "none",
    webm: bool = False,
    duration: float = 4.0,
    timeout: float | None = None,
    config: UEConfig | None = None,
    launcher: Launcher | None = None,
) -> dict[str, Any]:
    config = config or UEConfig.from_env()
    if config is None:
        return _failure("E_UE_CONFIG", "no Unreal Engine installation found; set AGENTVIEWER_UE_ENGINE")
    ok, reason = config.available()
    if not ok:
        return _failure("E_UE_CONFIG", reason)

    project_id = str((project.get("meta") or {}).get("id") or "untitled")
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    run_dir = base_dir() / "projects" / "export" / project_id / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    request_path = run_dir / "request.json"
    report_path = run_dir / "report.json"
    log_path = run_dir / "ue.log"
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
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    ue_audio = audio == "ue"
    if ue_audio:
        _write_audio_assets(run_dir)

    # UE rejects DDC paths longer than 119 characters, and the default user DDC
    # is frequently read-only in sandboxed/CI environments. Keep one short,
    # reusable cache outside the (potentially deep) run directory.
    ddc_dir = Path(tempfile.gettempdir()) / "agentviewer-ddc"
    if len(str(ddc_dir)) >= 119:
        return _failure("E_UE_DDC", f"DDC path is too long for Unreal Engine: {ddc_dir}")
    ddc_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env.update(
        {
            "AGENTVIEWER_REQUEST": str(request_path),
            "AGENTVIEWER_REPORT": str(report_path),
            "AGENTVIEWER_ROOT": str(base_dir()),
            "AGENTVIEWER_RUN_DIR": str(run_dir),
            "AGENTVIEWER_AUDIO_DIR": str(run_dir / "audio") if ue_audio else "",
            # DDC must live somewhere the process may write; the default user
            # location is often blocked in sandboxed/CI environments.
            "UE-LocalDataCachePath": str(ddc_dir),
            "UE-SharedDataCachePath": "None",
        }
    )
    if mode in ("play", "mrq"):
        # PIE needs the editor alive between frames, so the bridge is injected
        # through ExecCmds and drives a tick state machine.
        args = [
            str(config.editor_cmd),
            str(config.project),
            f"-ExecCmds=py {config.bridge}",
            "-unattended",
            "-nosplash",
            "-windowed",
            "-ResX=640",
            "-ResY=360",
            "-nop4",
            "-nosound",
            "-NoThrottle",
            "-stdout",
            "-FullStdOutLogOutput",
            f"-abslog={log_path}",
            f"-LocalDataCachePath={ddc_dir}",
        ]
    else:
        args = [
            str(config.editor_cmd),
            str(config.project),
            f"-ExecutePythonScript={config.bridge}",
            "-unattended",
            "-nosplash",
            "-nop4",
            "-nosound",
            "-stdout",
            "-FullStdOutLogOutput",
            f"-abslog={log_path}",
            f"-LocalDataCachePath={ddc_dir}",
        ]
        if capture:
            # Rendering is required for screenshots; keep the window small so a
            # desktop session can run it unattended.
            args.extend(["-windowed", "-ResX=1280", "-ResY=720"])
        else:
            args.append("-nullrhi")
    effective_timeout = timeout if timeout is not None else config.timeout
    launcher = launcher or _launch_default
    started = time.perf_counter()
    artifacts = {
        "runDir": str(run_dir),
        "request": str(request_path),
        "log": str(log_path),
        "report": str(report_path),
        "ddc": str(ddc_dir),
    }

    def fail(code: str, message: str) -> dict[str, Any]:
        report = _failure(code, message, artifacts)
        try:
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
        return report

    try:
        completed = launcher(args, env, run_dir, effective_timeout)
    except subprocess.TimeoutExpired:
        return fail(
            "E_UE_TIMEOUT",
            f"Unreal Engine did not finish within {effective_timeout:.0f}s; see {log_path}",
        )
    except OSError as exc:
        return fail("E_UE_LAUNCH", f"failed to launch Unreal Engine: {exc}")

    if not report_path.is_file():
        stderr = (getattr(completed, "stderr", "") or "").strip()
        stdout = (getattr(completed, "stdout", "") or "").strip()
        tail = (stderr or stdout)[-800:]
        return fail(
            "E_UE_NO_REPORT",
            f"engine exited with code {getattr(completed, 'returncode', '?')} without writing a report; tail: {tail}",
        )

    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return fail("E_UE_REPORT", f"cannot read report: {exc}")

    report.setdefault("backend", "ue")
    report.setdefault("mode", mode)
    report.setdefault("seed", seed)
    report.setdefault("diagnostics", [])
    report.setdefault("trace", [])
    report.setdefault("variables", {})
    report.setdefault("sceneActions", [])
    report.setdefault("checks", [])
    report["artifacts"] = {**(report.get("artifacts") or {}), **artifacts}
    screenshot = report["artifacts"].get("screenshot")
    if screenshot:
        info = _png_info(Path(screenshot))
        if info:
            report["artifacts"]["screenshotInfo"] = info
    elif capture or mode == "play":
        report["diagnostics"].append(
            {
                "severity": "warning",
                "code": "W_UE_CAPTURE",
                "message": "capture was requested but the engine produced no screenshot",
            }
        )
    before = report["artifacts"].get("screenshotBefore")
    if before:
        info = _png_info(Path(before))
        if info:
            report["artifacts"]["screenshotBeforeInfo"] = info
    report["durationMs"] = report.get("durationMs") or round((time.perf_counter() - started) * 1000, 2)
    report["wallMs"] = round((time.perf_counter() - started) * 1000, 2)
    _apply_visual_checks(project, report, Path(run_dir))
    _apply_video(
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
        # Persist adapter-side additions (video/gif/visual diffs) so the
        # /api/latest endpoint can replay the same result after a reload.
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    if mode == "mrq" and not (report.get("artifacts") or {}).get("frames"):
        fallback = run_scenario(
            project,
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
            config=config,
            launcher=launcher,
        )
        fallback.setdefault("diagnostics", []).append(
            {
                "severity": "warning",
                "code": "W_UE_MRQ_FALLBACK",
                "message": "MRQ did not produce frames; fell back to PIE fixed-step capture",
            }
        )
        fallback["mrqFallback"] = True
        return fallback
    return report


def _write_audio_assets(run_dir: Path) -> Path:
    """Generate WAV assets (ambient + impact) for UE-side playback."""
    import math
    import struct
    import wave

    audio_dir = run_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    sample_rate = 44100

    def write_wav(name: str, samples: list[float]) -> None:
        with wave.open(str(audio_dir / (name + ".wav")), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(
                b"".join(struct.pack("<h", int(max(-1.0, min(1.0, value)) * 32767)) for value in samples)
            )

    count = sample_rate * 3
    ambient = []
    for index in range(count):
        t = index / sample_rate
        envelope = min(1.0, index / (sample_rate * 0.2), (count - index) / (sample_rate * 0.4))
        ambient.append(0.12 * envelope * math.sin(2 * math.pi * 196 * t))
    write_wav("ambient", ambient)
    count = int(sample_rate * 0.35)
    impact = []
    for index in range(count):
        t = index / sample_rate
        envelope = math.exp(-t * 12.0)
        impact.append(0.7 * envelope * math.sin(2 * math.pi * 110 * t + 0.5 * math.sin(2 * math.pi * 7 * t)))
    write_wav("impact", impact)
    return audio_dir


def _apply_video(
    project: dict[str, Any],
    report: dict[str, Any],
    run_dir: Path,
    enabled: bool = True,
    fps: int = 30,
    watermark: str = "",
    audio: str = "none",
    webm: bool = False,
) -> None:
    if not enabled:
        return
    artifacts = report.setdefault("artifacts", {})
    frames = artifacts.get("frames") or []
    if len(frames) < 2:
        return
    result = encode_video(
        frames,
        str(run_dir),
        fps=int(fps),
        watermark=watermark or None,
        audio=None if audio in ("", "none", "ue", None) else audio,
        webm=webm,
    )
    if result.get("ok"):
        artifacts["video"] = result["video"]["path"]
        video_info = {
            "mp4": {key: result["video"][key] for key in ("bytes", "frames", "fps")},
        }
        if result.get("gif"):
            artifacts["gif"] = result["gif"]["path"]
            video_info["gif"] = {key: result["gif"][key] for key in ("bytes", "frames", "fps")}
        if result.get("webm"):
            artifacts["webm"] = result["webm"]["path"]
            video_info["webm"] = {key: result["webm"][key] for key in ("bytes", "frames", "fps")}
        artifacts["videoInfo"] = video_info
        if result.get("warnings"):
            report.setdefault("diagnostics", []).append(
                {
                    "severity": "warning",
                    "code": "W_UE_VIDEO_PARTIAL",
                    "message": "video export partially failed: " + "; ".join(result["warnings"]),
                }
            )
    else:
        message = result.get("reason") or "; ".join(result.get("errors", []))
        hint = result.get("hint")
        report.setdefault("diagnostics", []).append(
            {
                "severity": "warning",
                "code": "W_UE_VIDEO",
                "message": f"video export skipped: {message}" + (f" ({hint})" if hint else ""),
            }
        )


def _apply_visual_checks(project: dict[str, Any], report: dict[str, Any], run_dir: Path) -> None:
    project_id = str((project.get("meta") or {}).get("id") or "untitled")
    baseline_root = base_dir() / "projects" / "baselines" / project_id
    artifacts = report.setdefault("artifacts", {})
    checks = report.setdefault("checks", [])
    checks[:] = [c for c in checks if not (c.get("kind") == "assert_visual" and c.get("skipped"))]
    visual_steps = [
        step
        for test in project.get("tests", [])
        for step in test.get("steps", [])
        if step.get("kind") == "assert_visual"
    ]
    if not visual_steps:
        return
    for step in visual_steps:
        name = step.get("name") or "screenshot"
        baseline_name = step.get("baseline") or name
        tolerance = float(step.get("tolerance", 0.01))
        shot = artifacts.get(name)
        if not shot or not Path(shot).is_file():
            checks.append(
                {
                    "test": step.get("test"),
                    "kind": "assert_visual",
                    "op": "ratio",
                    "passed": False,
                    "skipped": False,
                    "detail": f"visual artifact {name!r} is missing",
                }
            )
            continue
        try:
            result = compare_with_baseline(
                Path(shot),
                baseline_root / f"{baseline_name}.png",
                run_dir / f"diff_{baseline_name}.png",
                tolerance=tolerance,
            )
        except Exception as exc:
            checks.append(
                {
                    "test": step.get("test"),
                    "kind": "assert_visual",
                    "op": "ratio",
                    "passed": False,
                    "skipped": False,
                    "detail": f"visual diff failed: {exc}",
                }
            )
            continue
        detail = (
            f"baseline created: {result['baseline']}"
            if result["status"] == "created"
            else f"changed {result['ratio'] * 100:.2f}% (limit {tolerance * 100:.2f}%)"
        )
        checks.append(
            {
                "test": step.get("test"),
                "kind": "assert_visual",
                "op": "ratio",
                "passed": result["passed"],
                "skipped": result["skipped"],
                "detail": detail,
                "ratio": result["ratio"],
            }
        )
        if result.get("diff"):
            artifacts[f"diff:{baseline_name}"] = result["diff"]
    report["ok"] = not any(d.get("severity") == "error" for d in report.get("diagnostics", [])) and all(
        check["passed"] for check in checks
    )
