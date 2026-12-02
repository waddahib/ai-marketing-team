"""Compare model presets on your own briefs, to find out which is actually best.

Benchmarks say who is better in general; this measures who is better at YOUR
marketing jobs. Each preset runs the full team on the same briefs, then judges
from both companies score every section and their scores are averaged, so
neither company's model is the only one grading its own writing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .evals import PASS_MARK, SECTIONS, EvalScore
from .models import ModelChoice
from .team import TITLES, TeamResult

TIE_MARGIN = 0.05  # score differences smaller than this are noise on a small test


@dataclass
class PresetResult:
    preset: str
    choices: dict[str, ModelChoice]
    runs: list[TeamResult] = field(default_factory=list)
    scores: list[EvalScore] = field(default_factory=list)

    @property
    def good(self) -> list[EvalScore]:
        return [s for s in self.scores if s.error is None]

    def average(self) -> float | None:
        vals = [s.overall for s in self.good if s.overall is not None]
        return sum(vals) / len(vals) if vals else None

    def section_average(self, key: str) -> float | None:
        vals = [s.sections[key].score for s in self.good if key in s.sections]
        return sum(vals) / len(vals) if vals else None

    def pass_rate(self) -> float | None:
        return sum(1 for s in self.good if s.passed) / len(self.good) if self.good else None

    def judge_average(self, judge: str) -> float | None:
        vals = [s.by_judge.get(judge) for s in self.scores]
        vals = [v for v in vals if v is not None]
        return sum(vals) / len(vals) if vals else None

    def team_cost(self) -> float | None:
        costs = [r.estimated_cost for r in self.runs]
        if not costs or any(c is None for c in costs):
            return None
        return sum(costs) / len(costs)  # type: ignore[arg-type]

    def seconds(self) -> float:
        return sum(r.seconds for r in self.runs) / len(self.runs) if self.runs else 0.0

    def failed_runs(self) -> int:
        return sum(1 for r in self.runs if r.failed)


def _fmt(value: float | None, money: bool = False) -> str:
    if value is None:
        return "–"
    return f"${value:.2f}" if money else f"{value:.2f}"


def best_mix(results: list[PresetResult]) -> dict[str, tuple[str, ModelChoice, float]]:
    """For each section, the preset whose agent scored highest (ties go to the cheaper run)."""
    best: dict[str, tuple[str, ModelChoice, float]] = {}
    for key in SECTIONS:
        ranked = []
        for r in results:
            avg = r.section_average(key)
            if avg is not None and key in r.choices:
                cost = r.team_cost()
                ranked.append((avg, -(cost if cost is not None else float("inf")), r))
        if ranked:
            avg, _, winner = max(ranked, key=lambda t: (t[0], t[1]))
            best[key] = (winner.preset, winner.choices[key], avg)
    return best


def write_compare_report(results: list[PresetResult], judges: list[ModelChoice], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    judge_names = [j.model for j in judges]
    businesses = sorted({s.business for r in results for s in r.scores})
    ranked = sorted(results, key=lambda r: (r.average() is None, -(r.average() or 0)))
    winner = ranked[0] if ranked and ranked[0].average() is not None else None

    lines = [
        "# Model comparison",
        "",
        f"_Generated {datetime.now():%Y-%m-%d %H:%M}. Businesses: {', '.join(businesses) or '–'}. "
        f"Judges (averaged): {', '.join(judge_names)}. Pass mark: {PASS_MARK}._",
        "",
    ]
    if winner:
        tied = [r.preset for r in ranked[1:]
                if r.average() is not None and winner.average() - r.average() < TIE_MARGIN]  # type: ignore[operator]
        note = (f" That is within {TIE_MARGIN} of {', '.join(f'`{t}`' for t in tied)}, so treat it as a tie "
                "and pick on cost or test more businesses.") if tied else ""
        lines += [f"**Best overall:** `{winner.preset}` with an average score of {_fmt(winner.average())}.{note}", ""]
    lines += [
        "## Overall",
        "",
        "| Preset | Average score | Pass rate | Avg team cost per run | Avg time per run | Failed runs |",
        "|---|---|---|---|---|---|",
    ]
    for r in ranked:
        rate = r.pass_rate()
        lines.append(
            f"| `{r.preset}` | {_fmt(r.average())} | {'–' if rate is None else f'{rate:.0%}'} | "
            f"{_fmt(r.team_cost(), money=True)} | {r.seconds():.0f}s | {r.failed_runs()} |"
        )

    lines += ["", "## Score by agent", "",
              "| Agent | " + " | ".join(f"`{r.preset}`" for r in results) + " |",
              "|---|" + "---|" * len(results)]
    for key in SECTIONS:
        avgs = [r.section_average(key) for r in results]
        top = max((a for a in avgs if a is not None), default=None)
        cells = [("**" + _fmt(a) + "**") if a is not None and a == top else _fmt(a) for a in avgs]
        lines.append(f"| {TITLES[key]} | " + " | ".join(cells) + " |")

    lines += ["", "## Which model each preset used", "",
              "| Agent | " + " | ".join(f"`{r.preset}`" for r in results) + " |",
              "|---|" + "---|" * len(results)]
    for key in (*SECTIONS[:-1], "reviewer", SECTIONS[-1]):
        cells = [r.choices[key].label() if key in r.choices else "–" for r in results]
        lines.append(f"| {TITLES[key]} | " + " | ".join(cells) + " |")

    mix = best_mix(results)
    if mix:
        lines += ["", "## Suggested best mix", "",
                  "The highest-scoring model for each agent in this test:", "",
                  "| Agent | Best | From preset | Score |", "|---|---|---|---|"]
        for key, (preset, choice, avg) in mix.items():
            lines.append(f"| {TITLES[key]} | {choice.label()} | `{preset}` | {avg:.2f} |")
        base = winner if winner else results[0]
        sets = " ".join(
            f"--set {key}={choice.model}:{choice.effort}" for key, (_, choice, _) in mix.items()
            if base.choices.get(key) != choice
        )
        command = f"python -m marketing_team run my_brief.yaml --preset {base.preset} {sets}".rstrip()
        lines += ["", "Try it with:", "", "```", command, "```"]

    if len(judges) > 1:
        lines += ["", "## How each judge scored", "",
                  "If one judge always prefers its own company's preset, trust the average more than either judge.", "",
                  "| Preset | " + " | ".join(judge_names) + " |", "|---|" + "---|" * len(judge_names)]
        for r in results:
            lines.append(f"| `{r.preset}` | " + " | ".join(_fmt(r.judge_average(j)) for j in judge_names) + " |")

    lines += ["", "## Notes", "",
              "- A small test (a few businesses) can swing either way. Differences under about 0.05 are a tie.",
              "- Costs are token estimates; web search fees are extra.",
              "- Read some outputs yourself: scores are a guide, not the final word."]

    (folder / "compare_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    data = {
        "judges": judge_names,
        "best_overall": winner.preset if winner else None,
        "presets": {
            r.preset: {
                "average": r.average(),
                "pass_rate": r.pass_rate(),
                "avg_team_cost_usd": r.team_cost(),
                "avg_seconds": round(r.seconds(), 1),
                "failed_runs": r.failed_runs(),
                "by_section": {k: r.section_average(k) for k in SECTIONS},
                "by_judge": {j: r.judge_average(j) for j in judge_names},
                "choices": {k: c.__dict__ for k, c in r.choices.items()},
            }
            for r in results
        },
        "best_mix": {k: {"preset": p, "model": c.model, "effort": c.effort, "score": a}
                     for k, (p, c, a) in mix.items()},
    }
    (folder / "compare_results.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return folder
