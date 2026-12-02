"""AI Marketing Team: a multi-agent marketing department powered by Claude."""

from .brief import BusinessBrief, BriefError, load_brief
from .team import MarketingTeam, TeamResult

__all__ = [
    "BusinessBrief",
    "BriefError",
    "load_brief",
    "MarketingTeam",
    "TeamResult",
]

__version__ = "0.1.0"
