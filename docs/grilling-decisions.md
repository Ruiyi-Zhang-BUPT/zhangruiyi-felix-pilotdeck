# 设计树自答（grill-with-docs，lead 代决）

用户 2026-12-26 追加「再加一个本地重构项目 pilotdeck，命名为 zhangruiyi-felix-pilotdeck」。
沿用 deerflow/chatdev 的同一套技能流程与验收规格。

| # | 问题 | 决定 |
|---|---|---|
| Q1 | 上游与边界？ | `repos/PilotDeck` @10091d0 只读；本机 3001 只读调用；不改 App/profile（ADR-0001）。 |
| Q2 | 对外暴露哪些能力？ | MCP `pilotdeck.skills.list`；A2A `pilotdeck.skill.brief`（ADR-0002）。 |
| Q3 | 数据分级？ | 技能元数据 `internal`；可选合成 `contact_phone` 检测为 `sensitive_personal` 并脱敏。 |
| Q4 | live 能否真正读取？ | 有 `PILOTDECK_TOKEN` 时 `/health` + `/api/skills/list` 实测；无令牌则只健康并标 degraded（ADR-0003）。 |
| Q5 | 令牌安全？ | 只从环境变量读取，不写文件、不进证据、不进命令行参数。 |
| Q6 | 与 oracle 如何对齐？ | 共享 `conformance` 导出 cases；`check-trace` / `verify-ledger` 联跑。 |
| Q7 | 是否用 TypeScript 重写核心？ | 否；Python 侧车调用本机 HTTP API，核心逻辑共享 `acps-refactored`。 |
