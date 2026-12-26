# 技能发现能力、用途与数据分级

登记两个能力：MCP `pilotdeck.skills.list`（用途 `skill-discovery`，最高 `sensitive_personal`，
字段 `query`/`limit`/`contact_phone`）与 A2A `pilotdeck.skill.brief`（用途 `skill-discovery`，
最高 `sensitive_personal`，消息数据 `slug`/可选 `contact_phone`）。技能元数据按 `internal` 声明；
合成 `contact_phone` 若出现会被检测为 `sensitive_personal` 并默认脱敏。

修订（2026-12-26，实施中）：初稿把 `max_data_class` 设为 `internal`，但带 phone 的请求会把
有效级别推高到 `sensitive_personal`、触发 `CLASS_EXCEEDS_CAPABILITY`，无法验证默认脱敏；
因此把两个能力上限提升为 `sensitive_personal`，并保留正常元数据的 `internal` 声明。

## 后果

- 同意必须同时覆盖 `internal` 与 `sensitive_personal`（`declared_classes=("internal",)` 经 gateway 扩展传入）以及用途。
- 归一化输出只保留 `slug/name/description/scope`，不把 App 绝对路径与原始 JSON 落盘。
