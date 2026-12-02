"""Runs the agents in the right order.

    Research
      -> [Listings | Social | Ads & Email | Meta Ads]    (in parallel)
      -> automatic checks -> Reviewer -> revisions        (repeat up to N rounds)
      -> final automatic checks -> Director

Each agent uses its own model and effort level (see ``models.py``). The review
loop is Anthropic's "evaluator-optimizer" pattern: one call writes, another
evaluates against a rubric and sends feedback, the writer revises.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .agents import AGENTS, SPECIALISTS, AgentOutput, parse_review
from .brief import BusinessBrief
from .checks import Finding, has_errors, render_findings, run_checks
from .images import DEFAULT_IMAGE_MODEL, DEFAULT_QUALITY, AdImage, ImageClient, make_ad_images
from .llm import LLMClient, Usage
from .models import DEFAULT_PRESET, ModelChoice, resolve_choices
from .skills import SkillLibrary

ALL_ROLES = ("research", *SPECIALISTS)
TITLES = {key: cls.title for key, cls in AGENTS.items()}

ProgressFn = Callable[[str, str], None]  # (agent title, status message)
# (agent key, state, details). States: working, revising, done, failed, skipped.
EventFn = Callable[[str, str, dict], None]


@dataclass
class ReviewRound:
    number: int
    review: AgentOutput
    findings: list[Finding]
    revised: list[str] = field(default_factory=list)
    approved: list[str] = field(default_factory=list)


@dataclass
class TeamResult:
    brief: BusinessBrief
    choices: dict[str, ModelChoice]
    outputs: dict[str, AgentOutput] = field(default_factory=dict)
    drafts: dict[str, list[AgentOutput]] = field(default_factory=dict)  # replaced versions
    rounds: list[ReviewRound] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)  # final automatic check
    warnings: list[str] = field(default_factory=list)
    images: list[AdImage] = field(default_factory=list)
    seconds: float = 0.0
    skills: dict[str, list[str]] = field(default_factory=dict)  # agent -> skill names used

    def all_calls(self) -> list[AgentOutput]:
        """Every API call made in the run (final outputs, replaced drafts, reviews)."""
        calls = list(self.outputs.values())
        for versions in self.drafts.values():
            calls += versions
        calls += [r.review for r in self.rounds]
        return calls

    @property
    def usage(self) -> Usage:
        total = Usage()
        for out in self.all_calls():
            total = total + out.usage
        return total

    @property
    def estimated_cost(self) -> float | None:
        """Sum of every call's token cost, or None if any model's price is unknown."""
        costs = [o.estimated_cost for o in self.all_calls()]
        if not costs or any(c is None for c in costs):
            return None
        return sum(costs)  # type: ignore[arg-type]

    @property
    def failed(self) -> list[AgentOutput]:
        return [o for o in self.outputs.values() if not o.ok]


def _checks_output(findings: list[Finding]) -> AgentOutput:
    return AgentOutput("checks", "Automatic copy checks", content=render_findings(findings, TITLES))


class MarketingTeam:
    def __init__(
        self,
        client: LLMClient,
        *,
        roles: Iterable[str] = ALL_ROLES,
        include_director: bool = True,
        revision_rounds: int = 1,
        choices: dict[str, ModelChoice] | None = None,
        web_search: bool = True,
        max_searches: int = 5,
        max_parallel: int = 4,
        progress: ProgressFn | None = None,
        on_event: EventFn | None = None,
        images: int = 0,
        image_client: ImageClient | None = None,
        image_sizes: tuple[str, ...] = ("square",),
        image_model: str = DEFAULT_IMAGE_MODEL,
        image_quality: str = DEFAULT_QUALITY,
        image_base_dir: "Path | None" = None,
        skills: "SkillLibrary | None" = None,
    ) -> None:
        roles = list(dict.fromkeys(roles))  # de-duplicate, keep order
        unknown = [r for r in roles if r not in ALL_ROLES]
        if unknown:
            raise ValueError(
                f"Unknown role(s): {', '.join(unknown)}. Choose from: {', '.join(ALL_ROLES)}"
            )
        if not roles:
            raise ValueError("Pick at least one role for the team.")
        if not 0 <= revision_rounds <= 3:
            raise ValueError("revision_rounds must be between 0 and 3.")
        self.client = client
        self.roles = roles
        self.include_director = include_director
        self.revision_rounds = revision_rounds
        self.choices = choices or resolve_choices(DEFAULT_PRESET)
        needed = [*roles, "director"] + (["reviewer"] if revision_rounds else [])
        missing = [k for k in needed if k not in self.choices]
        if missing:
            raise ValueError(f"No model chosen for: {', '.join(missing)}")
        self.web_search = web_search
        self.max_searches = max_searches
        self.max_parallel = max(1, max_parallel)
        self.progress = progress or (lambda _title, _msg: None)
        self.on_event = on_event or (lambda _key, _state, _info: None)
        if images and image_client is None:
            raise ValueError("images > 0 needs an image_client.")
        self.images = images
        self.image_client = image_client
        self.image_sizes = image_sizes
        self.image_model = image_model
        self.image_quality = image_quality
        self.image_base_dir = image_base_dir
        self.skills = skills

    # ------------------------------------------------------------ helpers
    def _report(self, title: str, out: AgentOutput, took: float) -> None:
        info = {"seconds": round(took, 1), "model": out.model, "effort": out.effort,
                "input_tokens": out.usage.input_tokens, "output_tokens": out.usage.output_tokens,
                "cost": out.estimated_cost, "version": out.version, "truncated": out.truncated}
        if out.ok:
            note = " (hit the length limit; output may be cut off)" if out.truncated else ""
            self.progress(title, f"done in {took:.0f}s{note}")
            self.on_event(out.key, "done", info)
        else:
            self.progress(title, f"FAILED: {out.error}")
            self.on_event(out.key, "failed", {**info, "error": out.error})

    def _agent(self, key: str):
        agent = AGENTS[key]()
        agent.team_roles = tuple(self.roles)
        if self.skills is not None:
            agent.skills_text = self.skills.text_for(key)
        return agent

    def _run_one(self, key: str, brief: BusinessBrief, context: dict[str, AgentOutput]) -> AgentOutput:
        agent = self._agent(key)
        choice = self.choices[key]
        self.progress(agent.title, f"working ({choice.label()})...")
        self.on_event(key, "working", {"model": choice.model, "effort": choice.effort})
        start = time.monotonic()
        out = agent.run(
            self.client, brief, context, choice,
            web_search=self.web_search, max_searches=self.max_searches,
        )
        self._report(agent.title, out, time.monotonic() - start)
        return out

    def _revise_one(
        self, key: str, brief: BusinessBrief, context: dict[str, AgentOutput],
        previous: AgentOutput, feedback: str, findings: list[Finding],
    ) -> AgentOutput:
        agent = self._agent(key)
        choice = self.choices[key]
        self.progress(agent.title, f"revising draft {previous.version} ({choice.label()})...")
        self.on_event(key, "revising", {"model": choice.model, "effort": choice.effort,
                                        "version": previous.version + 1})
        start = time.monotonic()
        own = [f for f in findings if f.section == key]
        out = agent.revise(
            self.client, brief, context, choice, previous, feedback, render_findings(own, TITLES)
        )
        self._report(agent.title, out, time.monotonic() - start)
        return out

    def _make_images(self, brief: BusinessBrief, result: TeamResult) -> tuple[list[AdImage], list[str]]:
        meta = result.outputs.get("meta")
        if meta is None or not meta.ok:
            self.on_event("images", "skipped", {"reason": "no Meta ads to illustrate"})
            return [], ["Image agent skipped: it needs the Meta Ads agent's ad concepts."]
        self.progress("Image Agent", f"making up to {self.images * len(self.image_sizes)} image(s) "
                                     f"with {self.image_model}...")
        self.on_event("images", "working", {"model": self.image_model, "effort": self.image_quality})
        start = time.monotonic()
        made, warnings = make_ad_images(
            self.image_client, brief, meta.content, count=self.images,  # type: ignore[arg-type]
            sizes=self.image_sizes, model=self.image_model, quality=self.image_quality,
            base_dir=self.image_base_dir,
        )
        ok = sum(1 for i in made if i.error is None)
        state = "done" if made and ok else ("failed" if made else "skipped")
        self.progress("Image Agent", f"{ok} of {len(made)} image(s) made" + (f"; {warnings[0]}" if warnings else ""))
        self.on_event("images", state, {"seconds": round(time.monotonic() - start, 1), "made": ok,
                                        "model": self.image_model, "effort": self.image_quality,
                                        "error": warnings[0] if warnings and not ok else None})
        return made, warnings

    def _parallel(self, fn, keys: list[str], *args_per_key) -> dict[str, AgentOutput]:
        with ThreadPoolExecutor(max_workers=min(self.max_parallel, len(keys))) as pool:
            futures = {k: pool.submit(fn, k, *args_per_key[i]) for i, k in enumerate(keys)}
            return {k: futures[k].result() for k in keys}  # stable order

    def _texts(self, result: TeamResult) -> dict[str, str]:
        return {k: o.content for k, o in result.outputs.items() if o.ok}

    # ---------------------------------------------------------------- run
    def run(self, brief: BusinessBrief) -> TeamResult:
        start = time.monotonic()
        result = TeamResult(brief=brief, choices=self.choices)
        if self.skills is not None:
            used = [*self.roles, *(["reviewer"] if self.revision_rounds else []),
                    *(["director"] if self.include_director else [])]
            result.skills = {k: self.skills.names_for(k) for k in used if self.skills.names_for(k)}
            result.warnings += [f"Skills: {w}" for w in self.skills.warnings]

        # Step 1: research first, because everyone else builds on it.
        if "research" in self.roles:
            result.outputs["research"] = self._run_one("research", brief, result.outputs)

        # Step 2: the specialists draft at the same time, each reading the research.
        specialists = [r for r in SPECIALISTS if r in self.roles]
        if specialists:
            snapshot = dict(result.outputs)
            drafts = self._parallel(self._run_one, specialists, *[(brief, snapshot)] * len(specialists))
            result.outputs.update(drafts)

        # Step 3: check -> review -> revise, up to N rounds.
        for number in range(1, self.revision_rounds + 1):
            ready = [k for k in specialists if result.outputs[k].ok]
            if not ready:
                break
            findings = run_checks(brief, self._texts(result))
            context = {**result.outputs, "checks": _checks_output(findings)}
            review = self._run_one("reviewer", brief, context)
            rnd = ReviewRound(number, review, findings)
            result.rounds.append(rnd)
            if not review.ok:
                result.warnings.append(f"Review round {number} failed, so drafts were not revised.")
                break

            decisions = parse_review(review.content)
            to_revise: dict[str, str] = {}
            for key in ready:
                decision = decisions.get(key)
                forced = has_errors(findings, key)
                if decision is None and not forced:
                    result.warnings.append(
                        f"Round {number}: reviewer gave no feedback block for '{key}'; kept as is."
                    )
                    rnd.approved.append(key)
                elif forced or decision.status == "REVISE":
                    feedback = decision.feedback if decision else ""
                    if forced and decision and decision.status == "APPROVED":
                        feedback = "Fix the automatic check errors below. " + feedback
                    to_revise[key] = feedback
                else:
                    rnd.approved.append(key)

            if not to_revise:
                self.progress(TITLES["reviewer"], f"round {number}: all drafts approved")
                break

            keys = list(to_revise)
            snapshot = dict(result.outputs)
            revised = self._parallel(
                self._revise_one, keys,
                *[(brief, snapshot, snapshot[k], to_revise[k], findings) for k in keys],
            )
            for key, new in revised.items():
                if new.ok:
                    result.drafts.setdefault(key, []).append(result.outputs[key])
                    result.outputs[key] = new
                    rnd.revised.append(key)
                else:
                    # Keep the previous draft but count the failed call's cost.
                    result.drafts.setdefault(key, []).append(new)
                    result.warnings.append(
                        f"Round {number}: revising {TITLES[key]} failed ({new.error}); kept the earlier draft."
                    )

        # Step 4: final automatic check, then the director writes the plan while the
        # image agent (if turned on) makes ad pictures, at the same time.
        result.findings = run_checks(brief, self._texts(result))
        with ThreadPoolExecutor(max_workers=2) as pool:
            director = None
            if self.include_director and any(o.ok for o in result.outputs.values()):
                context = {**result.outputs, "checks": _checks_output(result.findings)}
                if result.rounds and result.rounds[-1].review.ok:
                    context["reviewer"] = result.rounds[-1].review
                director = pool.submit(self._run_one, "director", brief, context)
            images = pool.submit(self._make_images, brief, result) if self.images else None
            if director is not None:
                result.outputs["director"] = director.result()
            if images is not None:
                result.images, image_warnings = images.result()
                result.warnings += image_warnings

        result.seconds = time.monotonic() - start
        return result
