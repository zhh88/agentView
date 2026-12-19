# agentViewer 应用驱动

连接 DeepSeek Harness 与本地 agentViewer 服务，向 Agent 提供：

- **场景 IR / 工程工具**：生成、读取、保存 agentViewer 项目；
- **持久化应用工具服务**：通过 agentViewer 的通用应用驱动协议，把场景 IR
  应用到常驻的 Unreal Engine Editor 插件（HTTP 127.0.0.1:8765）；
- **工作流工具**：启动 UE 渲染任务、轮询任务、发布作品、生成抖音分享包、查看作品库。

## 使用前

1. 启动 agentViewer：`python server.py --port 8777`（默认地址 `http://127.0.0.1:8777`）。
2. 如需在 UE 中实时看到场景：把 `ue_plugin/AgentViewerUE` 安装到 UE 工程
   （`python tools/install_ue_plugin.py --project <工程.uproject>`），打开 UE 编辑器；
   插件会在 `127.0.0.1:8765` 启动持久化桥。
3. 如只使用渲染队列，不安装 UE 桥也可以（应用列表会显示桥离线，但 batchRender 可用）。

## 工具

- `agentviewer_apps`：查看应用驱动（UE、剪映预留）与在线状态。
- `agentviewer_generate_scene`：用规则/模板生成场景 IR（默认 `planner=rules`，由 DSH Agent 负责意图）。
- `agentviewer_get_project` / `agentviewer_save_project`：读取/修改项目 IR。
- `agentviewer_apply_scene`：把项目 IR 应用到持久化应用（默认 `ue`），直接修改当前 UE 关卡。
- `agentviewer_app_state` / `agentviewer_app_invoke`：查询应用状态、调用应用动作。
- `agentviewer_render`：启动异步渲染任务（当前 UE 视频渲染使用 agentViewer 的 UE 渲染队列）。
- `agentviewer_job`：轮询任务，返回产物摘要、断言与位移数据。
- `agentviewer_publish`：把一次成功运行发布为作品（分享页 + 分享包）。
- `agentviewer_douyin`：启动一键抖音分享包任务。
- `agentviewer_works`：列出已发布作品。
- `agentviewer_project_history` / `agentviewer_restore_project`：查看项目自动备份并回滚。

## 审批与回滚

- 保存项目、应用场景、恢复项目、启动渲染/抖音任务、危险的 `app_invoke` 动作
  （`scene.clear` / `actor.delete` / `world.save` / `render.*`）会通过 DSH 原生审批
  返回 `ask`；`config.requireApproval=false` 可关闭。
- 每次项目覆盖写入前备份到 `projects/.history/<projectId>/`，保留最近 20 版；
  `agentviewer_project_history` 列出，`agentviewer_restore_project` 恢复并生成新版本号。
- UE 持久化桥的场景/角色操作包裹在 `ScopedEditorTransaction` 中，可在 UE 编辑器
  中 Ctrl+Z 撤销。

## 边界

- UE 桥支持场景编辑/状态/保存，以及通过现有 `bridge.py` 在常驻编辑器内运行
  PIE/MRQ 渲染（`render.start`）；桥离线时回退到批量 UE 渲染进程。
- 剪映/CapCut 仅预留驱动协议，没有随包实现剪映桥。
- 受应用实现约束：UE 插件只管理 `AV_` 前缀的 Actor，不删除用户 Actor。
