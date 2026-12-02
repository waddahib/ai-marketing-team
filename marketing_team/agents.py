"""The marketing team members.

Each agent is a role with its own instructions (system prompt), a list of
teammates whose work it reads, and an output section in the final report.
To add a new role, subclass ``Agent`` and register it in ``AGENTS``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import ClassVar

from .brief import BusinessBrief
from .llm import LLMClient, Source, Usage
from .models import ModelChoice
from .rubric import rubric_markdown

SHARED_RULES = """\
Rules for everyone on the team:
- Write in the language(s) listed in the brief. If more than one, give each piece in every language.
- Match the brand voice in the brief.
- Never invent facts about the business: prices, specs, certifications, reviews, discounts,
  shipping times or awards. If you need a detail the brief does not give, write a sensible
  placeholder and mark it like this: [CONFIRM: what the owner must check].
- Never invent statistics or market numbers. Only state figures you found in a cited source.
- Respect everything in the brief's "Avoid" list, and do not make medical or health claims.
- Format your answer in clean Markdown with the exact section headings you are given.
- Be specific and ready to use: real copy, not advice about how to write copy.
"""


@dataclass
class AgentOutput:
    key: str
    title: str
    content: str = ""
    sources: list[Source] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    truncated: bool = False
    error: str | None = None
    model: str = ""
    effort: str = ""
    version: int = 1  # 1 = first draft, 2 = after one revision, ...

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def estimated_cost(self) -> float | None:
        return self.usage.estimated_cost(self.model)

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "title": self.title,
            "content": self.content,
            "sources": [{"title": s.title, "url": s.url} for s in self.sources],
            "usage": {
                "input_tokens": self.usage.input_tokens,
                "output_tokens": self.usage.output_tokens,
                "web_searches": self.usage.web_searches,
            },
            "truncated": self.truncated,
            "error": self.error,
            "model": self.model,
            "effort": self.effort,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AgentOutput":
        u = d.get("usage") or {}
        return cls(
            key=d["key"],
            title=d.get("title", d["key"]),
            content=d.get("content", ""),
            sources=[Source(s.get("title", ""), s["url"]) for s in d.get("sources", [])],
            usage=Usage(u.get("input_tokens", 0), u.get("output_tokens", 0), u.get("web_searches", 0)),
            truncated=d.get("truncated", False),
            error=d.get("error"),
            model=d.get("model", ""),
            effort=d.get("effort", ""),
            version=d.get("version", 1),
        )


class Agent:
    key: ClassVar[str]
    title: ClassVar[str]
    role: ClassVar[str]
    reads_from: ClassVar[tuple[str, ...]] = ()
    uses_web_search: ClassVar[bool] = False
    # Which roles are on this run's team; set by MarketingTeam so agents can avoid overlap.
    team_roles: tuple[str, ...] = ()
    # Expert guides from skills/ (see marketing_team/skills.py); set by MarketingTeam.
    skills_text: str = ""

    def system_prompt(self, brief: BusinessBrief) -> str:
        base = f"{self.role}\n\n{SHARED_RULES}"
        return f"{base}\n\n{self.skills_text}" if self.skills_text else base

    def task(self, brief: BusinessBrief) -> str:
        raise NotImplementedError

    def build_prompt(self, brief: BusinessBrief, context: dict[str, AgentOutput]) -> str:
        parts = [brief.to_markdown()]
        for key in self.reads_from:
            out = context.get(key)
            if out and out.ok and out.content:
                label = "From your teammate" if key in AGENTS else "Team input"
                parts.append(f"\n---\n# {label}: {out.title}\n\n{out.content}")
        parts.append(f"\n---\n# Your task\n{self.task(brief)}")
        return "\n".join(parts)

    def _call(
        self,
        client: LLMClient,
        brief: BusinessBrief,
        prompt: str,
        choice: ModelChoice,
        *,
        label: str,
        web_search: bool,
        max_searches: int,
        version: int = 1,
    ) -> AgentOutput:
        try:
            response = client.complete(
                system=self.system_prompt(brief),
                prompt=prompt,
                model=choice.model,
                effort=choice.effort,
                max_tokens=choice.max_tokens,
                web_search=web_search and self.uses_web_search,
                max_searches=max_searches,
                label=label,
            )
        except Exception as exc:  # keep the rest of the team running
            return AgentOutput(
                self.key, self.title, error=f"{type(exc).__name__}: {exc}",
                model=choice.model, effort=choice.effort, version=version,
            )
        return AgentOutput(
            key=self.key,
            title=self.title,
            content=response.text,
            sources=response.sources,
            usage=response.usage,
            truncated=response.truncated,
            model=choice.model,
            effort=choice.effort,
            version=version,
        )

    def run(
        self,
        client: LLMClient,
        brief: BusinessBrief,
        context: dict[str, AgentOutput],
        choice: ModelChoice,
        *,
        web_search: bool = True,
        max_searches: int = 5,
    ) -> AgentOutput:
        return self._call(
            client, brief, self.build_prompt(brief, context), choice,
            label=self.key, web_search=web_search, max_searches=max_searches,
        )

    def revise(
        self,
        client: LLMClient,
        brief: BusinessBrief,
        context: dict[str, AgentOutput],
        choice: ModelChoice,
        previous: AgentOutput,
        feedback: str,
        check_report: str,
    ) -> AgentOutput:
        """Rewrite a previous draft using the reviewer's feedback (evaluator-optimizer loop)."""
        prompt = "\n".join([
            self.build_prompt(brief, context),
            "\n---\n# Your previous draft\n",
            previous.content,
            "\n---\n# Feedback from the quality reviewer\n",
            feedback.strip() or "Fix the automatic check findings below.",
            "\n---\n# Automatic check findings for your section\n",
            check_report,
            "\n---\n# Revise\n"
            "Rewrite your complete section, applying every fix above. Remove or replace every word "
            "flagged as an error. Keep everything that was already good. Use the same section "
            "headings as your task. Return only the revised section, with no notes about what changed.",
        ])
        # Revisions don't re-run web search; the research is already in context.
        return self._call(
            client, brief, prompt, choice, label=f"{self.key}_revise",
            web_search=False, max_searches=0, version=previous.version + 1,
        )


