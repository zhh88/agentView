/* agentViewer — 描述驱动的 UE 场景生成工作台（原生 JS，无构建步骤） */

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const NODE_W = 200;
const HEADER_H = 32;
const ROW_H = 24;
const BODY_PAD = 8;

const CATEGORY_ZH = {
  Events: "事件",
  Variables: "变量",
  Literals: "字面量",
  Math: "数学",
  Flow: "流程",
  Scene: "场景",
  Other: "其他",
};

const state = {
  project: null,
  projects: [],
  registry: { nodes: {}, pins: {} },
  capabilities: null,
  config: null,
  activeGraphId: null,
  selection: null,
  view: { x: 60, y: 60, k: 1 },
  pan: null,
  drag: null,
  connect: null,
  lastReport: null,
  lastExport: null,
  lastUsd: null,
  lastInfo: null,
  frameTimer: null,
  works: [],
  activeJobId: null,
  lastDouyin: null,
};

const canvas = $("#canvas");
const world = $("#world");
const nodesEl = $("#nodes");
const edgesEl = $("#edges");
const statusEl = $("#status");

// ---------------------------------------------------------------- helpers

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function setStatus(text, kind = "") {
  statusEl.textContent = text;
  statusEl.className = "status " + kind;
}

function renderOptions() {
  return {
    fps: Number($("#fps-select")?.value || 30),
    aspect: $("#aspect-select")?.value || "16:9",
    lighting: $("#lighting-select")?.value || "outdoor",
    watermark: ($("#watermark-input")?.value || "").trim(),
    audio: $("#audio-select")?.value || "none",
    webm: !!$("#webm-check")?.checked,
    template: $("#template-select")?.value || "auto",
    renderMode: $("#mrq-check")?.checked ? "mrq" : "pie",
    duration: Number($("#duration-input")?.value || 4),
    postprocess: {
      bloom: Number($("#bloom-input")?.value || 0),
      dof: !!$("#dof-check")?.checked,
      focalDistance: Number($("#dof-focus-input")?.value || 600),
      fstop: 2.8,
    },
  };
}

async function api(method, path, body) {
  const options = { method, headers: { "Content-Type": "application/json" } };
  if (body !== undefined) options.body = JSON.stringify(body);
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({ ok: false, error: "invalid response" }));
  if (!response.ok || data.ok === false) {
    const error = new Error(data.error || `HTTP ${response.status}`);
    error.payload = data;
    error.status = response.status;
    throw error;
  }
  return data;
}

function activeGraph() {
  if (!state.project) return null;
  return state.project.graphs.find((g) => g.id === state.activeGraphId) || state.project.graphs[0] || null;
}

function nodeById(id) {
  const graph = activeGraph();
  return graph ? graph.nodes.find((n) => n.id === id) : null;
}

function nodeSpec(node) {
  return state.registry.nodes[node.type] || { title: node.type, inputs: [], outputs: [], properties: [], color: "#888" };
}

function nodeTitle(spec, node) {
  return spec.titleZh || spec.title || node.type;
}

function pinSpec(node, dir, pin) {
  const spec = nodeSpec(node);
  return (dir === "in" ? spec.inputs : spec.outputs).find((p) => p.name === pin) || null;
}

function pinPos(node, dir, pin) {
  const spec = nodeSpec(node);
  const list = dir === "in" ? spec.inputs : spec.outputs;
  const index = Math.max(0, list.findIndex((p) => p.name === pin));
  const x = node.pos.x + (dir === "in" ? 0 : NODE_W);
  const y = node.pos.y + HEADER_H + BODY_PAD + index * ROW_H + ROW_H / 2;
  return { x, y };
}

function pinTypeClass(pinName) {
  const type = state.registry.pins[pinName]?.type || "any";
  return state.registry.pins[pinName]?.kind === "exec" ? "exec" : type;
}

function edgePath(a, b) {
  const dx = Math.max(50, Math.abs(b.x - a.x) * 0.5);
  return `M ${a.x} ${a.y} C ${a.x + dx} ${a.y}, ${b.x - dx} ${b.y}, ${b.x} ${b.y}`;
}

function applyView() {
  world.style.transform = `translate(${state.view.x}px, ${state.view.y}px) scale(${state.view.k})`;
}

function toWorld(clientX, clientY) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: (clientX - rect.left - state.view.x) / state.view.k,
    y: (clientY - rect.top - state.view.y) / state.view.k,
  };
}

function markDirty() {
  document.title = "* agentViewer";
}

function markClean() {
  document.title = "agentViewer — 描述生成 UE 场景视频";
}

// ---------------------------------------------------------------- graph render

function renderAll() {
  if (!state.project) return;
  renderGraphSelect();
  renderPalette();
  renderNodes();
  renderEdges();
  renderInspector();
  renderSceneEditor();
}

function renderGraphSelect() {
  const select = $("#graph-select");
  if (!select) return;
  const graphs = state.project?.graphs || [];
  select.innerHTML = graphs.map((g) => `<option value="${esc(g.id)}">${esc(g.name || g.id)}</option>`).join("");
  select.value = state.activeGraphId;
  select.disabled = graphs.length < 2;
}

function renderPalette() {
  const container = $("#palette-list");
  const groups = new Map();
  for (const [type, spec] of Object.entries(state.registry.nodes)) {
    const category = CATEGORY_ZH[spec.category] || spec.category || "其他";
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push({ type, spec });
  }
  const html = [];
  for (const [category, items] of groups) {
    html.push(`<div class="pal-group"><h3>${esc(category)}</h3>`);
    for (const { type, spec } of items) {
      html.push(
        `<button class="pal-item" data-add="${esc(type)}" title="${esc(type)}">
           <span class="dot" style="background:${esc(spec.color || "#888")}"></span>${esc(nodeTitle(spec, { type }))}
         </button>`
      );
    }
    html.push("</div>");
  }
  container.innerHTML = html.join("");
  const caps = state.capabilities?.backends || {};
  $("#capability-list").innerHTML = Object.entries(caps)
    .map(([key, cap]) => {
      return `<div class="cap-row"><div class="name">${esc(cap.title || key)}</div>
        <div class="state">${esc(key)} · ${esc(cap.status || "unknown")}</div></div>`;
    })
    .join("");
}

function nodeStatus(node) {
  const report = state.lastReport;
  if (!report) return "";
  if (node.type === "assert.motion" || node.type === "assert.artifact") {
    const kind = { "assert.motion": "assert_motion", "assert.artifact": "assert_artifact" }[node.type];
    const check = (report.checks || []).find((c) => c.kind === kind);
    if (check) return check.skipped ? "" : check.passed ? "ok" : "fail";
  }
  if (node.type === "scene.object" || node.type === "event.begin_play" || node.type === "scene.spawn_prim") return "ok";
  if (node.type === "action.verb" || node.type === "scene.camera") return report.ok ? "ok" : "";
  return "";
}

function nodeHTML(node) {
  const spec = nodeSpec(node);
  const selected = state.selection?.kind === "node" && state.selection.id === node.id;
  const status = nodeStatus(node);
  const inputs = spec.inputs
    .map(
      (p) => `<div class="pin-row"><span class="socket ${pinTypeClass(p.pin)}" data-node="${esc(node.id)}" data-pin="${esc(p.name)}" data-dir="in"></span><span class="pin-label">${esc(p.name)}</span></div>`
    )
    .join("");
  const outputs = spec.outputs
    .map(
      (p) => `<div class="pin-row"><span class="pin-label">${esc(p.name)}</span><span class="socket ${pinTypeClass(p.pin)}" data-node="${esc(node.id)}" data-pin="${esc(p.name)}" data-dir="out"></span></div>`
    )
    .join("");
  let title = nodeTitle(spec, node);
  if (node.type === "scene.object") title = `${node.args?.role || "对象"} · ${node.args?.prim || ""}`;
  if (node.type === "action.verb" && node.args?.label) title = node.args.label;
  if (node.type === "assert.motion") title = `运动断言 · ${node.args?.name || ""}`;
  return `<div class="node ${selected ? "selected" : ""} ${status ? "status-" + status : ""}" data-node="${esc(node.id)}" style="left:${node.pos.x}px;top:${node.pos.y}px">
    <div class="node-head" data-node="${esc(node.id)}">
      <span class="dot" style="background:${esc(spec.color || "#888")}"></span>
      <span class="title">${esc(title)}</span>
      ${status ? `<span class="node-status-badge ${status}">${status === "ok" ? "✓" : "✗"}</span>` : ""}
    </div>
    <div class="node-body">
      <div class="col in">${inputs}</div>
      <div class="col out">${outputs}</div>
    </div>
    ${nodeDetailHTML(node)}
  </div>`;
}

