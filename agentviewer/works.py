"""Published works: immutable snapshots of a render run plus a share page."""

from __future__ import annotations

import html
import io
import json
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from .ir import base_dir

WORK_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
ARTIFACT_FILES = {
    "playback.mp4",
    "playback.webm",
    "playback.gif",
    "poster.png",
    "project.json",
    "report.json",
    "manifest.json",
}
MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".gif": "image/gif",
    ".png": "image/png",
    ".json": "application/json",
}


def _default_roots() -> tuple[Path, Path]:
    root = base_dir()
    return root / "works", root / "projects"


def _load_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def publish_work(
    project: dict | None,
    run_dir: str | Path | None,
    *,
    title: str | None = None,
    description: str | None = None,
    template: str | None = None,
    works_dir: str | Path | None = None,
    projects_dir: str | Path | None = None,
) -> dict[str, Any]:
    if not run_dir:
        raise ValueError("runDir is required")
    default_works, default_projects = _default_roots()
    works_root = Path(works_dir or default_works)
    projects_root = Path(projects_dir or default_projects)
    export_root = (projects_root / "export").resolve()
    run_path = Path(run_dir).resolve()
    if export_root not in run_path.parents:
        raise ValueError("run directory is outside projects/export")
    report = _load_json(run_path / "report.json")
    if report is None:
        raise ValueError("run report.json is missing")
    request = _load_json(run_path / "request.json") or {}
    source_project = request.get("project") if isinstance(request.get("project"), dict) else project
    if not isinstance(source_project, dict):
        source_project = {}
    meta = source_project.get("meta") or {}
    artifacts = report.get("artifacts") or {}
    work_id = "work-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    target = works_root / work_id
    target.mkdir(parents=True, exist_ok=False)
    copied: dict[str, str] = {}
    for key, out_name in (("video", "playback.mp4"), ("webm", "playback.webm"), ("gif", "playback.gif")):
        source = artifacts.get(key)
        if source and Path(source).is_file():
            shutil.copyfile(source, target / out_name)
            copied[key] = out_name
    poster: Path | None = None
    frames = [Path(f) for f in (artifacts.get("frames") or []) if Path(f).is_file()]
    if frames:
        poster = frames[min(len(frames) - 1, int(len(frames) * 0.4))]
    elif artifacts.get("screenshot") and Path(artifacts["screenshot"]).is_file():
        poster = Path(artifacts["screenshot"])
    elif artifacts.get("screenshotBefore") and Path(artifacts["screenshotBefore"]).is_file():
        poster = Path(artifacts["screenshotBefore"])
    if poster is not None:
        shutil.copyfile(poster, target / "poster.png")
    (target / "project.json").write_text(
        json.dumps(source_project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (target / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    stages = [str(s.get("title")) for s in ((source_project.get("flow") or {}).get("stages") or []) if s.get("title")]
    engine = report.get("engine") or {}
    manifest: dict[str, Any] = {
        "format": "agentviewer.work",
        "version": 1,
        "id": work_id,
        "title": str(title or meta.get("name") or "未命名作品"),
        "description": str(description if description is not None else (meta.get("description") or "")),
        "template": str(template or meta.get("template") or ""),
        "generator": str(meta.get("generator") or ""),
        "generatorInfo": meta.get("generatorInfo") or {},
        "sourceProjectId": str(meta.get("id") or ""),
        "sourceRunId": run_path.name,
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "engine": {"name": engine.get("name") or "Unreal Engine", "version": engine.get("version") or ""},
        "render": {
            "mode": report.get("mode") or request.get("mode") or "",
            "fps": report.get("fps") or request.get("fps") or 30,
            "aspect": report.get("aspect") or request.get("aspect") or "16:9",
            "quality": request.get("quality") or "",
            "lighting": report.get("lighting") or request.get("lighting") or "",
            "watermark": request.get("watermark") or "",
            "audio": request.get("audio") or "none",
            "webm": bool(request.get("webm")),
            "duration": request.get("duration") or "",
            "videoSeconds": report.get("videoSeconds"),
            "recordSeconds": report.get("recordSeconds"),
            "frames": artifacts.get("frameCount"),
            "mrq": report.get("mrq") or {},
        },
        "checks": report.get("checks") or [],
        "motions": report.get("motions") or {},
        "stages": stages,
        "artifacts": {
            "video": copied.get("video", ""),
            "webm": copied.get("webm", ""),
            "gif": copied.get("gif", ""),
            "poster": "poster.png" if poster is not None else "",
        },
        "projectFile": "project.json",
        "reportFile": "report.json",
    }
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def list_works(works_dir: str | Path | None = None) -> list[dict[str, Any]]:
    default_works, _ = _default_roots()
    root = Path(works_dir or default_works)
    if not root.is_dir():
        return []
    items = []
    for directory in root.iterdir():
        if not directory.is_dir() or not WORK_ID.match(directory.name):
            continue
        manifest = _load_json(directory / "manifest.json")
        if manifest is None:
            continue
        items.append(manifest)
    items.sort(key=lambda item: str(item.get("createdAt") or ""), reverse=True)
    return items


def get_work(work_id: str, works_dir: str | Path | None = None) -> dict[str, Any] | None:
    if not WORK_ID.match(str(work_id or "")):
        return None
    default_works, _ = _default_roots()
    root = Path(works_dir or default_works)
    return _load_json(root / work_id / "manifest.json")


def delete_work(work_id: str, works_dir: str | Path | None = None) -> bool:
    if not WORK_ID.match(str(work_id or "")):
        return False
    default_works, _ = _default_roots()
    root = Path(works_dir or default_works)
    target = root / work_id
    if not target.is_dir():
        return False
    shutil.rmtree(target, ignore_errors=True)
    return not target.exists()


def attach_douyin(work_id: str, info: dict[str, Any], works_dir: str | Path | None = None) -> dict[str, Any] | None:
    manifest = get_work(work_id, works_dir)
    if manifest is None:
        return None
    if not WORK_ID.match(str(work_id or "")):
        return None
    default_works, _ = _default_roots()
    root = Path(works_dir or default_works)
    manifest["douyin"] = info
    (root / work_id / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def work_file(work_id: str, name: str, works_dir: str | Path | None = None) -> Path | None:
    if not WORK_ID.match(str(work_id or "")) or name not in ARTIFACT_FILES:
        return None
    default_works, _ = _default_roots()
    root = Path(works_dir or default_works)
    target = root / work_id / name
    return target if target.is_file() else None


def _escape(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def render_share_html(manifest: dict[str, Any], media_base: str = "", zip_url: str | None = None) -> str:
    safe_manifest = json.dumps(manifest, ensure_ascii=False).replace("</", "<\\/")
    title = _escape(manifest.get("title"))
    description = _escape(manifest.get("description"))
    artifacts = manifest.get("artifacts") or {}
    render = manifest.get("render") or {}
    engine = manifest.get("engine") or {}
    stages = manifest.get("stages") or []
    checks = manifest.get("checks") or []
    motions = manifest.get("motions") or {}
    passed = sum(1 for check in checks if check.get("passed"))
    poster = media_base + "poster.png" if artifacts.get("poster") else ""
    video = media_base + "%s" % artifacts.get("video") if artifacts.get("video") else ""
    downloads = []
    if artifacts.get("video"):
        downloads.append(f'<a class="btn" download href="{_escape(media_base + "playback.mp4")}">MP4</a>')
    if artifacts.get("webm"):
        downloads.append(f'<a class="btn" download href="{_escape(media_base + "playback.webm")}">WebM</a>')
    if artifacts.get("gif"):
        downloads.append(f'<a class="btn" download href="{_escape(media_base + "playback.gif")}">GIF</a>')
    if artifacts.get("poster"):
        downloads.append(f'<a class="btn" download href="{_escape(media_base + "poster.png")}">封面 PNG</a>')
    if zip_url:
        downloads.append(f'<a class="btn primary" href="{_escape(zip_url)}">下载分享包 ZIP</a>')
        if manifest.get("douyin"):
            downloads.append(
                f'<a class="btn" href="/api/douyin/artifact?id={_escape(manifest.get("id"))}&file=douyin_share.zip">抖音分享包 ZIP</a>'
            )
    download_html = " ".join(downloads)
    stage_html = "".join(f'<span class="chip">{_escape(stage)}</span>' for stage in stages)
    check_html = "".join(
        f'<li><span class="dot {"ok" if check.get("passed") else "fail"}"></span>{_escape(check.get("kind"))}'
        f'<span class="muted"> · {_escape(check.get("detail"))}</span></li>'
        for check in checks
    ) or '<li class="muted">无断言</li>'
    motion_html = "".join(
        f'<div class="kv"><span class="k">{_escape(name)}</span><span>{float(value):.1f} units</span></div>'
        for name, value in motions.items()
    )
    player_html = (
        f'<video id="video" controls loop muted playsinline preload="metadata" '
        f'{"poster=\"" + _escape(poster) + "\"" if poster else ""} src="{_escape(video)}"></video>'
        if video
        else (f'<img class="poster" src="{_escape(poster)}" alt="poster">' if poster else '<div class="empty">没有视频产物</div>')
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · agentViewer</title>
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:type" content="video.other">
<meta property="og:image" content="{_escape(poster)}">
<style>
:root {{ --bg:#080c14; --panel:#111824; --line:#243145; --text:#e6edf7; --muted:#8b9bb4; --accent:#3b82f6; --ok:#2f9e62; --fail:#c74a4a; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:radial-gradient(circle at top,#13203a,var(--bg) 55%); color:var(--text); font:14px/1.55 "Segoe UI","Microsoft YaHei",system-ui,sans-serif; }}
.wrap {{ max-width:1180px; margin:0 auto; padding:28px 20px 60px; }}
.head {{ display:flex; flex-wrap:wrap; justify-content:space-between; gap:16px; align-items:flex-start; margin-bottom:20px; }}
.brand {{ font-size:13px; color:var(--muted); letter-spacing:.08em; text-transform:uppercase; }}
h1 {{ margin:6px 0 8px; font-size:28px; }}
.desc {{ color:#c7d2e4; max-width:760px; }}
.grid {{ display:grid; grid-template-columns:minmax(0,1.7fr) minmax(280px,1fr); gap:20px; }}
@media (max-width:900px) {{ .grid {{ grid-template-columns:1fr; }} }}
.player {{ background:#000; border:1px solid var(--line); border-radius:12px; overflow:hidden; }}
video, .poster {{ width:100%; display:block; background:#000; }}
.actions {{ display:flex; flex-wrap:wrap; gap:8px; margin:14px 0; }}
.btn {{ display:inline-block; padding:7px 12px; border:1px solid var(--line); border-radius:7px; color:var(--text); text-decoration:none; font-size:12px; background:var(--panel); cursor:pointer; }}
.btn.primary {{ background:var(--accent); border-color:var(--accent); color:#fff; }}
.btn:hover {{ filter:brightness(1.15); }}
.panel {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:16px; margin-bottom:14px; }}
.panel h2 {{ margin:0 0 10px; font-size:14px; color:#cbd6e8; }}
.kv {{ display:flex; justify-content:space-between; gap:10px; padding:5px 0; border-bottom:1px dashed #1f2a3c; font-size:13px; }}
.kv:last-child {{ border-bottom:0; }}
.k {{ color:var(--muted); }}
.quote {{ border-left:3px solid var(--accent); padding-left:12px; color:#dbe5f4; }}
.chip {{ display:inline-block; padding:3px 9px; margin:2px 4px 2px 0; border-radius:999px; background:#152238; border:1px solid #283a54; font-size:12px; }}
.muted {{ color:var(--muted); }}
.mono {{ font-family:ui-monospace,Consolas,monospace; }}
ul.checks {{ list-style:none; margin:0; padding:0; }}
ul.checks li {{ padding:4px 0; font-size:12px; }}
.dot {{ display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:6px; background:var(--muted); }}
.dot.ok {{ background:var(--ok); }}
.dot.fail {{ background:var(--fail); }}
.empty {{ padding:60px 20px; text-align:center; color:var(--muted); }}
.foot {{ margin-top:26px; color:var(--muted); font-size:12px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="head">
    <div>
      <div class="brand">agentViewer · 作品分享</div>
      <h1>{title}</h1>
      <div class="desc">{description}</div>
    </div>
    <div class="actions">
      <button class="btn" id="copy-link">复制链接</button>
    </div>
  </div>
  <div class="grid">
    <div>
      <div class="player">{player_html}</div>
      <div class="actions">{download_html}</div>
      <div class="panel">
        <h2>用户需求</h2>
        <div class="quote">{description or "（无描述）"}</div>
      </div>
      <div class="panel">
        <h2>流程阶段</h2>
        {stage_html or '<span class="muted">无阶段信息</span>'}
      </div>
    </div>
    <aside>
      <div class="panel">
        <h2>制作信息</h2>
        <div class="kv"><span class="k">模板</span><span>{_escape(manifest.get("template") or "—")}</span></div>
        <div class="kv"><span class="k">生成方式</span><span>{_escape(manifest.get("generator") or "—")}</span></div>
        <div class="kv"><span class="k">渲染模式</span><span>{_escape(render.get("mode") or "—")}</span></div>
        <div class="kv"><span class="k">引擎</span><span>{_escape(engine.get("version") or "—")}</span></div>
        <div class="kv"><span class="k">视频</span><span>{_escape(render.get("videoSeconds") or render.get("duration") or "—")} s · {_escape(render.get("fps") or "—")} fps · {_escape(render.get("aspect") or "—")}</span></div>
        <div class="kv"><span class="k">画质 / 灯光</span><span>{_escape(render.get("quality") or "—")} / {_escape(render.get("lighting") or "—")}</span></div>
        <div class="kv"><span class="k">水印 / 音频</span><span>{_escape(render.get("watermark") or "无")} / {_escape(render.get("audio") or "none")}</span></div>
        <div class="kv"><span class="k">帧数</span><span>{_escape(render.get("frames") or "—")}</span></div>
      </div>
      <div class="panel">
        <h2>断言结果 <span class="muted">({passed}/{len(checks)})</span></h2>
        <ul class="checks">{check_html}</ul>
      </div>
      <div class="panel">
        <h2>物体位移</h2>
        {motion_html or '<div class="muted">无数据</div>'}
      </div>
      <div class="panel">
        <h2>来源</h2>
        <div class="kv"><span class="k">作品 ID</span><span class="mono">{_escape(manifest.get("id"))}</span></div>
        <div class="kv"><span class="k">项目</span><span class="mono">{_escape(manifest.get("sourceProjectId") or "—")}</span></div>
        <div class="kv"><span class="k">运行</span><span class="mono">{_escape(manifest.get("sourceRunId") or "—")}</span></div>
        <div class="kv"><span class="k">发布时间</span><span>{_escape(manifest.get("createdAt") or "—")}</span></div>
      </div>
    </aside>
  </div>
  <div class="foot">由 agentViewer 发布 · 作品快照不可变，后续重新渲染不会改变本页面。</div>
</div>
<script>
window.WORK = {safe_manifest};
document.getElementById("copy-link").addEventListener("click", async function () {{
  try {{ await navigator.clipboard.writeText(location.href); this.textContent = "已复制"; }}
  catch (err) {{ window.prompt("复制链接", location.href); }}
}});
</script>
</body>
</html>"""


def build_share_zip(work_id: str, works_dir: str | Path | None = None) -> bytes | None:
    manifest = get_work(work_id, works_dir)
    if manifest is None:
        return None
    default_works, _ = _default_roots()
    root = Path(works_dir or default_works)
    directory = root / work_id
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        archive.writestr("index.html", render_share_html(manifest, media_base="", zip_url=None))
        for name in ("project.json", "report.json", "poster.png", "playback.mp4", "playback.webm", "playback.gif"):
            path = directory / name
            if path.is_file():
                archive.write(path, name)
        archive.writestr(
            "README.txt",
            "agentViewer 分享包\n\nindex.html 可离线直接打开作品页；project.json 可导入回 agentViewer；"
            "manifest.json 包含生成参数与断言结果；视频/封面为本次发布的成品快照。\n",
        )
    return buffer.getvalue()
