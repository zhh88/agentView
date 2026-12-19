/**
 * DSH Host bundle: agentViewer scene IR, works and persistent application
 * drivers. The model owns intent understanding; this bundle exposes bounded
 * tools that talk to the local agentViewer service.
 */

export const inject = ['tools'];

const DEFAULT_BASE = 'http://127.0.0.1:8777';

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function combineSignal(exec, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const abort = () => controller.abort();
  const signal = exec && exec.signal;
  if (signal) {
    if (signal.aborted) controller.abort();
    else signal.addEventListener('abort', abort, { once: true });
  }
  return {
    signal: controller.signal,
    dispose() {
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', abort);
    },
  };
}

function textOutput(maxChars = 12000) {
  return {
    schema: {},
    render(_args, value) {
      let text = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
      if (text === undefined) text = '';
      if (text.length > maxChars) {
        text = `${text.slice(0, maxChars)}\n… truncated (${text.length - maxChars} chars omitted)`;
      }
      return [{ type: 'text', text }];
    },
  };
}

function params(properties, required = []) {
  return {
    type: 'object',
    properties,
    required,
    additionalProperties: false,
  };
}

function cleanJson(value) {
  if (value === undefined) return null;
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return value;
  if (typeof value === 'number') return Number.isFinite(value) ? value : null;
  if (Array.isArray(value)) return value.map(cleanJson);
  if (typeof value === 'object') {
    const out = {};
    for (const [key, item] of Object.entries(value)) {
      if (item !== undefined) out[key] = cleanJson(item);
    }
    return out;
  }
  return null;
}

function summarizeState(state) {
  if (!state || typeof state !== 'object') return state;
  const actors = Array.isArray(state.actors) ? state.actors.slice(0, 40) : [];
  return {
    application: state.application,
    engine: state.engine,
    projectDir: state.projectDir,
    map: state.map,
    actorCount: state.actorCount ?? actors.length,
    actors,
    actorsTruncated: (state.actorCount ?? actors.length) > actors.length,
    actions: state.actions,
  };
}

function summarizeReport(report) {
  if (!report || typeof report !== 'object') return report;
  const artifacts = report.artifacts || {};
  return {
    ok: report.ok,
    mode: report.mode,
    fps: report.fps,
    aspect: report.aspect,
    videoSeconds: report.videoSeconds,
    recordSeconds: report.recordSeconds,
    engine: report.engine,
    checks: report.checks,
    motions: report.motions,
    diagnostics: report.diagnostics,
    runDir: artifacts.runDir,
    artifacts: {
      video: artifacts.video,
      gif: artifacts.gif,
      webm: artifacts.webm,
      screenshot: artifacts.screenshot,
      frameCount: artifacts.frameCount,
    },
  };
}

function summarizeJobResult(result) {
  if (!result || typeof result !== 'object') return result;
  const out = {};
  if (result.report) out.report = summarizeReport(result.report);
  if (result.project && result.project.meta) {
    out.project = {
      id: result.project.meta.id,
      name: result.project.meta.name,
      version: result.project.meta.version,
    };
  }
  if (result.work) {
    out.work = {
      id: result.work.id,
      title: result.work.title,
      sharePath: `/s/${result.work.id}`,
      shareUrl: result.douyin?.shareUrl,
    };
  }
  if (result.douyin) {
    const info = result.douyin;
    out.douyin = {
      workId: info.workId,
      title: info.title,
      shareUrl: info.shareUrl,
      duration: info.duration,
      clipDuration: info.clipDuration,
      urls: info.urls,
      files: info.files,
      copy: info.copy,
    };
  }
  if (result.info) out.info = result.info;
  return out;
}

