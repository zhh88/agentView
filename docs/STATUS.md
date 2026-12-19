# agentViewer 当前状态（2026-12）

## 已实现

- 中文描述 → 规则/LLM(Ollama/OpenAI 兼容) → 场景 IR + 节点图 + 流程阶段 + 测试断言；
  球/平面/立方体尺寸归一化、斜面落球几何修正。
- 内置模板：多米诺、堆叠、轨道滑球、摆锤（含支架/锚点/可视绳、固定相机、物理约束）。
- UE 5.4 PIE 固定步长录制与 MRQ 离线渲染；自动回退；MP4/GIF/WebM、水印、音频、9:16。
- 节点图编辑（对象/相机/动作/断言节点、内联参数、执行状态），场景属性编辑、材质/灯光/后处理。
- 项目版本（`meta.version`/`updatedAt`，409 冲突保护）、“重载”按钮、运行参数持久化
  （`renderSettings`）、任务取消、旧运行清理（默认每项目保留最近 8 次）。
- 作品/分享：不可变 Work 快照、`manifest.json`、`/s/<id>` 分享页、分享包 ZIP、作品库、
  媒体 Range 传输、作品工程回载。
- 抖音分享包：一键渲染/复用 9:16 竖屏、发布作品、自动生成成片（标题/需求字幕/片尾卡）、
  封面、发布文案（标题/正文/话题/口播）、作品页链接与 `douyin_share.zip`。
- DSH/持久化应用：`dsh-plugin/agentviewer-apps`（12 个工具，DSH Host bundle）、
  `ue_plugin/AgentViewerUE`（常驻 UE Editor HTTP 桥）、通用 `/api/apps` 驱动层与
  `apps.json` 配置；剪映等应用通过同一协议扩展。
- 工程化：`tools/preflight.py`、`.env.example`、`agentviewer/env.py`、GitHub Actions CI。

## 当前边界

- Windows + UE 5.4 验证；其他平台/UE 版本需回归。
- MRQ 固定相机、无 UE 音频；PIE 支持相机跟随/固定/镜头脚本。
- LLM 输出仍以规则校验+几何归一化兜底；未做 JSON Schema 工具调用与自动修复重试。
- 节点图 `action.verb` 偏语义标签，实际物理主要由 UE 场景与固定物理规则驱动。
- 分享页面向本地/离线；未做账号、公网托管、鉴权与云端渲染队列。
- 浏览器交互无自动化 E2E（接口/UE/单元测试为主）。

## 下一步建议

1. 分享增强：二维码、iframe/oEmbed、作品搜索/标签、版本对比、可选帧序列 ZIP、局域网访问令牌。
2. 生成可靠性：LLM 结构化输出 + 修复重试 + 模型配置 UI；提示词/模型版本写入 manifest（已有 generatorInfo 基础）。
3. 节点编辑体验：撤销/重做、复制粘贴、自动布局；固定相机位置/旋转等属性补全。
4. MRQ 与 PIE 一致性：MRQ 相机跟随/多镜头、音频；MRQ 时长按物理落定估算。
5. UE 资产：清理 MRQ 生成的关卡/Sequence 资产；材质/灯光库；更多模板。
