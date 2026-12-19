# agentViewer

AI 智能体生成的内容，在 UE 蓝图层面的**节点图 IR**里可视化、编辑、运行、验证。

## 最简单用法：只写中文需求

打开页面 → 右侧“需求描述（中文）”输入一句话（例如
“一个球下落到斜面，然后在斜面上滚下来，最后落到地面”）→ 点 **生成并运行**。

系统会自动：解析中文需求 → 生成场景/节点图/测试 IR → 在 UE PIE 中模拟 →
录制 30fps 帧序列 → 断言（场景/位移/截图）→ 合成 MP4/GIF 并显示在右侧结果区。
画质可选 high / balanced / draft；描述中的角度（如“30度”）会作用到斜坡。
未配置 LLM 时使用内置中文规则；配置 `AGENTVIEWER_LLM_API_KEY` 等后可接
OpenAI 兼容模型生成任意 IR。

LLM 自动探测：优先 `AGENTVIEWER_LLM_API_KEY`（OpenAI 兼容），否则检测本机
Ollama（`http://127.0.0.1:11434`，优先 model `qwen3:14b`）；解析结果先做结构归一化
（`graphs` 数组、`kind→type`、引脚名、参数类型、中文 prim 名称等），校验失败自动回退内置规则。
生成视频显示在画布右侧的“视频预览”栏，可播放/暂停、下载 MP4/GIF，并支持刷新后通过
`/api/latest` 恢复最近一次结果。

**节点图**：不再提供单独的流程图页签。生成的节点图直接由 LLM/规则解析结果构成：
`开始事件 → 生成物体 → 动作节点（动词接口，带需求原文片段/关联对象/IR 摘要）`，
并包含每个场景对象的 `场景对象` 节点（球体半径/质量/高度、斜面倾斜角/尺寸/位置、IR 字段等），
对象通过 `prim` 数据线连到动作节点。右侧“场景属性（IR）”仍可修改数值并重新生成视频。

**视频详情**：只有已完成视频生成的项目才显示右侧“视频预览 + 场景属性”栏；未生成视频的项目
（如 `demo-health`）隐藏详情栏，项目下拉也会标注“未生成视频”。

**项目栏**：项目下拉旁提供“＋ 新建”（创建空白项目并落盘，自动打开需求输入）与“删除”
（二次确认，同时删除项目 JSON、历史运行视频与基线目录）。

启动播种：仅在项目目录为空（首次安装）时复制示例项目并写入 `.examples-seeded` 标记；
用户删除的项目不会在重启后复活。

**更多 UE 内容**：右侧“场景属性”可“＋ 物体”（Sphere/Cube/Cylinder/Cone/Plane，可勾动态）
与“＋ 点光源”；新对象同时以场景对象节点加入节点图。光源可在节点内编辑强度/半径；材质可选
default/red/blue/green/gold/white/dark/wood。中文描述里的颜色/夜晚/日落/摄影棚/方块/圆柱/圆锥
等关键词会被规则解析进材质、灯光与额外物体；LLM 提示词也会产出这些丰富字段。

**相机 / 固定步长录制 / 节点内编辑**（第一批增强）：
- 相机节点（`scene.camera`）：`follow` 跟随目标、`fixed` 固定机位，可改目标、FOV；配置存于项目
  `camera`，UE bridge 在 PIE 每帧更新 SceneCapture2D，固定机位可指定 `location`/`rotation`。
- 固定步长录制：`fps` 可选 30 / 60；bridge 每个渲染 tick 精确推进 `1/fps` 模拟时间（逐帧调整
  time dilation），每 tick 捕获唯一帧，视频时长 = 帧数 / fps = 模拟时长，不再依赖编辑器实时帧率。
- 节点内直接编辑：场景对象节点的半径、倾斜角、长度、宽度、高度 Z、质量；相机节点的模式/目标/FOV；
  运动断言节点的最小位移；改动写回场景/测试 IR，并与右侧属性编辑器同步。
- 断言节点：节点图包含 `assert.motion` / `assert.artifact` 节点，运行后按 report.checks 显示 ✓/✗，
  其他节点显示执行状态描边；失败检查仍保留在结果中。

**第二批增强**：
- **多镜头/分镜**：`camera.shots` 为 `[{at, mode, fov, target?, offset?, location?, rotation?}]`，
  bridge 按模拟时间切换机位；相机节点内可添加/删除分镜并编辑切换秒数、模式、FOV。
