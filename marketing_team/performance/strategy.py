"""Run the Performance Strategist and decide when it should run on its own."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..agents import AgentOutput, StrategistAgent
from ..brief import BusinessBrief
from ..llm import LLMClient
from ..models import ModelChoice
from ..skills import SkillLibrary
from .analysis import Analysis, to_markdown

AUTO_MIN_HOURS = 24  # run automatically at most once a day, to keep costs predictable


@dataclass
class SavedStrategy:
    created_at: str
    status_when_made: str
    business: str
    model: str
    effort: str
    content: str
    path: str
    trigger: str = "manual"   # manual | auto
    error: str | None = None
    cost: float | None = None


class StrategyStore:
    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder) / "strategies"

    def save(self, s: SavedStrategy) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromisoformat(s.created_at).strftime("%Y%m%d-%H%M%S")
        path = self.folder / f"strategy-{stamp}.json"
        n = 2
        while path.exists():
            path = self.folder / f"strategy-{stamp}-{n}.json"
            n += 1
        s.path = path.name
        path.write_text(json.dumps(s.__dict__, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    def all(self) -> list[SavedStrategy]:
        if not self.folder.is_dir():
            return []
        items = []
        for p in self.folder.glob("strategy-*.json"):
            try:
                items.append(SavedStrategy(**json.loads(p.read_text(encoding="utf-8"))))
            except (ValueError, TypeError):
                continue
        return sorted(items, key=lambda s: s.created_at, reverse=True)

    def latest(self) -> SavedStrategy | None:
        items = self.all()
        return items[0] if items else None


def should_auto_run(analysis: Analysis, latest: SavedStrategy | None, *, enabled: bool,
                    now: datetime | None = None, min_hours: int = AUTO_MIN_HOURS) -> tuple[bool, str]:
    """Return (run?, reason). Runs only when enabled, the numbers say 'not working',
    and the last strategy is older than ``min_hours``."""
    if not enabled:
        return False, "Automatic strategy updates are turned off."
    if analysis.status != "not_working":
        return False, "Performance doesn't need a new strategy right now."
    now = now or datetime.now()
    if latest is not None:
        age = now - datetime.fromisoformat(latest.created_at)
        if age < timedelta(hours=min_hours):
            wait = timedelta(hours=min_hours) - age
            return False, f"A strategy was made {age.seconds // 3600}h ago; next automatic update in about {wait.seconds // 3600 + 1}h."
    return True, "Performance is down, so the Strategist is updating the plan."


def run_strategist(
    client: LLMClient,
    brief: BusinessBrief,
    analysis: Analysis,
    choice: ModelChoice,
    *,
    plan_text: str = "",
    previous: SavedStrategy | None = None,
    trigger: str = "manual",
    skills: "SkillLibrary | None" = None,
) -> SavedStrategy:
    agent = StrategistAgent()
    if skills is not None:
        agent.skills_text = skills.text_for("strategist")
    context = {
        "plan": AgentOutput("plan", "Current marketing plan",
                            content=plan_text or "No saved plan yet: judge the numbers on their own."),
        "metrics": AgentOutput("metrics", "Performance scorecard", content=to_markdown(analysis)),
    }
    if previous and not previous.error:
        context["previous_strategy"] = AgentOutput(
            "previous_strategy", f"Previous strategy ({previous.created_at[:10]})", content=previous.content)
    out = agent.run(client, brief, context, choice, web_search=False)
    return SavedStrategy(
        created_at=datetime.now().replace(microsecond=0).isoformat(),
        status_when_made=analysis.status,
        business=brief.business_name,
        model=choice.model,
        effort=choice.effort,
        content=out.content,
        path="",
        trigger=trigger,
        error=out.error,
        cost=out.estimated_cost,
    )
