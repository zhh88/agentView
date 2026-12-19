# 应用驱动协议（Application Driver）

agentViewer 不把 UE 写死在 Agent 工具里。任何应用只要实现下面的本地 HTTP
协议，就可以作为可被 DSH Agent 持续调用的工具服务；场景/时间线 IR 和作品分享
仍由 agentViewer 管理。

## 协议

```text
GET  /health        -> { ok: true, application: "ue", engine: "...", version: "..." }
GET  /capabilities  -> { ok: true, actions: ["scene.apply", "state.get", ...] }
GET  /state         -> { ok: true, state: { ... } }
POST /invoke        -> { ok: true, result: ... }
                       body: { "action": "<capability>", "arguments": { ... } }
```

- 监听地址限定 `127.0.0.1`；可选 `X-AgentViewer-Token` 请求头。
- 所有会修改应用状态的操作必须可被 Agent 通过工具调用，并返回紧凑结果。
- 长时间操作应返回 jobId 或由调用方轮询状态，不要在 HTTP 请求里长期阻塞。

## 配置

复制 `apps.example.json` 为 `apps.json`（或用 `AGENTVIEWER_APPS_CONFIG` 指定路径）：

```json
{
  "apps": [
    { "id": "ue", "label": "Unreal Engine", "url": "http://127.0.0.1:8765", "enabled": true },
    { "id": "jianying", "label": "剪映专业版", "url": "http://127.0.0.1:8766", "enabled": false }
  ]
}
```

`GET /api/apps` 返回在线状态、能力列表；`batchRender` 表示 agentViewer 现有的
UE 异步渲染回退是否可用（即使持久化桥离线）。

agentViewer 端点：

- `GET /api/apps`
- `GET /api/apps/<id>/state`
- `POST /api/apps/<id>/invoke` `{action, arguments}`
- `POST /api/apps/<id>/apply_scene` `{projectId? | project?, save?}`

## UE 驱动当前能力

`ue_plugin/AgentViewerUE` 实现：

- `state.get`
- `scene.apply`（把项目 IR 的 prims 应用到当前关卡）
- `scene.clear`
- `actor.spawn`
- `actor.set_transform`
- `actor.set_material`
- `actor.set_physics`
- `actor.delete`
- `world.save`
- `world.save_as`（保存当前关卡到 `/Game/...` 地图资产）
- `assets.cleanup`（清理历史 `AVMRQ_*` / `AVSeq_*` 临时资产）
- `render.start` / `render.status`（在常驻编辑器内执行 PIE/MRQ，不再启动新 UE 进程；
  渲染前后临时清理/恢复 `AV_` 场景；见 `agentviewer/persistent_ue.py`）

约束（摆锤关节/绳索）由渲染桥处理；持久化桥离线时，视频渲染仍回退到 agentViewer
现有批量 UE 渲染 worker。

持久化 MRQ 会创建 `AVMRQ_<runId>` 临时地图和 `AVSeq_<runId>` 序列，渲染后恢复原地图
（若原地图已保存）并删除临时资产；未保存地图会停留在临时地图但场景会恢复。

## 扩展到剪映/CapCut 等应用

1. 写一个本地桥（插件/脚本），实现上面的 HTTP 协议；动作可以是
   `media.import`、`timeline.add_text`、`timeline.add_effect`、`project.export`。
2. 在 `apps.json` 里注册 `id: "jianying"`；不需要改 DSH 工具定义，
   Agent 通过 `agentviewer_apps` 发现能力，通过 `agentviewer_app_invoke` 调用。
3. 如需专属高层工具，再在 agentViewer 或 DSH 插件里增加薄封装即可；
   场景 IR/作品库不需要重写。
