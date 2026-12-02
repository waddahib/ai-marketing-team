"""Saves the team's work as Markdown files plus JSON, and loads saved runs back."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .agents import AgentOutput
from .brief import BusinessBrief
from .checks import CheckSummary, Finding, count_confirms, render_findings
from .images import AdImage
from .models import ModelChoice
from .team import TITLES, ReviewRound, TeamResult

FILE_NAMES = {
    "director": "00_campaign_report.md",
    "research": "01_market_research.md",
    "listing": "02_product_listings.md",
    "social": "03_social_media.md",
    "ads": "04_ads_and_email.md",
    "meta": "05_meta_ads.md",
}
REVIEW_FILE = "06_quality_review.md"
RESULT_FILE = "team_result.json"


def _section_markdown(out: AgentOutput) -> str:
    lines = [f"# {out.title}", ""]
    if out.model:
        version = f", version {out.version}" if out.version > 1 else ""
        lines += [f"_Model: {out.model}, effort: {out.effort}{version}_", ""]
    if not out.ok:
        lines.append(f"> This agent failed: {out.error}")
        return "\n".join(lines) + "\n"
    if out.truncated:
        lines.append("> Note: this output reached the length limit and may be cut off.\n")
    lines.append(out.content)
    if out.sources:
        lines += ["", "## Sources", ""]
        lines += [f"- [{s.title}]({s.url})" for s in out.sources]
    return "\n".join(lines) + "\n"


def _review_markdown(result: TeamResult) -> str:
    lines = ["# Quality Review", ""]
    lines += ["## Final automatic check", "", render_findings(result.findings, TITLES), ""]
    if not result.rounds:
        lines += ["_No review rounds were run._", ""]
    for rnd in result.rounds:
        lines.append(f"## Round {rnd.number}")
        lines.append("")
        if rnd.revised:
            lines.append("**Revised:** " + ", ".join(TITLES[k] for k in rnd.revised))
        if rnd.approved:
            lines.append("**Approved as is:** " + ", ".join(TITLES[k] for k in rnd.approved))
        lines += ["", "### Automatic check before review", "", render_findings(rnd.findings, TITLES), ""]
        lines += ["### Reviewer notes", ""]
        lines.append(rnd.review.content if rnd.review.ok else f"> Review failed: {rnd.review.error}")
        lines.append("")
    if result.warnings:
        lines += ["## Warnings", ""] + [f"- {w}" for w in result.warnings]
    return "\n".join(lines) + "\n"


def _finding_dict(f: Finding) -> dict:
    return f.__dict__.copy()


def save_report(result: TeamResult, out_dir: str | Path, *, timestamp: str | None = None) -> Path:
    """Write every agent's output to ``out_dir/<business>-<timestamp>/``."""
    stamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    base = Path(out_dir) / f"{result.brief.slug}-{stamp}"
    folder, n = base, 2
    while folder.exists():  # never overwrite an earlier run
        folder = base.with_name(f"{base.name}-{n}")
        n += 1
    folder.mkdir(parents=True)

    written: dict[str, str] = {}
    for key, out in result.outputs.items():
        name = FILE_NAMES.get(key, f"{key}.md")
        (folder / name).write_text(_section_markdown(out), encoding="utf-8")
        written[key] = name

    # Earlier drafts, so you can see what the review changed.
    for key, versions in result.drafts.items():
        drafts_dir = folder / "drafts"
        drafts_dir.mkdir(exist_ok=True)
        stem = FILE_NAMES.get(key, f"{key}.md").removesuffix(".md")
        for out in versions:
            (drafts_dir / f"{stem}_v{out.version}.md").write_text(_section_markdown(out), encoding="utf-8")

    (folder / REVIEW_FILE).write_text(_review_markdown(result), encoding="utf-8")

    # Ad pictures from the image agent.
    if result.images:
        img_dir = folder / "images"
        img_dir.mkdir(exist_ok=True)
        lines = ["# Ad images", "", "_Made by AI from your product photo. Check that the product looks "
                 "exactly right before using any image. Meta labels AI-made ad images with \"AI info\"._", ""]
        for img in result.images:
            if img.data and not img.error:
                (img_dir / img.filename).write_bytes(img.data)
                lines.append(f"## {img.concept} ({img.size_name})\n\n![{img.concept}](images/{img.filename})\n")
            else:
                lines.append(f"## {img.concept} ({img.size_name})\n\n> Failed: {img.error}\n")
        (folder / "07_ad_images.md").write_text("\n".join(lines), encoding="utf-8")

    # One combined file that is easy to share or paste into a doc.
    combined = [f"# Marketing plan: {result.brief.business_name}", ""]
    combined += [
        f"_Generated {datetime.now():%Y-%m-%d %H:%M} by the AI marketing team. "
        "Review everything before publishing._",
        "",
    ]
    for key in ["director", "research", "listing", "social", "ads", "meta"]:
        if key in result.outputs:
            combined.append(_section_markdown(result.outputs[key]))
            combined.append("\n---\n")
    combined.append("# Automatic copy check\n\n" + render_findings(result.findings, TITLES))
    (folder / "full_marketing_plan.md").write_text("\n".join(combined), encoding="utf-8")

    _write_summary(result, folder, written)
    _write_result(result, folder)
    return folder


