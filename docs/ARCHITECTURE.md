# 架构总览

## 一句话

agentViewer 是**跨引擎内容创作框架**：语义层负责“想清楚”，执行层负责“在成熟软件里跑”，
验证层负责“证明它对”。UE、Isaac Sim、Web/AR 都只是后端运行时，通过适配器接入。

```
        AI Agent / 人
             │  MCP / HTTP / 手工编辑
             ▼
 ┌────────────────────── 语义层（唯一事实源） ──────────────────────┐
 │ 项目清单：场景IR · 行为IR(节点图) · 动画IR · 测试Spec · 资产引用 │
 │ 类型/契约系统 · 校验器 · 能力矩阵 · 场景编排器 · 报告器          │
 └───────────────┬───────────────────┬───────────────────┬──────────┘
                 ▼                   ▼                   ▼
           UE 适配器            Isaac 适配器           Web/AR 适配器
       (Phase 2: Python桥)    (Phase 3: Kit扩展)     (Phase 4: WebXR)
                 │                   │                   │
          UnrealEditor-Cmd       isaac-sim --headless    浏览器
                 └──────── 编译 → 执行 → 捕获 → 断言 闭环 ────────┘
```

## 三个平面

### 1. 语义层（本阶段已实现）

- **IR 是唯一事实源**：编辑器渲染它、执行器消费它、适配器翻译它。
- **数据模型**：`project` → `scene` + `graphs[]` + `tests[]`，见 [IR-SPEC](IR-SPEC.md)。
- **契约**：节点/引脚类型、接口签名、能力矩阵。任何“不支持”的组合在校验期暴露，
  而不是等到引擎里崩溃。
- **上下文友好**：图是结构化 JSON，Agent 读“摘要 + 诊断”，不必吞整份代码；
  修改是结构化 patch，天然可 diff、可回滚。

### 2. 执行层（mock 与 UE 均已实现）

- **mock 后端**：确定性解释器，无 GPU、无启动开销，用于单元测试、CI、Agent 快速反馈。
- **UE 适配器**：框架进程启动 `UnrealEditor-Cmd -nullrhi`，引擎内桥应用场景、执行图、
  跑断言并回写同构报告；语义与 mock 共用 `agentviewer/execution.py`。
  细节见 [UE-ADAPTER](UE-ADAPTER.md)，协议见 [ADAPTER-PROTOCOL](ADAPTER-PROTOCOL.md)。
- **Isaac Sim（第三阶段）**：Kit 扩展 + USD Stage；物理/机器人语义优先。
- **Web/AR（第四阶段）**：Three.js / WebXR，用于展示与设备无关评审。

### 3. 验证层（本阶段已实现基本闭环）

- 静态校验：格式/版本、节点/引脚、类型、exec 环、数据环、变量、测试结构。
- 执行报告：`ok`、诊断、轨迹、变量、场景动作、断言明细、耗时。
- 第二阶段补：引擎截图（视觉回归）、仿真时钟对齐、跨后端对比报告。

## 场景中枢：USD 与几何

**场景中枢用 USD** 是既定方向（用户已确认）：

- USD 是 Isaac Sim 的原生格式，UE 有 USD Stage 导入；用 USD 避免“每个引擎一套场景格式”。
- 场景 IR 按 USD 概念设计：`prim`（id/name/kind/transform/source/physics）→
  `UsdGeom.Mesh`、`UsdGeom.Points`、`UsdGeom.Xform`、`UsdPhysics`。

### 点云与网格（已预留）

`scene.prims[].kind` 支持 `mesh`、`points`、`pointcloud`、`light`、`camera`、`empty`。

**几何数据不进 JSON**：

```json
{
  "id": "p-scan-a",
  "name": "ScanA",
  "kind": "pointcloud",
  "source": "asset://scans/scanA.e57",
  "transform": { "location": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1] },
  "meta": { "crs": "EPSG:32650", "pointCount": 1200000, "lod": ["scanA_lod0.laz", "scanA_lod1.laz"] }
}
```

- 大资产走外部引用（GLB/FBX/PLY/LAZ/E57/USD），IR 只保存引用、变换与元数据。
- 点云显示路径：USD Points / 3D Tiles / Potree；UE 侧用点云插件或转 Mesh/SDF。
- **几何处理是独立平面（reserved）**：`GeometryOps`（decimate / remesh / collision hull /
  pointcloud→mesh / SDF / 法线修复），适配 Open3D、trimesh、Blender、UE Geometry Script、
  Isaac 的 mesh utils。它不污染场景 IR，只读资产、写新资产并回报引用。

## 契约边界（产品级预留）

| 边界 | 契约 | 稳定性 |
|---|---|---|
| 框架 ↔ 项目 | `agentviewer.project` v1 | 版本化 + 迁移 |
| 框架 ↔ 节点库 | `agentviewer.registry` v1 | 只加不改；破坏性变更升版本 |
| 框架 ↔ 适配器 | 适配器协议（JSONL RPC） | v1 草案，Phase 2 冻结 |
| 框架 ↔ Agent | HTTP API（`/api/*`），未来 MCP 工具 | v1 草案 |
| 框架 ↔ 引擎 | 适配器内部；不进公共契约 | 随引擎版本 |

## 目录职责

- `agentviewer/ir.py`：加载/保存/查找，格式常量。
- `agentviewer/registry.py`：节点与引脚注册表、类型兼容规则。
- `agentviewer/validate.py`：静态校验（引擎无关）。
- `agentviewer/backends/mock.py`：确定性执行。
- `agentviewer/runner.py`：编排 + 断言 + 报告。
- `agentviewer/ue_export.py`：UE 场景脚本与行为清单。
- `server.py`：本地 HTTP 与静态资源（只绑 127.0.0.1）。

## 安全边界

- 服务器**只监听回环地址**；API 可写项目文件，不对公网暴露。
- 执行是**解释 IR**，不 `eval` 用户字符串；UE 脚本由框架生成、可审阅。
- 第二阶段接引擎后：命令白名单、路径沙箱、破坏性操作审批、超时与取消。

## 为什么不用“代码 → 图”反向解析

宏、模板、内联、控制流合并、指针别名……任意代码到节点图是**有损且不可逆**的。
“代码优先”只适合做只读解释视图；可编辑闭环必须图优先。若两者都要：
只读视图不参与编辑，编辑永远回到 IR。
