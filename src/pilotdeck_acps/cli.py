"""PilotDeck ACPs-R 侧车命令行：可复跑 demo 证据与只读 live smoke。

子命令::

    python -m pilotdeck_acps.cli demo --out DIR
        固定时钟 + 合成数据（StubPilotDeck）跑通「技能目录允许（脱敏合成手机号）」
        「无同意拒绝」「技能简介允许」「撤销同意拒绝」四条路径，写出五份证据：
        audit-ledger.jsonl、trace.json、conformance-cases.json、report.json、summary.md。

    python -m pilotdeck_acps.cli live-smoke --out FILE --base-url URL --timeout N
        只读调用本机 PilotDeck：先 GET /health；仅当环境变量 ``PILOTDECK_TOKEN``
        非空时再 POST /api/skills/list（query=""、limit=3）。无令牌时输出
        ``degraded: true``、``skills: null``。输出任何字段都不包含令牌值。

边界：demo 全部为合成数据、进程内 stub、非生产系统、不构成合规认证，也未验证
真实 Agent / 真实 A2A HTTP/SSE。live-smoke 只做健康与目录只读探测，不写回。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from acps_refactored import reasons
from acps_refactored.audit import AuditLedger
from acps_refactored.conformance import (
    case_from_observation,
    export_conformance_cases,
    observed_from_result,
)
from acps_refactored.gateway import ACPsGateway
from acps_refactored.models import (
    ConsentGrant,
    DataClass,
    InvocationResult,
    PolicyRequest,
)

from . import __version__
from .adapter import (
    AGENT_AIC,
    OPERATOR_AIC,
    PURPOSE,
    SKILL_BRIEF_ID,
    SKILLS_TOOL_ID,
    PilotDeckACPS,
)
from .upstream import (
    DEFAULT_BASE_URL,
    TOKEN_ENV,
    HttpPilotDeck,
    PilotDeckUnavailable,
    StubPilotDeck,
    public_skill,
)

__all__ = [
    "ARTIFACT_FILES",
    "BOUNDARIES",
    "CONSENT_ID",
    "FIXED_NOW",
    "LIVE_SMOKE_SCHEMA",
    "REPORT_SCHEMA",
    "TRACE_IDS",
    "build_parser",
    "main",
    "run_demo",
    "run_live_smoke",
]

#: 固定 demo 时钟：report.generated_at / 账本 clock / cases.now 共用。
FIXED_NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)

REPORT_SCHEMA = "acps-r-pilotdeck-demo-report/v0.1"
LIVE_SMOKE_SCHEMA = "acps-r-pilotdeck-live-smoke/v0.1"

CONSENT_ID = "consent-pilotdeck-001"
CONSENT_EXPIRES_AT = "2027-12-31T23:59:59Z"

#: 合成手机号，仅用于演示默认脱敏；不能出现在 ledger/report/trace/summary。
SYNTHETIC_PHONE = "13800138000"
MASKED_PHONE = "138****8000"

LIST_ALLOW_TRACE = "demo-pilotdeck-list-allow"
LIST_DENY_TRACE = "demo-pilotdeck-list-deny"
BRIEF_ALLOW_TRACE = "demo-pilotdeck-brief-allow"
REVOKED_DENY_TRACE = "demo-pilotdeck-list-revoked-deny"
TRACE_IDS = (
    LIST_ALLOW_TRACE,
    LIST_DENY_TRACE,
    BRIEF_ALLOW_TRACE,
    REVOKED_DENY_TRACE,
)

ARTIFACT_FILES = (
    "audit-ledger.jsonl",
    "trace.json",
    "conformance-cases.json",
    "report.json",
    "summary.md",
)

BOUNDARIES = [
    "全部数据为合成数据（含合成手机号），不是真实用户信息，也不是本机 PilotDeck 真实技能目录的复制。",
    "下游为进程内 StubPilotDeck 桩（engine=stub），不访问外网、不调用本机 PilotDeck 服务；不是真实 Agent 调用。",
    "本 demo 为演示级参考实现，非生产系统，非合规认证（不构成合规认证）；未验证真实 Agent、真实 A2A HTTP/SSE 或真实 LLM。",
    "conformance-cases.json 为独立测试神谕复核保留合成请求快照（含合成手机号），其余证据文件不含原始手机号。",
    "审计账本只写摘要/分级/决定，不含原始载荷；本地 SM3 哈希链无法独自发现整链重写或尾部截断。",
    "live-smoke 仅只读探测 GET /health 与 POST /api/skills/list；只允许 loopback 的 http base_url 且不跟随重定向；令牌只从环境变量 PILOTDECK_TOKEN 读取，不写入任何输出。",
    "A2A skill 的输入字段未做 schema 白名单（v0.1 共享核心限制：input_fields=None，仅 MCP 工具字段受 FIELD_NOT_REGISTERED 校验）；brief handler 只读取 parts[0].data.slug。",
]


# --------------------------------------------------------------------- helpers


def _utc_iso(value: datetime) -> str:
    """Render an aware datetime as UTC ISO-8601 with a ``Z`` suffix."""
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _now_iso() -> str:
    """Current UTC instant (seconds precision, ``Z`` suffix) for live-smoke ``at``."""
    return _utc_iso(datetime.now(timezone.utc).replace(microsecond=0))


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _make_consent() -> ConsentGrant:
    """The single synthetic consent covering both capabilities and both data classes."""
    return ConsentGrant(
        consent_id=CONSENT_ID,
        subject="operator",
        grantee=OPERATOR_AIC,
        capability_ids=(SKILLS_TOOL_ID, SKILL_BRIEF_ID),
        purposes=(PURPOSE,),
        data_classes=(DataClass.INTERNAL, DataClass.SENSITIVE_PERSONAL),
        allow_raw=False,
        expires_at=CONSENT_EXPIRES_AT,
    )


def _capability(gateway: ACPsGateway, capability_id: str) -> Any:
    """Fetch the registered capability used as the conformance-case snapshot."""
    record = gateway.registry.get(capability_id)
    if record is None:  # pragma: no cover - demo invariant
        raise RuntimeError(f"demo invariant violated: capability {capability_id!r} is not registered")
    return record.capability


def _brief_request_payload(result: InvocationResult) -> dict[str, Any]:
    """Reconstruct the raw synthetic A2A message from the already-masked forward.

    ``PilotDeckACPS.brief`` builds the message internally; the only externally visible
    copy of that exact message (same ``messageId``) is ``result.forwarded_payload`` after
    masking. Restoring the synthetic phone gives the input snapshot the gateway saw,
    so the oracle can independently re-derive MASK / sensitive_personal.
    """
    forwarded = result.forwarded_payload
    if not isinstance(forwarded, Mapping):  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: brief allow path has no forwarded message")
    message = copy.deepcopy(dict(forwarded))
    try:
        data = message["parts"][0]["data"]
    except (KeyError, IndexError, TypeError):  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: brief forwarded message has no data part") from None
    if data.get("contact_phone") != MASKED_PHONE:  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: brief contact_phone was not masked")
    data["contact_phone"] = SYNTHETIC_PHONE
    return message


def _case_for(
    *,
    trace_id: str,
    capability: Any,
    consent: ConsentGrant | None,
    consent_id: str | None,
    payload: Any,
    result: InvocationResult,
) -> dict:
    """Build one oracle case from the exact inputs/consent used by the gateway."""
    request = PolicyRequest(
        actor=OPERATOR_AIC,
        capability_id=capability.id,
        purpose=PURPOSE,
        declared_classes=("internal",),
        payload=payload,
        consent_id=consent_id,
        trace_id=trace_id,
    )
    return case_from_observation(
        trace_id,
        capability=capability,
        actor_state="active",
        consent=consent,
        request=request,
        now=FIXED_NOW,
        observed=observed_from_result(result),
    )


def _summary_markdown(report: dict) -> str:
    counts = report["counts"]
    verify = report["ledger_verify"]
    lines = [
        "# PilotDeck ACPs-R demo 摘要",
        "",
        f"- 生成时间（固定时钟）：`{report['generated_at']}`",
        f"- 版本：`{report['version']}` · 引擎：`{report['engine']}`（StubPilotDeck 合成数据）",
        f"- 场景：技能目录允许（合成手机号脱敏）、无同意拒绝、技能简介允许、撤销同意拒绝",
        "",
        "## 结果",
        "",
        "| 路径 | trace_id | 绑定 | 能力 | 决定 | 理由码 | 义务 | 转发载荷 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for path in report["paths"]:
        decision = "allow" if path["allowed"] else "deny"
        reason_text = ", ".join(path["reason_codes"]) or "—"
        obligation_text = ", ".join(path["obligations"]) or "—"
        if not path["allowed"]:
            forwarded = "不转发（下游未调用）"
        elif path["masked"]:
            forwarded = "已脱敏（合成手机号 → 掩码）后转发"
        else:
            forwarded = "原样转发"
        lines.append(
            "| {name} | `{trace}` | {binding} | `{cap}` | {decision} | {reason} | "
            "{obligations} | {forwarded} |".format(
                name=path["name"],
                trace=path["trace_id"],
                binding=path["binding"],
                cap=path["capability_id"],
                decision=decision,
                reason=reason_text,
                obligations=obligation_text,
                forwarded=forwarded,
            )
        )
    reason_text = ", ".join(
        f"{code} ×{count}" for code, count in report["reason_codes"].items()
    ) or "—"
    lines.extend(
        [
            "",
            "## 计数",
            "",
            f"- 用例 {counts['cases']} 条：允许 {counts['allowed']}，拒绝 {counts['denied']}，"
            f"脱敏 {counts['masked']} 次。",
            f"- 理由码：{reason_text}。",
            f"- 审计账本：{verify['count']} 条记录，verify={str(verify['ok']).lower()}"
            f"（first_bad_seq={verify['first_bad_seq']}）。",
            f"- 一致性用例：`conformance-cases.json`（{counts['cases']} 条，"
            "schema `acps-r-conformance/v0.1`），供独立测试神谕的 `check-trace` 复核。",
            "",
            "## 证据文件",
            "",
            "- `audit-ledger.jsonl` — SM3 哈希链账本（只含摘要/分级/决定）。",
            "- `trace.json` — 各 trace_id 对应的账本事件。",
            "- `conformance-cases.json` — 一致性用例（输入快照 + observed）。",
            "- `report.json` — 机器可读的计数、理由码与决定。",
            "- `summary.md` — 本摘要。",
            "",
            "## 复跑与独立复核",
            "",
            "```bash",
            "scripts/verify.sh   # pytest → demo → 独立测试神谕 check-trace → 独立测试神谕 verify-ledger",
            "```",
            "",
            "## 边界",
            "",
        ]
    )
    lines.extend(f"- {item}" for item in report["boundaries"])
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------------ demo


def run_demo(out_dir: str | Path) -> dict:
    """Run the deterministic synthetic demo, write the five evidence files, return report."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    # Re-running into the same directory must not append to (or keep) stale evidence.
    for name in ARTIFACT_FILES:
        target = out / name
        if target.is_file() or target.is_symlink():
            target.unlink()

    ledger = AuditLedger(out / "audit-ledger.jsonl")
    gateway = ACPsGateway(ledger, clock=lambda: FIXED_NOW)
    upstream = StubPilotDeck()
    adapter = PilotDeckACPS(gateway, upstream=upstream)
    adapter.register()
    gateway.register_actor(OPERATOR_AIC)

    consent = _make_consent()
    gateway.grant_consent(consent)

    # ① 技能目录允许：带合成 contact_phone → 核心默认 MASK；upstream 只见脱敏参数。
    list_allow = adapter.list_skills(
        actor=OPERATOR_AIC,
        consent_id=CONSENT_ID,
        query="code",
        limit=2,
        contact_phone=SYNTHETIC_PHONE,
        trace_id=LIST_ALLOW_TRACE,
    )
    # ② 技能目录无同意 → CONSENT_MISSING（仍带合成 contact_phone，验证拒绝优先于脱敏）。
    list_deny = adapter.list_skills(
        actor=OPERATOR_AIC,
        consent_id=None,
        query="code",
        limit=2,
        contact_phone=SYNTHETIC_PHONE,
        trace_id=LIST_DENY_TRACE,
    )
    # ③ 技能简介允许：A2A message 内的合成 contact_phone 同样先脱敏再转发。
    brief_allow = adapter.brief(
        actor=OPERATOR_AIC,
        slug="code-review",
        consent_id=CONSENT_ID,
        contact_phone=SYNTHETIC_PHONE,
        trace_id=BRIEF_ALLOW_TRACE,
    )
    # ④ 撤销同一同意后再查目录 → CONSENT_REVOKED（只影响之后的调用）。
    revoked_consent = gateway.revoke_consent(CONSENT_ID)
    revoked_deny = adapter.list_skills(
        actor=OPERATOR_AIC,
        consent_id=CONSENT_ID,
        query="code",
        limit=2,
        contact_phone=SYNTHETIC_PHONE,
        trace_id=REVOKED_DENY_TRACE,
    )

    if [list_allow.allowed, list_deny.allowed, brief_allow.allowed, revoked_deny.allowed] != [
        True,
        False,
        True,
        False,
    ]:  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: allow/deny outcomes are not as expected")
    if list_deny.reason_codes != ["CONSENT_MISSING"]:  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: missing-consent path reason drifted")
    if revoked_deny.reason_codes != ["CONSENT_REVOKED"]:  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: revoked-consent path reason drifted")
    if "MASK" not in list_allow.obligations or "MASK" not in brief_allow.obligations:
        # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: allowed paths were not masked")
    brief_data = brief_allow.result["parts"][0]["data"]  # type: ignore[index]
    if not isinstance(brief_data, Mapping) or brief_data.get("found") is not True:
        # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: brief allow path did not find code-review")

    list_payload = {
        "query": "code",
        "limit": 2,
        "contact_phone": SYNTHETIC_PHONE,
    }
    brief_payload = _brief_request_payload(brief_allow)

    skills_capability = _capability(gateway, SKILLS_TOOL_ID)
    brief_capability = _capability(gateway, SKILL_BRIEF_ID)

    # name, binding, capability, consent-for-case, consent_id passed, payload, result
    invocations: list[dict[str, Any]] = [
        {
            "name": "skills-list-allow",
            "capability": skills_capability,
            "consent": consent,
            "consent_id": CONSENT_ID,
            "payload": list_payload,
            "result": list_allow,
        },
        {
            "name": "skills-list-consent-missing",
            "capability": skills_capability,
            "consent": None,
            "consent_id": None,
            "payload": list_payload,
            "result": list_deny,
        },
        {
            "name": "skill-brief-allow",
            "capability": brief_capability,
            "consent": consent,
            "consent_id": CONSENT_ID,
            "payload": brief_payload,
            "result": brief_allow,
        },
        {
            "name": "skills-list-consent-revoked",
            "capability": skills_capability,
            "consent": revoked_consent,
            "consent_id": CONSENT_ID,
            "payload": list_payload,
            "result": revoked_deny,
        },
    ]

    cases: list[dict] = []
    paths: list[dict] = []
    for item in invocations:
        result: InvocationResult = item["result"]
        capability = item["capability"]
        trace_id = result.trace_id
        cases.append(
            _case_for(
                trace_id=trace_id,
                capability=capability,
                consent=item["consent"],
                consent_id=item["consent_id"],
                payload=item["payload"],
                result=result,
            )
        )
        paths.append(
            {
                "name": item["name"],
                "trace_id": trace_id,
                "binding": capability.binding,
                "capability_id": capability.id,
                "purpose": PURPOSE,
                "consent_id": item["consent_id"],
                "allowed": bool(result.allowed),
                "masked": reasons.OBLIGATION_MASK in result.obligations,
                "obligations": list(result.obligations),
                "reason_codes": list(result.reason_codes),
                "effective_classes": [
                    DataClass.from_value(value).value for value in result.effective_classes
                ],
                "audit_seq": result.audit_seq,
                "forwarded_payload": result.forwarded_payload,
                "result": result.result,
            }
        )

    # Defensive: the raw synthetic phone must never reach the forwarded payloads in
    # the report (conformance-cases.json is the only place it is kept, as input).
    for path in paths:
        forwarded_text = json.dumps(path["forwarded_payload"], ensure_ascii=False)
        if SYNTHETIC_PHONE in forwarded_text:  # pragma: no cover - demo invariant
            raise RuntimeError("demo invariant violated: forwarded payload is not masked")

    export_conformance_cases(cases, out / "conformance-cases.json")

    traces = {trace_id: ledger.trace(trace_id) for trace_id in TRACE_IDS}
    if any(len(events) != 1 for events in traces.values()):  # pragma: no cover - invariant
        raise RuntimeError("demo invariant violated: expected exactly one audit event per trace")
    _write_json(out / "trace.json", traces)

    ok, record_count, first_bad_seq = ledger.verify()
    if (ok, record_count, first_bad_seq) != (True, len(paths), None):
        # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: audit ledger verification failed")

    reason_counts: dict[str, int] = {}
    for code in reasons.ALL_REASON_CODES:
        count = sum(1 for path in paths if code in path["reason_codes"])
        if count:
            reason_counts[code] = count
    for path in paths:
        for code in path["reason_codes"]:
            if code not in reason_counts:
                reason_counts[code] = sum(
                    1 for other in paths if code in other["reason_codes"]
                )

    allowed_count = sum(1 for path in paths if path["allowed"])
    masked_count = sum(1 for path in paths if path["masked"])
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "version": __version__,
        "generated_at": _utc_iso(FIXED_NOW),
        "fixed_now": _utc_iso(FIXED_NOW),
        "engine": "stub",
        "counts": {
            "cases": len(paths),
            "allowed": allowed_count,
            "denied": len(paths) - allowed_count,
            "masked": masked_count,
        },
        "reason_codes": reason_counts,
        "trace_ids": list(TRACE_IDS),
        "ledger_verify": {
            "ok": ok,
            "count": record_count,
            "first_bad_seq": first_bad_seq,
        },
        # Mirror of core demo's report shape for reviewers comparing the two.
        "ledger": {"verify": [ok, record_count, first_bad_seq]},
        "ledger_file": "audit-ledger.jsonl",
        "trace_file": "trace.json",
        "cases_file": "conformance-cases.json",
        "summary_file": "summary.md",
        "consent_id": CONSENT_ID,
        "actors": {"operator_aic": OPERATOR_AIC, "agent_aic": AGENT_AIC},
        "paths": paths,
        "boundaries": list(BOUNDARIES),
    }

    report_text = json.dumps(report, ensure_ascii=False)
    if SYNTHETIC_PHONE in report_text:  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: raw synthetic phone leaked into report")
    _write_json(out / "report.json", report)

    summary = _summary_markdown(report)
    if SYNTHETIC_PHONE in summary:  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: raw synthetic phone leaked into summary")
    (out / "summary.md").write_text(summary, encoding="utf-8")

    ledger_text = (out / "audit-ledger.jsonl").read_text(encoding="utf-8")
    if SYNTHETIC_PHONE in ledger_text:  # pragma: no cover - demo invariant
        raise RuntimeError("demo invariant violated: raw synthetic phone leaked into ledger")
    return report