class ResearchAgent(Agent):
    key = "research"
    title = "Market & Competitor Research"
    uses_web_search = True
    role = """\
You are the Market Research Analyst on a small, sharp marketing team. You find out who the
customers are, what they want, who the competitors are and how this business can win.
Use web search to look at real competitors, real prices, marketplace listings, reviews and
trends in the brief's markets. Cite what you find. If you could not search, say clearly at
the top that your findings are general knowledge and must be verified."""

    def task(self, brief: BusinessBrief) -> str:
        return """\
Research this business's market and write a research brief your teammates will use.
Use exactly these sections:

## Market snapshot
What is happening in this category in the brief's markets right now (only cited figures).

## Target customer profiles
1-3 customer types. For each: who they are, what they want, their pains, their objections
to buying, and the exact words and phrases they use (from reviews, forums, searches).

## Competitors
A table: Competitor | Where they sell | Price range | Positioning | Strengths | Weaknesses.
Only real competitors you found or that the brief names.

## Keywords and hashtags
Search terms buyers use (marketplace and Google), grouped by intent, plus relevant hashtags.

## Positioning recommendation
How this business should stand out, and why. One sentence positioning statement.

## Key messages
The 3-5 messages every teammate should repeat."""


class ListingAgent(Agent):
    key = "listing"
    title = "Product Listings"
    reads_from = ("research",)
    role = """\
You are the E-commerce Copywriter. You write product listings that rank in search and
convert browsers into buyers, for Amazon and for online stores (Shopify, websites)."""

    def task(self, brief: BusinessBrief) -> str:
        if brief.sells_on_amazon:
            channel = """\
For EACH product write an Amazon listing:
### <Product name>
- **Title:** brand + product + key feature + size/variant. Keep it concise and readable;
  add [CONFIRM: check title length limit for this category in Seller Central].
- **Bullet points:** 5 bullets, each starting with a short CAPITALISED benefit.
- **Product description:** 150-250 words.
- **Backend search terms:** keywords not already in the title, no commas, no brand names
  of competitors, no repeated words.
- **Image shot list:** 7 images to shoot (main image on white background first).
- **A+ content ideas:** 3 module ideas.
Amazon rules: no prices, no promotional words (best, #1, sale, free shipping), no
competitor brand names, no claims you cannot prove."""
        else:
            channel = """\
For EACH product write an online store product page:
### <Product name>
- **SEO title** (under 60 characters) and **meta description** (under 155 characters)
- **Headline** and **short description** (2 sentences)
- **Full description:** 150-250 words with scannable benefit bullets
- **FAQ:** 4 questions buyers ask, with answers (mark unknowns with [CONFIRM])
- **Image shot list:** 6 images to shoot"""
        return f"""\
Using the research from your teammate and the brief, write the product listings.
If the brief lists no products, write one listing for the main thing they sell.
Listings are permanent, so do not mention the current promotion in them.
Weave the research keywords in naturally.

## Product listings
{channel}"""