- **材质/灯光预设**：对象节点可选 `default/red/blue/green/gold/white/dark/wood` 材质；
  项目 `lighting.preset` 支持 `outdoor/studio/sunset/night`（切换太阳强度/角度/颜色、天光与曝光）。
- **画幅**：`aspect` 可选 `16:9` / `9:16`（RT 尺寸随画质档位交换，如 balanced 竖屏 540×960）。
- **音频/水印/WebM**：MP4 可选合成环境音（低频 sine，AAC）、水印（ffmpeg 无 drawtext 时自动用
  Pillow 逐帧绘制，需本机安装 Pillow）；可选额外输出 `playback.webm`（VP9）；GIF 保留。
  输出目录内 MP4/GIF/WebM 均通过 `/api/artifact` 提供下载，运行结果会列出对应链接。

**第三批增强（进行中）**：
- 光源类型：`light.type` 支持 `point / spot / directional`，节点内可切换并编辑强度/半径；
  spot 支持 innerCone/outerCone，directional 强度为 lux。
- 后处理：项目 `postprocess = {bloom, dof, focalDistance, fstop}`；bridge 开启 Bloom/DOF 质量并设置
  SceneCapture 的 PostProcessSettings；右侧可调 Bloom、DOF、焦距。
- 材质参数：对象材质在预设颜色之外可设置 `metallic / roughness / emissive`（写入 MaterialInstanceDynamic
  参数，BasicShapeMaterial 无对应参数时仅保留数据不报错）。
- 物理：`physics.initialVelocity` 在 PIE 开始时通过 set_physics_linear_velocity / add_impulse 尝试施加。
- 内置场景模板：`template=domino`（多米诺骨牌 + 球）与 `template=stack`（方块堆叠 + 球），
  以及 `template=track`（双段轨道滑球）；右侧模板下拉选择；模板直接生成确定性 IR，不依赖 LLM。
  - domino：小球带 +X 初速度撞倒第一块骨牌，骨牌逐块连锁倒下；meta.duration=3s。
  - stack：小球从侧面以 550cm/s 撞入窄高方块堆，上方方块被撞飞；meta.duration=2.5s。
  - 模板使用各自的阶段流程（小球下落→撞击骨牌→骨牌连锁→校验 / 小球下落→撞击方块→方块散落→校验），
    对象节点按 4 列网格排布；PIE 录制上限取 meta.duration，暂停判定改为“所有动态物体稳定”。
  - MRQ 世界就绪后同样施加 physics.initialVelocity 与约束（与 PIE 路径一致）。
- UE 内音效：`audio=ue` 时 adapter 生成 ambient/impact WAV，bridge 在编辑器中导入
  `/Game/AgentViewer/Audio` 并在 PIE 按 `project.audio.events`（默认环境 0s + 撞击 1s）调用
  `play_sound_2d`；`audio=tone` 仍是 ffmpeg 合成音轨。
- 物理材质：`physics.friction / restitution` 写入动态物体；bridge 尝试复制引擎 PhysicalMaterial
  并设置 override（API 不可用会写入 warning）。
- 摆锤模板：Anchor 静态锚点 + 动态球，经 PhysicsConstraintActor 连接；约束在编辑器中创建并带标签，
  PIE 世界就绪后在 PIE 世界内重新调用 SetConstrainedComponents 绑定该世界的组件并应用线性锁定/角限位，
  实测形成摆动（180 帧 / 6 秒，球未落地，帧间位置变化）。
- Movie Render Queue：已启用 MovieRenderPipeline/SequencerScripting 插件，新增 `mode=mrq`
  （LevelSequence + Camera Cut（spawnable 相机）+ MoviePipelineQueue + PIE Executor + PNG 序列）。
  右侧可勾选“MRQ 离线渲染”并设置时长；MRQ 固定相机、无音频/水印（水印在编码阶段仍可加），
  MRQ 无帧产出时自动回退 PIE 固定步长录制并给出 W_UE_MRQ_FALLBACK。

