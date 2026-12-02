"""Score the team's output with an LLM judge.

Follows the approach Anthropic describes for its multi-agent research system:
start with a small set of realistic test cases, and have one judge prompt give a
0.0-1.0 score plus a pass/fail grade against a rubric. The judge uses the same
rubric as the in-run Reviewer (see ``rubric.py``). Automated scores don't
replace reading the output yourself.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .agents import AGENTS, Agent
from .brief import BusinessBrief
from .llm import LLMClient, Usage
from .models import DEFAULT_JUDGE, ModelChoice
from .rubric import RUBRIC_CRITERIA, rubric_markdown
from .team import TITLES, TeamResult, _checks_output

SECTIONS = ("research", "listing", "social", "ads", "meta", "director")
PASS_MARK = 0.7


class JudgeAgent(Agent):
    """Not part of the team: an independent grader used only by `eval`."""

    key = "judge"
    title = "Quality Judge"
    reads_from = (*SECTIONS, "checks")
    role = f"""\
You are an independent judge of marketing work produced by an AI team for a small business.
Grade strictly but fairly against this rubric. You did not write any of this work.

Rubric:
{rubric_markdown()}

Score scale: 1.0 = ready to publish after the owner fills [CONFIRM] items; 0.7 = usable with
small edits; 0.4 = needs major rework; 0.0 = unusable or harmful. A section with an invented
fact, a health claim or a clear platform-rule break cannot pass."""

    def __init__(self, present: list[str]) -> None:
        self.present = present

    def system_prompt(self, brief: BusinessBrief) -> str:
        return self.role  # the team's writing rules don't apply to the judge

    def task(self, brief: BusinessBrief) -> str:
        keys = ", ".join(f'"{k}"' for k in self.present)
        return f"""\
Grade each section above. Sections present: {keys}. The automatic check findings are hard
evidence; use them. Reply with ONLY a JSON object, no other text, in this shape:

{{
  "overall_score": <0.0-1.0>,
  "pass": <true|false>,
  "summary": "<two sentences>",
  "sections": {{
    "<section key>": {{
      "score": <0.0-1.0>,
      "pass": <true|false>,
      "issues": ["<most important problem, quoting the text>", "..."],
      "strengths": ["<what works>", "..."]
    }}
  }}
}}

Include one entry in "sections" for every section present, using exactly those keys.
Pass a section only if its score is at least {PASS_MARK} and it has no disqualifying issue."""


@dataclass
class SectionScore:
    score: float
    passed: bool
    issues: list[str] = field(default_factory=list)
    strengths: list[str] = field(default_factory=list)


@dataclass
class EvalScore:
    business: str
    source: str
    overall: float | None = None
    passed: bool | None = None
    summary: str = ""
    sections: dict[str, SectionScore] = field(default_factory=dict)
    error: str | None = None
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    cost: float | None = 0.0  # judging cost in USD (None if a price is unknown)
    by_judge: dict[str, float | None] = field(default_factory=dict)  # overall score per judge


def _clamp(value: object) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"score is not a number: {value!r}") from exc
    return max(0.0, min(1.0, number))


def parse_judgement(text: str, present: list[str]) -> tuple[float, bool, str, dict[str, SectionScore]]:
    """Pull the JSON object out of the judge's reply and validate it."""
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text or "", re.DOTALL)
    raw = fenced.group(1) if fenced else (text or "")[text.find("{"): text.rfind("}") + 1]
    if not raw:
        raise ValueError("no JSON object found in judge reply")
    data = json.loads(raw)
    sections: dict[str, SectionScore] = {}
    for key in present:
        s = (data.get("sections") or {}).get(key)
        if not isinstance(s, dict):
            raise ValueError(f"judge gave no score for section '{key}'")
        score = _clamp(s.get("score"))
        sections[key] = SectionScore(
            score=score,
            passed=bool(s.get("pass")) and score >= PASS_MARK,
            issues=[str(i) for i in s.get("issues") or []],
            strengths=[str(i) for i in s.get("strengths") or []],
        )
    overall = _clamp(data.get("overall_score"))
    passed = bool(data.get("pass")) and overall >= PASS_MARK
    return overall, passed, str(data.get("summary", "")), sections


def judge_result(
    client: LLMClient,
    result: TeamResult,
    choice: ModelChoice = DEFAULT_JUDGE,
    *,
    source: str = "",
) -> EvalScore:
    present = [k for k in SECTIONS if k in result.outputs and result.outputs[k].ok]
    score = EvalScore(business=result.brief.business_name, source=source, model=choice.model)
    if not present:
        score.error = "nothing to judge: every agent failed"
        return score

    judge = JudgeAgent(present)
    context = {**result.outputs, "checks": _checks_output(result.findings)}
    prompt = judge.build_prompt(result.brief, context)
    for attempt in (1, 2):  # one retry if the reply isn't valid JSON
        if attempt == 2:
            prompt += "\n\nYour previous reply was not valid JSON in the required shape. Reply with only the JSON object."
        out = judge._call(client, result.brief, prompt, choice, label="judge",
                          web_search=False, max_searches=0)
        score.usage = score.usage + out.usage
        call_cost = out.estimated_cost
        score.cost = None if call_cost is None or score.cost is None else score.cost + call_cost
        if not out.ok:
            score.error = out.error
            return score
        try:
            score.overall, score.passed, score.summary, score.sections = parse_judgement(out.content, present)
            score.error = None
            score.by_judge = {choice.model: score.overall}
            return score
        except (ValueError, json.JSONDecodeError) as exc:
            score.error = f"could not read judge reply: {exc}"
    return score


