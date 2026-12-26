# PilotDeck 本地重构项目术语表

本上下文是 `zhangruiyi-felix-pilotdeck` 的领域语言；共享协议词（AIC、ACS、同意凭据、数据分级标签等）见程序根 `../GLOSSARY.md`。
**技能**：
PilotDeck 的技能条目（`/api/skills/list` 返回的 builtin/user/project items），带 slug、名称、描述、scope。
_Avoid_: 插件、工具

**技能目录**：
一次 `POST /api/skills/list` 获得的技能清单（builtin/user/project/items）。
_Avoid_: 列表

**技能发现**：
经 MCP 工具 `pilotdeck.skills.list` 查询技能目录的能力。
_Avoid_: 搜索

**技能简介**：
经 A2A 能力 `pilotdeck.skill.brief` 对某个 slug 返回的摘要（名称+描述+scope）。
_Avoid_: 技能说明

**PilotDeck 本地工作台**：
已安装的 PilotDeck App 本地服务（`http://127.0.0.1:3001`），需 `PILOTDECK_TOKEN` 环境变量。
_Avoid_: App、桌面端

**侧车适配层**：
本仓库的 `pilotdeck_acps` 包；只组装 ACPs 信封、调用 ACPs 合规网关、导出证据。
_Avoid_: 适配器、插件

**降级桩**：
无本地服务或令牌时用于确定性验收的 `StubPilotDeck`；证据中必须标 `engine=stub`。
_Avoid_: mock
