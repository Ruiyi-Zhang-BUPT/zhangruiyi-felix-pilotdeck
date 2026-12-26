# zhangruiyi-felix-pilotdeck · ACPs-R 集成 spec

来源：`docs/project-charter.md`、`docs/grilling-decisions.md`、程序级
`docs/architecture/acps-refactored.md`；术语见本仓库 `GLOSSARY.md` 与程序根 `GLOSSARY.md`。

## Problem Statement

PilotDeck 的本机技能目录是本地工作台的重要能力面，但对外提供「技能发现」时没有统一的
同意、目的、分级、脱敏与审计门禁：查询可能带出内部元数据，调用方可能夹带联系方式，
也缺少「谁查了什么」的可核验记录。需要在不动 `repos/PilotDeck`、不重启 App 的前提下，
把技能目录/简介接到 ACPs 合规网关后面。

## Solution

`pilotdeck_acps` 侧车：
- 用共享 `ACPsGateway` 登记 MCP `pilotdeck.skills.list` 与 A2A `pilotdeck.skill.brief`；
- `PilotDeckACPS.list_skills(actor, consent_id, query="", limit=10, contact_phone=None)`
  走 MCP 路径；`brief(actor, slug, consent_id, contact_phone=None)` 走 A2A 路径；
- `HttpPilotDeck` 只读调用本机 `GET /health` 与 `POST /api/skills/list`（token 从
  `PILOTDECK_TOKEN` 环境变量读）；`StubPilotDeck` 提供确定性验收数据；
- demo / live-smoke CLI 与证据（report、ledger、conformance cases、summary）。

## User Stories

1. 作为平台工程师，我要登记后发现 `pilotdeck.skills.list`（mcp）与 `pilotdeck.skill.brief`（a2a）。
2. 作为调用方，我要在有效同意下查询技能目录并得到精简结果（slug/name/description/scope）。
3. 作为调用方，我要在有效同意下用 slug 取回安全简介。
4. 作为数据保护官，我要查询中夹带的合成 `contact_phone` 在到达上游前被脱敏。
5. 作为数据保护官，我要无同意被拒（`CONSENT_MISSING`）且上游未被调用。
6. 作为数据保护官，我要未登记 actor 被拒（`ACTOR_NOT_ACTIVE`）、撤销同意被拒（`CONSENT_REVOKED`）。
7. 作为数据保护官，我要声明 `internal` 而同意不含 internal 时被拒（`CONSENT_CLASS_MISMATCH`）。
8. 作为数据保护官，我要字段白名单 `query`/`limit`/`contact_phone` 之外字段被拒（`FIELD_NOT_REGISTERED`）。
9. 作为审计员，我要允许/拒绝均写 `interaction.decision`，哈希链 verify 通过、trace 可查、无原手机号。
10. 作为测试者，我要 conformance cases 能被独立 oracle 的 `check-trace` 验证。
11. 作为运维，我要 live-smoke 未设 `PILOTDECK_TOKEN` 时只做 `/health` 并标 `degraded:true`；
    有令牌时同时记录 `/api/skills/list` 的 HTTP 状态与条数，绝不记录令牌。
12. 作为评审者，我要 demo 输出 report.json、summary.md、ledger 与 cases。
13. 作为平台工程师，我要同一同意覆盖两个能力；`declared_classes=("internal",)` 生效。
14. 作为安全评审者，我要拒绝路径不调用 `PilotDeckUpstream.list_skills` 与 A2A stub。

## Implementation Decisions

- 包 `pilotdeck_acps`：`upstream.py`、`adapter.py`、`cli.py`。
- 常量：agent AIC `1.2.156.3088.1.1.34C2.478BE1.3GF548.0JTR`；operator AIC
  `1.2.156.3088.1.1.34C2.478BDF.3GF600.1BZJ`；purpose `skill-discovery`。
- MCP tool：`{"name":"pilotdeck.skills.list","description":...,"inputSchema":{"type":"object","properties":{"query":{"type":"string"},"limit":{"type":"integer"},"contact_phone":{"type":"string"}}}}`。
- A2A skill：`{"id":"pilotdeck.skill.brief","name":"PilotDeck 技能简介","description":...}`。
- Message data：`{"slug": str, "contact_phone": str|None}`；
  `message = {"messageId": uuid4().hex, "role":"ROLE_USER","parts":[{"data": data}]}`。
- 归一化目录：`{"count": int, "items":[{"slug","name","description","scope"}], "engine":"stub"|"live"}`；
  上游原始响应中的绝对路径、mtime、raw 字段一律不进入输出/证据。