**重新生成与任务进度**：`/api/jobs` + `/api/job?id=` 后台任务接口轮询进度（生成场景 → UE 模拟录制），
页面按钮会持续显示已等待秒数并自动更新，无需刷新页面；失败时保留上一次成功视频并在预览区显示失败原因。
`/api/latest?video=1` 返回最近一次带视频的报告。UE 超时默认提升到 900 秒（冷启动着色器/DDC 编译可能很慢），
可用 `AGENTVIEWER_UE_TIMEOUT` 覆盖；超时等失败也会写入 `report.json`。

第一阶段（本目录）交付一个**无第三方依赖、可本地运行**的闭环：
AI/人编辑节点图 → 静态校验 → 确定性执行 → 断言报告 → 导出 UE Python 场景脚本。

第二阶段已接通**真实引擎闭环**：同一份 IR 在无头 UnrealEditor-Cmd 里应用场景、
执行图、跑断言，返回与 mock 同构的报告（UE 5.4.4 实测通过）。

**游戏模拟（play 模式）**：PIE 里跑真实重力/物理，0.4 s 与 2.2 s 各截一张图，
并用 `assert_motion` 断言动态物体位移——对应“斜坡 + 重力 + 2 秒后截图验证球体滚动”。

> 设计原则：**IR 是唯一事实源**。不要“先让 AI 写代码再反解成图”（有损、不可逆），
> 而是让 AI 写节点图 IR，代码/场景/报告都由 IR 派生。

## 快速开始

```powershell
cd E:\zh\apps\dsh\agentViewer
python server.py --port 8777 --open
```

浏览器打开 <http://127.0.0.1:8777/>。默认加载 `demo-play` 示例。

无需安装任何 Python/JS 依赖：后端只用标准库，前端是原生 JS + SVG。

### 环境检查与配置

```powershell
python tools/preflight.py            # 检查 Python / UE / ffmpeg / LLM / Pillow / 目录
python tools/preflight.py --json
python tools/preflight.py --require-ue --require-ffmpeg
```

- 环境变量：复制 `.env.example` 为 `.env`（已 gitignore）；`agentviewer/env.py` 会读取 `.env`，
  但不会覆盖已存在的同名系统环境变量。
- 常用变量：`AGENTVIEWER_UE_ENGINE`、`AGENTVIEWER_UE_PROJECT`、`AGENTVIEWER_UE_TIMEOUT`、
  `AGENTVIEWER_FFMPEG`、`AGENTVIEWER_LLM_API_KEY`、`AGENTVIEWER_LLM_BASE_URL`、
  `AGENTVIEWER_LLM_MODEL`、`AGENTVIEWER_OLLAMA_MODEL`、`AGENTVIEWER_KEEP_RUNS`。
  持久化应用驱动相关：`AGENTVIEWER_UE_BRIDGE_PORT`、`AGENTVIEWER_UE_BRIDGE_URL`、
  `AGENTVIEWER_UE_BRIDGE_TOKEN`、`AGENTVIEWER_APPS_CONFIG`、`AGENTVIEWER_CAPCUT_BRIDGE_URL`。
- CI：`.github/workflows/ci.yml` 在 windows-latest 跑 Python 单测、compileall、
  `node --check web/app.js` 与 `python tools/preflight.py`（无 UE/ffmpeg 时只告警）。

### 项目版本、任务取消与旧运行清理

- 项目 `meta.version` / `meta.updatedAt` 每次保存/模板生成/LLM 生成递增；
  页面顶栏显示 `ID: xxx · v3`。
- 保存/应用修改会带 `baseVersion`；若服务端已被模板生成或另一页面更新，返回
  `409 E_PROJECT_CONFLICT`，页面会提示重新加载，避免旧页面静默覆盖新模板 IR。
  顶栏“重载”按钮可手动拉取服务端最新项目。
- 运行参数（fps、画幅、灯光、水印、音频、WebM、MRQ、时长、后处理）写入
  `project.renderSettings`，重新加载项目时恢复到界面。
- 支持深链接：`http://127.0.0.1:8777/?project=<projectId>` 直接打开指定项目（便于录屏/演示/分享）。
- 运行中可点“取消当前任务”：终止 UE 子进程树；生成阶段取消则跳过 UE 启动。
- 旧运行目录默认每个项目保留最近 8 次（`AGENTVIEWER_KEEP_RUNS`），任务结束后自动清理；
  作品库底部“清理旧运行”可手动触发并显示释放空间。已发布作品快照不受影响。

## 30 秒演示

