"""Automatic copy checks that run in plain code (no AI, no cost).

They catch words that break marketplace rules or sound risky, so the reviewer
and director don't have to rely on spotting them. "error" findings force a
revision; "warning" findings are passed to the reviewer to judge.

Word lists are a starting point, not legal advice: check each platform's
current policies (for Amazon, the listing style guide in Seller Central).
Matching is English-only and case-insensitive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .brief import BusinessBrief

CHECKED_SECTIONS = ("listing", "social", "ads", "meta")

# Meta ad text lengths (Meta's recommended limits, checked Nov 2026):
# primary text shows ~125 characters before "See more"; headline max 40; description max 30.
META_LIMITS = {"primary text": (125, "warning"), "headline": (40, "error"), "description": (30, "error")}
_META_FIELD = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?(primary text|headline|description)\s*\d*\s*(?:\(\s*[a-z]{2}\s*\))?"
    r"\s*(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+?)\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Rule:
    name: str
    severity: str  # "error" or "warning"
    phrases: tuple[str, ...]
    why: str
    sections: tuple[str, ...] = CHECKED_SECTIONS
    amazon_only: bool = False


@dataclass(frozen=True)
class Finding:
    section: str
    rule: str
    severity: str
    phrase: str
    line: int
    excerpt: str
    why: str


DEFAULT_RULES: tuple[Rule, ...] = (
    Rule(
        name="amazon-promotional-claims",
        severity="error",
        phrases=("#1", "number one", "best seller", "bestseller", "best-selling", "top rated",
                 "top-rated", "free shipping", "limited time", "cheapest", "lowest price"),
        why="Amazon listings must not use promotional or rank claims.",
        sections=("listing",),
        amazon_only=True,
    ),
    Rule(
        name="amazon-subjective-words",
        severity="warning",
        phrases=("best", "sale", "discount", "guarantee", "guaranteed", "deal"),
        why="Subjective or promotional words are risky in Amazon listings; prefer facts.",
        sections=("listing",),
        amazon_only=True,
    ),
    Rule(
        name="health-claims",
        severity="error",
        phrases=("cure", "cures", "heals", "clinically proven", "medically proven",
                 "fda approved", "doctor recommended", "relieves pain", "relieves anxiety",
                 "boosts immunity", "detox"),
        why="Health or medical claims need proof and can break ad and marketplace rules.",
    ),
    Rule(
        name="personal-attributes",
        severity="error",
        phrases=("are you muslim", "are you a muslim", "as a muslim", "fellow muslim",
                 "fellow muslims", "other muslims", "muslims like you", "your faith",
                 "your religion", "your deen", "your iman", "your beliefs", "are you christian",
                 "are you jewish", "are you hindu", "are you religious"),
        why="Meta bans ad text that asserts or implies the viewer's religion or other personal attributes.",
        sections=("ads", "meta"),
    ),
    Rule(
        name="hype-words",
        severity="warning",
        phrases=("revolutionary", "game-changer", "game changer", "unleash", "world-class",
                 "elevate your", "unlock your", "once-in-a-lifetime"),
        why="Overused hype makes copy generic; replace with specific benefits.",
    ),
)

_CONFIRM = re.compile(r"\[CONFIRM:[^\]]*\]", re.IGNORECASE)


UNLISTED_PROMOTION = Rule(
    name="promotion-not-in-brief",
    severity="error",
    phrases=("free shipping", "% off", "promo code", "coupon", "limited time", "flash sale",
             "sale ends", "today only"),
    why="The brief has no current promotion, so the ad must not advertise a deal.",
    sections=("social", "ads", "meta"),
)


def _pattern(phrase: str) -> re.Pattern[str]:
    # Whole-word match that also works for phrases like "#1" and "% off".
    start = r"(?<![\w#])" if phrase[0].isalnum() or phrase[0] == "#" else ""
    end = r"(?!\w)" if phrase[-1].isalnum() else ""
    return re.compile(start + re.escape(phrase) + end, re.IGNORECASE)


def rules_for(brief: BusinessBrief) -> list[Rule]:
    rules = [r for r in DEFAULT_RULES if not r.amazon_only or brief.sells_on_amazon]
    if brief.promotion is None:
        rules.append(UNLISTED_PROMOTION)
    if brief.banned_words:
        rules.append(
            Rule(
                name="brief-banned-words",
                severity="error",
                phrases=tuple(brief.banned_words),
                why="The business owner listed this word as banned in the brief.",
            )
        )
    return rules


def check_text(section: str, text: str, rules: Iterable[Rule]) -> list[Finding]:
    findings: list[Finding] = []
    active = [r for r in rules if section in r.sections]
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = _CONFIRM.sub("", raw_line)  # placeholders for the owner aren't copy
        excerpt = raw_line.strip()
        if len(excerpt) > 140:
            excerpt = excerpt[:137] + "..."
        hits = [
            Finding(section, rule.name, rule.severity, phrase, number, excerpt, rule.why)
            for rule in active
            for phrase in rule.phrases
            if _pattern(phrase).search(line)
        ]
        # Don't report "best" again when "best seller" on the same line already matched.
        findings += [
            h for h in hits
            if not any(o is not h and len(o.phrase) > len(h.phrase)
                       and _pattern(h.phrase).search(o.phrase) for o in hits)
        ]
    return findings


def _clean_value(value: str) -> str:
    value = re.sub(r"\s*\(\s*\d+\s*(?:chars?|characters)?\s*\)\s*$", "", value.strip(), flags=re.I)
    return value.strip().strip("*`\"'“”‘’").strip()


def check_meta_lengths(text: str) -> list[Finding]:
    """Measure each 'Primary text / Headline / Description' line in the Meta ads section."""
    findings: list[Finding] = []
    for number, raw_line in enumerate(text.splitlines(), start=1):
        match = _META_FIELD.match(raw_line)
        if not match:
            continue
        field_name = match.group(1).lower()
        value = _clean_value(match.group(2))
        limit, severity = META_LIMITS[field_name]
        if len(value) > limit:
            excerpt = raw_line.strip()
            if len(excerpt) > 140:
                excerpt = excerpt[:137] + "..."
            findings.append(Finding(
                "meta", "meta-length", severity, f"{field_name} {len(value)}/{limit}", number, excerpt,
                f"Meta {field_name} should be at most {limit} characters"
                + (" (the rest is hidden behind 'See more')." if severity == "warning" else "."),
            ))
    return findings


def run_checks(brief: BusinessBrief, sections: dict[str, str]) -> list[Finding]:
    """Check each section's text. ``sections`` maps agent key -> Markdown text."""
    rules = rules_for(brief)
    findings: list[Finding] = []
    for key in CHECKED_SECTIONS:
        if key in sections and sections[key]:
            findings += check_text(key, sections[key], rules)
            if key == "meta":
                findings += check_meta_lengths(sections[key])
    return findings