function nodeDetailHTML(node) {
  const args = node.args || {};
  const editRow = (label, unit, field, axis, value, factor, step = "any") =>
    `<div class="node-edit-row"><label>${esc(label)}</label><input type="number" step="${step}" data-node-edit="prim" data-prim="${esc(args.prim || "")}" data-field="${field}" data-axis="${axis}" data-factor="${factor}" value="${fmtNum(value)}"><span class="unit">${esc(unit)}</span></div>`;
  if (node.type === "scene.object") {
    const prim = (state.project?.scene?.prims || []).find(
      (p) => String(p.id) === String(args.prim) || String(p.name) === String(args.prim)
    );
    if (!prim) return "";
    const transform = prim.transform || {};
    const loc = transform.location || [0, 0, 0];
    const rot = transform.rotation || [0, 0, 0];
    const scl = transform.scale || [1, 1, 1];
    const src = String(prim.source || "").toLowerCase();
    const primKey = prim.id || prim.name;
    const rows = [];
    const row = (label, unit, field, axis, value, factor) =>
      `<div class="node-edit-row"><label>${esc(label)}</label><input type="number" step="0.1" data-node-edit="prim" data-prim="${esc(primKey)}" data-field="${field}" data-axis="${axis}" data-factor="${factor}" value="${fmtNum(value)}"><span class="unit">${esc(unit)}</span></div>`;
    if (prim.kind === "light") {
      const light = prim.light || {};
      const ltype = light.type || "point";
      rows.push(
        `<div class="node-edit-row"><label>类型</label><select data-light-edit="type">${[
          ["point", "Point 点光源"],
          ["spot", "Spot 聚光灯"],
          ["directional", "Directional 方向光"],
        ]
          .map(([value, label]) => `<option value="${value}" ${ltype === value ? "selected" : ""}>${label}</option>`)
          .join("")}</select></div>`
      );
      rows.push(row("高度 Z", "cm", "location", 2, loc[2], 1));
      rows.push(
        `<div class="node-edit-row"><label>强度</label><input type="number" step="100" data-light-edit="intensity" value="${fmtNum(light.intensity ?? 1500)}"></div>`
      );
      rows.push(
        `<div class="node-edit-row"><label>半径</label><input type="number" step="100" data-light-edit="radius" value="${fmtNum(light.radius ?? 1200)}"></div>`
      );
      return `<div class="node-detail">${rows.join("")}<div class="node-ir">IR：prim=${esc(prim.id || prim.name)} · kind=light · type=${esc(ltype)} · intensity=${fmtNum(light.intensity ?? 1500)} · radius=${fmtNum(light.radius ?? 1200)}</div></div>`;
    }
    if ((prim.physics || {}).body === "dynamic") {
      rows.push(
        `<div class="node-edit-row"><label>摩擦</label><input type="number" step="0.05" min="0" max="1" data-physics-edit="friction" value="${fmtNum(prim.physics?.friction ?? 0.5, 2)}"></div>`
      );
      rows.push(
        `<div class="node-edit-row"><label>弹性</label><input type="number" step="0.05" min="0" max="1" data-physics-edit="restitution" value="${fmtNum(prim.physics?.restitution ?? 0.3, 2)}"></div>`
      );
    }
    if (src.includes("sphere")) {
      rows.push(row("半径", "cm", "scale", 0, Number(scl[0]) * 50, 50));
      rows.push(row("高度 Z", "cm", "location", 2, loc[2], 1));
      rows.push(row("质量", "kg", "mass", 0, (prim.physics || {}).mass ?? 1, 1));
    } else if (src.includes("plane") || src.includes("cube")) {
      rows.push(row("倾斜角", "°", "rotation", 2, rot[2], 1));
      rows.push(row("长度", "cm", "scale", 1, Number(scl[1]) * 100, 100));
      rows.push(row("宽度", "cm", "scale", 0, Number(scl[0]) * 100, 100));
      rows.push(row("高度 Z", "cm", "location", 2, loc[2], 1));
    } else {
      rows.push(row("高度 Z", "cm", "location", 2, loc[2], 1));
    }
    const materialPreset = prim.material?.preset || "default";
    rows.push(
      `<div class="node-edit-row"><label>材质</label><select data-material-edit="preset">${["default", "red", "blue", "green", "gold", "white", "dark", "wood"]
        .map((name) => `<option value="${name}" ${materialPreset === name ? "selected" : ""}>${name}</option>`)
        .join("")}</select></div>`
    );
    rows.push(
      `<div class="node-edit-row"><label>金属度</label><input type="number" step="0.05" min="0" max="1" data-material-edit="metallic" value="${fmtNum(prim.material?.metallic ?? 0, 2)}"></div>`
    );
    rows.push(
      `<div class="node-edit-row"><label>粗糙度</label><input type="number" step="0.05" min="0" max="1" data-material-edit="roughness" value="${fmtNum(prim.material?.roughness ?? 0.5, 2)}"></div>`
    );
    rows.push(
      `<div class="node-edit-row"><label>自发光</label><input type="number" step="0.1" min="0" data-material-edit="emissive" value="${fmtNum(prim.material?.emissive ?? 0, 2)}"></div>`
    );
    const ir = `IR：prim=${esc(prim.id || prim.name)} · loc=${loc.map((v) => fmtNum(v)).join(",")} · rot=${rot.map((v) => fmtNum(v)).join(",")} · scale=${scl.map((v) => fmtNum(v)).join(",")}${prim.physics?.body ? ` · physics=${esc(prim.physics.body)}` : ""}`;
    return `<div class="node-detail">${rows.join("")}<div class="node-ir">${ir}</div></div>`;
  }
  if (node.type === "scene.camera") {
    const camera = state.project?.camera || {};
    const mode = camera.mode || args.mode || "follow";
    const shots = Array.isArray(camera.shots) ? camera.shots : [];
    const shotRows = shots
      .map(
        (shot, index) => `<div class="node-edit-row shot-row">
          <input type="number" step="0.1" data-shot-edit="at" data-shot-index="${index}" value="${fmtNum(shot.at ?? 0)}">
          <select data-shot-edit="mode" data-shot-index="${index}">
            <option value="follow" ${(shot.mode || "follow") === "follow" ? "selected" : ""}>follow</option>
            <option value="fixed" ${shot.mode === "fixed" ? "selected" : ""}>fixed</option>
          </select>
          <input type="number" data-shot-edit="fov" data-shot-index="${index}" value="${fmtNum(shot.fov ?? camera.fov ?? 60)}">
          <button type="button" data-shot-action="remove" data-shot-index="${index}" title="删除分镜">×</button>
        </div>`
      )
      .join("");
    return `<div class="node-detail">
      <div class="node-edit-row"><label>模式</label><select data-camera-edit="mode">
        <option value="follow" ${mode === "follow" ? "selected" : ""}>follow 跟随</option>
        <option value="fixed" ${mode === "fixed" ? "selected" : ""}>fixed 固定</option>
      </select></div>
      <div class="node-edit-row"><label>目标</label><input type="text" data-camera-edit="target" value="${esc(camera.target || args.target || "")}"></div>
      <div class="node-edit-row"><label>FOV</label><input type="number" data-camera-edit="fov" value="${fmtNum(camera.fov ?? args.fov ?? 60)}"><span class="unit">°</span></div>
      <div class="node-edit-row"><label>分镜</label><span class="unit">秒 / 模式 / FOV</span></div>
      ${shotRows}
      <button type="button" class="mini-btn" data-shot-action="add">＋ 添加分镜</button>
      <div class="node-ir">IR：camera.mode=${esc(mode)} · target=${esc(camera.target || args.target || "")} · fov=${fmtNum(camera.fov ?? args.fov ?? 60)}</div>
    </div>`;
  }
  if (node.type === "assert.motion") {
    return `<div class="node-detail">
      <div class="node-edit-row"><label>对象</label><span class="fixed-value">${esc(args.name || "")}</span></div>
      <div class="node-edit-row"><label>最小位移</label><input type="number" step="1" data-assert-edit="min" value="${fmtNum(args.min ?? 20)}"><span class="unit">units</span></div>
      <div class="node-ir">IR：assert_motion(name=${esc(args.name || "")}, min=${fmtNum(args.min ?? 20)})</div>
    </div>`;
  }
  if (node.type === "assert.artifact") {
    return `<div class="node-detail"><div>需求产物：${esc(args.name || "screenshot")}</div><div class="node-ir">IR：assert_artifact(name=${esc(args.name || "screenshot")})</div></div>`;
  }
  if (node.type === "action.verb") {
    const lines = [];
    if (args.description) lines.push(`需求：“${esc(args.description)}”`);
    lines.push(`接口：<code>${esc(args.verb || "")}</code>`);
    const targets = [args.prim, args.other].filter(Boolean);
    if (targets.length) lines.push(`对象：${esc(targets.join(" → "))}`);
    if (args.ir) lines.push(`IR：${esc(args.ir)}`);
    return `<div class="node-detail">${lines.map((line) => `<div>${line}</div>`).join("")}</div>`;
  }
  return "";
}

function renderNodes() {
  const graph = activeGraph();
  nodesEl.innerHTML = graph ? graph.nodes.map(nodeHTML).join("") : "";
}

function renderEdges() {
  const graph = activeGraph();
  if (!graph) {
    edgesEl.innerHTML = "";
    return;
  }
  const parts = [];
  for (const edge of graph.edges) {
    const from = nodeById(edge.from.node);
    const to = nodeById(edge.to.node);
    if (!from || !to) continue;
    const outPin = pinSpec(from, "out", edge.from.pin);
    const inPin = pinSpec(to, "in", edge.to.pin);
    if (!outPin || !inPin) continue;
    const a = pinPos(from, "out", edge.from.pin);
    const b = pinPos(to, "in", edge.to.pin);
    const kind = state.registry.pins[outPin.pin]?.kind === "exec" ? "exec" : pinTypeClass(outPin.pin);
    const selected = state.selection?.kind === "edge" && state.selection.id === edge.id;
    parts.push(
      `<path class="edge ${selected ? "sel " : ""}${kind === "exec" ? "exec" : "pin-" + kind}" d="${edgePath(a, b)}"/>` +
        `<path class="edge hit" data-edge="${esc(edge.id)}" d="${edgePath(a, b)}"/>`
    );
  }
  if (state.connect) {
    const from = nodeById(state.connect.node);
    if (from) {
      const a = pinPos(from, state.connect.dir, state.connect.pin);
      const b = state.connect.mouse;
      const cls = state.connect.kind === "exec" ? "exec" : "pin-" + state.connect.kind;
      parts.push(`<path class="edge temp ${cls}" d="${edgePath(a, b)}"/>`);
    }
  }
  edgesEl.innerHTML = parts.join("");
}

