# PilotDeck ACPs-R demo 摘要

- 生成时间（固定时钟）：`2026-12-26T12:00:00Z`
- 版本：`0.1.0` · 引擎：`stub`（StubPilotDeck 合成数据）
- 场景：技能目录允许（合成手机号脱敏）、无同意拒绝、技能简介允许、撤销同意拒绝

## 结果

| 路径 | trace_id | 绑定 | 能力 | 决定 | 理由码 | 义务 | 转发载荷 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| skills-list-allow | `demo-pilotdeck-list-allow` | mcp | `pilotdeck.skills.list` | allow | — | AUDIT, RETENTION, MASK | 已脱敏（合成手机号 → 掩码）后转发 |
| skills-list-consent-missing | `demo-pilotdeck-list-deny` | mcp | `pilotdeck.skills.list` | deny | CONSENT_MISSING | — | 不转发（下游未调用） |
| skill-brief-allow | `demo-pilotdeck-brief-allow` | a2a | `pilotdeck.skill.brief` | allow | — | AUDIT, RETENTION, MASK | 已脱敏（合成手机号 → 掩码）后转发 |
| skills-list-consent-revoked | `demo-pilotdeck-list-revoked-deny` | mcp | `pilotdeck.skills.list` | deny | CONSENT_REVOKED | — | 不转发（下游未调用） |

## 计数

- 用例 4 条：允许 2，拒绝 2，脱敏 2 次。
- 理由码：CONSENT_MISSING ×1, CONSENT_REVOKED ×1。
- 审计账本：4 条记录，verify=true（first_bad_seq=None）。
- 一致性用例：`conformance-cases.json`（4 条，schema `acps-r-conformance/v0.1`），供独立测试神谕的 `check-trace` 复核。

## 证据文件

- `audit-ledger.jsonl` — SM3 哈希链账本（只含摘要/分级/决定）。
- `trace.json` — 各 trace_id 对应的账本事件。
- `conformance-cases.json` — 一致性用例（输入快照 + observed）。
- `report.json` — 机器可读的计数、理由码与决定。
- `summary.md` — 本摘要。

## 复跑与独立复核

```bash
scripts/verify.sh   # pytest → demo → 独立测试神谕 check-trace → 独立测试神谕 verify-ledger
```

## 边界

- 全部数据为合成数据（含合成手机号），不是真实用户信息，也不是本机 PilotDeck 真实技能目录的复制。
- 下游为进程内 StubPilotDeck 桩（engine=stub），不访问外网、不调用本机 PilotDeck 服务；不是真实 Agent 调用。
- 本 demo 为演示级参考实现，非生产系统，非合规认证（不构成合规认证）；未验证真实 Agent、真实 A2A HTTP/SSE 或真实 LLM。
- conformance-cases.json 为独立测试神谕复核保留合成请求快照（含合成手机号），其余证据文件不含原始手机号。
- 审计账本只写摘要/分级/决定，不含原始载荷；本地 SM3 哈希链无法独自发现整链重写或尾部截断。
- live-smoke 仅只读探测 GET /health 与 POST /api/skills/list；只允许 loopback 的 http base_url 且不跟随重定向；令牌只从环境变量 PILOTDECK_TOKEN 读取，不写入任何输出。
- A2A skill 的输入字段未做 schema 白名单（v0.1 共享核心限制：input_fields=None，仅 MCP 工具字段受 FIELD_NOT_REGISTERED 校验）；brief handler 只读取 parts[0].data.slug。