1. 左侧节点库点击任意节点，画布中央会出现该节点；拖动节点、从引脚拖出连线。
2. 点 **校验**：错误/警告显示在底部“诊断”；类型不匹配、exec 环、悬空连线都会被拦住。
3. 点 **运行**：默认 `mock` 后端秒级返回；把“后端”切到 **UE**，模式选 `play` 走 PIE
   游戏模拟（约 15–20 s），`edit` 只做场景截图（见 [docs/UE-ADAPTER.md](docs/UE-ADAPTER.md)）。
4. 点 **导出 UE**：生成 `projects/export/<id>/apply_scene.py`（在 UE 编辑器里 `py` 执行）
   与 `manifest.json`（蓝图/C++ 物化的输入）。
5. 点 **导出 USD**：生成 `projects/export/<id>/usd/scene.usda` + 清单（场景中枢交换格式）。
6. 点 **保存**：写回 `projects/<id>.json`；Ctrl+S 同效。

> **可视化闭环**：后端 `UE` + 模式 `play` 运行，会在 PIE 里真实模拟，
> 把 11 帧 1280×720 序列写进 run 目录并显示在“场景 / 导出”；
> `demo-play` 用 `assert_motion` 断言球体 2 秒内位移（实测 318.6 units）。

> **帧序列回放**：play 模式额外录制 11 帧（`frames/frame_000.png…`），
> UI 里可直接播放/拖动进度；`demo-showcase` 带 `assert_visual`，
> 首次运行创建视觉基线，之后按“变化像素比例”回归。

> **分享视频**：装了 ffmpeg 时，play 模式额外合成 `playback.mp4` 与 `playback.gif`
> （MP4 30 fps，分辨率随画质档位；GIF 480 宽/15 fps），UI 可直接播放/下载；
> 没有 ffmpeg 只给 `W_UE_VIDEO` 警告，不影响断言。

> **画质**：工具栏“画质”可选 `high`（1280×720、ScreenPercentage 100、TSR、Lumen/VSM 开启）、
> `balanced`（960×540）、`draft`（640×360、低画质、无 AA，最快）。默认 `high`。

## 目录

```
agentViewer/
  server.py               本地 HTTP 服务（标准库）
  agentviewer/            框架核心（IR / 校验 / 执行 / 导出）
    execution.py          唯一执行语义（mock 与 UE 共用）
    backends/mock.py      记录型运行时（CI 与 agent 反馈用）
    backends/ue_adapter.py UE 进程管理
    backends/ue/bridge.py 引擎内桥
    ue_export.py          UE Python 场景脚本 + 行为清单
    usd_export.py         USDA 场景导出
  registry/
    nodes.json            节点类型注册表（加节点不改代码）
    capabilities.json     后端能力矩阵
  ir/examples/            示例项目
  web/                    图编辑器（原生 JS）
  tests/                  单元测试（40 项 + 1 项可选引擎冒烟）
  docs/                   架构、IR、能力矩阵、适配器协议、路线图
  projects/               运行时项目与导出产物（自动生成）
```

## 运行测试

```powershell
python -m unittest discover -s tests -v
$env:AGENTVIEWER_UE_SMOKE="1"; python -m unittest tests.test_ue_smoke -v   # 可选，约 2 分钟
```

## 当前边界（诚实清单）

- **蓝图物化未做**：UE 侧能应用场景并执行图，但**不生成 Blueprint 资产**；C++/蓝图
  codegen 是下一项。
- **play 模式无 Pawn/输入**：`editor_play_simulate()` 只验证物理与画面，玩法输入需另补。
- **阴影条带**：默认几何 + 低阴影质量下斜坡/大平面周围可能有伪影，属画质调优，不影响断言。
- **视频预览**：在右侧“视频预览”舞台播放（支持 Range 拖动）；节点图不内嵌播放器。
- **渲染路径**：默认 PIE 固定时间步长录制；可选 MRQ 离线渲染（固定相机、无 UE 音频；失败自动回退 PIE）。
- **USD 只导出不导入**：USDA 已能生成（内建几何、点云引用、物理 API），回读与校验待做。
- **点云/网格**：`scene.prims[].kind` 已预留 `points`/`pointcloud`/`mesh`，
  几何数据走外部资产引用，不在 JSON 里内嵌；几何处理管线见 `docs/ARCHITECTURE.md`。
