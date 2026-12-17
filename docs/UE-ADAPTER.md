# UE 适配器（Phase 2）

真实引擎闭环：**同一份 IR，在 mock 与 UnrealEditor-Cmd 里得到同构的报告。**

两种引擎运行模式：

| 模式 | 启动方式 | 用途 |
|---|---|---|
| `edit` | `-ExecutePythonScript` + `-nullrhi`（或带窗口截图） | 快速应用场景/执行图/断言 |
| `play` | `-ExecCmds="py bridge.py"` + 窗口渲染 | **PIE 游戏模拟**：重力/物理、0.2 s 帧序列、位移断言 |

## 组成

| 文件 | 运行位置 | 职责 |
|---|---|---|
| `agentviewer/backends/ue_adapter.py` | 框架进程 | 配置、启动引擎、传请求、读报告、超时/清理 |
| `agentviewer/backends/ue/bridge.py` | 引擎内 | 应用场景、执行图、跑测试、渲染截图、写报告、退出 |
| `agentviewer/execution.py` | 两边共用 | 图的唯一执行语义（变量/数学/分支/轨迹/步数上限） |
| `agentviewer/checks.py` | 两边共用 | 断言比较（带浮点容差） |

执行语义只写一次，mock 与 UE 不可能“各按各的理解跑”。

## 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `AGENTVIEWER_UE_ENGINE` | 自动探测 `E:\EpicUE\UE\UE_5.4`、`UE_5.9` | 引擎根目录 |
| `AGENTVIEWER_UE_PROJECT` | `ue_smoke/AgentViewerSmoke.uproject` | 目标工程 |
| `AGENTVIEWER_UE_TIMEOUT` | `420` | 秒 |

**引擎与工程必须匹配**：5.4 工程配 5.4 二进制。5.9 需要新建/升级工程并在你确认后执行，
框架不会自动转换工程。

## 运行一次

```powershell
python tools/ue_smoke.py demo-slope --timeout 300
```

产物在 `projects/export/<id>/runs/<runId>/`：`request.json`、`report.json`、`ue.log`，
`capture=true` 时还可能有 `screenshot.png`。

## 报告

与 mock 同构，额外字段：

```json
{
  "backend": "ue",
  "engine": { "name": "Unreal Engine", "version": "5.4.4-..." },
  "wallMs": 112345.6,
  "artifacts": { "runDir": "...", "log": "...", "report": "..." }
}
```

- `durationMs` 是桥内耗时；`wallMs` 含引擎启动。
- 引擎内 spawn/transform 直接作用于当前关卡；不保存关卡（smoke 工程无默认地图）。

## 已知限制

- **截图**：`-nullrhi` 无渲染管线，`take_high_res_screenshot` 通常拿不到图；已做成 best-effort，
  **但开图运行时改用 SceneCapture2D + RGBA8 RenderTarget 同步导出 PNG**（`capture=true`，
  自动加窗口渲染），截图写入 run 目录并作为 `artifacts.screenshot` 返回。
- **截图细节**：使用 `SCS_FINAL_COLOR_LDR`；默认相机按场景包围盒自动取景；无灯场景会自动
  加一组太阳/天空/大气/雾作为拍摄用光照（不写入场景资产）。
- **旋转约定**：IR 的 `rotation` 是 `[pitch, yaw, roll]`，而 `unreal.Rotator` 构造顺序是
  `(roll, pitch, yaw)`，桥里做了显式转换（踩过坑，已修正）。
- **蓝图物化**：不生成 Blueprint 资产；C++/蓝图 codegen 尚未实现。
- **关卡状态**：连续运行会复用已存在的同名 Actor；每次 smoke 建议独立引擎进程（adapter 默认如此）。
- **启动时间**：约 1–3 分钟，属于预期；UI 会提示“分钟级”。
- **DDC 路径长度**：Unreal Engine 拒绝长度 ≥119 字符的 DDC 路径。适配器固定使用
  `%TEMP%\agentviewer-ddc`（短路径、可复用），首次运行会建缓存，之后启动明显更快。
