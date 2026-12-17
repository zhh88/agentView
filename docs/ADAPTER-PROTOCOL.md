# 适配器协议（v1 草案，Phase 2 冻结）

## 实现状态

Phase 2 先落地**文件式 v0 传输**，语义与下表一致：

```
runs/<runId>/request.json   { project, seed, capture, runId, framework }
runs/<runId>/report.json    { ok, backend, engine, trace, variables, sceneActions, checks, diagnostics, artifacts }
runs/<runId>/ue.log         引擎日志
```

框架通过环境变量把路径交给引擎内桥（`AGENTVIEWER_REQUEST` / `AGENTVIEWER_REPORT`）。
stdio JSONL 的 v1 传输与幂等缓存尚未实现；方法名与错误码以下表为准。

这是**产品级预留接口**：框架与 UE / Isaac / Web 后端之间的稳定边界。
Phase 1 只实现了框架内核与 UE 场景脚本导出；本协议定义 Phase 2 如何把
“执行、截图、断言、取消”接进来，而不改上层 IR 与编辑器。

## 传输

- 首选：**stdio + JSONL**（每行一个 JSON 对象），适配器作为子进程启动。
- 备选（预留）：HTTP + WebSocket，用于远程仿真机。
- 编码：UTF-8；单行上限 16 MiB；二进制资产只传路径或 ID。

## 握手

```json
// → 
{ "jsonrpc": "2.0", "id": 1, "method": "adapter.describe", "params": {} }
// ←
{
  "jsonrpc": "2.0", "id": 1,
  "result": {
    "name": "ue",
    "version": "0.2.0",
    "engine": { "name": "UnrealEngine", "version": "5.9" },
    "irVersion": 1,
    "capabilities": { "scene.apply": "full", "graph.compile": "partial" },
    "limits": { "platforms": ["Win64"], "headless": true }
  }
}
```

框架拒绝 `irVersion` 不匹配的适配器；`capabilities` 与本项目的
`registry/capabilities.json` 合并，以更保守者为准。

## 方法

| 方法 | 入参 | 出参 | 说明 |
|---|---|---|---|
| `adapter.describe` | – | 适配器信息 | 握手 |
| `scene.apply` | `{scene, options}` | `{applied, warnings}` | 幂等：以内容哈希去重 |
| `graph.compile` | `{graph, target}` | `{artifact, warnings}` | `target`: `cpp` / `blueprint` / `python` |
| `scenario.run` | `{project, seed, capture}` | `report` | 与 mock 报告同构 |
| `capture.frame` | `{camera, path}` | `{path, width, height}` | 截图用于视觉回归 |
| `cancel` | `{requestId}` | `{cancelled}` | 协作式取消 |
| `shutdown` | – | `{ok}` | 优雅退出 |

### 幂等与重试

- `scene.apply` 以 `sha256(scene)` 去重；重复调用返回同一 `applied` 结果。
- 所有请求带唯一 `id`；同一 `id` 重发返回缓存结果（至少保留最近 100 条）。
- 超时（默认 120 s，仿真类可配置）→ 框架发 `cancel`，失败则杀进程并报 `E_TIMEOUT`。

## 错误码

| 码 | 含义 |
|---|---|
| `E_IR_VERSION` | IR/协议版本不匹配 |
| `E_VALIDATION` | 适配器侧校验失败（附诊断） |
| `E_UNSUPPORTED` | 能力矩阵为 `none` 的操作 |
| `E_RUNTIME` | 执行期错误（附日志/截图路径） |
| `E_TIMEOUT` | 超时 |
| `E_PERMISSION` | 权限/审批拒绝 |

错误对象：`{ "code": "...", "message": "...", "detail": {...}, "artifacts": [...] }`。

## 生命周期

1. 框架启动适配器子进程 → `adapter.describe`。
2. `scene.apply` 建立/复用场景；返回实际应用与跳过项。
3. `scenario.run` 跑 IR，产出报告；需要视觉验证时调 `capture.frame`。
4. 结束 → `shutdown`；异常 → 杀进程并清理临时目录。

## 安全

- 适配器只接受**框架生成的命令**，不执行任意代码字符串。
- 文件操作限制在项目根与导出目录；越界路径返回 `E_PERMISSION`。
- 破坏性操作（清空场景、批量删除）需要框架侧审批标记。
- 日志与截图默认落到 `projects/export/<id>/runs/<runId>/`，可审计。