- **环境依赖**：当前验证过 Windows + UE 5.4（默认 `E:\EpicUE\UE\UE_5.4`）、Python 3.12、ffmpeg
  （Shotcut 内置可用）；其他平台/引擎版本需回归验证。LLM 优先 `AGENTVIEWER_LLM_API_KEY`，
  否则自动探测本机 Ollama。
- **分享边界**：作品页与分享包面向本地/离线分享；默认只监听 127.0.0.1，公网访问需另加鉴权/反代。

## 作品与分享（第一步产品化）

- 运行完成后点击“发布作品”，生成不可变 Work 快照：`works/<workId>/` 包含 `manifest.json`、
  `project.json`、`report.json`、`playback.mp4/.webm/.gif`、`poster.png`；manifest 记录描述、模板、
  生成方式、渲染参数、引擎、断言、位移、阶段；重新渲染不会改变已发布作品。
- 分享页 `/s/<workId>`：大播放器（支持 Range 拖动）、下载 MP4/WebM/GIF/封面/分享包、用户需求、
  流程阶段、制作信息、断言结果与位移、来源与发布时间、复制链接。
- 作品库（顶栏“作品库”）：海报卡片、模板/时长/fps/模式/检查摘要；可打开分享页、下载分享包、
  复制链接、打开作品工程、删除。
- 分享包 ZIP：`index.html`（离线可打开）+ `manifest.json` + `project.json` + `report.json` +
  媒体与封面 + `README.txt`。
- 接口：`POST /api/publish`、`GET /api/works`、`GET /api/work`、`GET /api/work-project`、
  `GET /api/work-artifact`、`GET /api/work/share`、`DELETE /api/work`。

## 抖音分享包（一键发布）

- 右侧舞台“抖音分享包”按钮或 `POST /api/jobs {kind:"douyin", ...}`：
  1. 自动渲染/复用 1080×1920 9:16 竖屏视频（PIE 或 MRQ，按当前 quality/fps/时长）；
  2. 发布不可变作品快照；
  3. 生成 `video_douyin.mp4`（9:16 + 标题/需求字幕 + 2.5s 片尾卡）、
     `cover.png`、`copy.md`（3 个标题、正文、话题、口播稿）、`README.txt`、`project.json`、
     `douyin_share.zip`，并附作品页 `/s/<workId>` 链接。
- 作品库卡片出现“抖音包”下载；作品 manifest 记录 `douyin` 信息；分享页在线版也提供抖音分享包下载。
- 接口：`GET /api/douyin/artifact?id=<workId>&file=video_douyin.mp4|cover.png|copy.md|douyin_share.zip`
  （视频/封面支持 Range）。
- 依赖：ffmpeg（必需）+ Pillow（排版必需）；成片默认无音轨，上传抖音后添加 BGM/配音。
- 可设置 `AGENTVIEWER_PUBLIC_URL`（或请求里的 `baseUrl`）作为作品页链接前缀，
  默认 `http://127.0.0.1:8777`。

## DSH Agent + 持久化应用驱动（产品化架构）

当前架构把“理解/编排、场景 IR、应用执行”拆成三层：

```text
DSH Agent（模型 + tools + 会话/审批）
    │  agentviewer_* 工具（dsh-plugin/agentviewer-apps）
    ▼
agentViewer 服务（场景 IR / 项目 / 作品分享 / 应用驱动）
    │  GET /api/apps + /api/apps/<id>/state|invoke|apply_scene
    ▼
持久化应用驱动（UE Editor 插件 / 未来的剪映等）
    │  agentViewer 协议：/health /capabilities /state /invoke
    ▼
当前打开的 UE 关卡（AV_ 前缀 Actor）→ 场景编辑/状态/保存
```

- **UE 持久化插件**：`ue_plugin/AgentViewerUE`（Python/Content 编辑器插件）。
  安装：`python tools/install_ue_plugin.py --project <你的.uproject>`，打开 UE 后
  自动监听 `http://127.0.0.1:8765`；支持 `scene.apply`、`scene.clear`、
  `actor.spawn/set_transform/set_material/set_physics/delete`、`world.save`。
  只操作 `AV_` 前缀 Actor，不会删除用户自己的 Actor；场景写入使用编辑器事务，支持 Ctrl+Z。
  `render.start/render.status` 在已打开编辑器内运行 PIE/MRQ（调用现有 bridge.py），
  不再为渲染启动新 UE 进程；渲染前后会临时清理并恢复 `AV_` 场景。持久化桥离线时自动回退批量渲染。
