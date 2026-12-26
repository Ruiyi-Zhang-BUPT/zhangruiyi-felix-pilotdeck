# 02: 技能发现/简介经网关的策略、脱敏与审计端到端

**What to build:** `PilotDeckACPS.list_skills(...)` 与 `brief(...)` 经网关：有同意时返回归一化结果、
`contact_phone` 被脱敏后才到上游 stub；无同意/未登记/撤销/级别不符被拒且不调用下游；
审计哈希链可 verify、trace 可查；`declared_classes=("internal",)` 与字段白名单生效。

**Blocked by:** 01

**Status:** done

- [x] 正向 list：返回 items（仅 slug/name/description/scope + count/engine），stub 收到掩码电话（能力 max_data_class=SENSITIVE_PERSONAL）
- [x] 正向 brief：按精确 slug 返回简介；未知 slug 返回 found:false
- [x] 负向：无同意 → CONSENT_MISSING；未登记 actor → ACTOR_NOT_ACTIVE；撤销 → CONSENT_REVOKED；
      下游 calls 为空，deny 审计存在
- [x] declared internal 且同意不含 internal → CONSENT_CLASS_MISMATCH；补齐后 allowed
- [x] 越界字段 → FIELD_NOT_REGISTERED；审计 verify/trace；账本无原手机号
- [x] 既有测试仍绿

## Comments

- 2026-12-26 lead: 已合并；全量 44 passed。
