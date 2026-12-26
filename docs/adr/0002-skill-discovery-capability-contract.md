# 技能发现能力、用途与数据分级

登记两个能力：MCP `pilotdeck.skills.list`（用途 `skill-discovery`，最高 `internal`，
字段 `query`/`limit`/`contact_phone`）与 A2A `pilotdeck.skill.brief`（用途 `skill-discovery`，
最高 `internal`，消息数据 `slug`/可选 `contact_phone`）。技能元数据按 `internal` 声明；
合成 `contact_phone` 若出现会被检测为 `sensitive_personal` 并默认脱敏。

## 后果

- 同意必须覆盖 `internal`（`declared_classes=("internal",)` 经 gateway 扩展传入）以及用途。
- 归一化输出只保留 `slug/name/description/scope`，不把 App 绝对路径与原始 JSON 落盘。
