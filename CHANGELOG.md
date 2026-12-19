# Changelog

本文件记录 agentViewer 的重要提交与功能变化。格式参考 Keep a Changelog；仓库早期未打版本 tag，因此同时保留 commit hash。

## 2026-12-19 — 持久化 UE 工具服务完善（本次提交）

### Added
- UE 常驻 Editor 工具服务（Python/Content 插件 + 可选 C++ Editor 模块）：
  - `/health`、`/capabilities`、`/state`、`/invoke` 本地 HTTP 协议；
  - 场景动作：`scene.apply`、`scene.clear`、`actor.spawn/set_transform/set_material/set_physics/delete`、`world.save`、`world.save_as`、`state.get`、`assets.cleanup`；
  - 持久化渲染动作：`render.start`、`render.status`，在已打开 UE 编辑器内执行 PIE/MRQ，不再为渲染启动新 UE 进程；
  - 场景编辑支持约束（摆锤 PhysicsConstraint）、灯光预设、物理材质（摩擦/弹性）、可见绳；编辑操作使用 `ScopedEditorTransaction` 支持 Ctrl+Z。
- 持久化渲染编排 `agentviewer/persistent_ue.py`：创建 run/request、轮询 report、编码 MP4/GIF/WebM、串行渲染队列、取消信号；桥离线时回退原有批量 UE 渲染。
- MRQ 临时资产隔离与清理：唯一 `AVMRQ_<runId>` 临时地图与 `AVSeq_<runId>` 序列；渲染后恢复已保存原地图并删除临时资产，启动前清理历史临时资产；`assets.cleanup` 动作。
- DSH Host 插件 `dsh-plugin/agentviewer-apps`（14 个工具）与通用应用驱动层：
  - `/api/apps`、`/api/apps/<id>/state|invoke|apply_scene`；
  - `apps.json` / `apps.example.json` 配置；UE 与剪映/CapCut 预留驱动；
  - 工具：apps、generate_scene、get/save_project、apply_scene、app_state、app_invoke、render、job、publish、douyin、works、project_history、restore_project。
- DSH 审批：`tools/pre-execute` 对保存/应用场景/恢复项目/渲染/抖音/危险 `app_invoke` 返回 `ask`，`requireApproval:false` 可关闭。
- 回滚：项目每次覆盖前自动备份最近 20 版（`projects/.history/<id>/`）；新增 `/api/project/history`、`/api/project/restore`；删除项目时同步清理备份。
- C++ Editor 模块 overlay：`ue_plugin_native/AgentViewerUE`；安装器支持 `--native`；`PostEngineInit` 启动共享 Python 桥。
- UE 自动化冒烟：`tools/ue_persistent_smoke.py` 与 `.github/workflows/ue-smoke.yml`（self-hosted Windows + UE 5.4 runner）。
- Web 编辑器增加 UE 应用状态提示；新增项目深链接 `/?project=<id>`。

### Changed
- UE 插件场景应用与批量桥的 PIE/MRQ 渲染逻辑共享 `agentviewer/backends/ue/bridge.py`；`keepEditorOpen`/取消文件/清理临时 Actor 支持持久化模式。
- 持久化渲染报告增加 `persistent=true`；持久化 PIE/MRQ 支持取消并恢复 `AV_` 场景。
- 项目删除同时清理历史备份；生成接口支持 `planner=rules`（由 DSH Agent 负责意图理解，避免重复 LLM 调用）。

### Fixed
- 修复持久化 MRQ 保存新临时地图路径时 `could not save current map` 的问题（使用早先保存结果与现有资产校验）。
- 修复 MRQ 后临时地图/Sequence 残留及当前地图未恢复；已保存地图会恢复原地图并清理临时资产（Untitled 地图仍会停留在临时地图，场景内容恢复）。
- 修复持久化渲染取消后任务未正确收敛；取消中间态在 1.6s 内完成。
- 修复工作区/作品页中 `AV_` 场景与渲染桥临时 Actor 冲突；渲染后自动恢复场景。
- 修复项目版本冲突、旧页面覆盖、任务取消与旧运行清理问题（前置提交）。

### Verification
- Python 单测：59 项通过（1 跳过）；
- DSH 插件 smoke：14 个工具注册、审批规则断言通过；
- UE 5.4.4 实机冒烟（Python 形态与 C++ 原生形态均通过）：
  - `health+render capability`
  - `scene.apply constraints/lighting/rope`
  - `PIE persistent render (30 frames)`
  - `MRQ persistent render (30 frames)`
  - `MRQ map isolated + temp assets cleaned`
  - `mid-render cancel`
- 验证期间仅存在同一只 `UnrealEditor-Cmd` 进程，渲染未启动额外 UE 进程；MRQ 无帧回退。

### Known limitations
- 持久化 MRQ 要求当前地图已保存才能真正恢复原地图；Untitled 地图会停留在 `AVMRQ_<runId>` 临时地图。
- C++ Editor 模块目前是原生生命周期/启动层，实际场景与渲染协议仍由共享 Python bridge 实现；打包 Runtime 未支持。
- DSH 审批规则已自动断言，但实际 DSH Web 审批弹窗需在交互会话中人工确认；`ue-smoke.yml` 需 self-hosted UE runner。
- 场景编辑器中绳为静态预览，initialVelocity 与后处理主要由渲染桥生效。

## 此前提交（2026-12-17）

- `c354ab4` Initial commit（LICENSE、README）。
- `ad59d76` Add agentViewer UE scene/video generator, works/share gallery and documentation：生成器/LLM 归一化、PIE/MRQ UE bridge、视频编码、节点编辑器、作品库/分享页/分享包、47 项单测。
- `8b00b5c` Add CI, preflight/config, project version guard, job cancel and run cleanup：macOS/Windows CI、`tools/preflight.py`、`.env.example`、项目版本冲突 409 保护、运行参数持久化、任务取消、旧运行清理、文档同步。
- `260e487` Add project deep link (?project=id) for demos and screenshots。
- `f5567ac` Add one-click Douyin package: 9:16 video, cover, copy, share page link：`agentviewer/douyin.py`、抖音任务、作品 manifest 抖音信息、分享页下载。
- `106a18e` Add DSH app-driver architecture: persistent UE editor bridge, generic app hub, DSH tools：DSH 插件、通用 `/api/apps`、UE 持久化桥、场景/状态/渲染基础。