# ------------------------------------------------------------------ live smoke


def _token_from_env() -> str:
    """The configured token value, only ever used for presence checks and redaction."""
    return (os.environ.get(TOKEN_ENV) or "").strip()


def _redact(value: Any, token: str) -> Any:
    """Recursively replace any occurrence of ``token`` (never expected) in output."""
    if not token:
        return value
    if isinstance(value, str):
        return value.replace(token, "[REDACTED]")
    if isinstance(value, Mapping):
        return {
            _redact(key, token) if isinstance(key, str) else key: _redact(item, token)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item, token) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact(item, token) for item in value)
    return value


def _public_sample(catalog: Mapping[str, Any]) -> list[dict[str, str]]:
    """Keep only the four public skill fields in the live-smoke sample.

    Uses the shared :func:`public_skill` normalizer (missing name falls back to slug).
    """
    sample: list[dict[str, str]] = []
    raw_items = catalog.get("items")
    if not isinstance(raw_items, list):
        return sample
    for item in raw_items:
        skill = public_skill(item)
        if skill is not None:
            sample.append(skill)
    return sample


def _health_summary(health: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only the non-identifying health fields that live-smoke records.

    Deliberately drops pid / instanceId / timestamp / startedAt / installMode and any
    other extra key the service may return.
    """
    status = health.get("status")
    engine = health.get("engine")
    return {
        "status": status if isinstance(status, str) else None,
        "http_status": 200,
        "engine": engine if isinstance(engine, str) else None,
    }


def run_live_smoke(
    out_path: str | Path,
    *,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 10,
) -> dict:
    """Probe the local PilotDeck read-only API and write the live-smoke JSON.

    ``reachable`` reflects ``GET /health`` only. Without ``PILOTDECK_TOKEN`` the
    catalog endpoint is never called: ``degraded`` is true and ``skills`` is null.
    Any occurrence of the token value is defensively redacted from the output.
    """
    out = Path(out_path)
    token = _token_from_env()
    client = HttpPilotDeck(base_url, timeout)
    out.parent.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {
        "schema": LIVE_SMOKE_SCHEMA,
        "at": _now_iso(),
        "base_url": base_url,
        "reachable": False,
        "degraded": True,
        "health": None,
        "skills": None,
        "note": "",
    }

    try:
        health = client.health()
    except PilotDeckUnavailable as exc:
        error = str(exc)
        report["error"] = error
        report["note"] = (
            "PilotDeck health probe failed; catalog was not called; smoke is unreachable."
        )
    else:
        report["reachable"] = True
        report["health"] = _health_summary(health)
        if not token:
            report["degraded"] = True
            report["skills"] = None
            report["note"] = (
                "PILOTDECK_TOKEN is not set; /api/skills/list was skipped; health-only degraded smoke."
            )
        else:
            try:
                catalog = client.list_skills(query="", limit=3)
            except PilotDeckUnavailable as exc:
                error = str(exc)
                report["degraded"] = True
                report["skills"] = None
                report["error"] = error
                report["note"] = (
                    "PILOTDECK_TOKEN is set but /api/skills/list failed; skill catalog unavailable."
                )
            else:
                sample = _public_sample(catalog)
                count = catalog.get("count")
                report["skills"] = {
                    "count": count if isinstance(count, int) else len(sample),
                    "sample": sample,
                    "http_status": 200,
                }
                report["degraded"] = False
                report["note"] = (
                    "PILOTDECK_TOKEN is set; /api/skills/list succeeded (query=\"\", limit=3)."
                )

    report = _redact(report, token)
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if token and token in text:  # pragma: no cover - defensive invariant
        raise RuntimeError("live-smoke invariant violated: token leaked into output")
    out.write_text(text, encoding="utf-8")
    return report


# ------------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    """Build the ``pilotdeck_acps`` argument parser (also usable in tests)."""
    parser = argparse.ArgumentParser(
        prog="pilotdeck-acps",
        description="PilotDeck ACPs-R 侧车：可复跑 demo 证据与只读 live smoke",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    demo_parser = subparsers.add_parser(
        "demo", help="用固定时钟与 StubPilotDeck 合成数据生成 demo 证据（五件）"
    )
    demo_parser.add_argument(
        "--out",
        required=True,
        metavar="DIR",
        help="输出目录；会先移除其中同名的五份 demo 证据文件再重建",
    )

    live_parser = subparsers.add_parser(
        "live-smoke", help="只读探测本机 PilotDeck /health（有令牌时再查技能目录）"
    )
    live_parser.add_argument(
        "--out",
        required=True,
        metavar="FILE",
        help="live-smoke JSON 输出文件（父目录自动创建）",
    )
    live_parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        metavar="URL",
        help=(
            "PilotDeck 本机地址；只允许 http loopback：127.0.0.1 / localhost / ::1"
            f"（默认 {DEFAULT_BASE_URL}）"
        ),
    )
    live_parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="单次 HTTP 请求超时秒数（默认 10）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "demo":
        report = run_demo(args.out)
        counts = report["counts"]
        verify = report["ledger_verify"]
        print(f"demo evidence written to: {args.out}")
        print(
            "cases={cases} allowed={allowed} denied={denied} masked={masked}".format(
                **counts
            )
        )
        print(
            f"ledger verify: ok={verify['ok']} count={verify['count']} "
            f"first_bad_seq={verify['first_bad_seq']}"
        )
        return 0
    if args.command == "live-smoke":
        try:
            report = run_live_smoke(args.out, base_url=args.base_url, timeout=args.timeout)
        except ValueError as exc:
            # Invalid --base-url (non-loopback, userinfo, query, fragment): fail
            # gracefully with a message that never echoes the URL or its credentials.
            print(f"live-smoke: {exc}", file=sys.stderr)
            return 2
        skills = report["skills"]
        count = skills["count"] if isinstance(skills, dict) else None
        print(f"live smoke written to: {args.out}")
        print(
            f"reachable={str(report['reachable']).lower()} "
            f"degraded={str(report['degraded']).lower()} skills_count={count}"
        )
        return 0 if report["reachable"] else 1
    parser.error(f"unknown command: {args.command!r}")  # pragma: no cover
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
