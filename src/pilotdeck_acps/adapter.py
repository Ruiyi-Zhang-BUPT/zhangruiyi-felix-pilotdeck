"""PilotDeck ACPs-R 侧车适配层：登记并调用技能目录（MCP）与技能简介（A2A）能力。

``list_skills`` / ``brief`` 只构造最小入参并交给 ``ACPsGateway``：同意、目的、分级、
字段白名单、默认脱敏与审计都由共享核心执行。可选 ``contact_phone`` 只进入网关的
原始参数 / 原始 A2A message（供其检测 ``sensitive_personal`` 并默认脱敏），
**绝不**转发给 upstream。下游 handler 只返回白名单字段（slug/name/description/scope）。

构造 ``PilotDeckACPS`` **不会**自动登记，必须显式调用 ``register()``。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from acps_refactored.adapters.a2a import A2AAgentStub
from acps_refactored.adapters.mcp import McpToolStub
from acps_refactored.gateway import ACPsGateway
from acps_refactored.models import (
    ActorState,
    CapabilityRecord,
    DataClass,
    InvocationResult,
)

from .upstream import PilotDeckUpstream, StubPilotDeck

__all__ = [
    "AGENT_AIC",
    "OPERATOR_AIC",
    "PURPOSE",
    "SKILL_BRIEF_ID",
    "SKILLS_TOOL_ID",
    "PilotDeckACPS",
]

#: PilotDeck 技能能力提供方（demo）AIC。
AGENT_AIC = "1.2.156.3088.1.1.34C2.478BE1.3GF548.0JTR"
#: 操作者（同意 grantee / 调用 actor，demo）AIC。
OPERATOR_AIC = "1.2.156.3088.1.1.34C2.478BDF.3GF600.1BZJ"

#: MCP 技能目录工具 id。
SKILLS_TOOL_ID = "pilotdeck.skills.list"
#: A2A 技能简介能力 id。
SKILL_BRIEF_ID = "pilotdeck.skill.brief"
#: 两个能力共用的用途。
PURPOSE = "skill-discovery"

AGENT_NAME = "PilotDeck Skill Agent"
BRIEF_SKILL_NAME = "PilotDeck 技能简介"

_SKILLS_TOOL_DESCRIPTION = (
    "PilotDeck 技能目录（技能发现）：按可选 query 过滤本机技能，"
    "返回精简后的 slug、name、description、scope。"
)
_BRIEF_DESCRIPTION = (
    "PilotDeck 技能简介：按精确 slug 返回技能的名称、描述与 scope。"
)

#: MCP tools/list 的工具声明；字段白名单 query/limit/contact_phone 由 inputSchema 决定。
_SKILLS_TOOL: dict[str, Any] = {
    "name": SKILLS_TOOL_ID,
    "description": _SKILLS_TOOL_DESCRIPTION,
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "按 slug、名称、描述做子串过滤；空串返回全部。",
            },
            "limit": {
                "type": "integer",
                "description": "最多返回条数（默认 20）。",
            },
            "contact_phone": {
                "type": "string",
                "description": "可选合成联系电话；属于 sensitive_personal，默认脱敏。",
            },
        },
    },
}

#: A2A Agent Card 的 skills[] 声明。
_BRIEF_SKILL: dict[str, Any] = {
    "id": SKILL_BRIEF_ID,
    "name": BRIEF_SKILL_NAME,
    "description": _BRIEF_DESCRIPTION,
}


class PilotDeckACPS:
    """PilotDeck 侧车：装配 A2A/MCP 下游 stub，并在 ACPs 网关登记两个能力。"""

    def __init__(
        self,
        gateway: ACPsGateway,
        upstream: PilotDeckUpstream | None = None,
    ) -> None:
        self.gateway = gateway
        self.upstream: PilotDeckUpstream = (
            upstream if upstream is not None else StubPilotDeck()
        )
        #: A2A 下游（技能简介）；send_message handler 在 ticket 02 接入。
        self.agent = A2AAgentStub(
            agent_aic=AGENT_AIC,
            name=AGENT_NAME,
            description="PilotDeck 本地工作台的技能简介 A2A 端点。",
            skills=[dict(_BRIEF_SKILL)],
            handler=self._handle_brief,
        )
        #: MCP 下游（技能目录）。
        self.mcp = McpToolStub(
            [dict(_SKILLS_TOOL)],
            handlers={SKILLS_TOOL_ID: self._handle_skills_list},
        )

    def register(self) -> list[CapabilityRecord]:
        """登记 A2A 技能简介与 MCP 技能目录，并把调用方 actor 置为 ACTIVE。

        显式调用；不写审计。返回按登记顺序排列的能力记录（A2A 在前，MCP 在后）。

        技能元数据本身按 ``internal`` 声明；能力上限取 ``SENSITIVE_PERSONAL``，
        因为可选的合成 ``contact_phone`` 会被核心检测为 ``sensitive_personal``，
        只有上限覆盖它才能进入默认的 MASK 路径（而不是被级别门槛直接拒绝）。
        """
        records = self.gateway.register_a2a_agent(
            AGENT_AIC,
            self.agent.agent_card(),
            allowed_purposes=(PURPOSE,),
            max_data_class=DataClass.SENSITIVE_PERSONAL,
            allow_raw_sensitive=False,
        )
        records = list(records) + list(
            self.gateway.register_mcp_server(
                AGENT_AIC,
                self.mcp.list_tools(),
                allowed_purposes=(PURPOSE,),
                max_data_class=DataClass.SENSITIVE_PERSONAL,
                allow_raw_sensitive=False,
            )
        )
        # 提供方 AIC 与同意 grantee/调用 actor（操作者）都要处于 ACTIVE，
        # 否则经网关的允许路径会全部落到 ACTOR_NOT_ACTIVE。
        self.gateway.register_actor(AGENT_AIC, ActorState.ACTIVE)
        self.gateway.register_actor(OPERATOR_AIC, ActorState.ACTIVE)
        return records

    # -------------------------------------------------------------- 经网关的调用

    def list_skills(
        self,
        *,
        actor: str,
        consent_id: str | None,
        query: str = "",
        limit: int = 10,
        contact_phone: str | None = None,
        trace_id: str | None = None,
    ) -> InvocationResult:
        """经 MCP 网关查询技能目录（``pilotdeck.skills.list``）。

        ``arguments`` 恒为 ``{"query": query, "limit": limit}``；只有
        ``contact_phone is not None`` 时才加入该键。技能元数据按 ``internal`` 声明，
        可选的合成手机号由核心检测为 ``sensitive_personal`` 并按同意决定是否 MASK。
        """
        arguments: dict[str, Any] = {"query": query, "limit": limit}
        if contact_phone is not None:
            arguments["contact_phone"] = contact_phone
        return self.gateway.invoke_mcp_tool(
            tool_name=SKILLS_TOOL_ID,
            arguments=arguments,
            purpose=PURPOSE,
            consent_id=consent_id,
            stub=self.mcp,
            trace_id=trace_id,
            declared_classes=("internal",),
            actor=actor,
        )

    def brief(
        self,
        *,
        actor: str,
        slug: str,
        consent_id: str | None,
        contact_phone: str | None = None,
        trace_id: str | None = None,
    ) -> InvocationResult:
        """经 A2A 网关请求技能简介（``pilotdeck.skill.brief``）。

        message 为 ``ROLE_USER`` + 单个 ``data`` part：``{"slug": slug}``，仅在
        ``contact_phone is not None`` 时附加该键。整条 message 交给核心评估与默认脱敏。
        """
        data: dict[str, Any] = {"slug": slug}
        if contact_phone is not None:
            data["contact_phone"] = contact_phone
        message: dict[str, Any] = {
            "messageId": uuid.uuid4().hex,
            "role": "ROLE_USER",
            "parts": [{"data": data}],
        }
        return self.gateway.invoke_a2a_skill(
            skill_id=SKILL_BRIEF_ID,
            message=message,
            purpose=PURPOSE,
            consent_id=consent_id,
            agent=self.agent,
            trace_id=trace_id,
            declared_classes=("internal",),
            actor=actor,
        )

    # ----------------------------------------------------------------- 下游 handler

    def _handle_skills_list(self, arguments: dict) -> dict[str, Any]:
        """MCP 下游：只转发 query/limit，并把上游目录收敛为公开三字段。

        ``contact_phone``（若经网关脱敏后仍存在）不传给 upstream。
        """
        catalog = self.upstream.list_skills(
            query=arguments.get("query", ""),
            limit=arguments.get("limit", 20),
        )
        return _normalize_catalog(catalog)

    def _handle_brief(self, message: dict) -> dict[str, Any]:
        """A2A 下游：按精确 slug（回退 casefold）从上游目录取安全简介。

        命中返回 A2A message 形状（``parts[0]["data"] = {"found": True, "skill": ...}``，
        skill 仅含 slug/name/description/scope）；未命中返回
        ``{"found": False, "slug": slug}``。绝对路径、mtime、raw 等字段不会出现。
        """
        slug = _message_slug(message)
        catalog = self.upstream.list_skills(query=slug, limit=50)
        skill = _find_skill(catalog, slug)
        if skill is None:
            return {"found": False, "slug": slug}
        return {
            "kind": "message",
            "messageId": uuid.uuid4().hex,
            "role": "ROLE_AGENT",
            "parts": [{"data": {"found": True, "skill": skill}}],
        }


def _public_skill(raw: Any) -> dict[str, str] | None:
    """把一条技能摘要收敛为四字段白名单；没有非空字符串 slug 的条目返回 None。"""
    if not isinstance(raw, Mapping):
        return None
    slug = raw.get("slug")
    if not isinstance(slug, str) or not slug:
        return None
    name = raw.get("name")
    description = raw.get("description")
    scope = raw.get("scope")
    return {
        "slug": slug,
        "name": name if isinstance(name, str) and name else slug,
        "description": description if isinstance(description, str) else "",
        "scope": scope if isinstance(scope, str) else "",
    }


def _normalize_catalog(raw: Any) -> dict[str, Any]:
    """把上游目录响应收敛为 ``{"count", "items", "engine"}``（丢弃任何额外字段）。"""
    items: list[dict[str, str]] = []
    engine: Any = None
    if isinstance(raw, Mapping):
        raw_items = raw.get("items")
        if isinstance(raw_items, list):
            for entry in raw_items:
                skill = _public_skill(entry)
                if skill is not None:
                    items.append(skill)
        engine = raw.get("engine")
    return {
        "count": len(items),
        "items": items,
        "engine": engine if isinstance(engine, str) and engine else "stub",
    }


def _find_skill(catalog: Any, slug: str) -> dict[str, str] | None:
    """先找 slug 完全一致的条目，再回退到 casefold 一致；只返回公开字段。"""
    if not isinstance(catalog, Mapping):
        return None
    raw_items = catalog.get("items")
    if not isinstance(raw_items, list):
        return None
    skills = [
        skill
        for entry in raw_items
        if (skill := _public_skill(entry)) is not None
    ]
    for skill in skills:
        if skill["slug"] == slug:
            return skill
    folded = slug.casefold()
    for skill in skills:
        if skill["slug"].casefold() == folded:
            return skill
    return None


def _message_slug(message: Any) -> str:
    """从已通过 A2A 校验的 message 里取出 ``parts[0]["data"]["slug"]``。"""
    if not isinstance(message, Mapping):
        return ""
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        return ""
    first = parts[0]
    if not isinstance(first, Mapping):
        return ""
    data = first.get("data")
    if not isinstance(data, Mapping):
        return ""
    slug = data.get("slug")
    return slug if isinstance(slug, str) else ""