// ---------------------------------------------------------------- inspector

function field(label, inputHtml) {
  return `<div class="field"><label>${esc(label)}</label>${inputHtml}</div>`;
}

function renderInspector() {
  const body = $("#inspector-body");
  const selection = state.selection;
  if (!selection) {
    const meta = state.project.meta || {};
    body.innerHTML =
      `<div class="field"><label>项目名称</label><input type="text" data-meta="name" value="${esc(meta.name || "")}"></div>` +
      `<div class="field"><label>项目 ID</label><input type="text" data-meta="id" value="${esc(meta.id || "")}"></div>` +
      `<div class="field"><label>描述</label><input type="text" data-meta="description" value="${esc(meta.description || "")}"></div>`;
    return;
  }
  if (selection.kind === "edge") {
    const graph = activeGraph();
    const edge = graph?.edges.find((e) => e.id === selection.id);
    if (!edge) {
      state.selection = null;
      return renderInspector();
    }
    body.innerHTML =
      `<div class="kv"><span class="k">连线</span><span class="mono">${esc(edge.id)}</span></div>` +
      `<div class="kv"><span class="k">从</span><span class="mono">${esc(edge.from.node)}.${esc(edge.from.pin)}</span></div>` +
      `<div class="kv"><span class="k">到</span><span class="mono">${esc(edge.to.node)}.${esc(edge.to.pin)}</span></div>` +
      `<button class="btn-danger mt" id="btn-delete-selection">删除连线</button>`;
    return;
  }
  const node = nodeById(selection.id);
  if (!node) {
    state.selection = null;
    return renderInspector();
  }
  const spec = nodeSpec(node);
  const args = node.args || (node.args = {});
  const props = (spec.properties || [])
    .map((prop) => {
      const value = args[prop.name] ?? prop.default ?? "";
      if (prop.type === "bool") {
        return field(prop.name, `<label><input type="checkbox" data-prop="${esc(prop.name)}" ${value ? "checked" : ""}> 启用</label>`);
      }
      const type = prop.type === "number" ? "number" : "text";
      return field(prop.name, `<input type="${type}" data-prop="${esc(prop.name)}" value="${esc(value)}">`);
    })
    .join("");
  body.innerHTML =
    `<div class="kv"><span class="k">类型</span><span>${esc(nodeTitle(spec, node))}</span></div>` +
    `<div class="kv"><span class="k">ID</span><span class="mono">${esc(node.id)}</span></div>` +
    props +
    `<button class="btn-danger mt" id="btn-delete-selection">删除节点</button>`;
}

// ---------------------------------------------------------------- result

function renderResult(report) {
  const box = $("#stage-body");
  const wrap = $("#canvas-wrap");
  showStageError("");
  if (state.project) {
    renderNodes();
    renderEdges();
  }
  const hasVideo = !!(
    report &&
    report.artifacts &&
    report.artifacts.video
  );
  if (wrap) wrap.classList.toggle("no-stage", !hasVideo);
  if (!report) {
    box.innerHTML = "";
    return;
  }
  if (!hasVideo) {
    box.innerHTML = "";
    return;
  }
  const a = report.artifacts || {};
  const frames = a.frames || [];
  const motions = report.motions || {};
  const parts = [];
  parts.push(
    `<div class="kv"><span class="k">状态</span><span class="badge ${report.ok ? "ok" : "fail"}">${report.ok ? "完成" : "失败"}</span></div>`
  );
  if (report.engine) parts.push(`<div class="kv"><span class="k">引擎</span><span>${esc(report.engine.version || "")}</span></div>`);
  if (a.frameCount) parts.push(`<div class="kv"><span class="k">帧数</span><span>${esc(a.frameCount)}</span></div>`);
  if (report.videoSeconds) parts.push(`<div class="kv"><span class="k">视频时长</span><span>${esc(report.videoSeconds)} s · ${esc(report.fps || 30)} fps${report.aspect ? " · " + esc(report.aspect) : ""}</span></div>`);
  for (const [name, delta] of Object.entries(motions)) {
    parts.push(`<div class="kv"><span class="k">${esc(name)} 位移</span><span>${Number(delta).toFixed(1)} units</span></div>`);
  }

  if (a.video) {
    const cacheBust = Date.now();
    parts.push(
      `<video id="stage-video" controls loop muted playsinline preload="metadata" src="/api/artifact?path=${encodeURIComponent(a.video)}&t=${cacheBust}"></video>` +
        `<div class="player-row"><button id="stage-toggle">▶ 播放</button><span id="stage-time" class="muted mono"></span>` +
        `<a class="muted mono" download href="/api/artifact?path=${encodeURIComponent(a.video)}">下载 MP4</a>` +
        (a.gif ? `<a class="muted mono" download href="/api/artifact?path=${encodeURIComponent(a.gif)}">下载 GIF</a>` : "") +
        (a.webm ? `<a class="muted mono" download href="/api/artifact?path=${encodeURIComponent(a.webm)}">下载 WebM</a>` : "") +
        `</div>`
    );
  }
  const errors = (report.diagnostics || []).filter((d) => d.severity === "error");
  if (errors.length) {
    parts.push(
      `<div class="errors mt">${errors
        .map((d) => `<div class="row-line"><b>${esc(d.code)}</b> ${esc(d.message)}</div>`)
        .join("")}</div>`
    );
  }
  const failed = (report.checks || []).filter((c) => !c.passed && !c.skipped);
  if (failed.length) {
    parts.push(
      `<div class="errors mt">${failed
        .map((c) => `<div class="row-line">未通过：${esc(c.kind)} · ${esc(c.detail)}</div>`)
        .join("")}</div>`
    );
  }
  box.innerHTML = parts.join("");
  setupStageVideo();
}

function showStageError(text) {
  const el = $("#stage-error");
  if (!el) return;
  el.textContent = text || "";
  el.classList.toggle("active", !!text);
}

function describeReportFailure(report) {
  if (!report) return "运行失败";
  const errors = (report.diagnostics || [])
    .filter((d) => d.severity === "error")
    .map((d) => `${d.code} ${d.message}`);
  const failed = (report.checks || [])
    .filter((c) => !c.passed && !c.skipped)
    .map((c) => `${c.kind}: ${c.detail}`);
  const parts = [...errors, ...failed];
  return (parts.join("；") || "运行未通过").slice(0, 300);
}

async function showLatestVideoWithFallback(projectId, report) {
  try {
    const latestVideo = await api("GET", `/api/latest?project=${encodeURIComponent(projectId)}&video=1`);
    if (latestVideo.report) {
      state.lastReport = latestVideo.report;
      renderResult(latestVideo.report);
      return;
    }
  } catch (ignored) {
    /* fall through */
  }
  if (report && report.artifacts && report.artifacts.video) {
    state.lastReport = report;
    renderResult(report);
  } else {
    renderResult(report || null);
  }
}

async function waitForJob(kind, payload, onProgress) {
  const started = await api("POST", "/api/jobs", { kind, ...payload });
  const jobId = started.job.id;
  state.activeJobId = jobId;
  const cancelButton = $("#btn-cancel-job");
  if (cancelButton) cancelButton.classList.remove("hidden");
  const startedAt = Date.now();
  try {
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      const data = await api("GET", `/api/job?id=${encodeURIComponent(jobId)}`);
      const job = data.job;
      if (onProgress) onProgress(job, Math.round((Date.now() - startedAt) / 1000));
      if (job.status === "done") return job.result;
      if (job.status === "cancelled") {
        const error = new Error("任务已取消");
        error.cancelled = true;
        throw error;
      }
      if (job.status === "error") throw new Error(job.error || "任务失败");
    }
  } finally {
    state.activeJobId = null;
    if (cancelButton) cancelButton.classList.add("hidden");
  }
}

async function cancelActiveJob() {
  const jobId = state.activeJobId;
  if (!jobId) {
    setStatus("当前没有运行中的任务", "ok");
    return;
  }
  try {
    const data = await api("POST", "/api/job/cancel", { id: jobId });
    setStatus(`正在取消任务（已终止 ${data.killedProcesses || 0} 个 UE 进程）…`);
  } catch (error) {
    setStatus(`取消失败：${error.message}`, "err");
  }
}

async function handleProjectConflict(error, projectId) {
  if (!(error.payload && error.payload.code === "E_PROJECT_CONFLICT")) return false;
  const reload = window.confirm(
    "项目已在服务端更新（可能由模板生成、其他页面或历史操作导致）。\n加载最新版本会丢弃当前页面尚未保存的修改，是否重新加载？"
  );
  if (reload) await loadProject(projectId);
  else setStatus("服务端版本已变化：请先“重载”项目，或确认要覆盖时再保存", "err");
  return true;
}

function fmtNum(value, digits = 1) {
  const number = Number(value);
  return Number.isFinite(number) ? String(Number(number.toFixed(digits))) : "0";
}

