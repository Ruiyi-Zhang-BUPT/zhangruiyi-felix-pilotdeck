"""Ticket 02：技能发现/简介经网关的策略、脱敏与审计端到端。

只走公开接口：``PilotDeckACPS.list_skills`` / ``brief``、``gateway.invoke_mcp_tool``、
``AuditLedger``、``StubPilotDeck``。所有调用均为进程内 stub，不触网。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest

from acps_refactored.audit import AuditLedger
from acps_refactored.gateway import ACPsGateway
from acps_refactored.models import ConsentGrant, DataClass

from pilotdeck_acps.adapter import (
    OPERATOR_AIC,
    PURPOSE,
    SKILL_BRIEF_ID,
    SKILLS_TOOL_ID,
    PilotDeckACPS,
)
from pilotdeck_acps.upstream import StubPilotDeck

FIXED_NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
RAW_PHONE = "13800138000"
MASKED_PHONE = "138****8000"
CONSENT_ID = "consent-pilotdeck-001"
#: 与已登记的 AGENT_AIC / OPERATOR_AIC 都不同的未登记 AIC。
UNREGISTERED_AIC = "1.2.156.3088.1.1.34C2.478BE1.3GF548.0JTS"
SKILL_FIELDS = {"slug", "name", "description", "scope"}
TRACE_PREFIX = "trace-pd02-"


@dataclass
class Flow:
    adapter: PilotDeckACPS
    gateway: ACPsGateway
    upstream: StubPilotDeck
    ledger: AuditLedger


def _wire(tmp_path: Path) -> Flow:
    ledger = AuditLedger(tmp_path / "audit-ledger.jsonl")
    gateway = ACPsGateway(ledger=ledger, clock=lambda: FIXED_NOW)
    upstream = StubPilotDeck()
    adapter = PilotDeckACPS(gateway, upstream=upstream)
    adapter.register()
    return Flow(adapter=adapter, gateway=gateway, upstream=upstream, ledger=ledger)


def _consent(
    consent_id: str = CONSENT_ID,
    *,
    grantee: str = OPERATOR_AIC,
    data_classes: tuple[DataClass, ...] = (
        DataClass.INTERNAL,
        DataClass.SENSITIVE_PERSONAL,
    ),
) -> ConsentGrant:
    return ConsentGrant(
        consent_id=consent_id,
        subject="operator",
        grantee=grantee,
        capability_ids=(SKILLS_TOOL_ID, SKILL_BRIEF_ID),
        purposes=(PURPOSE,),
        data_classes=tuple(data_classes),
        allow_raw=False,
        expires_at="2027-12-31T23:59:59Z",
    )


@pytest.fixture
def flow(tmp_path: Path) -> Flow:
    """已登记能力与 ACTIVE actors、尚未授予任何同意。"""
    return _wire(tmp_path)


@pytest.fixture
def consented(flow: Flow) -> Flow:
    flow.gateway.grant_consent(_consent())
    return flow


def _call(
    flow: Flow,
    kind: str,
    *,
    actor: str = OPERATOR_AIC,
    consent_id: str | None = CONSENT_ID,
    contact_phone: str | None = None,
    trace_id: str | None = None,
):
    if kind == "list":
        return flow.adapter.list_skills(
            actor=actor,
            consent_id=consent_id,
            query="code",
            limit=2,
            contact_phone=contact_phone,
            trace_id=trace_id,
        )
    return flow.adapter.brief(
        actor=actor,
        slug="code-review",
        consent_id=consent_id,
        contact_phone=contact_phone,
        trace_id=trace_id,
    )


def _assert_no_downstream_calls(flow: Flow) -> None:
    assert flow.adapter.mcp.calls == []
    assert flow.adapter.agent.calls == []
    assert flow.upstream.calls == []


def _assert_denied(flow: Flow, result, reason: str) -> None:
    assert result.allowed is False
    assert reason in result.reason_codes
    assert result.result is None
    assert result.forwarded_payload is None
    _assert_no_downstream_calls(flow)

    records = list(flow.ledger.records())
    assert len(records) == 1
    event = records[0]
    assert event["event_type"] == "interaction.decision"
    assert event["decision"] == "deny"
    assert reason in event["reasons"]
    assert event["seq"] == result.audit_seq
    assert flow.ledger.trace(result.trace_id) == [event]
    assert flow.ledger.verify() == (True, 1, None)


# ------------------------------------------------------------------ 正向：列表


def test_list_skills_allows_and_masks_phone_end_to_end(consented: Flow) -> None:
    flow = consented
    result = flow.adapter.list_skills(
        actor=OPERATOR_AIC,
        consent_id=CONSENT_ID,
        query="code",
        limit=2,
        contact_phone=RAW_PHONE,
        trace_id="trace-pd02-list-allow",
    )

    assert result.allowed is True
    assert result.reason_codes == []
    assert "MASK" in result.obligations
    assert result.trace_id == "trace-pd02-list-allow"
    assert result.audit_seq == 1

    # 网关先脱敏再转发，stub 与 forwarded_payload 都只见掩码。
    assert result.forwarded_payload == {
        "query": "code",
        "limit": 2,
        "contact_phone": MASKED_PHONE,
    }
    assert flow.adapter.mcp.calls == [
        (
            SKILLS_TOOL_ID,
            {"query": "code", "limit": 2, "contact_phone": MASKED_PHONE},
        )
    ]
    # contact_phone 在到达 upstream 之前已被完全丢弃。
    assert flow.upstream.calls == [("list_skills", {"query": "code", "limit": 2})]

    catalog = result.result
    assert set(catalog) == {"count", "items", "engine"}
    assert catalog["engine"] == "stub"
    assert catalog["count"] == 1
    assert [item["slug"] for item in catalog["items"]] == ["code-review"]
    for item in catalog["items"]:
        assert set(item) == SKILL_FIELDS
    serialized_result = json.dumps(catalog, ensure_ascii=False)
    for forbidden in (
        RAW_PHONE,
        MASKED_PHONE,
        "contact_phone",
        "mtime",
        "skillFile",
        "/Users",
    ):
        assert forbidden not in serialized_result

    trace = flow.ledger.trace("trace-pd02-list-allow")
    assert len(trace) == 1
    event = trace[0]
    assert event["decision"] == "allow"
    assert event["capability_id"] == SKILLS_TOOL_ID
    assert event["binding"] == "mcp"
    assert event["masked"] is True
    assert "MASK" in event["obligations"]
    assert event["consent_id"] == CONSENT_ID
    assert event["seq"] == result.audit_seq

    ledger_text = flow.ledger.path.read_text(encoding="utf-8")
    assert RAW_PHONE not in ledger_text
    assert MASKED_PHONE not in ledger_text
    assert flow.ledger.verify() == (True, 1, None)


def test_list_skills_defaults_omit_contact_phone(consented: Flow) -> None:
    flow = consented
    result = flow.adapter.list_skills(actor=OPERATOR_AIC, consent_id=CONSENT_ID)

    assert result.allowed is True
    assert result.reason_codes == []
    assert "MASK" not in result.obligations
    assert result.forwarded_payload == {"query": "", "limit": 10}
    assert "contact_phone" not in result.forwarded_payload
    assert flow.adapter.mcp.calls == [(SKILLS_TOOL_ID, {"query": "", "limit": 10})]
    assert flow.upstream.calls == [("list_skills", {"query": "", "limit": 10})]

    assert set(result.result) == {"count", "items", "engine"}
    assert result.result["engine"] == "stub"
    assert result.result["count"] == 5
    for item in result.result["items"]:
        assert set(item) == SKILL_FIELDS
    assert flow.ledger.verify() == (True, 1, None)


# ------------------------------------------------------------------ 正向：简介


def test_brief_allows_exact_slug_and_returns_public_summary(consented: Flow) -> None:
    flow = consented
    result = flow.adapter.brief(
        actor=OPERATOR_AIC,
        slug="code-review",
        consent_id=CONSENT_ID,
        trace_id="trace-pd02-brief-allow",
    )

    assert result.allowed is True
    assert result.reason_codes == []
    assert "MASK" not in result.obligations
    assert result.trace_id == "trace-pd02-brief-allow"
    assert flow.upstream.calls == [("list_skills", {"query": "code-review", "limit": 50})]

    message = result.forwarded_payload
    assert set(message) == {"messageId", "role", "parts"}
    assert message["role"] == "ROLE_USER"
    assert len(message["messageId"]) == 32
    uuid.UUID(hex=message["messageId"])
    assert message["parts"] == [{"data": {"slug": "code-review"}}]
    assert flow.adapter.agent.calls == [message]

    reply = result.result
    assert reply["kind"] == "message"
    assert reply["role"] == "ROLE_AGENT"
    assert len(reply["messageId"]) == 32
    uuid.UUID(hex=reply["messageId"])
    assert len(reply["parts"]) == 1
    data = reply["parts"][0]["data"]
    assert data["found"] is True
    assert set(data["skill"]) == SKILL_FIELDS
    assert data["skill"] == {
        "slug": "code-review",
        "name": "Code Review",
        "description": "Review code changes for correctness, clarity, and risk.",
        "scope": "builtin",
    }
    serialized_reply = json.dumps(reply, ensure_ascii=False)
    for forbidden in ("mtime", "skillFile", "skillDir", "/Users"):
        assert forbidden not in serialized_reply

    trace = flow.ledger.trace("trace-pd02-brief-allow")
    assert len(trace) == 1
    event = trace[0]
    assert event["decision"] == "allow"
    assert event["capability_id"] == SKILL_BRIEF_ID
    assert event["binding"] == "a2a"
    assert event["message_id"] == message["messageId"]
    assert "MASK" not in event["obligations"]
    assert event["seq"] == result.audit_seq
    assert flow.ledger.verify() == (True, 1, None)


def test_brief_unknown_slug_is_allowed_but_not_found(consented: Flow) -> None:
    flow = consented
    result = flow.adapter.brief(
        actor=OPERATOR_AIC,
        slug="no-such-skill",
        consent_id=CONSENT_ID,
        trace_id="trace-pd02-brief-unknown",
    )

    assert result.allowed is True
    assert result.reason_codes == []
    reply = result.result
    # 未命中与命中分支同形：A2A Message（kind/messageId/role/parts）。
    assert set(reply) == {"kind", "messageId", "role", "parts"}
    assert reply["kind"] == "message"
    assert reply["role"] == "ROLE_AGENT"
    assert len(reply["messageId"]) == 32
    uuid.UUID(hex=reply["messageId"])
    assert len(reply["parts"]) == 1
    assert reply["parts"][0]["data"] == {"found": False, "slug": "no-such-skill"}
    assert "skill" not in reply["parts"][0]["data"]
    assert flow.upstream.calls == [("list_skills", {"query": "no-such-skill", "limit": 50})]
    assert len(flow.adapter.agent.calls) == 1

    trace = flow.ledger.trace("trace-pd02-brief-unknown")
    assert len(trace) == 1
    assert trace[0]["decision"] == "allow"
    assert trace[0]["capability_id"] == SKILL_BRIEF_ID
    assert flow.ledger.verify() == (True, 1, None)


def test_brief_masks_nested_phone_before_agent_and_upstream(consented: Flow) -> None:
    flow = consented
    result = flow.adapter.brief(
        actor=OPERATOR_AIC,
        slug="code-review",
        consent_id=CONSENT_ID,
        contact_phone=RAW_PHONE,
        trace_id="trace-pd02-brief-mask",
    )

    assert result.allowed is True
    assert result.reason_codes == []
    assert "MASK" in result.obligations
    expected_data = {"slug": "code-review", "contact_phone": MASKED_PHONE}
    assert result.forwarded_payload["parts"][0]["data"] == expected_data
    assert flow.adapter.agent.calls[-1]["parts"][0]["data"] == expected_data
    # upstream 只拿到 slug，从不接触联系方式。
    assert flow.upstream.calls == [("list_skills", {"query": "code-review", "limit": 50})]
    assert result.result["parts"][0]["data"]["found"] is True

    ledger_text = flow.ledger.path.read_text(encoding="utf-8")
    assert RAW_PHONE not in ledger_text
    assert MASKED_PHONE not in ledger_text
    assert flow.ledger.verify() == (True, 1, None)


# ------------------------------------------------------------------ 负向：同意


@pytest.mark.parametrize("kind", ["list", "brief"])
@pytest.mark.parametrize("consent_id", [None, "consent-not-granted"])
def test_missing_consent_is_denied_without_downstream_calls(
    flow: Flow, kind: str, consent_id: str | None
) -> None:
    trace_id = f"trace-pd02-missing-{kind}"
    result = _call(flow, kind, consent_id=consent_id, trace_id=trace_id)

    _assert_denied(flow, result, "CONSENT_MISSING")
    assert result.reason_codes == ["CONSENT_MISSING"]
    assert result.trace_id == trace_id
    assert flow.ledger.trace(trace_id)[0]["capability_id"] == (
        SKILLS_TOOL_ID if kind == "list" else SKILL_BRIEF_ID
    )


@pytest.mark.parametrize("kind", ["list", "brief"])
def test_unregistered_actor_is_denied_even_with_valid_consent(flow: Flow, kind: str) -> None:
    flow.gateway.grant_consent(_consent("consent-unregistered", grantee=UNREGISTERED_AIC))

    result = _call(
        flow,
        kind,
        actor=UNREGISTERED_AIC,
        consent_id="consent-unregistered",
        trace_id=f"trace-pd02-actor-{kind}",
    )

    _assert_denied(flow, result, "ACTOR_NOT_ACTIVE")
    assert result.reason_codes == ["ACTOR_NOT_ACTIVE"]


@pytest.mark.parametrize("kind", ["list", "brief"])
def test_revoked_consent_is_denied_without_downstream_calls(consented: Flow, kind: str) -> None:
    flow = consented
    flow.gateway.revoke_consent(CONSENT_ID)

    result = _call(flow, kind, trace_id=f"trace-pd02-revoked-{kind}")

    _assert_denied(flow, result, "CONSENT_REVOKED")
    assert result.reason_codes == ["CONSENT_REVOKED"]


# --------------------------------------------------- declared internal 门槛


@pytest.mark.parametrize("kind", ["list", "brief"])
def test_declared_internal_requires_internal_in_consent(flow: Flow, kind: str) -> None:
    flow.gateway.grant_consent(_consent(data_classes=(DataClass.SENSITIVE_PERSONAL,)))

    result = _call(flow, kind, trace_id=f"trace-pd02-class-no-internal-{kind}")

    _assert_denied(flow, result, "CONSENT_CLASS_MISMATCH")
    assert result.reason_codes == ["CONSENT_CLASS_MISMATCH"]


@pytest.mark.parametrize("kind", ["list", "brief"])
def test_internal_only_consent_allows_phone_free_payload(flow: Flow, kind: str) -> None:
    flow.gateway.grant_consent(_consent(data_classes=(DataClass.INTERNAL,)))

    result = _call(flow, kind, trace_id=f"trace-pd02-class-internal-only-{kind}")

    assert result.allowed is True
    assert result.reason_codes == []
    # 无 phone 时有效级别只有 internal：不触发 MASK。
    assert "MASK" not in result.obligations
    if kind == "list":
        assert len(flow.adapter.mcp.calls) == 1
        assert flow.adapter.agent.calls == []
        assert result.result["count"] == 1
    else:
        assert len(flow.adapter.agent.calls) == 1
        assert flow.adapter.mcp.calls == []
        assert result.result["parts"][0]["data"]["found"] is True
    assert len(flow.upstream.calls) == 1
    assert flow.ledger.verify() == (True, 1, None)


@pytest.mark.parametrize("kind", ["list", "brief"])
def test_phone_without_sensitive_class_in_consent_is_denied(flow: Flow, kind: str) -> None:
    flow.gateway.grant_consent(_consent(data_classes=(DataClass.INTERNAL,)))

    result = _call(
        flow,
        kind,
        contact_phone=RAW_PHONE,
        trace_id=f"trace-pd02-class-phone-{kind}",
    )

    _assert_denied(flow, result, "CONSENT_CLASS_MISMATCH")
    assert result.reason_codes == ["CONSENT_CLASS_MISMATCH"]


# ---------------------------------------------------------- 字段白名单与审计


def test_unregistered_mcp_field_is_rejected_before_downstream(consented: Flow) -> None:
    flow = consented
    result = flow.gateway.invoke_mcp_tool(
        actor=OPERATOR_AIC,
        tool_name=SKILLS_TOOL_ID,
        arguments={"query": "x", "limit": 2, "evil": "y"},
        purpose=PURPOSE,
        consent_id=CONSENT_ID,
        stub=flow.adapter.mcp,
        trace_id="trace-pd02-field",
        declared_classes=("internal",),
    )

    assert result.allowed is False
    assert result.reason_codes == ["FIELD_NOT_REGISTERED"]
    assert result.result is None
    assert result.forwarded_payload is None
    _assert_no_downstream_calls(flow)

    trace = flow.ledger.trace("trace-pd02-field")
    assert len(trace) == 1
    event = trace[0]
    assert event["decision"] == "deny"
    assert event["reasons"] == ["FIELD_NOT_REGISTERED"]
    assert event["seq"] == result.audit_seq
    assert "evil" not in json.dumps(event, ensure_ascii=False)
    assert flow.ledger.verify() == (True, 1, None)


def test_allow_and_deny_records_share_one_verifiable_hash_chain(consented: Flow) -> None:
    flow = consented

    first = flow.adapter.list_skills(
        actor=OPERATOR_AIC,
        consent_id=CONSENT_ID,
        query="code",
        limit=2,
        contact_phone=RAW_PHONE,
        trace_id="trace-pd02-mixed-1",
    )
    second = flow.adapter.list_skills(
        actor=OPERATOR_AIC,
        consent_id=None,
        query="code",
        limit=2,
        trace_id="trace-pd02-mixed-2",
    )
    third = flow.adapter.brief(
        actor=OPERATOR_AIC,
        slug="code-review",
        consent_id=CONSENT_ID,
        contact_phone=RAW_PHONE,
        trace_id="trace-pd02-mixed-3",
    )
    flow.gateway.revoke_consent(CONSENT_ID)
    fourth = flow.adapter.brief(
        actor=OPERATOR_AIC,
        slug="code-review",
        consent_id=CONSENT_ID,
        trace_id="trace-pd02-mixed-4",
    )

    assert [first.allowed, second.allowed, third.allowed, fourth.allowed] == [
        True,
        False,
        True,
        False,
    ]
    assert [first.audit_seq, second.audit_seq, third.audit_seq, fourth.audit_seq] == [
        1,
        2,
        3,
        4,
    ]
    assert flow.ledger.verify() == (True, 4, None)

    records = list(flow.ledger.records())
    assert [record["decision"] for record in records] == ["allow", "deny", "allow", "deny"]
    assert [record["seq"] for record in records] == [1, 2, 3, 4]
    for index in range(1, 5):
        trace = flow.ledger.trace(f"trace-pd02-mixed-{index}")
        assert [record["seq"] for record in trace] == [index]

    # 被拒的两次没有新增下游调用。
    assert len(flow.adapter.mcp.calls) == 1
    assert len(flow.adapter.agent.calls) == 1
    assert flow.upstream.calls == [
        ("list_skills", {"query": "code", "limit": 2}),
        ("list_skills", {"query": "code-review", "limit": 50}),
    ]

    ledger_text = flow.ledger.path.read_text(encoding="utf-8")
    assert RAW_PHONE not in ledger_text
    assert MASKED_PHONE not in ledger_text
    for record in records:
        serialized = json.dumps(record, ensure_ascii=False)
        assert RAW_PHONE not in serialized
        assert MASKED_PHONE not in serialized
