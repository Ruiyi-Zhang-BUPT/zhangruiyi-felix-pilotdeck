# 01: 登记 PilotDeck 技能目录与技能简介能力

**What to build:** `pilotdeck_acps` 侧车构造 `ACPsGateway` 并登记 MCP 工具
`pilotdeck.skills.list`（字段 query/limit/contact_phone）与 A2A 技能 `pilotdeck.skill.brief`；
登记后 `discover(purpose="skill-discovery")` 能找到两者；上游 Protocol、`StubPilotDeck` 与
`HttpPilotDeck`（health/list）就位。

**Blocked by:** None (can start immediately)

**Status:** done

- [x] `PilotDeckUpstream` Protocol、`StubPilotDeck`、`HttpPilotDeck` 就位（token 从 env 读）
- [x] `PilotDeckACPS(gateway, upstream).register()` 登记 A2A card 与 MCP tools
- [x] 常量 AIC / capability id / purpose 正确；AIC 校验通过
- [x] 测试断言绑定、用途、级别、字段白名单、`discover` 结果
- [x] 无外网、无真实 3001 依赖（pytest）

## Comments

- 2026-12-26 lead: 实施中发现并裁决：两能力 max_data_class 由 internal 调整为 SENSITIVE_PERSONAL（否则带 contact_phone 的脱敏正向路径必被 CLASS_EXCEEDS_CAPABILITY 拒绝）。charter/spec/ADR-0002 已同步；ticket 01 测试断言随实现调整。

## Comments

- 2026-12-26 lead: 已合并；23 passed；max_data_class 按裁决改为 SENSITIVE_PERSONAL。
