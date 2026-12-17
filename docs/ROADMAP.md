# 路线图

## Phase 1（当前，已完成）

**目标**：单后端（mock）闭环，验证“图 → 校验 → 执行 → 断言 → 导出”这条路。

- [x] 项目/场景/节点图/测试 IR v1
- [x] 节点注册表与类型规则（加节点不改代码）
- [x] 静态校验：未知节点、引脚、类型、exec 环、数据环、必填属性、测试结构
- [x] mock 后端：确定性执行、轨迹、场景动作、断言、报告
- [x] Web 编辑器：节点/连线编辑、检查器、诊断/轨迹/结果面板
- [x] UE 场景导出：Python 脚本 + 行为清单（Phase 2 输入）
- [x] 11 项单元测试；HTTP API 冒烟通过

**验收**：`python -m unittest discover -s tests -v` 全绿；`demo-slope` 在 UI 里
运行 PASS；导出脚本 `ast.parse` 通过。

## Phase 2（UE 回环 + USD 起步）

**目标**：真实引擎里“跑起来、看得见、断言得住”。

- [x] `backends/ue/`：进程内 Python 桥 + `UnrealEditor-Cmd -nullrhi`
- [x] 执行语义单源：`execution.py` 同时服务 mock 与 UE 桥
- [x] `scenario.run`：IR → UE 场景执行 → 同构报告（UE 5.4.4 实测通过）
- [x] 文件式适配器协议 v0：request.json / report.json / 产物目录
- [ ] 适配器协议 v1 冻结（stdio JSONL、幂等、取消）
- [ ] 行为图的第一个物化目标：**C++ 模块代码**（`graph.compile` → `cpp`）
- [x] 场景 IR → USDA 导出（内建几何 + 点云引用 + 物理 API）
- [ ] USD 导入 / 回读校验（`scene.apply` 前置）
- [x] 能力矩阵驱动：UE 节点支持状态已更新为 phase2
- [x] 可视化截图：SceneCapture2D + RGBA8 RenderTarget 同步导出 PNG，UI 展示
- [x] **PIE 游戏模拟（play 模式）**：重力/物理真实运行，0.4 s / 2.2 s 双截图，
      `assert_motion` 位移断言（UE 5.4.4 实测：318.6 units）
- [x] **帧序列录制**：PIE 内 SceneCapture2D 同步导出 11 帧，UI 回放
- [x] **视觉回归**：baseline 自动创建 + 像素 diff（超阈值像素比例）+ 差异图
- [x] **分享视频**：ffmpeg 合成 MP4/GIF（ffmpeg 可选，缺失降级为警告）

**验收**：同一份 `demo-slope` 在 mock 与 UE 上执行，报告同构；UE 侧截图成功；
不支持节点给出明确诊断且不崩溃。

> 现状：mock/UE 报告同构已验证；截图在 `-nullrhi` 下不可用，推迟到带渲染 runner。

## Phase 3（Isaac Sim + 几何管线）

- [ ] Isaac 适配器：USD Stage + `omni.isaac` Python；headless 模式
- [ ] `PhysicsOps`：刚体/关节/重力/步进；能力矩阵标注与 UE 的差异
- [ ] **GeometryOps（点云/网格）**：decimate、remesh、碰撞壳、点云→网格、SDF
      （Open3D / trimesh / Blender / UE Geometry Script 适配）
- [ ] 点云 prim：外部引用 + LOD + CRS 元数据；显示走 USD Points / 3D Tiles
- [ ] 跨后端对比报告（同一场景分别跑 UE 与 Isaac）

**验收**：同一场景在 UE 与 Isaac 各自通过各自的能力子集测试；点云场景可加载、
可截图、可断言。

## Phase 4（Web/AR + 产品化）

- [ ] WebXR 适配器：Three.js / A-Frame；AR 放置（model-viewer）
- [ ] AR 测试矩阵：设备无关的展示验证
- [ ] MCP 工具层：`scene.*` / `graph.*` / `test.*` 供 Agent 直接调用
- [ ] 权限与审批：只读默认、写操作审批、路径沙箱
- [ ] CI：IR 校验 + 单测 + 黄金 codegen + 引擎冒烟
- [ ] 多用户与项目存储（Git/对象存储）

**验收**：Agent 通过 MCP 完成“生成场景 → 运行 → 修到通过 → 导出”全流程；
CI 在无 GPU 机器上跑 mock 层，在有 GPU 的 runner 上跑引擎冒烟。

## 明确不做

- **不把任意代码反向解析成可编辑节点图**（有损、不可逆）；只做只读解释视图。
- **不 fork 引擎**：适配器外置，引擎升级不绑死框架。
- **不承诺跨引擎 bit 级一致**：物理/浮点只保证容差内一致。
- **Phase 1 不物化蓝图资产**：UE Python 对任意节点图写入能力有限；
  先做 C++ 代码目标，蓝图物化另行评估。