def combine_scores(scores: list[EvalScore]) -> EvalScore:
    """Average several judges' verdicts on the same run into one score.

    Judges that failed are left out; the result only errors if every judge failed.
    """
    first = scores[0]
    good = [s for s in scores if s.error is None]
    combined = EvalScore(
        business=first.business,
        source=first.source,
        model=" + ".join(s.model for s in scores),
        by_judge={s.model: s.overall for s in scores},
    )
    for s in scores:
        combined.usage = combined.usage + s.usage
    costs = [s.cost for s in scores]
    combined.cost = None if any(c is None for c in costs) else sum(costs)  # type: ignore[arg-type]
    if not good:
        combined.error = "; ".join(f"{s.model}: {s.error}" for s in scores)
        return combined

    combined.overall = sum(s.overall for s in good) / len(good)  # type: ignore[misc]
    combined.passed = combined.overall >= PASS_MARK and all(s.passed for s in good)
    combined.summary = " ".join(f"[{s.model}] {s.summary}" for s in good)
    failed = [s for s in scores if s.error]
    if failed:
        combined.summary += " (Not counted: " + "; ".join(f"{s.model} failed: {s.error}" for s in failed) + ")"
    for key in SECTIONS:
        parts = [s.sections[key] for s in good if key in s.sections]
        if not parts:
            continue
        avg = sum(p.score for p in parts) / len(parts)
        combined.sections[key] = SectionScore(
            score=avg,
            passed=avg >= PASS_MARK and all(p.passed for p in parts),
            issues=[f"[{s.model}] {i}" for s in good if key in s.sections for i in s.sections[key].issues],
            strengths=[f"[{s.model}] {i}" for s in good if key in s.sections for i in s.sections[key].strengths],
        )
    return combined


def judge_with(
    client: LLMClient,
    result: TeamResult,
    judges: list[ModelChoice],
    *,
    source: str = "",
) -> EvalScore:
    """Judge one run with one or more judges (averaged)."""
    scores = [judge_result(client, result, j, source=source) for j in judges]
    return scores[0] if len(scores) == 1 else combine_scores(scores)


def _fmt(value: float | None) -> str:
    return "–" if value is None else f"{value:.2f}"


def write_eval_report(scores: list[EvalScore], folder: str | Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ok = [s for s in scores if s.error is None]

    def average(values: list[float]) -> float | None:
        return sum(values) / len(values) if values else None

    avg_overall = average([s.overall for s in ok if s.overall is not None])
    avg_by_section = {
        k: average([s.sections[k].score for s in ok if k in s.sections]) for k in SECTIONS
    }
    pass_rate = (sum(1 for s in ok if s.passed) / len(ok)) if ok else None

    head = "| Business | Overall | Pass | " + " | ".join(TITLES[k] for k in SECTIONS) + " |"
    lines = [
        "# Eval report",
        "",
        f"_Generated {datetime.now():%Y-%m-%d %H:%M}. Judge model: {scores[0].model if scores else '–'}. "
        f"Pass mark: {PASS_MARK}._",
        "",
        f"**Average overall score:** {_fmt(avg_overall)}  ",
        f"**Pass rate:** {'–' if pass_rate is None else f'{pass_rate:.0%}'} ({sum(1 for s in ok if s.passed)}/{len(ok)})",
        "",
        "## Scores",
        "",
        head,
        "|" + "---|" * (3 + len(SECTIONS)),
    ]
    for s in scores:
        if s.error:
            lines.append(f"| {s.business} | error | – | " + " | ".join("–" for _ in SECTIONS) + " |")
            continue
        cells = [_fmt(s.sections[k].score) if k in s.sections else "–" for k in SECTIONS]
        lines.append(f"| {s.business} | {_fmt(s.overall)} | {'✅' if s.passed else '❌'} | " + " | ".join(cells) + " |")
    lines.append("| **Average** | **" + _fmt(avg_overall) + "** | | "
                 + " | ".join(_fmt(avg_by_section[k]) for k in SECTIONS) + " |")

    lines += ["", "## Rubric", ""] + [f"- **{n}**: {d}" for n, d in RUBRIC_CRITERIA]
    lines += ["", "## Details", ""]
    for s in scores:
        lines.append(f"### {s.business}")
        lines.append(f"_Source: {s.source}_" if s.source else "")
        if s.error:
            lines += [f"> Judging failed: {s.error}", ""]
            continue
        lines += [s.summary, ""]
        for key, sec in s.sections.items():
            mark = "pass" if sec.passed else "FAIL"
            lines.append(f"**{TITLES[key]}: {sec.score:.2f} ({mark})**")
            lines += [f"- Issue: {i}" for i in sec.issues]
            lines += [f"- Strength: {i}" for i in sec.strengths]
            lines.append("")

    (folder / "eval_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    data = {
        "average_overall": avg_overall,
        "average_by_section": avg_by_section,
        "pass_rate": pass_rate,
        "pass_mark": PASS_MARK,
        "results": [
            {
                "business": s.business, "source": s.source, "overall": s.overall, "pass": s.passed,
                "summary": s.summary, "error": s.error, "judge_model": s.model,
                "judge_tokens": {"input": s.usage.input_tokens, "output": s.usage.output_tokens},
                "sections": {k: sec.__dict__ for k, sec in s.sections.items()},
            }
            for s in scores
        ],
    }
    (folder / "eval_results.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return folder


assert set(SECTIONS) <= set(AGENTS)  # keep the judge in sync with the team
