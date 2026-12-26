# 04: 代码评审修复（pilotdeck 两轴评审）

**What to build:** 处理 `evidence/code-review/pilotdeck-standards.md` 与 `pilotdeck-spec.md`。

**Blocked by:** 03

**Status:** done

- [x] 中：A2A `brief` 未找到时返回与成功分支同形的 Message（`kind="message"`, parts[0].data.found=false），
      同步修改 test_skill_flow 与文档（按 spec.md 的 Message 约定）
- [x] 高 S1：`HttpPilotDeck` 只允许 loopback host（127.0.0.1/localhost/::1，无 userinfo/query/fragment）；
      禁用 urllib 重定向（302 不跟随、不把 Authorization 带到新目标）；补测试（本地假服务 302 → 抛
      PilotDeckUnavailable 且重定向目标未收到请求/令牌）；非法 base_url 报错信息不含凭据
- [x] S2：令牌只从环境变量 `PILOTDECK_TOKEN` 读 —— 去掉 `HttpPilotDeck(token=...)` 构造参数（或如保留须同步修订
      ADR/README，推荐去掉）；同步更新测试（monkeypatch env）与 README 第 93 行
- [x] F1：抽一个共享归一化 helper 用于 upstream/adapter/cli，统一 name 回退 slug/缺省行为；加测试
- [x] S3：ADR-0003 的「只记录 HTTP 状态、计数与耗时」改为实际字段（health 摘要、sample、无令牌）；
      或缩小实际输出（不要含 pid/instanceId）——二选一保持一致
- [x] S5/S6 文案：README 中文散文里的 oracle→独立测试神谕（命令/path 保留）；ticket「四件套」→ 五件套
- [x] limit 默认一致性：inputSchema description 与公开 list_skills 默认（10）对齐
- [x] core ticket 11 合入后：重跑 demo/verify.sh；断言 ledger ts == fixed 12:00:00Z；证据路径指向主检出
- [x] README 边界补：A2A 输入字段未做 schema 白名单（v0.1 共享核心限制）；全量 pytest 全绿（原 56 + 新增）

## Comments

- 2026-12-26 lead: 已合并 ticket/04；80 passed；verify.sh 从主检出重跑 PASS；ledger ts 固定 12:00:00Z；证据路径已指向主检出。