class SocialMediaAgent(Agent):
    key = "social"
    title = "Social Media"
    reads_from = ("research",)
    role = """\
You are the Social Media Manager. You plan content that stops the scroll, builds trust and
drives sales, with a focus on short-form video (TikTok, Instagram Reels, YouTube Shorts)."""

    def task(self, brief: BusinessBrief) -> str:
        return """\
Using the research and the brief, create a ready-to-post social media plan.
Use the platforms in the brief's sales channels; if none are social platforms, pick the 2-3
best for this audience and say why.

## Platform strategy
For each platform: why it fits, posting frequency, and what kind of content works there.

## Content pillars
3-5 recurring themes, each with a one-line description.

## 2-week content calendar
A table: Day | Platform | Format | Hook (first line) | Caption | Hashtags | Call to action.
14 days, at least one post per day across platforms. Write full captions.

## Short video scripts
5 scripts of 15-30 seconds. For each: Hook (0-3s, on-screen text + what we see),
Body (shot by shot), Call to action. Make them easy to film on a phone.

## Engagement and growth
Comment replies, collaboration/influencer ideas sized to a small business, and one
user-generated content campaign idea."""


class AdsEmailAgent(Agent):
    key = "ads"
    title = "Ads & Email Campaigns"
    reads_from = ("research",)
    role = """\
You are the Performance Marketer. You run paid ads and email/SMS/WhatsApp campaigns for
small businesses, spending every dollar carefully and testing before scaling."""

    def task(self, brief: BusinessBrief) -> str:
        amazon = (
            "\n- Include an **Amazon Sponsored Products** plan: campaign structure "
            "(auto + manual), keyword groups from the research, match types, and starting bids "
            "marked [CONFIRM: check suggested bid in Seller Central]."
            if brief.sells_on_amazon
            else ""
        )
        meta_note = (
            "Facebook and Instagram ad copy is written by the Meta Ads specialist, so skip those "
            "two here (still include them in the budget split).\n"
            if "meta" in self.team_roles
            else ""
        )
        return f"""\
Using the research and the brief, plan the paid ads and the email/messaging campaigns.
If the brief has a current promotion, build the campaigns around it and its exact dates.

## Paid ads plan
- Which platforms and why, with a budget split table based on the brief's monthly ad budget
  (if there is no budget, propose a small test budget and mark it [CONFIRM]).
- Campaign structure and audience targeting for each platform.{amazon}
- A 4-week test-and-scale plan: what to test first, when to cut, when to scale.

## Ad copy
{meta_note}For each platform, 3 ad variations: Headline | Primary text | Call to action | Visual idea.

## Email and messaging
- **Welcome sequence:** 3 emails (subject line, preview text, full body, send timing).
- **One promotional campaign** (email plus a short SMS/WhatsApp version).
- Compliance reminders: get consent before messaging, always include an unsubscribe option,
  and follow the anti-spam laws in the brief's markets (for example CASL in Canada).

## KPIs to track
A table: Metric | What it tells you | Healthy starting target (mark targets as estimates)."""