function scenePrimById(id) {
  return (state.project?.scene?.prims || []).find((p) => String(p.id) === String(id) || String(p.name) === String(id));
}

function renderSceneEditor() {
  const box = $("#scene-editor");
  if (!box || !state.project) return;
  const prims = state.project.scene?.prims || [];
  if (!prims.length) {
    box.innerHTML = '<div class="muted">暂无场景对象</div>';
    return;
  }
  const axisRow = (label, group, values, id) =>
    `<div class="axis-row"><span class="k">${label}</span>${values
      .map(
        (value, axis) =>
          `<label>${"XYZ"[axis]}<input type="number" step="1" data-prim="${esc(id)}" data-group="${group}" data-axis="${axis}" value="${fmtNum(value)}"></label>`
      )
      .join("")}</div>`;
  box.innerHTML = prims
    .map((prim, index) => {
      const id = prim.id || prim.name || `p${index + 1}`;
      const transform = prim.transform || {};
      const location = transform.location || [0, 0, 0];
      const rotation = transform.rotation || [0, 0, 0];
      const scale = transform.scale || [1, 1, 1];
      const source = String(prim.source || "").toLowerCase();
      const physics = prim.physics || {};
      const derived = [];
      if (source.includes("plane")) derived.push(`倾斜角 ≈ ${Math.abs(Number(rotation[2]) || 0).toFixed(1)}°`);
      if (source.includes("sphere")) derived.push(`半径 ≈ ${(Number(scale[0]) * 50).toFixed(0)} cm`);
      if (source.includes("plane") || source.includes("cube")) {
        derived.push(`尺寸 ≈ ${(Number(scale[0]) * 100).toFixed(0)} × ${(Number(scale[1]) * 100).toFixed(0)} cm`);
      }
      derived.push(`高度 Z = ${fmtNum(location[2])} cm`);
      const rows = [
        axisRow("位置", "location", location, id),
        axisRow("旋转", "rotation", rotation, id),
        axisRow("缩放", "scale", scale, id),
      ];
      if (physics.body === "dynamic") {
        rows.push(
          `<div class="axis-row"><span class="k">质量</span><label>kg<input type="number" step="0.1" data-prim="${esc(id)}" data-group="mass" data-axis="0" value="${fmtNum(physics.mass ?? 1, 2)}"></label></div>`
        );
      }
      return `<div class="prim-card">
        <div class="prim-head"><b>${esc(prim.name || id)}</b><span class="muted">${esc(prim.kind || "")}</span></div>
        <div class="prim-derived muted">${esc(derived.join(" · "))}</div>
        ${rows.join("")}
      </div>`;
    })
    .join("");
}

async function applySceneChanges() {
  if (!state.project) return;
  const projectId = state.project.meta.id;
  const button = $("#btn-apply-scene");
  button.disabled = true;
  setStatus("保存修改…");
  try {
    const opts = renderOptions();
    state.project.lighting = state.project.lighting || {};
    state.project.lighting.preset = opts.lighting;
    state.project.postprocess = { ...(state.project.postprocess || {}), ...opts.postprocess };
    state.project.renderSettings = { ...(state.project.renderSettings || {}), ...opts };
    const saved = await api("PUT", `/api/project?id=${encodeURIComponent(projectId)}`, {
      project: state.project,
      baseVersion: state.project.meta?.version ?? 0,
    });
    state.project.meta.version = saved.version ?? state.project.meta?.version ?? 0;
    const quality = $("#quality-select").value;
    const data = await waitForJob(
      "run",
      { project: state.project, backend: "ue", mode: "play", quality, ...opts, video: true },
      (job, elapsed) => setStatus(`重新生成中（已等待 ${elapsed}s）· ${job.phase || "运行中"}`)
    );
    const report = data.report;
    if (report.ok) {
      state.lastReport = report;
      renderResult(report);
      showStageError("");
      setStatus("已按修改后的属性重新生成视频", "ok");
    } else {
      await showLatestVideoWithFallback(projectId, report);
      showStageError(`重新生成失败：${describeReportFailure(report)}`);
      setStatus(`重新生成失败：${describeReportFailure(report)}`, "err");
    }
    renderSceneEditor();
    await refreshProjects();
    $("#project-select").value = projectId;
  } catch (error) {
    if (error.cancelled) {
      setStatus("任务已取消，保留当前结果", "ok");
    } else if (await handleProjectConflict(error, projectId)) {
      return;
    } else {
      setStatus(`重新生成失败：${error.message}`, "err");
    }
  } finally {
    button.disabled = false;
  }
}

async function refreshResult() {
  if (!state.project) return;
  const projectId = state.project.meta.id;
  try {
    const latest = await api("GET", `/api/latest?project=${encodeURIComponent(projectId)}`);
    if (latest.report && latest.report.artifacts && latest.report.artifacts.video) {
      state.lastReport = latest.report;
      renderResult(latest.report);
      setStatus("已刷新结果", "ok");
    } else if (latest.report) {
      await showLatestVideoWithFallback(projectId, latest.report);
      showStageError(`最近一次运行失败：${describeReportFailure(latest.report)}`);
      setStatus("最近一次运行失败，已保留上次成功视频", "err");
    } else {
      state.lastReport = null;
      renderResult(null);
      setStatus("暂无运行结果", "ok");
    }
  } catch (error) {
    setStatus(`刷新失败：${error.message}`, "err");
  }
}

async function refreshWorks() {
  const data = await api("GET", "/api/works");
  state.works = data.works || [];
  renderGallery();
}

async function refreshAppStatus() {
  const label = $("#app-status");
  if (!label) return;
  try {
    const data = await api("GET", "/api/apps");
    const ue = (data.apps || []).find((app) => app.id === "ue");
    if (!ue) {
      label.textContent = "";
      return;
    }
    if (ue.online) {
      label.textContent = `UE 持久化桥在线 · 渲染在已打开 UE 编辑器中执行 · ${ue.capabilities.length} 项能力`;
    } else {
      const fallback = ue.batchRender?.available ? "将回退批量 UE 渲染进程" : "批量渲染也不可用";
      label.textContent = `UE 持久化桥离线 · ${fallback}`;
    }
  } catch (error) {
    label.textContent = `应用驱动状态不可用：${error.message}`;
  }
}

function renderGallery() {
  const box = $("#gallery-body");
  if (!box) return;
  if (!state.works.length) {
    box.innerHTML = '<div class="work-empty">还没有发布作品。运行生成视频后点击“发布作品”。</div>';
    return;
  }
  box.innerHTML = state.works
    .map((work) => {
      const render = work.render || {};
      const artifacts = work.artifacts || {};
      const checks = work.checks || [];
      const passed = checks.filter((check) => check.passed).length;
      const poster = artifacts.poster
        ? `/api/work-artifact?work=${encodeURIComponent(work.id)}&file=poster.png`
        : "";
      const createdAt = String(work.createdAt || "").replace("T", " ");
      return `<div class="work-card">
        ${poster ? `<img src="${poster}" alt="">` : ""}
        <div class="work-card-body">
          <div class="work-title">${esc(work.title || work.id)}</div>
          <div class="work-desc">${esc(work.description || "")}</div>
          <div class="work-meta">${esc(work.template || "—")} · ${esc(render.videoSeconds ?? "—")}s · ${esc(render.fps || "—")}fps · ${esc(render.aspect || "—")} · ${esc(render.mode || "—")}</div>
          <div class="work-meta">${esc(createdAt)} · 检查 ${passed}/${checks.length}</div>
          <div class="work-actions">
            <a href="/s/${encodeURIComponent(work.id)}" target="_blank" rel="noopener">分享页</a>
            <a href="/api/work/share?id=${encodeURIComponent(work.id)}">分享包</a>
            ${work.douyin ? `<a href="/api/douyin/artifact?id=${encodeURIComponent(work.id)}&file=douyin_share.zip">抖音包</a>` : ""}
            <button data-work-action="copy" data-work-id="${esc(work.id)}">复制链接</button>
            <button data-work-action="load" data-work-id="${esc(work.id)}">打开工程</button>
            <button data-work-action="delete" data-work-id="${esc(work.id)}">删除</button>
          </div>
        </div>
      </div>`;
    })
    .join("");
}

async function openGallery() {
  const modal = $("#gallery-modal");
  if (!modal) return;
  modal.classList.remove("hidden");
  setStatus("加载作品库…");
  try {
    await refreshWorks();
    setStatus("就绪", "ok");
  } catch (error) {
    setStatus(`加载作品库失败：${error.message}`, "err");
  }
}

function closeGallery() {
  const modal = $("#gallery-modal");
  if (modal) modal.classList.add("hidden");
}

async function publishWork() {
  if (!state.project || !state.lastReport || !(state.lastReport.artifacts || {}).runDir) {
    setStatus("请先运行生成视频，再发布作品", "err");
    return;
  }
  const defaultTitle = state.project.meta?.name || "未命名作品";
  const title = window.prompt("作品标题", defaultTitle);
  if (title === null) return;
  const templateValue = $("#template-select")?.value || "auto";
  const template = state.project.meta?.template || (templateValue !== "auto" ? templateValue : "");
  try {
    const data = await api("POST", "/api/publish", {
      project: state.project,
      runDir: state.lastReport.artifacts.runDir,
      title: title || defaultTitle,
      description: state.project.meta?.description || "",
      template,
    });
    setStatus(`已发布作品 ${data.work.id}`, "ok");
    await openGallery();
  } catch (error) {
    setStatus(`发布失败：${error.message}`, "err");
  }
}