def _money(value: float | None) -> float | None:
    return round(value, 4) if value is not None else None


def _write_summary(result: TeamResult, folder: Path, written: dict[str, str]) -> None:
    per_agent: dict[str, dict] = {}
    for out in result.all_calls():
        entry = per_agent.setdefault(out.key, {
            "model": out.model, "effort": out.effort, "calls": 0,
            "input_tokens": 0, "output_tokens": 0, "web_searches": 0, "estimated_token_cost_usd": 0.0,
        })
        entry["calls"] += 1
        entry["input_tokens"] += out.usage.input_tokens
        entry["output_tokens"] += out.usage.output_tokens
        entry["web_searches"] += out.usage.web_searches
        cost = out.estimated_cost
        if cost is None or entry["estimated_token_cost_usd"] is None:
            entry["estimated_token_cost_usd"] = None
        else:
            entry["estimated_token_cost_usd"] = round(entry["estimated_token_cost_usd"] + cost, 4)

    checks = CheckSummary.from_findings(result.findings)
    usage = result.usage
    summary = {
        "business": result.brief.business_name,
        "seconds": round(result.seconds, 1),
        "files": written,
        "failed_agents": {o.key: o.error for o in result.failed},
        "review_rounds": [
            {"round": r.number, "revised": r.revised, "approved": r.approved, "review_ok": r.review.ok}
            for r in result.rounds
        ],
        "final_checks": {"errors": checks.errors, "warnings": checks.warnings},
        "confirm_items": {k: count_confirms(o.content) for k, o in result.outputs.items()},
        "warnings": result.warnings,
        "skills": result.skills,
        "images": {"made": sum(1 for i in result.images if i.error is None),
                   "failed": sum(1 for i in result.images if i.error),
                   "note": "Image costs are not included in the estimate below."} if result.images else None,
        "agents": per_agent,
        "usage": {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "web_searches": usage.web_searches,
            "estimated_token_cost_usd": _money(result.estimated_cost),
        },
    }
    (folder / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def _write_result(result: TeamResult, folder: Path) -> None:
    """Machine-readable copy of the run, so `eval` can score it later without re-running."""
    data = {
        "brief": result.brief.to_dict(),
        "choices": {k: c.__dict__ for k, c in result.choices.items()},
        "outputs": {k: o.to_dict() for k, o in result.outputs.items()},
        "drafts": {k: [o.to_dict() for o in v] for k, v in result.drafts.items()},
        "rounds": [
            {"number": r.number, "review": r.review.to_dict(), "revised": r.revised,
             "approved": r.approved, "findings": [_finding_dict(f) for f in r.findings]}
            for r in result.rounds
        ],
        "findings": [_finding_dict(f) for f in result.findings],
        "warnings": result.warnings,
        "images": [i.to_dict() for i in result.images],
        "seconds": result.seconds,
        "skills": result.skills,
    }
    (folder / RESULT_FILE).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_result(folder: str | Path) -> TeamResult:
    """Load a run saved by ``save_report``."""
    path = Path(folder) / RESULT_FILE
    if not path.is_file():
        raise FileNotFoundError(f"No {RESULT_FILE} in {folder}. Is this a results folder?")
    data = json.loads(path.read_text(encoding="utf-8"))
    return TeamResult(
        brief=BusinessBrief.from_dict(data["brief"]),
        choices={k: ModelChoice(**c) for k, c in data.get("choices", {}).items()},
        outputs={k: AgentOutput.from_dict(o) for k, o in data["outputs"].items()},
        drafts={k: [AgentOutput.from_dict(o) for o in v] for k, v in data.get("drafts", {}).items()},
        rounds=[
            ReviewRound(r["number"], AgentOutput.from_dict(r["review"]),
                        [Finding(**f) for f in r.get("findings", [])],
                        r.get("revised", []), r.get("approved", []))
            for r in data.get("rounds", [])
        ],
        findings=[Finding(**f) for f in data.get("findings", [])],
        warnings=data.get("warnings", []),
        images=[AdImage(**i) for i in data.get("images", [])],
        seconds=data.get("seconds", 0.0),
        skills=data.get("skills", {}),
    )