export function apply(ctx, rawConfig = {}) {
  const baseUrl = String(rawConfig.baseUrl || process.env.AGENTVIEWER_BASE_URL || DEFAULT_BASE).replace(/\/+$/, '');
  const defaultTimeout = Number(rawConfig.timeoutMs) > 0 ? Number(rawConfig.timeoutMs) : 20000;

  async function apiCall(method, path, body, exec, timeoutMs = defaultTimeout) {
    const combined = combineSignal(exec, timeoutMs);
    try {
      let response;
      try {
        response = await fetch(baseUrl + path, {
          method,
          headers: body === undefined ? { Accept: 'application/json' } : { Accept: 'application/json', 'Content-Type': 'application/json' },
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: combined.signal,
        });
      } catch (error) {
        if (error && error.name === 'AbortError') throw new Error('agentViewer request aborted or timed out');
        throw new Error(`agentViewer service unavailable at ${baseUrl}: ${error?.message || error}`);
      }
      const text = await response.text();
      let data;
      try {
        data = text ? JSON.parse(text) : {};
      } catch {
        data = { ok: false, error: text.slice(0, 500) };
      }
      if (!response.ok || data.ok === false) {
        const error = new Error(data.error || `agentViewer HTTP ${response.status}`);
        error.code = data.code;
        error.status = response.status;
        throw error;
      }
      return data;
    } finally {
      combined.dispose();
    }
  }

  async function loadProject(projectId, exec) {
    const data = await apiCall('GET', `/api/project?id=${encodeURIComponent(projectId)}`, undefined, exec);
    return data.project;
  }

  function registerTool(name, description, parameters, execute, maxChars = 12000) {
    const definition = {
      name,
      description,
      parameters,
      output: textOutput(maxChars),
      execute: async (args, exec) => cleanJson(await execute(args, exec)),
    };
    if (typeof ctx.effect === 'function') {
      ctx.effect(() => ctx.tools.register(definition));
    } else {
      ctx.tools.register(definition);
    }
  }

  const requireApproval = rawConfig.requireApproval !== false;
  const dangerousAppActions = new Set(['scene.apply', 'scene.clear', 'actor.delete', 'world.save', 'world.save_as', 'render.start', 'render.cancel', 'assets.cleanup']);
  function approvalDecision(exec) {
    if (!requireApproval) return null;
    const name = String(exec?.name || '');
    if (!name.startsWith('agentviewer_')) return null;
    const args = exec?.arguments && typeof exec.arguments === 'object' ? exec.arguments : {};
    if (name === 'agentviewer_save_project') {
      const id = args.project?.meta?.id || '?';
      return { kind: 'ask', reason: `agentViewer：将保存并覆盖项目 ${id} 的 IR（旧版本会备份到项目历史，可用 agentviewer_restore_project 回滚）。是否允许？` };
    }
    if (name === 'agentviewer_apply_scene') {
      return { kind: 'ask', reason: `agentViewer：将把场景 IR 应用到应用 "${args.app || 'ue'}"，替换当前关卡中所有 AV_ 前缀 Actor（可用编辑器撤销或重新应用回滚）。是否允许？` };
    }
    if (name === 'agentviewer_restore_project') {
      return { kind: 'ask', reason: `agentViewer：将把项目 ${args.id || '?'} 恢复到历史备份版本并生成新版本号。是否允许？` };
    }
    if (name === 'agentviewer_render' || name === 'agentviewer_douyin') {
      return { kind: 'ask', reason: 'agentViewer：将启动渲染/分享包任务；持久化 UE 在线时会占用已打开编辑器并临时重建场景。是否允许？' };
    }
    if (name === 'agentviewer_app_invoke' && dangerousAppActions.has(String(args.action || ''))) {
      return { kind: 'ask', reason: `agentViewer：将对应用 "${args.app || 'ue'}" 执行 "${args.action}"，可能清除/修改当前编辑器内容。是否允许？` };
    }
    return null;
  }
  if (requireApproval && typeof ctx.on === 'function') {
    ctx.on('tools/pre-execute', async (exec, next) => {
      const decision = approvalDecision(exec);
      if (decision) return decision;
      return next();
    });
  }

  registerTool(
    'agentviewer_apps',
    'List agentViewer application drivers (Unreal Engine now; future editors such as CapCut), their online status, capabilities and batch render fallback. Call this before targeting an application.',
    params({}),
    async (_args, exec) => {
      const data = await apiCall('GET', '/api/apps', undefined, exec, 5000);
      return {
        apps: (data.apps || []).map((app) => ({
          id: app.id,
          label: app.label,
          kind: app.kind,
          enabled: app.enabled,
          online: app.online,
          status: app.status,
          capabilities: app.capabilities,
          batchRender: app.batchRender,
          error: app.error,
          health: app.health && typeof app.health === 'object'
            ? {
                application: app.health.application,
                engine: app.health.engine,
                bridgeVersion: app.health.bridgeVersion,
                map: app.health.map,
                pid: app.health.pid,
              }
            : undefined,
        })),
      };
    }
  );

  registerTool(
    'agentviewer_generate_scene',
    'Generate validated agentViewer scene IR from a Chinese description or a built-in template. Defaults to planner=rules (deterministic, no second LLM call) so you remain responsible for interpreting intent; pass planner=auto only when you explicitly want agentViewer LLM fallback. Use templates domino, stack, track or pendulum for built-in scenes. Returns projectId plus a compact IR summary; use agentviewer_get_project for full IR and agentviewer_save_project for edits.',
    params(
      {
        description: { type: 'string', description: 'Chinese scene description.' },
        template: { type: 'string', enum: ['auto', 'domino', 'stack', 'track', 'pendulum'], description: 'Optional built-in template.' },
        planner: { type: 'string', enum: ['rules', 'auto'], description: 'rules = deterministic (default); auto = try agentViewer LLM then rules.' },
        includeIr: { type: 'boolean', description: 'Include the complete project IR in the result.' },
      },
      ['description']
    ),
    async (args, exec) => {
      const data = await apiCall(
        'POST',
        '/api/generate',
        {
          description: String(args.description || ''),
          template: String(args.template || 'auto'),
          planner: String(args.planner || 'rules'),
        },
        exec,
        120000
      );
      const project = data.project || {};
      const prims = (project.scene && project.scene.prims) || [];
      const graph = ((project.graphs || [])[0]) || {};
      return {
        projectId: project.meta?.id,
        name: project.meta?.name,
        description: project.meta?.description,
        version: project.meta?.version,
        generator: data.info?.generator,
        notes: data.info?.notes,
        prims: prims.map((prim) => ({ name: prim.name, kind: prim.kind, source: prim.source })),
        nodeCount: (graph.nodes || []).length,
        edgeCount: (graph.edges || []).length,
        stages: ((project.flow || {}).stages || []).map((stage) => stage.title),
        ir: args.includeIr ? project : undefined,
      };
    }
  );

  registerTool(
    'agentviewer_get_project',
    'Read the full IR of an agentViewer project by id. Use this after agentviewer_generate_scene when details are needed, or before editing a project.',
    params({ id: { type: 'string', description: 'Project id.' } }, ['id']),
    async (args, exec) => {
      const project = await loadProject(String(args.id), exec);
      return project;
    },
    30000
  );

  registerTool(
    'agentviewer_save_project',
    'Save a complete agentViewer project IR. Pass the project object (usually read with agentviewer_get_project, then edited). IMPORTANT: pass baseVersion (or rely on project.meta.version) so a stale page cannot silently overwrite a newer project; conflicts return code E_PROJECT_CONFLICT. The previous version is backed up automatically; use agentviewer_project_history and agentviewer_restore_project to roll back. This is an approval-gated write.',
    params(
      {
        project: { type: 'object', additionalProperties: true, description: 'Complete project IR object.' },
        baseVersion: { type: 'integer', description: 'Version the edit is based on; defaults to project.meta.version.' },
      },
      ['project']
    ),
    async (args, exec) => {
      const project = args.project;
      if (!project || typeof project !== 'object' || Array.isArray(project)) throw new Error('project must be an object');
      const id = project.meta?.id;
      if (!id) throw new Error('project.meta.id is required');
      const baseVersion = Number.isInteger(args.baseVersion) ? args.baseVersion : project.meta?.version;
      const body = { project };
      if (Number.isInteger(baseVersion)) body.baseVersion = baseVersion;
      const data = await apiCall('PUT', `/api/project?id=${encodeURIComponent(id)}`, body, exec);
      return {
        ok: true,
        id: data.id,
        version: data.version,
        updatedAt: data.updatedAt,
        diagnostics: data.diagnostics,
      };
    }
  );

  registerTool(
    'agentviewer_apply_scene',
    'Apply a project IR to a persistent application driver (default app "ue"). With the UE editor plugin running, this replaces only AgentViewer AV_ actors in the current level and returns the resulting actor summary; it does not launch UE. Prefer projectId for an existing project, or pass an edited project object with save:true to persist it first. Check agentviewer_apps if the bridge is offline. This is an approval-gated write; the UE plugin wraps operations in editor transactions so Ctrl+Z can undo.',
    params({
      app: { type: 'string', description: 'Application id, default "ue".' },
      projectId: { type: 'string', description: 'Existing agentViewer project id.' },
      project: { type: 'object', additionalProperties: true, description: 'Complete project IR (alternative to projectId).' },
      save: { type: 'boolean', description: 'Persist project object before applying (default true when project is passed).' },
    }),
    async (args, exec) => {
      const app = String(args.app || 'ue');
      const body = {};
      if (args.projectId) body.projectId = String(args.projectId);
      if (args.project && typeof args.project === 'object') body.project = args.project;
      if (typeof args.save === 'boolean') body.save = args.save;
      if (!body.project && !body.projectId) throw new Error('projectId or project is required');
      const data = await apiCall('POST', `/api/apps/${encodeURIComponent(app)}/apply_scene`, body, exec, 90000);
      return {
        app: data.app,
        projectId: data.projectId,
        version: data.version,
        diagnostics: data.diagnostics,
        result: data.result && typeof data.result === 'object'
          ? {
              requested: data.result.requested,
              spawned: data.result.spawned,
              warnings: data.result.warnings,
              state: summarizeState(data.result.state),
            }
          : data.result,
      };
    },
    16000
  );

  registerTool(
    'agentviewer_app_state',
    'Read the live state of an application driver (default "ue"): current map, AgentViewer AV_ actors and available capabilities. Requires the persistent application bridge to be online.',
    params({ app: { type: 'string', description: 'Application id, default "ue".' } }),
    async (args, exec) => {
      const app = String(args.app || 'ue');
      const data = await apiCall('GET', `/api/apps/${encodeURIComponent(app)}/state`, undefined, exec, 20000);
      return { app: data.app, state: summarizeState(data.state) };
    },
    12000
  );

  registerTool(
    'agentviewer_app_invoke',
    'Invoke one low-level action on an application driver, for actions listed by agentviewer_apps/agentviewer_app_state (UE examples: scene.clear, actor.spawn, actor.set_transform, actor.delete, world.save). Arguments are driver-specific; prefer agentviewer_apply_scene for whole-scene changes.',
    params(
      {
        app: { type: 'string', description: 'Application id, default "ue".' },
        action: { type: 'string', description: 'Action name from that application driver.' },
        arguments: { type: 'object', additionalProperties: true, description: 'Driver action arguments.' },
      },
      ['action']
    ),
    async (args, exec) => {
      const data = await apiCall(
        'POST',
        `/api/apps/${encodeURIComponent(String(args.app || 'ue'))}/invoke`,
        { action: String(args.action), arguments: args.arguments && typeof args.arguments === 'object' ? args.arguments : {} },
        exec,
        60000
      );
      return { app: data.app, action: data.action, result: data.result };
    },
    14000
  );

  registerTool(
    'agentviewer_render',
    'Start an asynchronous UE video render job for a project (existing agentViewer pipeline, PIE or MRQ). Use projectId for a saved project or pass project. Returns jobId; poll with agentviewer_job(waitSeconds 0-45). Video rendering currently uses agentViewer\'s UE render worker; the persistent UE editor bridge is for scene authoring/state.',
    params({
      app: { type: 'string', description: 'Application id; only "ue" render is implemented now (default).' },
      projectId: { type: 'string', description: 'Saved project id.' },
      project: { type: 'object', additionalProperties: true, description: 'Complete project IR (alternative to projectId).' },
      mode: { type: 'string', enum: ['pie', 'mrq'], description: 'Render mode, default pie.' },
      quality: { type: 'string', description: 'draft / balanced / high (default high).' },
      fps: { type: 'integer', description: '30 or 60 (default 30).' },
      aspect: { type: 'string', description: '16:9 or 9:16 (default 16:9).' },
      duration: { type: 'number', description: 'Recording seconds (default 4).' },
    }),
    async (args, exec) => {
      const app = String(args.app || 'ue');
      if (app !== 'ue') throw new Error(`render for app "${app}" is not implemented; use agentviewer_app_invoke with its export action`);
      let project = args.project;
      if (!project && args.projectId) project = await loadProject(String(args.projectId), exec);
      if (!project || typeof project !== 'object') throw new Error('projectId or project is required');
      const mode = String(args.mode || 'pie');
      const data = await apiCall(
        'POST',
        '/api/jobs',
        {
          kind: 'run',
          project,
          backend: 'ue',
          mode: 'play',
          renderMode: mode === 'mrq' ? 'mrq' : 'pie',
          quality: String(args.quality || 'high'),
          fps: Number(args.fps || 30),
          aspect: String(args.aspect || '16:9'),
          duration: Number(args.duration || 4),
          video: true,
        },
        exec
      );
      return { jobId: data.job.id, status: data.job.status, phase: data.job.phase };
    }
  );

  registerTool(
    'agentviewer_job',
    'Poll an agentViewer asynchronous job. Optionally wait up to 45 seconds for completion; long renders may need repeated calls. Returns compact artifacts, checks, motion data and errors.',
    params(
      {
        id: { type: 'string', description: 'Job id returned by render/douyin/workflow tools.' },
        waitSeconds: { type: 'integer', description: '0-45 seconds to wait for completion; default 0.' },
      },
      ['id']
    ),
    async (args, exec) => {
      const id = String(args.id);
      const waitMs = Math.min(45, Math.max(0, Number(args.waitSeconds || 0))) * 1000;
      const deadline = Date.now() + waitMs;
      for (;;) {
        const data = await apiCall('GET', `/api/job?id=${encodeURIComponent(id)}`, undefined, exec);
        const job = data.job || {};
        const running = job.status === 'running' || job.status === 'cancelling';
        if (!running || Date.now() >= deadline) {
          const out = {
            jobId: job.id,
            kind: job.kind,
            status: job.status,
            phase: job.phase,
            error: job.error,
            elapsedSeconds: job.finishedAt
              ? Math.round(job.finishedAt - job.startedAt)
              : Math.round(Date.now() / 1000 - job.startedAt),
          };
          if (job.result) out.result = summarizeJobResult(job.result);
          return out;
        }
        await sleep(2000);
      }
    },
    12000
  );

  registerTool(
    'agentviewer_publish',
    'Publish a successful run as an immutable agentViewer work (share page /s/<workId> plus share ZIP). Pass the runDir returned by agentviewer_job for a successful report; optionally set a title.',
    params(
      {
        runDir: { type: 'string', description: 'Run directory from a successful report.' },
        title: { type: 'string', description: 'Work title; defaults to project name.' },
        description: { type: 'string', description: 'Work description.' },
        template: { type: 'string', description: 'Template label.' },
      },
      ['runDir']
    ),
    async (args, exec) => {
      const data = await apiCall(
        'POST',
        '/api/publish',
        {
          runDir: String(args.runDir),
          title: args.title,
          description: args.description,
          template: args.template,
        },
        exec,
        60000
      );
      return {
        workId: data.work?.id,
        title: data.work?.title,
        shareUrl: data.shareUrl,
        zipUrl: data.zipUrl,
      };
    }
  );

  registerTool(
    'agentviewer_douyin',
    'Start the one-click Douyin share package job for a project: renders/reuses 9:16, publishes a work, generates vertical video, cover, copy and ZIP. Returns jobId; poll with agentviewer_job.',
    params({
      projectId: { type: 'string', description: 'Saved project id.' },
      project: { type: 'object', additionalProperties: true, description: 'Complete project IR (alternative to projectId).' },
      title: { type: 'string' },
      quality: { type: 'string' },
      fps: { type: 'integer' },
      duration: { type: 'number' },
    }),
    async (args, exec) => {
      let project = args.project;
      if (!project && args.projectId) project = await loadProject(String(args.projectId), exec);
      if (!project || typeof project !== 'object') throw new Error('projectId or project is required');
      const data = await apiCall(
        'POST',
        '/api/jobs',
        {
          kind: 'douyin',
          project,
          title: args.title || project.meta?.name,
          quality: String(args.quality || 'high'),
          fps: Number(args.fps || 30),
          aspect: '9:16',
          duration: Number(args.duration || 4),
          renderMode: 'pie',
          baseUrl,
        },
        exec
      );
      return { jobId: data.job.id, status: data.job.status, phase: data.job.phase };
    }
  );

  registerTool(
    'agentviewer_works',
    'List published agentViewer works (newest first) with title, share path, render summary and whether a Douyin package exists.',
    params({ limit: { type: 'integer', description: 'Maximum works, default 20 (max 50).' } }),
    async (args, exec) => {
      const data = await apiCall('GET', '/api/works', undefined, exec, 5000);
      const limit = Math.min(50, Math.max(1, Number(args.limit || 20)));
      return {
        works: (data.works || []).slice(0, limit).map((work) => ({
          id: work.id,
          title: work.title,
          description: work.description,
          template: work.template,
          createdAt: work.createdAt,
          sharePath: `/s/${work.id}`,
          mode: work.render?.mode,
          fps: work.render?.fps,
          aspect: work.render?.aspect,
          duration: work.render?.videoSeconds,
          hasDouyin: !!work.douyin,
        })),
      };
    }
  );

  registerTool(
    'agentviewer_project_history',
    'List the automatic backup history of an agentViewer project (newest first). Every project save/restore keeps up to 20 previous versions, so a bad Agent edit can be rolled back.',
    params({ id: { type: 'string', description: 'Project id.' } }, ['id']),
    async (args, exec) => {
      const data = await apiCall('GET', `/api/project/history?id=${encodeURIComponent(String(args.id))}`, undefined, exec, 5000);
      return {
        id: data.id,
        currentVersion: data.currentVersion,
        backups: (data.backups || []).map((item) => ({
          backupId: item.backupId,
          version: item.version,
          createdAt: item.createdAt,
        })),
      };
    }
  );

  registerTool(
    'agentviewer_restore_project',
    'Restore an agentViewer project from its backup history. Pass backupId from agentviewer_project_history, or version, or omit both to restore the newest backup. The current version is backed up and the restored project gets a new version number; this is an approval-gated write.',
    params(
      {
        id: { type: 'string', description: 'Project id.' },
        backupId: { type: 'string', description: 'Backup filename/id from project history.' },
        version: { type: 'integer', description: 'Restore the newest backup with this project version.' },
      },
      ['id']
    ),
    async (args, exec) => {
      const body = { id: String(args.id) };
      if (args.backupId) body.backupId = String(args.backupId);
      if (Number.isInteger(args.version)) body.version = args.version;
      const data = await apiCall('POST', '/api/project/restore', body, exec, 30000);
      return {
        ok: true,
        id: data.id,
        version: data.version,
        restoredFrom: data.restoredFrom,
        name: data.project?.meta?.name,
      };
    }
  );
}
