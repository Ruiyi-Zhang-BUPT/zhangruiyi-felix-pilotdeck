"""PilotDeck ACPs-R 侧车适配层：登记技能目录（MCP）与技能简介（A2A）能力。

本模块只负责能力声明与登记；经网关的 ``list_skills`` / ``brief`` 业务方法在 ticket 02
实现。构造 ``PilotDeckACPS`` **不会**自动登记，必须显式调用 ``register()``。
"""

from __future__ import annotations

from typing import Any

from acps_refactored.adapters.a2a import A2AAgentStub
from acps_refactored.adapters.mcp import McpToolStub
from acps_refactored.gateway import ACPsGateway
from acps_refactored.models import ActorState, CapabilityRecord, DataClass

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
        )
        #: MCP 下游（技能目录）；handler 为 ticket 02 之前的占位转发。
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

    # ---------------------------------------------------------- 下游占位 handler

    def _handle_skills_list(self, arguments: dict) -> Any:
        """ticket 01 占位：转发 query/limit 到上游；完整适配在 ticket 02 完成。"""
        return self.upstream.list_skills(
            query=arguments.get("query", ""),
            limit=arguments.get("limit", 20),
        )