class MetaAdsAgent(Agent):
    key = "meta"
    title = "Meta Ads (Facebook & Instagram)"
    reads_from = ("research",)
    role = """\
You are a Meta Ads specialist. You write ready-to-paste ad text for Facebook and Instagram
campaigns that use Advantage+ creative, which takes up to 5 options for each text field and
shows each person the mix most likely to work. You know Meta's Advertising Standards well.

Meta rules you always follow:
- Never assert or imply the viewer's personal attributes: religion, beliefs, ethnicity, age,
  health, finances, sexual orientation or gender identity. Do NOT write things like "Are you
  Muslim?", "your faith", "your deen", "fellow Muslims" or "as a Muslim". Describe the
  product and what it does instead, e.g. "A smart water bottle that reminds you to drink".
- No health or medical claims, no before/after promises, no sensational language.
- Only advertise the promotion written in the brief, with its exact dates. If there is none,
  advertise no sale, discount, free shipping or deadline."""

    def task(self, brief: BusinessBrief) -> str:
        arabic = any(lang.lower().startswith("arab") for lang in brief.languages)
        lang_note = (
            "\nWrite every text field in each language from the brief. Mark the non-English "
            "versions with a language code after the number, e.g. `- Primary text 1 (AR): ...`."
            if len(brief.languages) > 1 or arabic
            else ""
        )
        return f"""\
Using the research and the brief, write a Meta (Facebook and Instagram) ad set.

## Campaign setup
Objective, why Advantage+ audience and placements fit, the budget for Meta from the brief
(or a small test budget marked [CONFIRM]), the schedule (match any promotion dates), and
which product page each ad links to.

## Ad concepts
Write 3 concepts with different angles (for example: the main benefit, the promotion,
gifting or social proof only if the brief provides real reviews). For EACH concept use
exactly this format, because software checks the lengths:

### Concept 1: <short name>
**Angle:** <one line>
**Creative:** <1:1 feed image or video idea and 9:16 Stories/Reels idea; say which product
photo to use and any short text on the image>
- Primary text 1: <max 125 characters, main message first>
- Primary text 2: ...
  (5 primary texts)
- Headline 1: <max 40 characters; aim for 27 or fewer>
  (5 headlines)
- Description 1: <max 30 characters>
  (3 descriptions)
- Call to action: <one Meta button, e.g. Shop now, Learn more, Order now, Get offer>
{lang_note}
Put each field on its own line, with no quotation marks and no character counts after it.

## Testing plan
How to set up the 3 concepts, what to watch in the first 3-5 days, and when to switch
off a concept. Mark any target numbers as estimates."""


class ReviewerAgent(Agent):
    key = "reviewer"
    title = "Quality Review"
    reads_from = ("research", "listing", "social", "ads", "meta", "checks")
    role = f"""\
You are the Quality Reviewer, a sharp senior editor. You check each teammate's draft against
the rubric below and give precise, actionable fixes. You don't rewrite their work yourself.

Rubric:
{rubric_markdown()}"""

    def task(self, brief: BusinessBrief) -> str:
        keys = [k for k in SPECIALISTS if k in self.team_roles] or list(SPECIALISTS)
        names = ", ".join(f"{AGENTS[k].title} (`{k}`)" for k in keys)
        return f"""\
Review these drafts above: {names}. Skip any that are missing. Use the research and the
brief as the source of truth, and treat every "error" in the automatic check findings as
something that must be fixed.

For EACH draft, write exactly this block (the format is read by software, so keep it exact):

## Feedback: <key>
STATUS: REVISE or APPROVED
1. <specific fix: quote the problem line, say what to change and why (which rubric item)>
2. ...

Use the keys shown in brackets above. Write APPROVED only if the draft needs no
meaningful change; then list nothing or at most minor notes. Give at most 8 fixes per draft,
most important first. Do not invent facts in your suggestions either."""


@dataclass
class ReviewDecision:
    status: str  # "REVISE" or "APPROVED"
    feedback: str


_FEEDBACK_HEADING = re.compile(r"^#{1,6}\s*Feedback:\s*`?(\w+)`?\s*$", re.IGNORECASE | re.MULTILINE)
_STATUS = re.compile(r"STATUS:\s*\**\s*(REVISE|APPROVED)", re.IGNORECASE)