async function deleteWork(id) {
  if (!window.confirm(`删除已发布作品 ${id}？`)) return;
  try {
    await api("DELETE", `/api/work?id=${encodeURIComponent(id)}`);
    await refreshWorks();
    setStatus(`已删除作品 ${id}`, "ok");
  } catch (error) {
    setStatus(`删除作品失败：${error.message}`, "err");
  }
}

async function loadWorkProject(id) {
  try {
    const data = await api("GET", `/api/work-project?id=${encodeURIComponent(id)}`);
    setProject(data.project);
    closeGallery();
    setStatus(`已打开作品工程 ${id}`, "ok");
  } catch (error) {
    setStatus(`打开作品工程失败：${error.message}`, "err");
  }
}

async function copyWorkLink(id) {
  const url = `${location.origin}/s/${id}`;
  try {
    await navigator.clipboard.writeText(url);
    setStatus(`分享链接已复制：${url}`, "ok");
  } catch (error) {
    window.prompt("复制分享链接", url);
  }
}

async function generateDouyinPackage() {
  if (!state.project) {
    setStatus("请先打开项目", "err");
    return;
  }
  const button = $("#btn-douyin");
  if (button) button.disabled = true;
  const quality = $("#quality-select").value;
  const opts = renderOptions();
  setStatus("正在生成抖音分享包：9:16 渲染 → 发布作品 → 封面/文案/打包…");
  try {
    const data = await waitForJob(
      "douyin",
      {
        project: state.project,
        title: state.project.meta?.name || "未命名作品",
        template: state.project.meta?.template || opts.template,
        quality,
        ...opts,
        baseUrl: location.origin,
      },
      (job, elapsed) => setStatus(`抖音分享包生成中（已等待 ${elapsed}s）· ${job.phase || "运行中"}`)
    );
    state.lastDouyin = data.douyin;
    renderDouyinResult(data.douyin);
    setStatus("抖音分享包已生成", "ok");
    await refreshWorks();
  } catch (error) {
    setStatus(
      error.cancelled ? "任务已取消" : `抖音分享包生成失败：${error.message}`,
      error.cancelled ? "ok" : "err"
    );
  } finally {
    if (button) button.disabled = false;
  }
}

function renderDouyinResult(info) {
  const modal = $("#douyin-modal");
  const box = $("#douyin-body");
  if (!modal || !box || !info) return;
  const copy = info.copy || {};
  const copyText =
    copy.fullText ||
    [copy.titles?.[0], copy.caption, (copy.hashtags || []).join(" "), copy.shareUrl]
      .filter(Boolean)
      .join("\n\n");
  box.innerHTML = `<div class="douyin-layout">
    <div class="douyin-preview">
      <video controls loop muted playsinline preload="metadata" poster="${esc(info.urls.cover)}" src="${esc(info.urls.video)}"></video>
      <img src="${esc(info.urls.cover)}" alt="cover">
    </div>
    <div class="douyin-info">
      <h3>${esc(info.title)}</h3>
      <div class="muted">1080×1920 · ${esc(info.fps)}fps · ${esc(info.duration)}s · 作品页 <a href="${esc(info.shareUrl)}" target="_blank" rel="noopener">${esc(info.shareUrl)}</a></div>
      <div class="douyin-actions">
        <a href="${esc(info.urls.video)}" download>下载视频</a>
        <a href="${esc(info.urls.cover)}" download>下载封面</a>
        <a href="${esc(info.urls.copy)}" download>下载文案</a>
        <a class="primary" href="${esc(info.urls.zip)}" download>下载分享包 ZIP</a>
        <a href="${esc(info.shareUrl)}" target="_blank" rel="noopener">打开作品页</a>
        <button data-douyin-copy="link">复制作品链接</button>
        <button data-douyin-copy="all">复制发布文案</button>
      </div>
      <div class="douyin-copy">${esc(copyText)}</div>
      <div class="muted mt">视频无音轨，可直接上传抖音后再加 BGM/配音；封面、标题、文案、作品页链接都在分享包中。</div>
    </div>
  </div>`;
  modal.classList.remove("hidden");
}

function closeDouyinModal() {
  $("#douyin-modal")?.classList.add("hidden");
}

async function copyDouyinText(kind) {
  const info = state.lastDouyin;
  if (!info) return;
  const copy = info.copy || {};
  const text =
    kind === "link"
      ? info.shareUrl
      : copy.fullText ||
        [copy.titles?.[0], copy.caption, (copy.hashtags || []).join(" "), copy.shareUrl]
          .filter(Boolean)
          .join("\n\n");
  try {
    await navigator.clipboard.writeText(text);
    setStatus(kind === "link" ? "作品链接已复制" : "发布文案已复制", "ok");
  } catch (error) {
    window.prompt("复制内容", text);
  }
}

function setupStageVideo() {
  const video = $("#stage-video");
  const toggle = $("#stage-toggle");
  if (!video || !toggle) return;
  const timeLabel = $("#stage-time");
  const fmt = (seconds) => {
    const value = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
    return `${Math.floor(value / 60)}:${String(Math.floor(value % 60)).padStart(2, "0")}`;
  };
  const update = () => {
    toggle.textContent = video.paused ? "▶ 播放" : "⏸ 暂停";
    if (timeLabel) timeLabel.textContent = `${fmt(video.currentTime)} / ${fmt(video.duration)}`;
  };
  toggle.onclick = () => {
    if (video.paused) video.play();
    else video.pause();
  };
  ["play", "pause", "ended", "loadedmetadata", "timeupdate", "seeking", "seeked"].forEach((eventName) =>
    video.addEventListener(eventName, update)
  );
  update();
}

function setupFramePlayer(frames) {
  if (state.frameTimer) {
    clearInterval(state.frameTimer);
    state.frameTimer = null;
  }
  const img = $("#frame-img");
  const range = $("#frame-range");
  const label = $("#frame-label");
  const button = $("#frame-play");
  if (!img || !range || !label || !button || frames.length < 2) return;
  let index = 0;
  const show = (next) => {
    index = Math.max(0, Math.min(frames.length - 1, next));
    img.src = "/api/artifact?path=" + encodeURIComponent(frames[index]);
    range.value = String(index);
    label.textContent = `${index + 1} / ${frames.length}`;
  };
  const stop = () => {
    if (state.frameTimer) {
      clearInterval(state.frameTimer);
      state.frameTimer = null;
    }
    button.textContent = "▶ 播放";
  };
  button.onclick = () => {
    if (state.frameTimer) {
      stop();
      return;
    }
    button.textContent = "⏸ 暂停";
    state.frameTimer = setInterval(() => {
      if (index >= frames.length - 1) stop();
      else show(index + 1);
    }, 33);
  };
  range.oninput = () => {
    stop();
    show(Number(range.value));
  };
  show(0);
}

// ---------------------------------------------------------------- actions

function setProject(project, keepResult = false) {
  state.project = project;
  state.project.graphs = state.project.graphs || [];
  for (const graph of state.project.graphs) {
    graph.nodes = graph.nodes || [];
    graph.edges = graph.edges || [];
    graph.nodes.forEach((node, index) => {
      node.pos = node.pos || { x: 80 + (index % 4) * 240, y: 80 + Math.floor(index / 4) * 160 };
      node.args = node.args || {};
    });
  }
  state.activeGraphId = state.project.graphs[0]?.id || null;
  state.selection = null;
  if (!keepResult) {
    state.lastReport = null;
    state.lastExport = null;
    state.lastUsd = null;
  }
  const req = $("#requirement");
  if (req && state.project.meta?.description) req.value = state.project.meta.description;
  const lightingSelect = $("#lighting-select");
  if (lightingSelect) lightingSelect.value = state.project.lighting?.preset || "outdoor";
  const pp = state.project.postprocess || {};
  if ($("#bloom-input")) $("#bloom-input").value = Number(pp.bloom || 0);
  if ($("#dof-check")) $("#dof-check").checked = !!pp.dof;
  if ($("#dof-focus-input")) $("#dof-focus-input").value = Number(pp.focalDistance || 600);
  const rs = state.project.renderSettings || {};
  const setControl = (selector, value) => {
    const element = $(selector);
    if (!element || value === undefined || value === null) return;
    if (element.tagName === "SELECT" && ![...element.options].some((option) => option.value === String(value))) return;
    element.value = String(value);
  };
  if (rs.fps !== undefined) setControl("#fps-select", rs.fps);
  if (rs.aspect !== undefined) setControl("#aspect-select", rs.aspect);
  if (rs.lighting !== undefined) setControl("#lighting-select", rs.lighting);
  if (rs.watermark !== undefined) setControl("#watermark-input", rs.watermark);
  if (rs.audio !== undefined) setControl("#audio-select", rs.audio);
  if (rs.webm !== undefined && $("#webm-check")) $("#webm-check").checked = !!rs.webm;
  if (rs.renderMode !== undefined && $("#mrq-check")) $("#mrq-check").checked = String(rs.renderMode).toLowerCase() === "mrq";
  if (rs.duration !== undefined && rs.duration !== null && rs.duration !== "") setControl("#duration-input", rs.duration);
  else if (state.project.meta?.duration !== undefined && state.project.meta?.duration !== null) setControl("#duration-input", state.project.meta.duration);
  const templateValue = rs.template || state.project.meta?.template;
  if (templateValue) setControl("#template-select", templateValue);
  if (rs.postprocess) {
    if ($("#bloom-input")) $("#bloom-input").value = Number(rs.postprocess.bloom || 0);
    if ($("#dof-check")) $("#dof-check").checked = !!rs.postprocess.dof;
    if ($("#dof-focus-input")) $("#dof-focus-input").value = Number(rs.postprocess.focalDistance || 600);
  }
  const idEl = $("#project-id");
  if (idEl) {
    idEl.textContent = state.project.meta?.id
      ? `ID: ${state.project.meta.id} · v${state.project.meta.version ?? 0}`
      : "";
  }
  renderAll();
  if (!keepResult) renderResult(null);
  markClean();
}

