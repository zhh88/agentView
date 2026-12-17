"""Build a ready-to-post Douyin package from a rendered vertical clip."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any

from .ir import base_dir
from .video import find_ffmpeg
from .works import WORK_ID, get_work

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except Exception:  # Pillow is optional for the rest of agentViewer
    Image = ImageDraw = ImageFilter = ImageFont = None  # type: ignore

ROOT = base_dir()
DOUYIN_DIR = ROOT / "shares" / "douyin"
W, H = 1080, 1920
ACCENT = (96, 165, 250)
ACCENT2 = (125, 211, 252)
WHITE = (244, 248, 255)
MUTED = (157, 176, 202)
BOLD_FONTS = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
REG_FONTS = [
    r"C:\Windows\Fonts\msyh.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
DOUYIN_FILES = {
    "video_douyin.mp4": "video/mp4",
    "cover.png": "image/png",
    "copy.md": "text/markdown; charset=utf-8",
    "README.txt": "text/plain; charset=utf-8",
    "douyin_share.zip": "application/zip",
    "project.json": "application/json",
}


def _font(size: int, bold: bool = True):
    candidates = BOLD_FONTS if bold else REG_FONTS
    for path in candidates:
        try:
            if Path(path).is_file():
                return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _shadow_text(draw, xy, text, fnt, fill=WHITE, spacing=14):
    x, y = xy
    draw.multiline_text((x + 3, y + 4), text, font=fnt, fill=(0, 0, 0, 150), spacing=spacing)
    draw.multiline_text((x, y), text, font=fnt, fill=fill, spacing=spacing)


def _wrap(draw, text: str, fnt, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for char in str(text):
        if char == "\n":
            lines.append(current)
            current = ""
            continue
        trial = current + char
        if draw.textlength(trial, font=fnt) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = char
    if current or not lines:
        lines.append(current)
    return lines


def _fit_lines(draw, text: str, fnt, max_width: int, max_lines: int) -> list[str]:
    lines = _wrap(draw, text, fnt, max_width)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines and draw.textlength(lines[-1] + "…", font=fnt) > max_width:
            lines[-1] = lines[-1][:-1]
        lines[-1] = (lines[-1] or "")[: max(0, len(lines[-1]) - 1)] + "…"
    return lines


def _gradient_bg() -> "Image.Image":
    base = Image.new("RGB", (W, H), (6, 11, 19))
    draw = ImageDraw.Draw(base)
    for y in range(H):
        t = y / (H - 1)
        draw.line([(0, y), (W, y)], fill=(int(12 + 4 * (1 - t)), int(22 + 8 * (1 - t)), int(42 + 18 * (1 - t))))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-220, -260, 900, 620), fill=(37, 99, 235, 60))
    gd.ellipse((520, 1340, 1340, 2120), fill=(14, 165, 233, 40))
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    return Image.alpha_composite(base.convert("RGBA"), glow).convert("RGB")


def _brand(draw):
    draw.rounded_rectangle((72, 82, 88, 116), radius=8, fill=ACCENT)
    draw.text((104, 78), "agentViewer", font=_font(38, True), fill=WHITE)
    draw.text((108, 122), "UE 5.4 · 中文场景生成", font=_font(22, False), fill=MUTED)


def _chip(draw, text: str, x: int, y: int, fill=(20, 36, 60, 235)):
    fnt = _font(32, True)
    box = draw.textbbox((0, 0), text, font=fnt)
    width = box[2] - box[0] + 48
    height = box[3] - box[1] + 28
    draw.rounded_rectangle((x, y, x + width, y + height), radius=height // 2, fill=fill, outline=(48, 78, 118, 255), width=2)
    draw.text((x + 24, y + 10), text, font=fnt, fill=ACCENT2)
    return width


def _overlay(title: str, description: str) -> "Image.Image":
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for y in range(0, 780):
        alpha = int(195 * (1 - y / 780))
        if alpha > 0:
            draw.line([(0, y), (W, y)], fill=(0, 0, 0, alpha))
    for y in range(1220, H):
        alpha = int(225 * ((y - 1220) / (H - 1220)))
        if alpha > 0:
            draw.line([(0, y), (W, y)], fill=(0, 0, 0, alpha))
    _brand(draw)
    _chip(draw, "AI 生成 · UE 物理短片", 72, 170)
    title_font = _font(92, True)
    lines = _fit_lines(draw, title, title_font, 940, 2)
    _shadow_text(draw, (66, 264), "\n".join(lines), title_font, fill=WHITE, spacing=22)
    y = 264 + len(lines) * 128 + 24
    desc_font = _font(40, False)
    desc_lines = _fit_lines(draw, description, desc_font, 930, 3)
    _shadow_text(draw, (72, y), "\n".join(desc_lines), desc_font, fill=WHITE, spacing=18)
    draw.rounded_rectangle((70, 1280, 1010, 1316), radius=18, fill=(*ACCENT, 230))
    _shadow_text(draw, (72, 1360), "Agent 生成  ·  节点可视化  ·  人工可改  ·  可验证", _font(36, True), fill=WHITE)
    _shadow_text(draw, (72, 1430), "节点图 / 参数 / 报告 全部保留", _font(30, False), fill=MUTED)
    return layer


def _end_card(title: str) -> "Image.Image":
    base = _gradient_bg()
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    _brand(draw)
    _chip(draw, "抖音分享包", 72, 170)
    draw.text((72, 320), "agentViewer", font=_font(108, True), fill=WHITE)
    draw.text((72, 456), "中文需求 → 可解释节点图 → 可修改 → UE 短视频", font=_font(38, False), fill=(*WHITE, 245))
    title_font = _font(72, True)
    title_lines = _fit_lines(draw, title, title_font, 930, 2)
    _shadow_text(draw, (72, 620), "\n".join(title_lines), title_font, fill=ACCENT2, spacing=20)
    features = ("节点图", "参数可改", "断言验证", "作品页")
    x = 72
    for label in features:
        x += _chip(draw, label, x, 900) + 16
    draw.text((72, 1090), "作品页 / 分享页 / 分享包 已生成", font=_font(38, True), fill=WHITE)
    draw.text((72, 1170), "UE 5.4 · 9:16 竖屏 · 30fps", font=_font(30, False), fill=MUTED)
    draw.text((72, 1420), "输入你的第一句需求", font=_font(36, False), fill=MUTED)
    return Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")


def build_douyin_copy(project: dict, work: dict, base_url: str) -> dict[str, Any]:
    title = str(work.get("title") or (project.get("meta") or {}).get("name") or "UE 场景")
    description = str(
        (project.get("meta") or {}).get("description")
        or work.get("description")
        or title
    ).strip()
    share_url = base_url.rstrip("/") + "/s/" + str(work.get("id"))
    titles = [
        f"{title}：一句话生成 UE 物理短片",
        "AI 自动生成 UE 物理场景，节点图还能改",
        "不写蓝图，也能做 UE 物理画面？",
    ]
    caption = (
        f"{description}\n\n"
        "输入一句中文，agentViewer 自动生成场景 IR、节点图、镜头、断言测试和视频。\n"
        "材质 / 物理 / 位置 / 相机 / 时长都能在节点里直接改，改完重跑立刻看到新结果。\n"
        "不只给视频，还输出运动位移、断言结果和可分享的作品页。"
    )
    hashtags = ["#AI工具", "#Agent", "#UE5", "#独立开发", "#技术分享", "#节点编辑", "#物理仿真", "#短视频制作"]
    voiceover = [
        "只输入一句中文，就能生成一条 UE 物理短视频。",
        "场景、镜头、物理自动生成，还会给你一张可读的节点图。",
        "材质、摩擦、质量、灯光、时长都能直接改，改完重跑立刻看到新结果。",
        "不只给视频，还给运动位移和断言结果。",
        "agentViewer，输入你的第一句需求。",
    ]
    full_text = titles[0] + "\n\n" + caption + "\n\n" + " ".join(hashtags) + "\n\n作品页：" + share_url
    return {
        "titles": titles,
        "caption": caption,
        "hashtags": hashtags,
        "voiceover": voiceover,
        "shareUrl": share_url,
        "fullText": full_text,
    }


def _run_ffmpeg(cmd: list[str]) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "")[-1200:]
        raise RuntimeError(f"ffmpeg failed: {tail}")


def _probe_duration(ffmpeg: str, source: Path) -> float:
    ffprobe = str(Path(ffmpeg).with_name("ffprobe.exe" if Path(ffmpeg).suffix.lower() == ".exe" else "ffprobe"))
    if Path(ffprobe).is_file():
        try:
            result = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(source)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if result.returncode == 0:
                return float(result.stdout.strip())
        except Exception:
            pass
    return 0.0


def build_douyin_package(
    project: dict,
    report: dict,
    work: dict,
    *,
    base_url: str = "http://127.0.0.1:8777",
    root: str | Path | None = None,
) -> dict[str, Any]:
    if Image is None:
        raise RuntimeError("Pillow is required for Douyin package covers/captions")
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required for Douyin package")
    artifacts = report.get("artifacts") or {}
    source = Path(str(artifacts.get("video") or ""))
    if not source.is_file():
        raise RuntimeError("9:16 source video is missing")
    ffmpeg = str(ffmpeg)
    work_id = str(work["id"])
    if not WORK_ID.match(work_id):
        raise RuntimeError("invalid work id")
    shares_root = Path(root) if root else DOUYIN_DIR
    package_dir = shares_root / work_id
    if package_dir.exists():
        shutil.rmtree(package_dir, ignore_errors=True)
    package_dir.mkdir(parents=True, exist_ok=True)
    title = str(work.get("title") or (project.get("meta") or {}).get("name") or "UE 场景")
    description = str((project.get("meta") or {}).get("description") or work.get("description") or title).strip()
    fps = 30
    source_duration = _probe_duration(ffmpeg, source)
    report_duration = float(report.get("videoSeconds") or 0)
    clip_duration = max(0.6, min(30.0, source_duration or report_duration or 4.0))
    overlay = _overlay(title, description)
    overlay_path = package_dir / "overlay_main.png"
    overlay.save(overlay_path)
    main_path = package_dir / "main.mp4"
    vf = (
        f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},"
        f"trim=duration={clip_duration:.3f},setpts=PTS-STARTPTS[bg];"
        "[1:v]format=rgba[ov];[bg][ov]overlay=0:0:shortest=1,format=yuv420p[v]"
    )
    _run_ffmpeg(
        [
            ffmpeg, "-y", "-i", str(source), "-loop", "1", "-i", str(overlay_path),
            "-filter_complex", vf, "-map", "[v]", "-r", str(fps), "-t", f"{clip_duration:.3f}",
            "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(main_path),
        ]
    )
    end_card = _end_card(title)
    end_path = package_dir / "end.png"
    end_card.save(end_path)
    end_mp4 = package_dir / "end.mp4"
    _run_ffmpeg(
        [
            ffmpeg, "-y", "-loop", "1", "-i", str(end_path),
            "-vf", f"scale={W}:{H},fps={fps},format=yuv420p", "-r", str(fps), "-t", "2.5",
            "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(end_mp4),
        ]
    )
    concat_file = package_dir / "concat.txt"
    concat_file.write_text("file 'main.mp4'\nfile 'end.mp4'\n", encoding="utf-8")
    video_path = package_dir / "video_douyin.mp4"
    _run_ffmpeg(
        [
            ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-c", "copy", "-movflags", "+faststart", str(video_path),
        ]
    )
    # Cover from a representative frame.
    cover_frame = package_dir / "cover_frame.png"
    seek = max(0.0, clip_duration * 0.42)
    _run_ffmpeg(
        [
            ffmpeg, "-y", "-ss", f"{seek:.2f}", "-i", str(source), "-frames:v", "1",
            "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}", str(cover_frame),
        ]
    )
    frame = Image.open(cover_frame).convert("RGBA")
    cover = Image.alpha_composite(frame, overlay).convert("RGB")
    cover_path = package_dir / "cover.png"
    cover.save(cover_path)
    copy = build_douyin_copy(project, work, base_url)
    copy_md = (
        "# 抖音发布文案\n\n"
        "## 标题（选一个）\n\n" + "\n".join(f"{i + 1}. {line}" for i, line in enumerate(copy["titles"])) + "\n\n"
        "## 正文\n\n" + copy["caption"] + "\n\n"
        "## 话题\n\n" + " ".join(copy["hashtags"]) + "\n\n"
        "## 作品页\n\n" + copy["shareUrl"] + "\n\n"
        "## 口播（可选）\n\n" + "\n".join(f"- {line}" for line in copy["voiceover"]) + "\n"
    )
    (package_dir / "copy.md").write_text(copy_md, encoding="utf-8")
    (package_dir / "project.json").write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    readme = (
        "agentViewer 抖音分享包\n\n"
        "video_douyin.mp4 : 1080x1920 / 30fps / 无音轨，可直接上传抖音（再添加 BGM/配音）\n"
        "cover.png        : 1080x1920 封面\n"
        "copy.md          : 标题、正文、话题、口播稿\n"
        "project.json     : 可导回 agentViewer 的工程 IR\n"
        "manifest/douyin  : 作品快照与分享页\n\n"
        f"作品页：{copy['shareUrl']}\n"
    )
    (package_dir / "README.txt").write_text(readme, encoding="utf-8")
    zip_path = package_dir / "douyin_share.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ("video_douyin.mp4", "cover.png", "copy.md", "README.txt", "project.json"):
            archive.write(package_dir / name, name)
    for name in ("main.mp4", "end.mp4", "end.png", "overlay_main.png", "cover_frame.png", "concat.txt"):
        try:
            (package_dir / name).unlink()
        except OSError:
            pass
    info: dict[str, Any] = {
        "workId": work_id,
        "title": title,
        "description": description,
        "shareUrl": copy["shareUrl"],
        "sharePath": f"/s/{work_id}",
        "copy": copy,
        "files": {
            "video": "video_douyin.mp4",
            "cover": "cover.png",
            "copy": "copy.md",
            "readme": "README.txt",
            "zip": "douyin_share.zip",
        },
        "urls": {
            "video": f"/api/douyin/artifact?id={work_id}&file=video_douyin.mp4",
            "cover": f"/api/douyin/artifact?id={work_id}&file=cover.png",
            "copy": f"/api/douyin/artifact?id={work_id}&file=copy.md",
            "zip": f"/api/douyin/artifact?id={work_id}&file=douyin_share.zip",
        },
        "width": W,
        "height": H,
        "fps": fps,
        "clipDuration": clip_duration,
        "endCardDuration": 2.5,
        "duration": round(clip_duration + 2.5, 2),
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    return info


def douyin_file(work_id: str, name: str, root: str | Path | None = None) -> Path | None:
    if not WORK_ID.match(str(work_id or "")) or name not in DOUYIN_FILES:
        return None
    shares_root = Path(root) if root else DOUYIN_DIR
    target = shares_root / work_id / name
    return target if target.is_file() else None