def count_confirms(text: str) -> int:
    return len(_CONFIRM.findall(text or ""))


def has_errors(findings: Iterable[Finding], section: str) -> bool:
    return any(f.section == section and f.severity == "error" for f in findings)


def render_findings(findings: list[Finding], titles: dict[str, str] | None = None) -> str:
    if not findings:
        return "No issues found by the automatic checks."
    titles = titles or {}
    rows = ["| Section | Severity | Word | Line | Text | Why |", "|---|---|---|---|---|---|"]
    for f in findings:
        text = f.excerpt.replace("|", "\\|")
        rows.append(
            f"| {titles.get(f.section, f.section)} | {f.severity} | {f.phrase} | {f.line} | {text} | {f.why} |"
        )
    errors = sum(f.severity == "error" for f in findings)
    warnings = len(findings) - errors
    return f"{errors} error(s), {warnings} warning(s).\n\n" + "\n".join(rows)


@dataclass
class CheckSummary:
    errors: int = 0
    warnings: int = 0
    by_section: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_findings(cls, findings: list[Finding]) -> "CheckSummary":
        summary = cls()
        for f in findings:
            if f.severity == "error":
                summary.errors += 1
            else:
                summary.warnings += 1
            summary.by_section[f.section] = summary.by_section.get(f.section, 0) + 1
        return summary