- **原生 C++ Editor 模块形态**：`ue_plugin_native/AgentViewerUE` 提供可选 C++ 模块
  overlay（`--native` 安装）：`PostEngineInit` 时由 `FAgentViewerUEModule` 启动同一个
  Python bridge，具备明确模块生命周期；需要 UE C++ 构建环境，构建项目的 Editor Target 即可。
  Python/Content 形态仍是蓝图工程/快速安装的默认形态，两种形态共享协议与全部功能。
- **MRQ 临时资产隔离/清理**：持久化 MRQ 使用独立的 `AVMRQ_<runId>` 临时地图和
  `AVSeq_<runId>` 序列；已保存的当前地图在渲染后自动恢复，临时地图/序列自动删除，
  每次 MRQ 启动前还会清理历史遗留的临时资产。未保存（Untitled）地图无法恢复原地图名，
  渲染后会停留在临时地图（场景内容会恢复），建议持久化 MRQ 前先保存地图。
- **UE 自动化冒烟**：`tools/ue_persistent_smoke.py` 会安装插件、启动无头 UE 与 agentViewer
  测试服务，验证场景约束/灯光/绳、PIE/MRQ 持久化渲染、无额外 UE 进程、MRQ 地图/资产清理、
  渲染中取消，并清理所有进程与测试项目。`workflow_dispatch` 工作流
  `.github/workflows/ue-smoke.yml` 需要带 `self-hosted, windows, unreal` 标签且安装 UE 5.4 的
  runner（设置仓库变量 `AGENTVIEWER_UE_ENGINE`）。本地执行：
  `python tools/ue_persistent_smoke.py --ue-engine <UE根目录>`。
- **通用驱动协议**：`GET /health`、`GET /capabilities`、`GET /state`、
  `POST /invoke {action, arguments}`；`apps.example.json` 可配置 UE、剪映等应用，
  `AGENTVIEWER_APPS_CONFIG` 指向实际配置文件。剪映/CapCut 目前是预留驱动，
  未来实现相同协议即可切换，不需要改 DSH 工具或场景 IR。
- **DSH 插件**：`dsh-plugin/agentviewer-apps`，Host bundle 注册 14 个工具：
  `agentviewer_apps`、`agentviewer_generate_scene`、`agentviewer_get_project`、
  `agentviewer_save_project`、`agentviewer_apply_scene`、`agentviewer_app_state`、
  `agentviewer_app_invoke`、`agentviewer_render`、`agentviewer_job`、
  `agentviewer_publish`、`agentviewer_douyin`、`agentviewer_works`、
  `agentviewer_project_history`、`agentviewer_restore_project`。
  DSH Agent 负责意图理解与编排；场景生成默认 `planner=rules`（或模板），
  避免重复调用第二个 LLM。
- **审批与回滚**：DSH 插件对保存/应用场景/恢复项目/渲染/抖音/危险 `app_invoke` 返回
  `ask`（DSH 原生审批）；项目每次覆盖前自动备份最近 20 版（`projects/.history`），可列表/恢复；
  UE 场景操作包在 `ScopedEditorTransaction` 中可撤销。`requireApproval:false` 可关闭审批。
- 安装 bundle：DSH 插件管理器（Plugins > Add plugin）选择
  `dsh-plugin/agentviewer-apps` 目录；或使用 `plugin_manager install_bundle`。
  安装后在新会话里工具可用。
- **当前边界**：UE 桥渲染使用现有 `bridge.py` 的 PIE/MRQ 路径，持久化桥离线时仍会回退到
  批量启动 UE；剪映/CapCut 仍为协议预留，未实现实际剪映桥。

## 文档

- [架构总览](docs/ARCHITECTURE.md)
- [当前状态与后续路线](docs/STATUS.md)
- [应用驱动协议 / 扩展新应用](docs/APP-DRIVER.md)
- [变更记录](CHANGELOG.md)
- [IR 规范](docs/IR-SPEC.md)
- [能力矩阵](docs/CAPABILITIES.md)
- [适配器协议（产品级接口预留）](docs/ADAPTER-PROTOCOL.md)
- [路线图](docs/ROADMAP.md)
