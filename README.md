# zhangruiyi-felix-pilotdeck

[![CI](https://github.com/Ruiyi-Zhang-BUPT/zhangruiyi-felix-pilotdeck/actions/workflows/ci.yml/badge.svg)](https://github.com/Ruiyi-Zhang-BUPT/zhangruiyi-felix-pilotdeck/actions/workflows/ci.yml) [![CodeQL](https://github.com/Ruiyi-Zhang-BUPT/zhangruiyi-felix-pilotdeck/actions/workflows/codeql.yml/badge.svg)](https://github.com/Ruiyi-Zhang-BUPT/zhangruiyi-felix-pilotdeck/actions/workflows/codeql.yml) [![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

PilotDeck 的 ACPs-R v0.1 本地旁路适配项目：**不动 PilotDeck、不重启 App**，把本机
技能目录（MCP `pilotdeck.skills.list`）与技能简介（A2A `pilotdeck.skill.brief`）接到
共享合规网关 `acps_refactored.ACPsGateway` 后面，由核心统一执行同意、目的、分级、
字段白名单、默认脱敏与 SM3 审计。ticket 03 追加可复跑 demo 证据、独立测试神谕
交叉复核与只读 live smoke。

- 立项书：`docs/project-charter.md`
- 设计自答：`docs/grilling-decisions.md`
- spec：`.scratch/acps-integration/spec.md` · tickets：`.scratch/acps-integration/issues/`
- 共享核心：`../acps-refactored`；独立测试神谕：`../zhangruiyi-felix-testtools`
- 程序总纲：`../docs/program-charter.md`

## 目录

```
src/pilotdeck_acps/upstream.py   StubPilotDeck / HttpPilotDeck / PilotDeckUnavailable
src/pilotdeck_acps/adapter.py    PilotDeckACPS：登记两个能力并经网关调用（ticket 01/02）
src/pilotdeck_acps/cli.py        demo / live-smoke 与证据导出（ticket 03）
tests/                           test_registration.py · test_skill_flow.py · test_demo.py
scripts/verify.sh                pytest → demo → 独立测试神谕 check-trace → 独立测试神谕 verify-ledger
evidence/                        真实命令输出（demo 五件、独立测试神谕输出、live smoke、verify 日志）
```

## 快速开始

在仓库根执行（主检出自带 `.venv`；worktree 无 `.venv` 时用主项目的 `.venv/bin/python`，
或直接运行自动寻找解释器的 `scripts/verify.sh`）：

```bash
# 全量测试（pyproject 的 pythonpath=src；80 passed = 既有 56 + 评审修复新增 24）
PYTHONPATH=src .venv/bin/python -m pytest -q

# 固定时钟 + 合成数据 demo（写五份证据到 evidence/demo/）
PYTHONPATH=src .venv/bin/python -m pilotdeck_acps.cli demo --out evidence/demo

# 一键复跑：pytest → demo → 独立测试神谕 check-trace → 独立测试神谕 verify-ledger
scripts/verify.sh
```

`scripts/verify.sh` 自动定位本仓库副本 / 主检出的 `.venv/bin/python` 与
`zhangruiyi-felix-testtools`（含其 `.venv/bin/python`），可用 `ACPS_PILOTDECK_PYTHON`、
`ACPS_TESTTOOLS`、`ACPS_ORACLE_PYTHON` 覆盖。独立测试神谕两条命令始终以
`PYTHONPATH=<testtools>/src` 单独运行，不把生产核心或本仓库 `src` 放进它的 import 路径，
保持独立测试神谕的边界。产物：`evidence/demo/`、`evidence/oracle/check-trace.json`、
`evidence/oracle/verify-ledger.json`、`evidence/verify-output.txt`。

## CLI

入口：`python -m pilotdeck_acps.cli`（`main(argv=None) -> int`）。

### `demo --out DIR`

固定时钟 `datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)`、账本
`DIR/audit-ledger.jsonl`、`ACPsGateway(clock=...)`、`PilotDeckACPS(StubPilotDeck)`；
登记 actor 与唯一同意 `consent-pilotdeck-001`（grantee 为 `OPERATOR_AIC`，覆盖两个能力、
`purposes=("skill-discovery",)`、`data_classes=(internal, sensitive_personal)`、
`allow_raw=False`、`expires_at="2027-12-31T23:59:59Z"`）。四条固定 trace 路径：

| 路径 | trace_id | 结果 |
| --- | --- | --- |
| 技能目录允许（`query="code", limit=2, contact_phone=13800138000`） | `demo-pilotdeck-list-allow` | `allowed`，合成手机号被核心脱敏为 `138****8000` 后才到 upstream |
| 技能目录无同意（同样带合成手机号） | `demo-pilotdeck-list-deny` | `CONSENT_MISSING`，下游未调用 |
| 技能简介允许（`slug="code-review"`, 带合成手机号） | `demo-pilotdeck-brief-allow` | `allowed`，`result["parts"][0]["data"]["found"] is True` |
| 撤销同一同意后再查目录 | `demo-pilotdeck-list-revoked-deny` | `CONSENT_REVOKED`，下游未调用 |

输出五件：`audit-ledger.jsonl`（4 条 SM3 哈希链）、`trace.json`（四个 trace 各自事件）、
`conformance-cases.json`（`acps-r-conformance/v0.1`，4 条，capability 取自已登记
registry、`actor_state="active"`、`consent` 为真实对象或 `None`、`request` 是
`PolicyRequest`、`now=FIXED_NOW`、`observed=observed_from_result(result)`）、
`report.json`、`summary.md`。`report.json` 为
`acps-r-pilotdeck-demo-report/v0.1`：`engine="stub"`、`counts={"cases":4,"allowed":2,
"denied":2,"masked":2}`、`reason_codes={"CONSENT_MISSING":1,"CONSENT_REVOKED":1}`、
`trace_ids`、`ledger_verify={"ok":true,"count":4,"first_bad_seq":null}`、每条路径
（脱敏后的转发载荷与结果）及 `boundaries`。对同一 `DIR` 复跑会先删除旧五件再重建。

### `live-smoke --out FILE [--base-url http://127.0.0.1:3001] [--timeout 10]`

`--base-url` **只允许 loopback**：http 的 `127.0.0.1`、`localhost` 或 `::1`（端口任意）。
非 http、非 loopback、带 userinfo/query/fragment 的 URL 在构造 `HttpPilotDeck` 时被拒；
CLI 打印不含 URL/凭据的错误并以退出码 2 结束（不写输出文件）。

只读探测本机 PilotDeck：先 `GET /health`；**仅当**环境变量 `PILOTDECK_TOKEN` 非空时
再 `POST /api/skills/list`（body `{"query": "", "limit": 3}`，带
`Authorization: Bearer <token>`）。HTTP 请求不跟随 3xx 重定向、不走环境代理。
输出 `acps-r-pilotdeck-live-smoke/v0.1`：`at`、`base_url`（loopback）、`reachable`、
`degraded`、`health` 摘要（只含 `status`、`http_status`、`engine`；不保留
`pid`/`instanceId`/`timestamp`/`startedAt`/`installMode` 等本机标识）、
`skills`（`{"count", "sample":[仅 slug/name/description/scope], "http_status":200}` 或
`null`）、`note`，失败时另含不含令牌的 `error`。无 token → 只做 `/health`，
`reachable=true`、`degraded=true`、`skills=null`；有 token 且目录 200 → `degraded=false`。
`/health` 失败/超时 → `reachable=false`、`degraded=true`、`health=null`、`skills=null`；
退出码：`reachable=true` 为 0（含无令牌的降级成功），不可达为 1。有 token 但目录失败 →
`reachable=true`、`degraded=true`、`skills=null`、`error` 含状态码。

### 令牌处理

- 令牌**唯一来源**是环境变量 `PILOTDECK_TOKEN`（空串视为无）；`HttpPilotDeck` 没有令牌构造参数，
  只把令牌放进 `POST /api/skills/list` 的 `Authorization` 请求头；`/health` 不带鉴权头。
- `HttpPilotDeck` 只接受 loopback 的 http `base_url`（`127.0.0.1` / `localhost` / `::1`），
  拒绝 userinfo、query、fragment 与其他 scheme/host；不跟随重定向、不走环境代理，
  `Authorization` 不会离开本机。非法 `base_url` 的错误消息不回显 URL 或凭据。
- 令牌**不写入任何文件**、不进入返回值/异常消息/终端摘要；live-smoke 输出前还会对
  整个结果递归做令牌值脱敏（即使上游意外回显令牌也只会得到 `[REDACTED]`）。
- 真实运行方式（`~/.pilotdeck/server-token` 只在该条命令的环境赋值中读取，不 echo、
  不落盘）：

  ```bash
  PILOTDECK_TOKEN="$(cat ~/.pilotdeck/server-token)" \
    .venv/bin/python -m pilotdeck_acps.cli live-smoke --out evidence/live-smoke.json
  env -u PILOTDECK_TOKEN .venv/bin/python -m pilotdeck_acps.cli live-smoke \
    --out evidence/live-smoke-degraded.json
  ```

- 证据中的技能样本只保留四字段（绝对路径、mtime、raw 等上游字段一律丢弃）。

## 证据（`evidence/`，真实命令输出）

- `demo/`：`report.json`、`summary.md`、`audit-ledger.jsonl`、`trace.json`、
  `conformance-cases.json`。本次：4 条路径（2 allow / 2 deny / 2 次 MASK），
  `ledger_verify` ok、count 4；报告/账本/trace/summary 均不含原合成手机号
  （原值只保留在独立测试神谕输入快照 `conformance-cases.json` 的请求 payload 中）。
- `oracle/check-trace.json`：独立测试神谕 `check-trace` → `cases=4, passed=4,
  mismatches=[]`。
- `oracle/verify-ledger.json`：独立测试神谕 `verify-ledger` → `ok=true, count=4,
  first_bad_seq=null`。
- `verify-output.txt`：`scripts/verify.sh` 的完整输出（pytest **80 passed**、demo、
  两条独立测试神谕命令与 PASS 结尾）。
- `live-smoke.json`：真实本机 PilotDeck（`http://127.0.0.1:3001`）带令牌运行 →
  `reachable=true`、`degraded=false`、`skills.count=3`、`http_status=200`、3 条四字段样本；
  `health` 只有 `{"status":"ok","http_status":200,"engine":null}` 摘要（真实服务无 `engine`
  字段），不含 `pid`/`instanceId`/时间戳。
- `live-smoke-degraded.json`：无 `PILOTDECK_TOKEN` 重跑 → `reachable=true`、
  `degraded=true`、`skills=null`，`/health` 摘要正常记录。
- 令牌核查（只扫描、不打印令牌）：`evidence/` 全部文件未出现令牌值，也无
  `Bearer ` / `authorization` 字样。

## 边界（引用结论时请一并引用）

- **合成数据**：demo 的全部技能与 `13800138000` 手机号均为合成数据，不来自真实用户，
  也不是本机 PilotDeck 真实目录的复制。
- **stub**：demo 下游是进程内 `StubPilotDeck`（`engine="stub"`），不触网、不调用本机
  PilotDeck 服务；真实 HTTP 路径只由 `live-smoke` 覆盖。
- **非生产、非合规认证**：本仓库是演示级参考实现，不是生产系统，不构成合规认证，
  也不构成法律意见。
- **未验证真实 Agent**：未验证真实 Agent、真实 A2A HTTP/SSE、mTLS/CAI 或真实 LLM；
  `live-smoke` 只读本机 HTTP `/health` 与 `/api/skills/list`（样本最多 3 条元数据），
  不代表真实 Agent 调用或技能正文解析。未修改 PilotDeck 源码/App/profile，不写回技能。
- **A2A 输入字段无 schema 白名单**：v0.1 共享核心对 A2A skill 不声明 `input_fields`
  （为 `None`），`pilotdeck.skill.brief` 的 message 字段没有 `FIELD_NOT_REGISTERED`
  校验；核心只做 A2A message 形状校验（`role`/`parts`），handler 只读取
  `parts[0].data.slug`。这是共享核心的既定限制；MCP `pilotdeck.skills.list` 的
  `query`/`limit`/`contact_phone` 白名单不受影响。
- **live-smoke 的健康摘要是最小化的**：只记录 `status`、`http_status`、`engine`；不记录
  `pid`、`instanceId`、`timestamp`、`startedAt`、`installMode`，不记录请求头、令牌或响应原文。
- 本地 SM3 哈希链只能发现链内篡改，**无法独自发现整链重写或尾部截断**；`conformance-cases.json`
  按独立测试神谕输入 schema 保留合成请求快照（含合成手机号），其余证据文件不含原始手机号。
- `verify.sh` 依赖同程序的 `zhangruiyi-felix-testtools` 仓库与其 `.venv`；找不到时请设置
  `ACPS_TESTTOOLS`（独立测试神谕的 Python 可用 `ACPS_ORACLE_PYTHON` 覆盖）。

## 许可与上游

本仓库原创代码以 **Apache License 2.0** 发布（见 `LICENSE`、`NOTICE`、`CHANGELOG.md`）。
本仓库是研究原型，不包含上游源码；涉及的上游项目及其许可证（仅作事实说明）：
DeerFlow（MIT）、ChatDev（Apache-2.0）、PilotDeck（AGPL-3.0-only）。若复用上游代码/素材，请遵守其相应许可证。

安全披露：见 `SECURITY.md`（使用 GitHub 私密漏洞报告）；贡献指南：`CONTRIBUTING.md`。
