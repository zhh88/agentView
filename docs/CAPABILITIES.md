# 能力矩阵

## 目的

跨引擎框架最大的风险是**语义差**：UE 的 Chaos、Isaac 的 PhysX、Web 的简化物理
不可能行为一致。能力矩阵把差异变成**可校验的数据**，而不是运行时的意外。

## 文件

`registry/capabilities.json`：

```json
{
  "format": "agentviewer.capabilities",
  "version": 1,
  "backends": {
    "ue": {
      "title": "Unreal Engine 5 Adapter",
      "status": "phase1-export-only",
      "supports": { "scene.spawn_prim": "partial", "flow.print": "none" },
      "notes": "Phase 1 exports scene only."
    }
  }
}
```

## 等级

| 等级 | 含义 |
|---|---|
| `full` | 语义一致，可在该后端作为验收目标 |
| `partial` | 可用但有限制（须在 notes 说明差异）；默认降级为警告 |
| `none` | 不支持；依赖它的测试在后端上不可执行 |
| 缺省 | 视作 `none` |

## 使用方式

- 编辑器与校验器读矩阵，对“当前后端不支持”的节点给出 `W_ADAPTER` 提示。
- 执行器在运行前检查：若测试依赖 `none` 能力，直接拒绝并说明原因（Phase 2 落地）。
- Agent 的工具描述里带上矩阵，避免生成注定不支持的内容。

## 当前状态

| 后端 | 状态 | 说明 |
|---|---|---|
| `mock` | implemented | 全节点解释执行，无渲染 |
| `ue` | phase2-headless | 场景 + 图执行 + 渲染截图 + PIE 物理模拟（5.4.4 实测）；蓝图物化待做 |
| `isaac` | reserved | Phase 3：USD 场景先行，物理算子随后 |
| `web` | reserved | Phase 4：WebXR 展示与 AR 验证 |

## 扩展规则

- 新后端必须声明：`status`、`supports`、`limits`（平台/IR 版本）、`notes`。
- 新节点类型默认 `none`，由适配器显式升级；**默认不支持**是安全默认。
- 矩阵是数据，不是断言；测试报告会记录：某能力在某次运行中是否被覆盖。
