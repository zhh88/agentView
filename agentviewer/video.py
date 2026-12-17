"""MP4 / GIF encoding for recorded frame sequences (optional ffmpeg).

ffmpeg is not a framework dependency: if it is missing, callers get a clear
warning and the PNG sequence remains usable. Resolution order:
    AGENTVIEWER_FFMPEG env var  ->  PATH  ->  a few common Windows locations.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

FFMPEG_ENV = "AGENTVIEWER_FFMPEG"
FRAME_RE = re.compile(r"^frame_(\d{3,})\.png$")
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_FILTER_CACHE: dict[str, bool] = {}


class VideoError(RuntimeError):
    pass


def find_ffmpeg(explicit: str | None = None) -> str | None:
    for candidate in (explicit, os.environ.get(FFMPEG_ENV), shutil.which("ffmpeg")):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    for path in (
        Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
        Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
        # Some editors (Shotcut here) bundle a usable ffmpeg build.
        Path(r"C:\Program Files\ShotcutVideo\ffmpeg.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links/ffmpeg.exe",
    ):
        if path.is_file():
            return str(path)
    return None


def _sequence(frames: list[str], work_dir: Path) -> tuple[str, Path | None]:
    """Return (input pattern, temp dir to clean up)."""
    ordered = sorted(frames)
    numbered = []
    for frame in ordered:
        match = FRAME_RE.match(Path(frame).name)
        numbered.append((int(match.group(1)), frame) if match else None)
    if all(item is not None for item in numbered):
        indices = [item[0] for item in numbered]
        if indices == list(range(indices[0], indices[0] + len(indices))):
            directory = Path(ordered[0]).parent
            return str(directory / "frame_%03d.png"), None

    temp = Path(tempfile.mkdtemp(prefix="agentviewer-seq-", dir=str(work_dir)))
    for index, frame in enumerate(ordered):
        shutil.copyfile(frame, temp / f"frame_{index:03d}.png")
    return str(temp / "frame_%03d.png"), temp


def _run(cmd: list[str], timeout: float, runner: Callable[[list[str], float], Any] | None) -> Any:
    if runner is not None:
        return runner(cmd, timeout)
    return subprocess.run(
        cmd,
        timeout=timeout,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )


def _filter_available(binary: str, name: str) -> bool:
    key = binary + "\0" + name
    if key in _FILTER_CACHE:
        return _FILTER_CACHE[key]
    try:
        completed = subprocess.run(
            [binary, "-hide_banner", "-filters"],
            timeout=10,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
        available = bool(re.search(r"\b" + re.escape(name) + r"\b", (completed.stdout or "") + (completed.stderr or "")))
    except Exception:
        available = False
    _FILTER_CACHE[key] = available
    return available


def _watermark_with_pil(frames: list[str], text: str, work_dir: Path) -> tuple[list[str], Path] | None:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return None
    ordered = sorted(frames)
    if not ordered:
        return None
    temp = Path(tempfile.mkdtemp(prefix="agentviewer-wm-", dir=str(work_dir)))
    try:
        sample = Image.open(ordered[0])
        _, height = sample.size
        sample.close()
        font_path = next(
            (p for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\arial.ttf") if Path(p).is_file()),
            None,
        )
        font = ImageFont.truetype(font_path, max(16, int(height * 0.04))) if font_path else ImageFont.load_default()
        out = []
        for index, frame in enumerate(ordered):
            image = Image.open(frame).convert("RGB")
            draw = ImageDraw.Draw(image, "RGBA")
            box = draw.textbbox((0, 0), text, font=font)
            text_w, text_h = box[2] - box[0], box[3] - box[1]
            draw.text(
                (image.width - text_w - 24, image.height - text_h - 20),
                text,
                font=font,
                fill=(255, 255, 255, 220),
                stroke_width=2,
                stroke_fill=(0, 0, 0, 160),
            )
            target = temp / f"frame_{index:03d}.png"
            image.save(target)
            image.close()
            out.append(str(target))
        return out, temp
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        return None


def encode_mp4(
    frames: list[str],
    output: str,
    fps: int = 8,
    ffmpeg: str | None = None,
    timeout: float = 180,
    runner: Callable[[list[str], float], Any] | None = None,
    watermark: str | None = None,
    audio: str | None = None,
) -> dict[str, Any]:
    binary = ffmpeg or find_ffmpeg()
    if not binary:
        raise VideoError("ffmpeg not found; set AGENTVIEWER_FFMPEG or install ffmpeg")
    work = Path(output).parent
    pattern, temp = _sequence(frames, work)
    cmd = [
        binary,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-framerate",
        str(fps),
        "-start_number",
        "0",
        "-i",
        pattern,
    ]
    vf_parts: list[str] = []
    watermark_applied = False
    if watermark and _filter_available(binary, "drawtext"):
        font = next(
            (p for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\arial.ttf") if Path(p).is_file()),
            None,
        )
        if font:
            text = (
                str(watermark)
                .replace("\\", "\\\\")
                .replace(":", "\\:")
                .replace("'", "\\'")
                .replace("%", "%%")
            )
            fontfile = font.replace(":", "\\:")
            vf_parts.append(
                f"drawtext=fontfile='{fontfile}':text='{text}':fontcolor=white:fontsize=24:borderw=2:bordercolor=black@0.6:x=w-tw-24:y=h-th-20"
            )
            watermark_applied = True
    audio_arg = None
    if audio == "tone":
        cmd += ["-f", "lavfi", "-i", "sine=frequency=196:sample_rate=44100"]
        audio_arg = "tone"
    elif audio and Path(audio).is_file():
        cmd += ["-i", audio]
        audio_arg = audio
    if vf_parts:
        cmd += ["-vf", ",".join(vf_parts)]
    cmd += [
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
    ]
    if audio_arg:
        cmd += ["-c:a", "aac", "-b:a", "96k", "-shortest"]
        if audio_arg == "tone":
            cmd += ["-filter:a", "volume=0.15"]
    cmd += [str(output)]
    started = time.perf_counter()
    try:
        completed = _run(cmd, timeout, runner)
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)
    if getattr(completed, "returncode", 0) != 0:
        raise VideoError(f"ffmpeg mp4 failed: {(getattr(completed, 'stderr', '') or '')[-400:]}")
    return {
        "format": "mp4",
        "path": str(output),
        "bytes": Path(output).stat().st_size if Path(output).exists() else 0,
        "frames": len(frames),
        "fps": fps,
        "durationMs": round((time.perf_counter() - started) * 1000, 2),
        "watermark": watermark_applied,
        "command": cmd,
    }


def encode_gif(
    frames: list[str],
    output: str,
    fps: int = 8,
    width: int = 640,
    ffmpeg: str | None = None,
    timeout: float = 180,
    runner: Callable[[list[str], float], Any] | None = None,
) -> dict[str, Any]:
    binary = ffmpeg or find_ffmpeg()
    if not binary:
        raise VideoError("ffmpeg not found; set AGENTVIEWER_FFMPEG or install ffmpeg")
    work = Path(output).parent
    pattern, temp = _sequence(frames, work)
    filters = (
        f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];"
        "[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer"
    )
    cmd = [
        binary,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-framerate",
        str(fps),
        "-start_number",
        "0",
        "-i",
        pattern,
        "-vf",
        filters,
        "-loop",
        "0",
        str(output),
    ]
    started = time.perf_counter()
    try:
        completed = _run(cmd, timeout, runner)
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)
    if getattr(completed, "returncode", 0) != 0:
        raise VideoError(f"ffmpeg gif failed: {(getattr(completed, 'stderr', '') or '')[-400:]}")
    return {
        "format": "gif",
        "path": str(output),
        "bytes": Path(output).stat().st_size if Path(output).exists() else 0,
        "frames": len(frames),
        "fps": fps,
        "durationMs": round((time.perf_counter() - started) * 1000, 2),
        "command": cmd,
    }


def encode_webm(
    frames: list[str],
    output: str,
    fps: int = 30,
    ffmpeg: str | None = None,
    timeout: float = 300,
    runner: Callable[[list[str], float], Any] | None = None,
    watermark: str | None = None,
) -> dict[str, Any]:
    binary = ffmpeg or find_ffmpeg()
    if not binary:
        raise VideoError("ffmpeg not found; set AGENTVIEWER_FFMPEG or install ffmpeg")
    work = Path(output).parent
    pattern, temp = _sequence(frames, work)
    cmd = [
        binary, "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", str(fps), "-start_number", "0", "-i", pattern,
    ]
    watermark_applied = False
    if watermark and _filter_available(binary, "drawtext"):
        font = next(
            (p for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\arial.ttf") if Path(p).is_file()),
            None,
        )
        if font:
            text = str(watermark).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "%%")
            fontfile = font.replace(":", "\\:")
            cmd += ["-vf", f"drawtext=fontfile='{fontfile}':text='{text}':fontcolor=white:fontsize=24:borderw=2:bordercolor=black@0.6:x=w-tw-24:y=h-th-20"]
            watermark_applied = True
    cmd += ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "32", "-pix_fmt", "yuv420p", str(output)]
    started = time.perf_counter()
    try:
        completed = _run(cmd, timeout, runner)
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)
    if getattr(completed, "returncode", 0) != 0:
        raise VideoError(f"ffmpeg webm failed: {(getattr(completed, 'stderr', '') or '')[-400:]}")
    return {
        "format": "webm",
        "path": str(output),
        "bytes": Path(output).stat().st_size if Path(output).exists() else 0,
        "frames": len(frames),
        "fps": fps,
        "durationMs": round((time.perf_counter() - started) * 1000, 2),
        "watermark": watermark_applied,
        "command": cmd,
    }


def encode_all(
    frames: list[str],
    output_dir: str,
    fps: int = 30,
    ffmpeg: str | None = None,
    watermark: str | None = None,
    audio: str | None = None,
    webm: bool = False,
) -> dict[str, Any]:
    if len(frames) < 2:
        return {"ok": False, "reason": "need at least two frames"}
    binary = ffmpeg or find_ffmpeg()
    if not binary:
        return {"ok": False, "reason": "ffmpeg not found", "hint": "set AGENTVIEWER_FFMPEG or install ffmpeg"}
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {"ok": True, "ffmpeg": binary}
    errors = []
    video_frames = frames
    watermark_for_ffmpeg = watermark
    watermark_temp: Path | None = None
    watermark_mode = "none"
    if watermark:
        if _filter_available(binary, "drawtext"):
            watermark_mode = "drawtext"
        else:
            pil = _watermark_with_pil(frames, watermark, target)
            if pil is not None:
                video_frames, watermark_temp = pil
                watermark_for_ffmpeg = None
                watermark_mode = "pil"
            else:
                watermark_for_ffmpeg = None
    try:
        try:
            result["video"] = encode_mp4(
                video_frames, str(target / "playback.mp4"), fps=fps, ffmpeg=binary,
                watermark=watermark_for_ffmpeg, audio=audio,
            )
        except Exception as exc:
            errors.append(f"mp4: {exc}")
        try:
            if fps > 30 or len(frames) > 45:
                step = max(1, round(fps / 15))
                gif_frames = frames[::step]
                gif_fps = 15
            else:
                gif_frames = frames
                gif_fps = fps
            result["gif"] = encode_gif(
                gif_frames, str(target / "playback.gif"), fps=gif_fps, width=480, ffmpeg=binary
            )
        except Exception as exc:
            errors.append(f"gif: {exc}")
        if webm:
            try:
                result["webm"] = encode_webm(
                    video_frames, str(target / "playback.webm"), fps=fps, ffmpeg=binary,
                    watermark=watermark_for_ffmpeg,
                )
            except Exception as exc:
                errors.append(f"webm: {exc}")
    finally:
        if watermark_temp is not None:
            shutil.rmtree(watermark_temp, ignore_errors=True)
    if watermark and watermark_mode == "none":
        errors.append("watermark skipped: ffmpeg build has no drawtext filter")
    result["watermark"] = watermark_mode
    if "video" in result:
        result["ok"] = True
        if errors:
            result["warnings"] = errors
    else:
        result["ok"] = False
        result["errors"] = errors
    return result