- **进程组隔离**：引擎在独立进程组中启动（`CREATE_NEW_PROCESS_GROUP` + 无窗口），
  引擎退出不会向宿主服务器所在控制台发信号；实测连续“运行 UE → 探活”服务器保持在线。
- **PIE 截图时机**：桥在 PIE 开始后 0.4 s 与 2.2 s 各请求一次 `take_high_res_screenshot`，
  由引擎在后续帧落盘；2.9 s 收尾并校验文件存在。
- **play 模式没有 Pawn**：`editor_play_simulate()` 只跑世界模拟，适合物理/视觉验证，
  不适合需要玩家输入的玩法验收。
- **阴影条带**：默认关卡与低阴影质量下斜坡周围会有阴影伪影；这是画质问题，不影响断言。
- **`assert_motion`**：从 PIE game world 读取动态 Actor 位移，`min` 为阈值；mock 后端标记 `skipped`。
- **帧序列**：PIE 内复制到 game world 的 SceneCapture2D 每 0.2 s 同步导出 1 帧
  （`frames/frame_000.png…`），报告 `artifacts.frames` 供 UI 回放。
- **分享视频**：`play` 模式自动调用 ffmpeg 合成 `playback.mp4`（H.264）与
  `playback.gif`（长序列降为 15 fps / 480 宽以控制体积）；ffmpeg 按 `AGENTVIEWER_FFMPEG` → PATH →
  常见安装路径查找，缺失只记 `W_UE_VIDEO`。
- **帧率**：捕获目标 30 fps（640×360，低画质、关 Lumen/VSM 降开销）；编辑器循环实际约
  19 fps，故用 `time_dilation=0.65` 让“90 帧 ≈ 3 s 模拟时间”，30 fps 视频按自然速度播放。

### 画质档位（`quality`）

| 档位 | 分辨率 | ScreenPercentage | AA | Lumen/VSM | 说明 |
|---|---|---|---|---|---|
| `high` | 1280×720 | 100 | TSR | 开 | 默认；清晰度优先 |
| `balanced` | 960×540 | 75 | TSR | Lumen 关 / VSM 开 | 折中 |
| `draft` | 640×360 | 50 | 无 | 关 | 最快，画面明显偏糊 |

时间膨胀按实测帧率**自适应**（`dilation = captured_fps / 30`），因此无论哪个档位，
MP4 都是 30 fps 唯一帧、按自然速度播放。**画面模糊主要来自 `draft` 的低分辨率 +
50% 内部渲染 + 关 AA + 低可扩展性**，不是 UE 渲染器本身故障；`high` 档已恢复清晰。
- **视觉回归**：`assert_visual` 由适配器在运行后比对 `projects/baselines/<id>/<baseline>.png`；
  首次自动创建基线并标记 `skipped`，之后输出 `changed x%` 与 `diff_<baseline>.png`。

## 已验证

- 引擎：Unreal Engine **5.4.4**（Launcher 安装版），Windows。
- 项目：`ue_smoke/AgentViewerSmoke.uproject`（Blueprint-only，启用 `PythonScriptPlugin`）。
- 结果：`demo-slope` 通过；`engine.version=5.4.4`，3 条断言全绿，2 个场景动作；
  报告与 mock 的 trace/sceneActions 逐项一致。
- 冷启动约 110 s，DDC 预热后约 14 s（同一台机器实测）。
- `capture=true` 的渲染运行约 14–18 s，产出 1280×720 PNG（示例约 1 MB）。
- `play` 模式约 15–18 s：PIE 启动 + 2.2 s 模拟 + 两张截图 + 收尾。
- `play` + 帧序列约 18–22 s：额外 11 帧同步导出。

`AGENTVIEWER_UE_SMOKE=1 python -m unittest tests.test_ue_smoke -v` 可在 CI/本机复跑。