- `StubPilotDeck`：`health()` → `{"status":"ok","engine":"stub"}`；`list_skills(query="", limit=20)` →
  固定 5 个合成技能（如 `audio-transcription`、`code-review`、`data-analysis`、`document-writer`、`test-runner`），
  支持 query 子串过滤与 limit。记录 calls。
- `HttpPilotDeck(base_url="http://127.0.0.1:3001", timeout=10)`：`base_url` 只允许 http 的
  loopback（`127.0.0.1` / `localhost` / `::1`，端口任意），拒绝 userinfo/query/fragment，
  不跟随 3xx 重定向、不走环境代理；令牌只从环境变量 `PILOTDECK_TOKEN` 读取（没有构造参数）；
  `health()` GET `/health`；`list_skills(query="", limit=20)` POST
  `/api/skills/list`，body `{"query": query, "limit": limit}`，`Authorization: Bearer <token>`（有则加）。
  从响应 `items` 或 `builtin` 中归一化；HTTP/网络错误抛 `PilotDeckUnavailable`。
- 共享归一化 `upstream.public_skill(raw, default_scope="")`：四字段白名单，`name` 缺失回退
  `slug`、`scope` 缺失回退 `default_scope`（默认空串）；upstream/adapter/cli 三处共用。
- `PilotDeckACPS(gateway, upstream)`：`register()` 登记能力；`list_skills(...)` → `invoke_mcp_tool`；
  `brief(...)` → `invoke_a2a_skill`；两者传 `declared_classes=("internal",)`。两个能力的 `max_data_class` 均为 `DataClass.SENSITIVE_PERSONAL`（2026-12-26 实施中发现：若设 internal，带合成 contact_phone 会 CLASS_EXCEEDS_CAPABILITY，无法验证默认脱敏；故提升上限并仍声明 normal 数据级别为 internal）。
  A2A handler 调 `upstream.list_skills(query=slug, limit=50)` 找精确 slug，找不到返回与命中同形的
  A2A Message：`{"kind":"message","messageId":uuid4().hex,"role":"ROLE_AGENT","parts":[{"data":{"found":False,"slug":slug}}]}`；
  命中为 `{"found":True,"skill":{slug,name,description,scope}}`。MCP `limit` 的 inputSchema 描述默认
  与公开 `PilotDeckACPS.list_skills(limit=10)` 对齐（10）。
- 同意：`ConsentGrant(consent_id="consent-pilotdeck-001", subject="operator", grantee=OPERATOR_AIC,
  capability_ids=("pilotdeck.skills.list","pilotdeck.skill.brief"), purposes=("skill-discovery",),
  data_classes=(INTERNAL, SENSITIVE_PERSONAL), allow_raw=False, expires_at="2027-12-31T23:59:59Z")`。
- 固定 demo 时钟 `datetime(2026,12,26,12,0,tzinfo=timezone.utc)`。
- CLI `demo --out DIR` 输出同前；`live-smoke --base-url http://127.0.0.1:3001 --out FILE`：
  无 `PILOTDECK_TOKEN` → `{"degraded": true, "health": {"status","http_status","engine"}, "skills": null}`；
  有 → `{"degraded": false, "health": {"status","http_status","engine"}, "skills": {"http_status":200,"count":n,"sample":[...]}}`；
  结果里绝不出现 token 字符串。

## Testing Decisions

- 公共接口：`PilotDeckACPS.register()/list_skills()/brief()`、`StubPilotDeck`、`HttpPilotDeck.health`
  （可用 localhost stub server 或只测 URL 构造；不依赖真实 3001）。
- 必测：能力发现；正向列出与简介（含脱敏 phone 到达 stub 为掩码）；无同意拒绝且 stub 未调用；
  未登记 actor；撤销；declared internal 门槛；字段越界；审计 verify/trace；conformance 导出；
  归一化结果不含路径/mtime。
- 不测私有方法；不访问外网；live 只脚本（令牌从环境变量）。

## Out of Scope

- 修改 PilotDeck 源码/App/profile；真实 A2A HTTP/SSE、mTLS、CAI；写回技能；真实 LLM。
- 解析 skill 正文（SKILL.md）；仅元数据与简介。

## Further Notes

- 基线：`repos/PilotDeck` @ `10091d0` 干净；3001 `/health` 200（来自已安装 App，不是源码 dev server）；
  `/api/skills/list` 用本机 token 实测 200（21 个 builtin）。
- 共享核心边界见 `../docs/architecture/acps-refactored.md` §8。
