# IR 规范 v1

三类文档：`project`、`scene`、`graph`，外加 `tests`。所有文档都带
`format` 与 `version`；不兼容变更必须升 `version` 并在这里登记迁移。

## project

```json
{
  "format": "agentviewer.project",
  "version": 1,
  "meta": { "id": "demo-slope", "name": "Slope Scene Demo", "description": "...", "createdBy": "agent" },
  "scene": { "format": "agentviewer.scene", "version": 1, "upAxis": "Z", "prims": [] },
  "graphs": [ ... ],
  "tests": [ ... ]
}
```

- `meta.id`：`[A-Za-z0-9_-]{1,64}`，同时是磁盘文件名与导出目录名。
- `createdBy`：`agent` / `human`，仅作审计提示，不参与语义。
- 执行后端（mock/ue）由运行时请求指定，不写入 IR；同一 IR 可在不同后端执行。

## scene

```json
{
  "format": "agentviewer.scene",
  "version": 1,
  "upAxis": "Z",
  "prims": [
    {
      "id": "p-ball",
      "name": "Ball",
      "kind": "mesh",
      "source": "engine:/Engine/BasicShapes/Sphere",
      "transform": { "location": [0, 0, 300], "rotation": [0, 0, 0], "scale": [1, 1, 1] },
      "physics": { "body": "dynamic", "mass": 1.0 },
      "meta": { }
    }
  ]
}
```

| 字段 | 规则 |
|---|---|
| `id` / `name` | 必填，项目内唯一 |
| `kind` | `mesh` `points` `pointcloud` `light` `camera` `empty` |
| `source` | `mesh/points/pointcloud` 必填；`engine:` 前缀表示引擎内置资源 |
| `transform.location/rotation/scale` | 各 3 个数字；`rotation` 为 `[pitch, yaw, roll]`。UE 适配器转换为 `unreal.Rotator(roll, pitch, yaw)` |
| `physics` | 可选；`body` 为 `static`/`dynamic`/`kinematic` |
| `meta` | 自由元数据（点云 CRS、点数、LOD 列表等） |

大几何资产只存引用；点云/网格引用外部文件（GLB/FBX/PLY/LAZ/E57/USD），
不把顶点塞进 JSON。

## graph

```json
{
  "id": "graph-scene",
  "name": "Scene Setup",
  "variables": [ { "name": "Health", "type": "float", "default": 100 } ],
  "nodes": [
    { "id": "n-spawn", "type": "scene.spawn_prim", "pos": { "x": 280, "y": 120 }, "args": { "prim": "Ball" } }
  ],
  "edges": [
    { "id": "e1", "from": { "node": "n-start", "pin": "exec" }, "to": { "node": "n-spawn", "pin": "exec" } }
  ]
}
```

- `pos` 只是编辑器布局，**不参与语义**；Agent 不需要为了改行为去算坐标。
- `args` 是节点属性；必填项由注册表声明。
- `variables` 是图级变量；`var.get` / `var.set` 用 `args.name` 引用。

## 节点与引脚契约

注册表 `registry/nodes.json`：

```json
{
  "pins": { "exec": { "kind": "exec" }, "float": { "kind": "data", "type": "float" } },
  "nodes": {
    "scene.spawn_prim": {
      "title": "Spawn Prim", "category": "Scene", "color": "#7a5a2f",
      "inputs":  [ { "name": "exec", "pin": "exec" } ],
      "outputs": [ { "name": "exec", "pin": "exec" }, { "name": "prim", "pin": "prim" } ],
      "properties": [ { "name": "prim", "type": "string", "required": true } ]
    }
  }
}
```

加节点**不需要改框架代码**：编辑器从注册表渲染，执行器按 `type` 分派。

### 类型规则

- `exec` 引脚只连 `exec`；数据引脚只连数据。
- `any` 与任意类型兼容；`int ↔ float` 兼容（`float → int` 产生 `W_NUMERIC_NARROW` 警告）。
- 其余类型不兼容，校验期报 `E_TYPE_MISMATCH`。

### 执行语义

- 入口是 `event.begin_play`；若存在 `event.tick` 再执行一次 `tick`（`delta = 0.016`）。
- exec 链按边顺序执行；`flow.branch` 根据条件选择 `true` / `false` 出口。
- 纯节点（`var.get`、字面量、数学、比较）在读取时惰性求值并缓存。
- exec 环与数据环都在校验期拒绝（`E_EXEC_CYCLE` / `E_DATA_CYCLE`）。
- 运行期上限 10,000 步（`E_RUNTIME`）。

## tests

```json
{
  "id": "t-scene",
  "name": "Ball spawned and moved",
  "steps": [
    { "kind": "assert_var",   "name": "Health", "op": "==", "value": 90 },
    { "kind": "assert_trace", "op": "contains", "value": "ball dropped" },
    { "kind": "assert_scene", "op": "count", "value": 2 }
  ]
}
```

- `op`：`==` `!=` `>` `<` `>=` `<=` `contains` `count`。
- `assert_artifact`：检查执行产物（如 `screenshot`）存在；后端不产物时标记 `skipped`，不算失败。
- `assert_motion`：`{kind, name, min}`，play 模式读取 PIE 中同名动态 Actor 的位移；
  后端不支持模拟时标记 `skipped`。
- `assert_visual`：`{kind, name, baseline, tolerance}`；由适配器在运行后做像素比对，
  基线首次运行自动创建（跳过），之后按超阈值像素比例判定。
- 数值比较带 `1e-6` 容差（为第二阶段的物理/浮点回归留余地）。

## 报告（执行输出）

```json
{
  "ok": true,
  "backend": "mock",
  "seed": 1,
  "durationMs": 1.2,
  "diagnostics": [],
  "trace": [ { "step": 1, "graph": "g", "node": "n", "type": "event.begin_play", "message": "BeginPlay" } ],
  "variables": { "Health": 90 },
  "sceneActions": [ { "op": "spawn", "prim": "Ball", "location": [0, 0, 300] } ],
  "checks": [ { "test": "t", "kind": "assert_var", "op": "==", "passed": true, "detail": "..." } ],
  "adapterNotes": []
}
```

## 版本与迁移策略

1. 加字段（可选、有默认值）→ 不升版本。
2. 改语义/改必填/删字段 → 升 `version`，在 `docs/IR-SPEC.md` 记录迁移规则，
   `server.py` 与适配器协商版本。
3. 未知 `format` / 更高 `version` → 拒绝加载并给出明确诊断，不猜测。