async function loadProject(id) {
  try {
    const data = await api("GET", `/api/project?id=${encodeURIComponent(id)}`);
    setProject(data.project);
    $("#project-select").value = data.project.meta.id;
    try {
      const latest = await api("GET", `/api/latest?project=${encodeURIComponent(id)}`);
      if (latest.report) {
        state.lastReport = latest.report;
        renderResult(latest.report);
      }
    } catch (ignored) {
      /* no previous run */
    }
    setStatus(`已加载 ${id}`, "ok");
  } catch (error) {
    setStatus(`加载失败：${error.message}`, "err");
  }
}

async function refreshProjects() {
  const data = await api("GET", "/api/projects");
  state.projects = data.projects;
  $("#project-select").innerHTML = state.projects
    .map((p) => `<option value="${esc(p.id)}">${esc(p.name)}${p.hasVideo ? "" : " · 未生成视频"}</option>`)
    .join("");
}

async function saveProject() {
  if (!state.project) return;
  const meta = state.project.meta || (state.project.meta = {});
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(meta.id || "")) {
    setStatus("项目 ID 只能包含字母、数字、下划线和短横线", "err");
    return;
  }
  const opts = renderOptions();
  state.project.renderSettings = { ...(state.project.renderSettings || {}), ...opts };
  try {
    const saved = await api("PUT", `/api/project?id=${encodeURIComponent(meta.id)}`, {
      project: state.project,
      baseVersion: meta.version ?? 0,
    });
    meta.version = saved.version ?? meta.version ?? 0;
    meta.updatedAt = saved.updatedAt || meta.updatedAt;
    markClean();
    await refreshProjects();
    $("#project-select").value = meta.id;
    const idEl = $("#project-id");
    if (idEl) idEl.textContent = `ID: ${meta.id} · v${meta.version}`;
    setStatus(`已保存 ${meta.id}`, "ok");
  } catch (error) {
    if (await handleProjectConflict(error, meta.id)) return;
    setStatus(`保存失败：${error.message}`, "err");
  }
}

async function reloadCurrentProject() {
  if (!state.project) return;
  const projectId = state.project.meta.id;
  if (!window.confirm("从服务端重新加载当前项目？当前页面未保存的修改将丢失。")) return;
  await loadProject(projectId);
}

async function cleanupOldRuns() {
  try {
    const data = await api("POST", "/api/cleanup", { keep: 8 });
    const mb = (Number(data.freedBytes || 0) / (1024 * 1024)).toFixed(1);
    const label = $("#cleanup-info");
    if (label) label.textContent = `已清理 ${data.deleted} 个旧运行，释放 ${mb} MB`;
    setStatus(`已清理 ${data.deleted} 个旧运行，释放 ${mb} MB`, "ok");
  } catch (error) {
    setStatus(`清理失败：${error.message}`, "err");
  }
}

async function exportUE() {
  if (!state.project) return;
  try {
    const data = await api("POST", "/api/export/ue", { project: state.project });
    state.lastExport = data;
    setStatus(`已导出 UE 脚本：${data.scriptPath}`, "ok");
  } catch (error) {
    setStatus(`导出失败：${error.message}`, "err");
  }
}

async function exportUSD() {
  if (!state.project) return;
  try {
    const data = await api("POST", "/api/export/usd", { project: state.project });
    state.lastUsd = data;
    setStatus(`已导出 USDA：${data.usdaPath}`, "ok");
  } catch (error) {
    setStatus(`USD 导出失败：${error.message}`, "err");
  }
}

async function newProject() {
  try {
    const data = await api("GET", "/api/template");
    const project = data.project;
    const meta = project.meta || (project.meta = {});
    const stamp = Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
    meta.id = "proj-" + stamp;
    meta.name = "新项目";
    meta.description = "";
    await api("PUT", `/api/project?id=${encodeURIComponent(meta.id)}`, { project });
    setProject(project);
    await refreshProjects();
    $("#project-select").value = meta.id;
    const requirement = $("#requirement");
    if (requirement) {
      requirement.value = "";
      requirement.focus();
    }
    setStatus(`已新建项目 ${meta.id}，输入中文需求后点击“生成并运行”`, "ok");
  } catch (error) {
    setStatus(`新建失败：${error.message}`, "err");
  }
}

async function deleteProject() {
  if (!state.project) return;
  const id = state.project.meta.id;
  if (!window.confirm(`删除项目“${id}”及其历史运行/视频？此操作不可恢复。`)) return;
  try {
    await api("DELETE", `/api/project?id=${encodeURIComponent(id)}`);
    await refreshProjects();
    const next = state.projects.find((p) => p.id !== id) || null;
    if (next) await loadProject(next.id);
    else await newProject();
    setStatus(`已删除项目 ${id}`, "ok");
  } catch (error) {
    setStatus(`删除失败：${error.message}`, "err");
  }
}

function nextPrimName(base) {
  const prims = state.project?.scene?.prims || [];
  const names = new Set(prims.map((p) => String(p.name)));
  const ids = new Set(prims.map((p) => String(p.id)));
  let index = 1;
  while (names.has(`${base}${index}`) || ids.has(`${base.toLowerCase()}${index}`)) index += 1;
  return { name: `${base}${index}`, id: `${base.toLowerCase()}${index}` };
}

function addObjectNode(prim, role) {
  const graph = activeGraph();
  if (!graph) return;
  graph.nodes = graph.nodes || [];
  const index = graph.nodes.length;
  graph.nodes.push({
    id: `obj-${prim.id}`,
    type: "scene.object",
    pos: { x: 900 + (index % 3) * 250, y: 420 + Math.floor(index / 3) * 140 },
    args: { prim: prim.name, role },
  });
  graph.edges = graph.edges || [];
}

function addScenePrim() {
  if (!state.project) return;
  const shape = $("#add-shape-select").value;
  const dynamic = $("#add-dynamic-check").checked;
  const { name, id } = nextPrimName(shape);
  const count = (state.project.scene.prims || []).length;
  const prim = {
    id,
    name,
    kind: "mesh",
    source: `engine:/Engine/BasicShapes/${shape}`,
    transform: {
      location: [220 + count * 130, -260, shape === "Plane" ? 10 : 100],
      rotation: [0, 0, 0],
      scale: shape === "Plane" ? [4, 4, 1] : [1, 1, 1],
    },
  };
  if (dynamic && shape !== "Plane") prim.physics = { body: "dynamic", mass: 1 };
  state.project.scene.prims.push(prim);
  addObjectNode(prim, shape === "Sphere" ? "球体" : shape === "Plane" ? "平面" : "物体");
  markDirty();
  renderAll();
  renderSceneEditor();
  setStatus(`已添加物体 ${name}（${shape}）`, "ok");
}

function addSceneLight() {
  if (!state.project) return;
  const lightType = $("#light-type-select")?.value || "point";
  const baseName = lightType === "spot" ? "Spot" : lightType === "directional" ? "Sun" : "Light";
  const { name, id } = nextPrimName(baseName);
  const count = (state.project.scene.prims || []).length;
  const prim = {
    id,
    name,
    kind: "light",
    transform: { location: [200 + (count % 3) * 200, -200, 300], rotation: [0, 0, 0], scale: [1, 1, 1] },
    light: {
      type: lightType,
      intensity: lightType === "directional" ? 5 : lightType === "spot" ? 3000 : 1500,
      color: [1.0, 0.9, 0.8],
      radius: 1200,
      innerCone: 25,
      outerCone: 45,
    },
  };
  state.project.scene.prims.push(prim);
  addObjectNode(prim, "灯光");
  markDirty();
  renderAll();
  renderSceneEditor();
  setStatus(`已添加点光源 ${name}`, "ok");
}

async function generateOnly() {
  const description = $("#requirement").value.trim();
  const template = $("#template-select").value;
  if (!description && template === "auto") {
    setStatus("请先填写中文需求描述（或选择内置模板）", "err");
    return;
  }
  setStatus("生成场景中…");
  try {
    const data = await api("POST", "/api/generate", { description, template });
    setProject(data.project);
    state.lastInfo = data.info;
    await refreshProjects();
    $("#project-select").value = data.project.meta.id;
    setStatus(`场景已生成（${(data.info.notes || []).join("；") || "完成"}）`, "ok");
  } catch (error) {
    setStatus(`生成失败：${error.message}`, "err");
  }
}

