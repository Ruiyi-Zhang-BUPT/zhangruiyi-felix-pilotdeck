# zhangruiyi-felix-pilotdeck 立项书

- 立项日期：2026-12-26（Asia/Shanghai，用户追加）
- 项目名：`zhangruiyi-felix-pilotdeck`
- 上游基线：`repos/PilotDeck` @ `10091d0`（PilotDeck 2026.1218.0）；已安装 PilotDeck.app 的本地服务
  `http://127.0.0.1:3001`（只读复用；不重启 App、不改 profile）
- 计划类型：本地重构（旁路适配层），不改上游源码
- 工程方法：mattpocock/skills（setup → grill-with-docs → to-spec → to-tickets → implement-spec/TDD → code-review）

## 1. 为什么做

PilotDeck 是一个本地 AI 开发工作台，技能（skills）目录里包含大量本机能力与说明。
把「技能发现」接到外部智能体时，需要一套可审计的门禁：谁在什么目的下可以查询哪些
技能元数据、返回的数据属于什么级别、有无同意、是否留痕。393 号文公开二手解读的
「权限最小化、数据应隐尽隐、操作留痕、可溯源」同样适用。本项目把 PilotDeck 的技能目录与
技能简介接到 **ACPs 合规网关** 后面。

## 2. 目标（v0.1）

1. 把 PilotDeck 技能目录登记为 ACPs-R 能力：
   - MCP 工具 `pilotdeck.skills.list`（参数 `query`/`limit`/可选 `contact_phone`，返回精简技能目录）；
   - A2A 技能 `pilotdeck.skill.brief`（消息数据 `slug`/可选 `contact_phone`，返回技能简介）。
2. `pilotdeck_acps` 侧车使用共享 `ACPsGateway`：有同意时查询技能目录（live 或 stub），合成手机号
   默认脱敏；无同意/未登记/撤销/级别不符被拒且不调用上游。
3. 每次允许/拒绝写 `interaction.decision` 到 SM3 哈希链；导出 conformance cases 给独立 oracle。
4. live smoke 在提供 `PILOTDECK_TOKEN` 环境变量时调用本机 `/health` 与 `/api/skills/list` 并记录结果
   （令牌不入库、不入日志、只从环境变量读取）。

## 3. 能力与数据契约

| 能力 id | 绑定 | 用途 | 最高级别 | 原值 | 输入字段 |
|---|---|---|---|---|---|
| `pilotdeck.skills.list` | MCP | `skill-discovery` | `sensitive_personal` | 否（默认 MASK） | `query`, `limit`, `contact_phone` |
| `pilotdeck.skill.brief` | A2A | `skill-discovery` | `sensitive_personal` | 否（默认 MASK） | 消息 `parts[].data` 含 `slug`、可选 `contact_phone` |

- 智能体 AIC：`1.2.156.3088.1.1.34C2.478BE1.3GF548.0JTR`（demo）；操作者 AIC：
  `1.2.156.3088.1.1.34C2.478BDF.3GF600.1BZJ`；ARSP salt `0x1234`。
- 同意：`ConsentGrant(consent_id="consent-pilotdeck-001", ...)` 覆盖两能力、用途 `skill-discovery`、
  `data_classes=("internal","sensitive_personal")`、`allow_raw=False`。
- 上游接口（`HttpPilotDeck`）：`GET /health`；`POST /api/skills/list`（JSON body `{query?,limit?}`，
  `Authorization: Bearer $PILOTDECK_TOKEN`），返回 `builtin/user/project/items` 对象；
  侧车归一化为 `{count, items:[{slug,name,description,scope}], engine}`（不落盘完整路径）。
- 完整实测结果（2026-12-26）：`/health` 200，`/api/skills/list` 200（21 个 builtin 可用）。

## 4. 不在范围

- 不修改 `repos/PilotDeck` 源码、不重启/重装 PilotDeck.app、不改 `~/.pilotdeck` profile。
- 不把 `PILOTDECK_TOKEN` 写入任何文件/证据；live smoke 未设令牌时降级为只做 `/health`。
- 不实现 A2A HTTP/SSE、mTLS、CAI、持久化注册中心。
- 不把测试通过表述为通过 393 号文合规测评。

## 5. 安全控制（局部已实现）

- 默认拒绝（能力/身份/同意 × 目的 × 级别 × 字段）。
- 应隐尽隐：`contact_phone` 为合成手机号时检测为 `sensitive_personal` → MASK；账本不含原值。
- 留痕与溯源：允许/拒绝均有 `interaction.decision`，SM3 哈希链可 verify，trace_id 可查。
- 数据分级：技能元数据按 `internal` 声明（`declared_classes` 经 gateway 扩展传入）；能力 `max_data_class=sensitive_personal` 以允许可选的合成 `contact_phone` 并被默认脱敏。同意必须同时覆盖 internal 与 sensitive_personal。

## 6. 验收标准

- AC-PD-1：pytest 全绿，覆盖能力登记/发现、正向脱敏、无同意拒绝、未登记 actor、撤销同意、
  declared internal 门槛、字段越界。
- AC-PD-2：`python -m pilotdeck_acps.cli demo --out evidence/demo` 产出 report.json、
  audit-ledger.jsonl、conformance-cases.json、summary.md；ledger verify 通过。
- AC-PD-3：独立 oracle `check-trace` / `verify-ledger` 对本案证据通过。
- AC-PD-4：live-smoke 记录 `/health` 与 `/api/skills/list`（有令牌时）实测；无令牌时明示降级。
- AC-PD-5：两轴代码评审报告存在，fix 后复审通过。

## 7. 团队与任务

- lead：总纲、集成、验收、最终交付。
- pilotdeck 实现子智能体：按 `.scratch/acps-integration/issues/` 的 tickets 在独立 worktree 实现。
- 评审子智能体：Standards / Spec 两轴评审。
- Timeline：`tree-cad038b4b14e3e38` 的 `pilotdeck` 组（`pd-setup`…`pd-verify`）。
