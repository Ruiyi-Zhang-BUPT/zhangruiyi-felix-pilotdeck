"""pilotdeck_acps：PilotDeck 技能目录/技能简介的 ACPs-R 侧车适配包。"""

from .adapter import (
    AGENT_AIC,
    OPERATOR_AIC,
    PURPOSE,
    SKILL_BRIEF_ID,
    SKILLS_TOOL_ID,
    PilotDeckACPS,
)
from .upstream import (
    HttpPilotDeck,
    PilotDeckUnavailable,
    PilotDeckUpstream,
    StubPilotDeck,
)

__version__ = "0.1.0"

__all__ = [
    "AGENT_AIC",
    "OPERATOR_AIC",
    "PURPOSE",
    "SKILL_BRIEF_ID",
    "SKILLS_TOOL_ID",
    "HttpPilotDeck",
    "PilotDeckACPS",
    "PilotDeckUnavailable",
    "PilotDeckUpstream",
    "StubPilotDeck",
    "__version__",
]