async function runWorkflow() {
  const description = $("#requirement").value.trim();
  const template = $("#template-select").value;
  if (!description && template === "auto") {
    setStatus("请先填写中文需求描述（或选择内置模板）", "err");
    return;
  }
  const quality = $("#quality-select").value;
  const opts = renderOptions();
  const button = $("#btn-workflow");
  button.disabled = true;
  setStatus("生成并运行中（生成场景 → UE 模拟 → 30fps 录制 → 视频）…");
  try {
    const data = await waitForJob(
      "workflow",
      { description, quality, ...opts, video: true },
      (job, elapsed) => setStatus(`生成并运行中（已等待 ${elapsed}s）· ${job.phase || "运行中"}`)
    );
    const report = data.report;
    setProject(data.project, true);
    state.lastInfo = data.info;
    if (report && report.ok) {
      state.lastReport = report;
      renderResult(report);
      showStageError("");
      setStatus("场景视频已生成", "ok");
    } else {
      await showLatestVideoWithFallback(data.project.meta.id, report);
      showStageError(`运行失败：${describeReportFailure(report)}`);
      setStatus(`运行失败：${describeReportFailure(report)}`, "err");
    }
    await refreshProjects();
    $("#project-select").value = data.project.meta.id;
  } catch (error) {
    setStatus(error.cancelled ? "任务已取消" : `工作流失败：${error.message}`, error.cancelled ? "ok" : "err");
  } finally {
    button.disabled = false;
  }
}

// ---------------------------------------------------------------- editing

function addNode(type) {
  const graph = activeGraph();
  if (!graph) return;
  const rect = canvas.getBoundingClientRect();
  const center = toWorld(rect.left + rect.width / 2, rect.top + rect.height / 2);
  const existing = new Set(graph.nodes.map((n) => n.id));
  let index = 1;
  while (existing.has(`n${index}`)) index += 1;
  const node = {
    id: `n${index}`,
    type,
    pos: { x: Math.round(center.x - NODE_W / 2), y: Math.round(center.y - 40) },
    args: {},
  };
  const spec = nodeSpec(node);
  for (const prop of spec.properties || []) {
    node.args[prop.name] = prop.default ?? "";
  }
  graph.nodes.push(node);
  markDirty();
  renderAll();
}

function deleteSelection() {
  const graph = activeGraph();
  const selection = state.selection;
  if (!graph || !selection) return;
  if (selection.kind === "edge") {
    graph.edges = graph.edges.filter((e) => e.id !== selection.id);
  } else {
    graph.nodes = graph.nodes.filter((n) => n.id !== selection.id);
    graph.edges = graph.edges.filter((e) => e.from.node !== selection.id && e.to.node !== selection.id);
  }
  state.selection = null;
  markDirty();
  renderAll();
}

function selectNode(id) {
  state.selection = { kind: "node", id };
  renderNodes();
  renderEdges();
  renderInspector();
}

function selectEdge(id) {
  state.selection = { kind: "edge", id };
  renderNodes();
  renderEdges();
  renderInspector();
}

function clearSelection() {
  if (!state.selection) return;
  state.selection = null;
  renderNodes();
  renderEdges();
  renderInspector();
}

function startPan(event) {
  state.pan = { x: event.clientX, y: event.clientY, vx: state.view.x, vy: state.view.y };
  canvas.classList.add("panning");
}

function startNodeDrag(event, nodeId) {
  const node = nodeById(nodeId);
  if (!node) return;
  const nodeEl = nodesEl.querySelector(`.node[data-node="${nodeId}"]`);
  if (!nodeEl) return;
  const start = toWorld(event.clientX, event.clientY);
  state.drag = { node, el: nodeEl, dx: start.x - node.pos.x, dy: start.y - node.pos.y };
}

function startConnect(socket, event) {
  const dir = socket.dataset.dir;
  const pin = socket.dataset.pin;
  const node = nodeById(socket.dataset.node);
  if (!node) return;
  const spec = pinSpec(node, dir, pin);
  if (!spec) return;
  state.connect = {
    node: node.id,
    pin,
    dir,
    kind: pinTypeClass(spec.pin),
    mouse: toWorld(event.clientX, event.clientY),
  };
  renderEdges();
}

function finishConnect(event) {
  const connection = state.connect;
  state.connect = null;
  if (!connection) return;
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest(".socket");
  if (!target || target.dataset.dir === connection.dir) {
    renderEdges();
    return;
  }
  const graph = activeGraph();
  const from = connection.dir === "out"
    ? { node: connection.node, pin: connection.pin }
    : { node: target.dataset.node, pin: target.dataset.pin };
  const to = connection.dir === "out"
    ? { node: target.dataset.node, pin: target.dataset.pin }
    : { node: connection.node, pin: connection.pin };
  const duplicate = graph.edges.some(
    (e) => e.from.node === from.node && e.from.pin === from.pin && e.to.node === to.node && e.to.pin === to.pin
  );
  if (!duplicate) {
    graph.edges.push({ id: `e-${Math.random().toString(36).slice(2, 8)}`, from, to });
    markDirty();
    renderAll();
  } else {
    renderEdges();
  }
}

// ---------------------------------------------------------------- events

canvas.addEventListener("pointerdown", (event) => {
  if (event.button === 1) {
    startPan(event);
    event.preventDefault();
    return;
  }
  if (event.button !== 0) return;
  const socket = event.target.closest(".socket");
  if (socket) {
    startConnect(socket, event);
    event.preventDefault();
    return;
  }
  const edgeHit = event.target.closest(".edge.hit");
  if (edgeHit) {
    selectEdge(edgeHit.dataset.edge);
    return;
  }
  const nodeEl = event.target.closest(".node");
  if (nodeEl) {
    if (event.target.closest("input, select, textarea, button")) return;
    selectNode(nodeEl.dataset.node);
    if (event.target.closest(".node-head")) startNodeDrag(event, nodeEl.dataset.node);
    return;
  }
  clearSelection();
  startPan(event);
});

window.addEventListener("pointermove", (event) => {
  if (state.pan) {
    state.view.x = state.pan.vx + (event.clientX - state.pan.x);
    state.view.y = state.pan.vy + (event.clientY - state.pan.y);
    applyView();
    return;
  }
  if (state.drag) {
    const point = toWorld(event.clientX, event.clientY);
    state.drag.node.pos.x = Math.round(point.x - state.drag.dx);
    state.drag.node.pos.y = Math.round(point.y - state.drag.dy);
    state.drag.el.style.left = `${state.drag.node.pos.x}px`;
    state.drag.el.style.top = `${state.drag.node.pos.y}px`;
    markDirty();
    renderEdges();
    return;
  }
  if (state.connect) {
    state.connect.mouse = toWorld(event.clientX, event.clientY);
    renderEdges();
  }
});

window.addEventListener("pointerup", (event) => {
  if (state.connect) finishConnect(event);
  if (state.drag) {
    state.drag = null;
    renderEdges();
  }
  if (state.pan) {
    state.pan = null;
    canvas.classList.remove("panning");
  }
});

canvas.addEventListener("wheel", (event) => {
  event.preventDefault();
  const rect = canvas.getBoundingClientRect();
  const mx = event.clientX - rect.left;
  const my = event.clientY - rect.top;
  const worldX = (mx - state.view.x) / state.view.k;
  const worldY = (my - state.view.y) / state.view.k;
  const factor = event.deltaY < 0 ? 1.1 : 1 / 1.1;
  const next = Math.min(2.5, Math.max(0.3, state.view.k * factor));
  state.view.k = next;
  state.view.x = mx - worldX * next;
  state.view.y = my - worldY * next;
  applyView();
}, { passive: false });

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    state.connect = null;
    renderEdges();
  }
  if ((event.key === "Delete" || event.key === "Backspace") && state.selection) {
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    event.preventDefault();
    deleteSelection();
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    saveProject();
  }
});

