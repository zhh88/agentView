import assert from 'node:assert/strict';
import http from 'node:http';
import { apply } from '../index.js';

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  let body = '';
  req.on('data', (chunk) => {
    body += chunk;
  });
  req.on('end', () => {
    const json = body ? JSON.parse(body) : {};
    const send = (payload) => {
      const data = JSON.stringify(payload);
      res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data) });
      res.end(data);
    };
    if (url.pathname === '/api/apps') {
      return send({
        ok: true,
        apps: [
          {
            id: 'ue',
            label: 'Unreal Engine',
            kind: 'unreal',
            enabled: true,
            online: true,
            status: 'online',
            capabilities: ['scene.apply', 'state.get'],
            batchRender: { available: true },
          },
        ],
      });
    }
    if (url.pathname === '/api/generate') {
      return send({
        ok: true,
        project: {
          meta: { id: 'p1', name: '红球下落', description: '红球', version: 1 },
          scene: { prims: [{ name: 'Ball', kind: 'mesh', source: 'engine:/Engine/BasicShapes/Sphere' }] },
          graphs: [{ nodes: [{ id: 'n1' }], edges: [{ id: 'e1' }] }],
          flow: { stages: [{ title: '重力下落' }] },
        },
        info: { generator: 'rules', notes: [] },
      });
    }
    if (url.pathname === '/api/job') {
      return send({
        ok: true,
        job: {
          id: url.searchParams.get('id'),
          kind: 'run',
          status: 'done',
          phase: '',
          startedAt: 1,
          finishedAt: 2,
          result: {
            report: {
              ok: true,
              mode: 'play',
              fps: 30,
              aspect: '16:9',
              videoSeconds: 4,
              engine: { name: 'Unreal Engine', version: '5.4' },
              checks: [{ kind: 'assert_motion', passed: true }],
              motions: { Ball: 10 },
              diagnostics: [],
              artifacts: { runDir: 'r1', video: 'v.mp4', gif: 'v.gif', frameCount: 120, frames: ['should-not-appear'] },
            },
          },
        },
      });
    }
    if (url.pathname === '/api/project') {
      return send({ ok: true, project: { meta: { id: 'p1', name: '红球下落', version: 1 } } });
    }
    if (url.pathname === '/api/apps/ue/apply_scene') {
      return send({
        ok: true,
        app: 'ue',
        projectId: 'p1',
        version: 1,
        diagnostics: [],
        result: { requested: 2, spawned: 2, warnings: [], state: { application: 'ue', map: 'L', actors: [], actorCount: 0 } },
      });
    }
    if (url.pathname === '/api/jobs') {
      return send({ ok: true, job: { id: 'job-new', status: 'running', phase: '准备中', kind: json.kind } });
    }
    if (url.pathname === '/api/project/history') {
      return send({
        ok: true,
        id: url.searchParams.get('id'),
        currentVersion: 3,
        backups: [{ backupId: 'v000002-20260101-000000-abcd.json', version: 2, createdAt: '2026-01-01T00:00:00' }],
      });
    }
    if (url.pathname === '/api/project/restore') {
      return send({ ok: true, id: json.id, version: 4, restoredFrom: json.backupId, project: { meta: { name: '恢复项目' } } });
    }
    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: false, error: 'not found' }));
  });
});

await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const port = server.address().port;
const tools = new Map();
const listeners = new Map();
const ctx = {
  effect(fn) {
    fn();
  },
  on(event, handler) {
    listeners.set(event, handler);
    return () => {};
  },
  tools: {
    register(definition) {
      tools.set(definition.name, definition);
      return () => {};
    },
  },
};
apply(ctx, { baseUrl: `http://127.0.0.1:${port}`, timeoutMs: 3000 });

for (const name of [
  'agentviewer_apps',
  'agentviewer_generate_scene',
  'agentviewer_get_project',
  'agentviewer_save_project',
  'agentviewer_apply_scene',
  'agentviewer_app_state',
  'agentviewer_app_invoke',
  'agentviewer_render',
  'agentviewer_job',
  'agentviewer_publish',
  'agentviewer_douyin',
  'agentviewer_works',
  'agentviewer_project_history',
  'agentviewer_restore_project',
]) {
  assert.ok(tools.has(name), `missing tool ${name}`);
  assert.equal(typeof tools.get(name).execute, 'function');
  assert.equal(tools.get(name).parameters.type, 'object');
  assert.ok(tools.get(name).output && typeof tools.get(name).output.render === 'function');
}

const apps = await tools.get('agentviewer_apps').execute({}, {});
assert.equal(apps.apps[0].id, 'ue');
assert.equal(apps.apps[0].online, true);

const generated = await tools.get('agentviewer_generate_scene').execute(
  { description: '红球落到斜面', planner: 'rules' },
  {}
);
assert.equal(generated.projectId, 'p1');
assert.equal(generated.nodeCount, 1);
assert.equal(generated.ir, undefined);

const applied = await tools.get('agentviewer_apply_scene').execute({ projectId: 'p1' }, {});
assert.equal(applied.result.spawned, 2);

const job = await tools.get('agentviewer_job').execute({ id: 'job1', waitSeconds: 0 }, {});
assert.equal(job.status, 'done');
assert.equal(job.result.report.runDir, 'r1');
assert.equal(job.result.report.artifacts.frames, undefined);
assert.equal(job.result.report.artifacts.frameCount, 120);

const started = await tools.get('agentviewer_render').execute({ projectId: 'p1', duration: 3 }, {});
assert.equal(started.jobId, 'job-new');

const history = await tools.get('agentviewer_project_history').execute({ id: 'p1' }, {});
assert.equal(history.backups[0].version, 2);
const restored = await tools.get('agentviewer_restore_project').execute({ id: 'p1', backupId: history.backups[0].backupId }, {});
assert.equal(restored.version, 4);
assert.equal(restored.restoredFrom, history.backups[0].backupId);

const preExecute = listeners.get('tools/pre-execute');
assert.equal(typeof preExecute, 'function');
const nextAllow = async () => ({ kind: 'allow' });
const askApply = await preExecute({ name: 'agentviewer_apply_scene', arguments: { app: 'ue', projectId: 'p1' } }, nextAllow);
assert.equal(askApply.kind, 'ask');
assert.ok(askApply.reason.includes('AV_'));
const askSave = await preExecute({ name: 'agentviewer_save_project', arguments: { project: { meta: { id: 'p1' } } } }, nextAllow);
assert.equal(askSave.kind, 'ask');
const askRender = await preExecute({ name: 'agentviewer_render', arguments: { projectId: 'p1' } }, nextAllow);
assert.equal(askRender.kind, 'ask');
const askClear = await preExecute({ name: 'agentviewer_app_invoke', arguments: { app: 'ue', action: 'scene.clear' } }, nextAllow);
assert.equal(askClear.kind, 'ask');
const allowSpawn = await preExecute({ name: 'agentviewer_app_invoke', arguments: { app: 'ue', action: 'actor.spawn' } }, nextAllow);
assert.equal(allowSpawn.kind, 'allow');
const allowApps = await preExecute({ name: 'agentviewer_apps', arguments: {} }, nextAllow);
assert.equal(allowApps.kind, 'allow');

const rendered = tools.get('agentviewer_apps').output.render({}, apps);
assert.ok(rendered[0].text.includes('"ue"'));

server.close();
console.log(`DSH plugin smoke ok: ${tools.size} tools`);
