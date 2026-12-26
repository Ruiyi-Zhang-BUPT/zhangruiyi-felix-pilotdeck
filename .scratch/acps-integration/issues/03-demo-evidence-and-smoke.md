# 03: demo 证据、conformance cases 与 live smoke

**What to build:** `python -m pilotdeck_acps.cli demo --out DIR` 用固定时钟与合成数据跑通
「技能目录允许（脱敏电话）」「无同意拒绝」「技能简介允许」三条路径并产出 report/ledger/cases/summary；
`live-smoke` 无 token 时只做 `/health` 并标 degraded，有 `PILOTDECK_TOKEN` 时也调
`/api/skills/list` 并只记录状态/计数/样本（绝不含 token）；`scripts/verify.sh` 串起 pytest、demo
与独立 oracle 的 `check-trace`/`verify-ledger`。

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] demo 输出四件套，计数稳定，engine=stub
- [ ] conformance cases 字段对齐 oracle schema 而 JSON 可序列化
- [ ] live-smoke 走环境变量令牌路径；输出不含 token/绝对路径/mtime
- [ ] README/边界/复跑命令就位；`scripts/verify.sh` 可复跑
- [ ] pytest 仍全绿