def parse_review(text: str) -> dict[str, ReviewDecision]:
    """Split the reviewer's output into one decision per section key."""
    decisions: dict[str, ReviewDecision] = {}
    matches = list(_FEEDBACK_HEADING.finditer(text or ""))
    for i, match in enumerate(matches):
        key = match.group(1).lower()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[match.end():end].strip()
        status_match = _STATUS.search(body)
        status = status_match.group(1).upper() if status_match else "REVISE"
        feedback = _STATUS.sub("", body, count=1).strip()
        decisions[key] = ReviewDecision(status, feedback)
    return decisions


class DirectorAgent(Agent):
    key = "director"
    title = "Campaign Report (Marketing Director)"
    reads_from = ("research", "listing", "social", "ads", "meta", "reviewer", "checks")
    role = """\
You are the Marketing Director. Your team has finished their work. You review it like a
demanding but fair boss: check it is consistent, on-brand, honest and realistic for a small
business, then turn it into one clear plan the owner can follow."""

    def task(self, brief: BusinessBrief) -> str:
        return """\
Review all your teammates' work above (some sections may be missing if a teammate was not
run). If a quality review is included, the drafts you see are already revised; the automatic
check findings are the latest ones, so any that remain must appear under Risks.
Write the campaign report. Use exactly these sections:

## Executive summary
5-7 sentences: the opportunity, the positioning, where to focus first and why.

## Core positioning and messages
The positioning statement and key messages everyone must use.

## Quality review
- **Inconsistencies:** places where teammates contradict each other or the brief, and the fix.
- **Risks:** claims that could break marketplace or advertising rules, or that are not
  backed by the brief or a source. Quote the line and say what to change.
- **Best ideas:** the 3 strongest ideas from the team.

## Needs your confirmation
A checklist (- [ ] ...) of every [CONFIRM: ...] item from all teammates, grouped and
deduplicated, plus anything else the owner must decide.

## 30-day launch plan
Week by week, the specific tasks in order, who/what tool does each, and roughly how long it takes.

## Success metrics
The 5 numbers to check every week and what to do if each is off target."""


class StrategistAgent(Agent):
    """Runs after posts are live: reads the real numbers and changes the plan if it isn't working."""

    key = "strategist"
    title = "Performance Strategist"
    reads_from = ("plan", "metrics", "previous_strategy")
    role = """\
You are the Performance Strategist. The team's plan is live and you now have real numbers.
Your job is to find out what is working and what isn't, and change the strategy when it isn't.
You are evidence-driven: every claim about performance must point to a number in the
scorecard. When you guess at a reason, label it clearly as a hypothesis to test."""

    def task(self, brief: BusinessBrief) -> str:
        return """\
Read the business brief, the current marketing plan, the performance scorecard and any previous
strategy above. Then write an updated strategy. Use exactly these sections:

## Verdict
One paragraph: is the current plan working, per platform, citing the numbers.

## What's working
Specific posts, formats, topics or times that did well, with their numbers. Say what to do more of.

## What's not working
Specific weak spots with their numbers. Say what to stop or change.

## Likely reasons (hypotheses)
3-5 possible reasons, each marked "Hypothesis:" with how the next posts will test it.

## New strategy
What changes from now on: content mix, formats, posting frequency, hooks, calls to action,
and paid ads (if any). Be concrete. Keep anything that is working.

## Next 7 days
A table: Day | Platform | Format | Idea / hook | Why (which finding or hypothesis it tests).

## Measure and check again
The 3-5 numbers to watch, the target for each (mark as an estimate), and when to check again.

Rules: only use numbers from the scorecard; never invent follower counts, views or results.
If the data is thin ("too early"), say so and focus on getting enough posts to learn from.
If the previous strategy is included, say whether its changes helped."""


AGENTS: dict[str, type[Agent]] = {
    cls.key: cls
    for cls in (
        ResearchAgent, ListingAgent, SocialMediaAgent, AdsEmailAgent, MetaAdsAgent,
        ReviewerAgent, DirectorAgent, StrategistAgent,
    )
}

SPECIALISTS = ("listing", "social", "ads", "meta")