function handleNodeEditInput(target) {
  if (!target.dataset) return false;
  if (target.dataset.nodeEdit === "prim") {
    const prim = (state.project?.scene?.prims || []).find(
      (p) => String(p.id) === String(target.dataset.prim) || String(p.name) === String(target.dataset.prim)
    );
    if (!prim) return false;
    const value = Number(target.value);
    if (!Number.isFinite(value)) return false;
    const field = target.dataset.field;
    const axis = Number(target.dataset.axis);
    const factor = Number(target.dataset.factor || 1);
    if (field === "mass") {
      prim.physics = prim.physics || {};
      prim.physics.mass = value;
    } else {
      prim.transform = prim.transform || {};
      const arr = prim.transform[field] || (field === "scale" ? [1, 1, 1] : [0, 0, 0]);
      arr[axis] = value / factor;
      prim.transform[field] = arr;
    }
    markDirty();
    renderSceneEditor();
    return true;
  }
  if (target.dataset.cameraEdit) {
    const camera = state.project.camera || (state.project.camera = { mode: "follow", target: "", fov: 60 });
    const key = target.dataset.cameraEdit;
    const value = Number(target.value);
    if (key === "fov") camera.fov = Number.isFinite(value) && value > 0 ? value : 60;
    else camera[key] = target.value;
    markDirty();
    return true;
  }
  if (target.dataset.assertEdit === "min") {
    const nodeEl = target.closest(".node");
    if (!nodeEl) return false;
    const assertNode = nodeById(nodeEl.dataset.node);
    const value = Number(target.value);
    if (!assertNode || !Number.isFinite(value)) return false;
    assertNode.args = assertNode.args || {};
    assertNode.args.min = value;
    for (const test of state.project.tests || []) {
      for (const step of test.steps || []) {
        if (step.kind === "assert_motion") step.min = value;
      }
    }
    markDirty();
    return true;
  }
  if (target.dataset.shotEdit) {
    const camera = state.project?.camera;
    if (!camera || !Array.isArray(camera.shots)) return false;
    const shot = camera.shots[Number(target.dataset.shotIndex)];
    if (!shot) return false;
    const field = target.dataset.shotEdit;
    if (field === "at" || field === "fov") {
      const value = Number(target.value);
      if (!Number.isFinite(value)) return false;
      shot[field] = value;
    } else {
      shot[field] = target.value;
    }
    markDirty();
    return true;
  }
  if (target.dataset.materialEdit) {
    const nodeEl = target.closest(".node");
    if (!nodeEl) return false;
    const node = nodeById(nodeEl.dataset.node);
    const prim = (state.project?.scene?.prims || []).find(
      (p) => String(p.id) === String(node?.args?.prim) || String(p.name) === String(node?.args?.prim)
    );
    if (!prim) return false;
    const field = target.dataset.materialEdit;
    if (field === "preset") {
      prim.material = { ...(prim.material || {}) };
      if (target.value === "default") delete prim.material.preset;
      else prim.material.preset = target.value;
    } else {
      const value = Number(target.value);
      if (!Number.isFinite(value)) return false;
      prim.material = { ...(prim.material || {}) };
      prim.material[field] = value;
    }
    markDirty();
    renderSceneEditor();
    return true;
  }
  if (target.dataset.lightEdit) {
    const nodeEl = target.closest(".node");
    if (!nodeEl) return false;
    const node = nodeById(nodeEl.dataset.node);
    const prim = (state.project?.scene?.prims || []).find(
      (p) => String(p.id) === String(node?.args?.prim) || String(p.name) === String(node?.args?.prim)
    );
    if (!prim) return false;
    prim.light = prim.light || {};
    if (target.dataset.lightEdit === "type") {
      prim.light.type = target.value;
    } else {
      const value = Number(target.value);
      if (!Number.isFinite(value)) return false;
      prim.light[target.dataset.lightEdit] = value;
    }
    markDirty();
    return true;
  }
  if (target.dataset.physicsEdit) {
    const nodeEl = target.closest(".node");
    if (!nodeEl) return false;
    const node = nodeById(nodeEl.dataset.node);
    const prim = (state.project?.scene?.prims || []).find(
      (p) => String(p.id) === String(node?.args?.prim) || String(p.name) === String(node?.args?.prim)
    );
    const value = Number(target.value);
    if (!prim || !Number.isFinite(value)) return false;
    prim.physics = prim.physics || {};
    prim.physics[target.dataset.physicsEdit] = value;
    markDirty();
    return true;
  }
  return false;
}

$("#nodes").addEventListener("input", (event) => {
  handleNodeEditInput(event.target);
});

$("#nodes").addEventListener("change", (event) => {
  if (handleNodeEditInput(event.target)) {
    renderNodes();
    renderEdges();
    renderSceneEditor();
  }
});

$("#nodes").addEventListener("click", (event) => {
  const button = event.target.closest("[data-shot-action]");
  if (!button || !state.project) return;
  const camera = state.project.camera || (state.project.camera = { mode: "follow", target: "", fov: 60 });
  if (!Array.isArray(camera.shots)) camera.shots = [];
  if (button.dataset.shotAction === "add") {
    const last = camera.shots[camera.shots.length - 1];
    camera.shots.push({ at: last ? Number(last.at || 0) + 1 : 0, mode: "follow", fov: 60 });
  } else if (button.dataset.shotAction === "remove") {
    camera.shots.splice(Number(button.dataset.shotIndex), 1);
  }
  markDirty();
  renderNodes();
  renderEdges();
});

$("#palette-list").addEventListener("click", (event) => {
  const button = event.target.closest("[data-add]");
  if (button) addNode(button.dataset.add);
});

$("#inspector-body").addEventListener("input", (event) => {
  const target = event.target;
  if (target.dataset.meta) {
    state.project.meta[target.dataset.meta] = target.value;
    markDirty();
    return;
  }
  if (!state.selection || state.selection.kind !== "node") return;
  const node = nodeById(state.selection.id);
  if (!node || !target.dataset.prop) return;
  const prop = target.dataset.prop;
  if (target.type === "checkbox") node.args[prop] = target.checked;
  else if (target.type === "number") node.args[prop] = Number(target.value);
  else node.args[prop] = target.value;
  markDirty();
});

$("#inspector-body").addEventListener("click", (event) => {
  if (event.target.id === "btn-delete-selection") deleteSelection();
});

$("#btn-project-new").addEventListener("click", newProject);
$("#btn-project-delete").addEventListener("click", deleteProject);
$("#btn-save").addEventListener("click", saveProject);
$("#btn-export").addEventListener("click", exportUE);
$("#btn-export-usd").addEventListener("click", exportUSD);
$("#btn-workflow").addEventListener("click", runWorkflow);
$("#btn-generate").addEventListener("click", generateOnly);
$("#btn-apply-scene").addEventListener("click", applySceneChanges);
$("#btn-refresh-result").addEventListener("click", refreshResult);
$("#btn-add-prim").addEventListener("click", addScenePrim);
$("#btn-add-light").addEventListener("click", addSceneLight);
$("#btn-gallery").addEventListener("click", openGallery);
$("#btn-gallery-close").addEventListener("click", closeGallery);
$("#btn-publish").addEventListener("click", publishWork);
$("#btn-douyin").addEventListener("click", generateDouyinPackage);
$("#btn-douyin-close").addEventListener("click", closeDouyinModal);
$("#douyin-modal").addEventListener("click", (event) => {
  if (event.target.id === "douyin-modal") closeDouyinModal();
});
$("#douyin-body").addEventListener("click", (event) => {
  const button = event.target.closest("[data-douyin-copy]");
  if (button) copyDouyinText(button.dataset.douyinCopy);
});
$("#btn-project-reload").addEventListener("click", reloadCurrentProject);
$("#btn-cancel-job").addEventListener("click", cancelActiveJob);
$("#btn-cleanup").addEventListener("click", cleanupOldRuns);
$("#gallery-modal").addEventListener("click", (event) => {
  if (event.target.id === "gallery-modal") closeGallery();
});
$("#gallery-body").addEventListener("click", (event) => {
  const button = event.target.closest("[data-work-action]");
  if (!button) return;
  const id = button.dataset.workId;
  if (button.dataset.workAction === "copy") copyWorkLink(id);
  else if (button.dataset.workAction === "delete") deleteWork(id);
  else if (button.dataset.workAction === "load") loadWorkProject(id);
});
$("#lighting-select").addEventListener("change", (event) => {
  if (!state.project) return;
  state.project.lighting = state.project.lighting || {};
  state.project.lighting.preset = event.target.value;
  markDirty();
});
$("#template-select").addEventListener("change", (event) => {
  const durations = { domino: 3, stack: 2.5, track: 2.5, pendulum: 6 };
  const durationInput = $("#duration-input");
  if (durationInput) durationInput.value = durations[event.target.value] || 4;
});
function syncPostprocessFromUI() {
  if (!state.project) return;
  state.project.postprocess = {
    ...(state.project.postprocess || {}),
    bloom: Number($("#bloom-input")?.value || 0),
    dof: !!$("#dof-check")?.checked,
    focalDistance: Number($("#dof-focus-input")?.value || 600),
    fstop: 2.8,
  };
  markDirty();
}
["bloom-input", "dof-check", "dof-focus-input"].forEach((id) => {
  const el = $(`#${id}`);
  if (!el) return;
  el.addEventListener("input", syncPostprocessFromUI);
  el.addEventListener("change", syncPostprocessFromUI);
});
$("#scene-editor").addEventListener("input", (event) => {
  const target = event.target;
  if (!target.dataset || !target.dataset.prim) return;
  const prim = scenePrimById(target.dataset.prim);
  if (!prim) return;
  const value = Number(target.value);
  if (!Number.isFinite(value)) return;
  if (target.dataset.group === "mass") {
    prim.physics = prim.physics || {};
    prim.physics.mass = value;
  } else {
    prim.transform = prim.transform || {};
    const group = target.dataset.group;
    const axis = Number(target.dataset.axis);
    const values = prim.transform[group] || [0, 0, 0];
    values[axis] = value;
    prim.transform[group] = values;
  }
  markDirty();
});

$("#scene-editor").addEventListener("change", (event) => {
  if (event.target.dataset && event.target.dataset.prim) renderSceneEditor();
});

$("#project-select").addEventListener("change", (event) => loadProject(event.target.value));
const graphSelectEl = $("#graph-select");
if (graphSelectEl) {
  graphSelectEl.addEventListener("change", (event) => {
    state.activeGraphId = event.target.value;
    state.selection = null;
    renderAll();
  });
}

// ---------------------------------------------------------------- boot

(async function boot() {
  try {
    const registry = await api("GET", "/api/registry");
    state.registry = { nodes: registry.nodes, pins: registry.pins };
    state.capabilities = registry.capabilities;
  state.config = await api("GET", "/api/config");
  await refreshProjects();
  const requestedProject = new URLSearchParams(location.search).get("project");
  const preferred =
    (requestedProject && state.projects.find((p) => p.id === requestedProject)) ||
    state.projects.find((p) => p.id === "demo-play" && p.hasVideo) ||
      state.projects.find((p) => p.hasVideo) ||
      state.projects.find((p) => p.id === "demo-play") ||
      state.projects.find((p) => p.id === "demo-showcase") ||
      state.projects[0];
  if (preferred) await loadProject(preferred.id);
  else await newProject();
  await refreshAppStatus();
  setStatus("就绪", "ok");
  } catch (error) {
    setStatus(`初始化失败：${error.message}`, "err");
  }
})();
