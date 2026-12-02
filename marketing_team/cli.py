"""Command line interface.

    python -m marketing_team init my_business.yaml
    python -m marketing_team models                      # show who uses which model
    python -m marketing_team run my_business.yaml
    python -m marketing_team run my_business.yaml --preset budget --revision-rounds 2
    python -m marketing_team run my_business.yaml --set research=claude-fable-5-2:high
    python -m marketing_team eval outputs/my-business-20261128-120000   # score a saved run
    python -m marketing_team eval --briefs evals/briefs                 # run + score many
    python -m marketing_team compare --presets balanced,openai,mixed    # which models are best?
    python -m marketing_team dashboard                                  # control panel in your browser
"""

from __future__ import annotations

import argparse
import sys
import threading
from datetime import datetime
from pathlib import Path

from .agents import AGENTS
from .brief import BRIEF_TEMPLATE, BriefError, BusinessBrief, load_brief
from .llm import LLMClient, MockClient, RouterClient, provider_for
from .models import (
    COMPARE_JUDGES,
    DEFAULT_JUDGE,
    DEFAULT_PRESET,
    EFFORT_LEVELS,
    PRESETS,
    ModelChoice,
    judge_choice,
    parse_override,
    resolve_choices,
)
from .report import load_result, save_report
from .skills import SkillError, SkillLibrary, approve, load_skills
from .team import ALL_ROLES, MarketingTeam, TeamResult


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def _parse_roles(value: str) -> list[str]:
    roles = [r.strip().lower() for r in value.split(",") if r.strip()]
    bad = [r for r in roles if r not in ALL_ROLES]
    if bad:
        raise argparse.ArgumentTypeError(
            f"unknown agent(s): {', '.join(bad)}. Choose from: {', '.join(ALL_ROLES)}"
        )
    return roles


def _parse_set(value: str) -> tuple[str, tuple[str | None, str | None]]:
    try:
        return parse_override(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _rounds(value: str) -> int:
    n = int(value)
    if not 0 <= n <= 3:
        raise argparse.ArgumentTypeError("must be 0, 1, 2 or 3")
    return n


def _add_model_options(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--preset", choices=sorted(PRESETS), default=DEFAULT_PRESET,
        help=f"Model plan for the team (default: {DEFAULT_PRESET}).",
    )
    p.add_argument("--model", help="Use this one model for every agent (overrides the preset).")
    p.add_argument("--effort", choices=EFFORT_LEVELS, help="Use this effort for every agent.")
    p.add_argument(
        "--set", dest="overrides", action="append", type=_parse_set, default=[],
        metavar="AGENT=MODEL[:EFFORT]",
        help="Change one agent, e.g. --set research=claude-fable-5-2:high or --set social=:low. "
             "Agents: research, listing, social, ads, meta, reviewer, director. Can be repeated.",
    )


def _add_team_options(p: argparse.ArgumentParser, models: bool = True) -> None:
    p.add_argument(
        "--agents", type=_parse_roles, default=list(ALL_ROLES),
        help=f"Comma-separated list of agents to run (default: all). Options: {','.join(ALL_ROLES)}",
    )
    p.add_argument("--no-director", action="store_true", help="Skip the final campaign report.")
    p.add_argument(
        "--revision-rounds", type=_rounds, default=1,
        help="Review-and-revise rounds after the first drafts (0-3, default 1). 0 turns review off.",
    )
    if models:
        _add_model_options(p)
    p.add_argument("--no-web-search", action="store_true", help="Research without live web search.")
    p.add_argument("--max-searches", type=int, default=5, help="Max web searches for research (default: 5).")
    p.add_argument("--out", default="outputs", help="Folder for the results (default: outputs).")
    p.add_argument("--mock", action="store_true", help="Use fake responses: no API key or cost.")
    p.add_argument("--skills-dir", default="skills",
                   help="Folder with skills.yaml (default: skills). See: python -m marketing_team skills")
    p.add_argument("--no-skills", action="store_true", help="Don't add any skills to the agents.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="marketing_team",
        description="An AI marketing team: research, listings, social media, ads and email.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="Create a blank business brief to fill in.")
    init.add_argument("path", help="Where to save it, e.g. my_business.yaml")
    init.add_argument("--force", action="store_true", help="Overwrite if the file exists.")

    models = sub.add_parser("models", help="Show which model and effort each agent will use.")
    _add_model_options(models)

    run = sub.add_parser("run", help="Run the marketing team on a business brief.")
    run.add_argument("brief", help="Path to a .yaml or .json business brief.")
    _add_team_options(run)
    run.add_argument("--images", type=int, default=0, metavar="N",
                     help="Make ad pictures for the first N Meta ad concepts from your product photo "
                          "(needs OPENAI_API_KEY and product_images in the brief). Default 0.")
    run.add_argument("--image-size", choices=["square", "story", "both"], default="square",
                     help="Square feed (default), 9:16 story, or both.")
    run.add_argument("--image-quality", choices=["low", "medium", "high"], default="medium",
                     help="Image quality (default medium; higher costs more).")

    dash = sub.add_parser("dashboard", help="Open the control panel in your browser.")
    dash.add_argument("--port", type=int, default=8765, help="Port (default 8765).")
    dash.add_argument("--out", default="outputs", help="Results folder (default: outputs).")
    dash.add_argument("--data", default="data", help="Folder for performance numbers (default: data).")
    dash.add_argument("--mock", action="store_true", help="Demo mode: fake answers and demo numbers, no keys needed.")
    dash.add_argument("--no-browser", action="store_true", help="Don't open the browser automatically.")
    dash.add_argument("--skills-dir", default="skills", help="Folder with skills.yaml (default: skills).")
    dash.add_argument("--no-skills", action="store_true", help="Don't add any skills to the agents.")

    sk = sub.add_parser("skills", help="List the skills each agent uses, show their text, or approve a reviewed file.")
    sk.add_argument("--skills-dir", default="skills", help="Folder with skills.yaml (default: skills).")
    sk.add_argument("--show", metavar="AGENT",
                    help="Print the exact skill text an agent receives, e.g. --show meta")
    sk.add_argument("--approve", metavar="NAME",
                    help="After reading a changed skill file, record its new fingerprint so it is used again.")

    ev = sub.add_parser("eval", help="Score saved runs, or run and score a set of briefs.")
    ev.add_argument("runs", nargs="*", help="Results folders from earlier runs to score.")
    ev.add_argument("--briefs", nargs="+", default=[],
                    help="Brief files or folders of briefs: run the team on each, then score.")
    ev.add_argument("--judge-model", action="append", default=None,
                    help=f"Model for the judge (default: {DEFAULT_JUDGE.model}). Repeat it to use "
                         "several judges and average them, e.g. --judge-model claude-opus-5-5 "
                         "--judge-model gpt-6.2-astra")
    ev.add_argument("--judge-effort", choices=EFFORT_LEVELS, default=DEFAULT_JUDGE.effort,
                    help=f"Effort for the judge (default: {DEFAULT_JUDGE.effort}).")
    ev.add_argument("--min-score", type=float,
                    help="Exit with an error if the average overall score is below this (e.g. 0.75).")
    _add_team_options(ev)

    cmp = sub.add_parser("compare", help="Run several model presets on the same briefs and score them.")
    cmp.add_argument("--presets", default="balanced,openai,mixed",
                     help="Comma-separated presets to compare (default: balanced,openai,mixed). "
                          f"Options: {', '.join(sorted(PRESETS))}")
    cmp.add_argument("--briefs", nargs="+", default=["evals/briefs"],
                     help="Brief files or folders (default: evals/briefs).")
    cmp.add_argument("--judge-model", action="append", default=None,
                     help="Judge model; repeat for several (default: "
                          + " and ".join(j.model for j in COMPARE_JUDGES) + ", averaged).")
    cmp.add_argument("--judge-effort", choices=EFFORT_LEVELS, default="medium",
                     help="Effort for the judges (default: medium).")
    _add_team_options(cmp, models=False)
    return parser


def _choices_from_args(args: argparse.Namespace) -> dict[str, ModelChoice]:
    return resolve_choices(
        args.preset, model=args.model, effort=args.effort, overrides=dict(args.overrides),
    )


def _needed_models(args: argparse.Namespace, choices: dict[str, ModelChoice]) -> list[str]:
    keys = list(args.agents)
    if args.revision_rounds:
        keys.append("reviewer")
    if not args.no_director:
        keys.append("director")
    return [choices[k].model for k in keys]


def _make_client(mock: bool, models: list[str]) -> LLMClient | None:
    """A client that sends each model to the right company. Fails early if a key is missing."""
    if mock:
        return MockClient()
    _load_env()
    client = RouterClient()
    try:
        client.check_ready(models)
    except (RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return None
    return client


def _judges(args: argparse.Namespace, default: list[ModelChoice]) -> list[ModelChoice]:
    if not args.judge_model:
        return list(default)
    return [judge_choice(m, args.judge_effort) for m in dict.fromkeys(args.judge_model)]


def _make_progress(prefix: str = ""):
    lock = threading.Lock()

    def progress(title: str, message: str) -> None:
        with lock:  # agents run in parallel; keep lines from mixing
            print(f"  {prefix}[{title}] {message}", flush=True)

    return progress


def _skill_library(args: argparse.Namespace) -> SkillLibrary | None:
    """Load skills once per command; print any warnings the first time."""
    if getattr(args, "no_skills", False):
        return None
    if not hasattr(args, "_skills"):
        lib = load_skills(args.skills_dir) if (Path(args.skills_dir) / "skills.yaml").is_file() else None
        if lib is not None:
            for w in lib.warnings:
                print(f"Skills warning: {w}", file=sys.stderr)
        args._skills = lib
    return args._skills


def _run_team(client: LLMClient, brief: BusinessBrief, args: argparse.Namespace,
              choices: dict[str, ModelChoice], prefix: str = "", **extra) -> TeamResult:
    extra.setdefault("skills", _skill_library(args))
    team = MarketingTeam(
        client,
        roles=args.agents,
        include_director=not args.no_director,
        revision_rounds=args.revision_rounds,
        choices=choices,
        web_search=not args.no_web_search,
        max_searches=args.max_searches,
        progress=_make_progress(prefix),
        **extra,
    )
    return team.run(brief)


def _print_plan(choices: dict[str, ModelChoice], keys: list[str]) -> None:
    width = max(len(AGENTS[k].title) for k in keys)
    for key in keys:
        c = choices[key]
        print(f"  {AGENTS[key].title:<{width}}  {c.model:<18} effort={c.effort:<6} max_tokens={c.max_tokens:,}")


def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if path.exists() and not args.force:
        print(f"{path} already exists. Use --force to overwrite.", file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BRIEF_TEMPLATE, encoding="utf-8")
    print(f"Created {path}. Fill it in, then run:\n  python -m marketing_team run {path}")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    try:
        choices = _choices_from_args(args)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"Model plan (preset: {args.preset}):")
    _print_plan(choices, [*ALL_ROLES, "reviewer", "director"])
    companies = sorted({provider_for(c.model) for c in choices.values()})
    keys = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
    print("Needs: " + " and ".join(keys[c] for c in companies))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    try:
        brief = load_brief(args.brief)
        choices = _choices_from_args(args)
    except (BriefError, ValueError) as exc:
        print(f"Brief problem: {exc}" if isinstance(exc, BriefError) else exc, file=sys.stderr)
        return 2
    client = _make_client(args.mock, _needed_models(args, choices))
    if client is None:
        return 2

    image_client = None
    if args.images:
        if "meta" not in args.agents:
            print("--images needs the Meta Ads agent (meta) in --agents.", file=sys.stderr)
            return 2
        from .images import MockImageClient, OpenAIImageClient
        try:
            image_client = MockImageClient() if args.mock else OpenAIImageClient()
        except RuntimeError as exc:
            print(exc, file=sys.stderr)
            return 2

    mode = " in MOCK mode (fake output)" if args.mock else ""
    print(f"Marketing team starting for '{brief.business_name}'{mode} "
          f"(preset: {args.preset}, review rounds: {args.revision_rounds})...")
    sizes = ("square", "story") if args.image_size == "both" else (args.image_size,)
    result = _run_team(client, brief, args, choices, images=args.images, image_client=image_client,
                       image_sizes=sizes, image_quality=args.image_quality,
                       image_base_dir=Path(args.brief).resolve().parent)
    folder = save_report(result, args.out)

    usage = result.usage
    print(f"\nFinished in {result.seconds:.0f}s. Results saved to: {folder}")
    print(f"  Start with: {folder / 'full_marketing_plan.md'}")
    for rnd in result.rounds:
        revised = ", ".join(rnd.revised) or "none"
        print(f"  Review round {rnd.number}: revised {revised}")
    errors = sum(f.severity == "error" for f in result.findings)
    print(f"  Final copy check: {errors} error(s), {len(result.findings) - errors} warning(s)"
          " (details in 06_quality_review.md)")
    print(f"  Tokens: {usage.input_tokens:,} in / {usage.output_tokens:,} out, web searches: {usage.web_searches}")
    cost = result.estimated_cost
    if cost is not None and not args.mock:
        print(f"  Estimated token cost: ${cost:.2f} USD (web search fees not included; "
              "per-agent costs in run_summary.json)")
    if result.images:
        made = sum(1 for i in result.images if i.error is None)
        print(f"  Ad images: {made} made, saved in {folder / 'images'} (image fees not included above)")
    for warning in result.warnings:
        print(f"  Warning: {warning}", file=sys.stderr)
    if result.failed:
        print(f"\n{len(result.failed)} agent(s) failed:", file=sys.stderr)
        for out in result.failed:
            print(f"  - {out.title} ({out.model}, effort {out.effort}): {out.error}", file=sys.stderr)
        return 1
    return 0


def _brief_paths(items: list[str]) -> list[Path]:
    paths: list[Path] = []
    for item in items:
        p = Path(item)
        if p.is_dir():
            paths += sorted(x for x in p.iterdir() if x.suffix.lower() in {".yaml", ".yml", ".json"})
        else:
            paths.append(p)
    return paths


def cmd_eval(args: argparse.Namespace) -> int:
    from .evals import judge_with, write_eval_report

    if not args.runs and not args.briefs:
        print("Give results folders to score, or --briefs to run and score.", file=sys.stderr)
        return 2
    try:
        choices = _choices_from_args(args)
        judges = _judges(args, [judge_choice(DEFAULT_JUDGE.model, args.judge_effort)])
        saved = [(str(f), load_result(f)) for f in args.runs]
        briefs = [(str(p), load_brief(p)) for p in _brief_paths(args.briefs)]
    except (BriefError, ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    needed = [j.model for j in judges] + (_needed_models(args, choices) if briefs else [])
    client = _make_client(args.mock, needed)
    if client is None:
        return 2

    eval_dir = Path(args.out) / f"eval-{datetime.now():%Y%m%d-%H%M%S}"
    to_judge = list(saved)
    for i, (path, brief) in enumerate(briefs, start=1):
        print(f"[{i}/{len(briefs)}] Running team for '{brief.business_name}' ({path})...")
        result = _run_team(client, brief, args, choices, prefix=f"{brief.slug}: ")
        folder = save_report(result, eval_dir / "runs")
        to_judge.append((str(folder), result))

    scores = []
    for source, result in to_judge:
        print(f"Judging '{result.brief.business_name}' with {', '.join(j.label() for j in judges)}...")
        score = judge_with(client, result, judges, source=source)
        status = f"error: {score.error}" if score.error else f"{score.overall:.2f} ({'pass' if score.passed else 'FAIL'})"
        print(f"  -> {status}")
        scores.append(score)

    folder = write_eval_report(scores, eval_dir)
    good = [s.overall for s in scores if s.error is None and s.overall is not None]
    average = sum(good) / len(good) if good else None
    print(f"\nEval report: {folder / 'eval_report.md'}")
    if average is not None:
        print(f"Average overall score: {average:.2f} across {len(good)} run(s)")
    if any(s.error for s in scores):
        return 1
    if args.min_score is not None and (average is None or average < args.min_score):
        print(f"Average is below --min-score {args.min_score}.", file=sys.stderr)
        return 1
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from .compare import PresetResult, write_compare_report
    from .evals import judge_with

    presets = [p.strip() for p in args.presets.split(",") if p.strip()]
    try:
        plans = {p: resolve_choices(p) for p in dict.fromkeys(presets)}
        judges = _judges(args, list(COMPARE_JUDGES))
        briefs = [(str(p), load_brief(p)) for p in _brief_paths(args.briefs)]
    except (BriefError, ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if len(plans) < 2:
        print("Give at least two presets to compare, e.g. --presets balanced,openai", file=sys.stderr)
        return 2
    if not briefs:
        print("No briefs found. Point --briefs at .yaml or .json files.", file=sys.stderr)
        return 2

    needed = [j.model for j in judges]
    for choices in plans.values():
        needed += _needed_models(args, choices)
    client = _make_client(args.mock, needed)
    if client is None:
        return 2

    total = len(plans) * len(briefs)
    print(f"Comparing {', '.join(plans)} on {len(briefs)} brief(s): {total} team runs, "
          f"each judged by {len(judges)} judge(s).")
    if not args.mock:
        print("This makes many API calls. Use --briefs with one or two files for a cheaper first test.")
    out_dir = Path(args.out) / f"compare-{datetime.now():%Y%m%d-%H%M%S}"
    results: list[PresetResult] = []
    n = 0
    for preset, choices in plans.items():
        pr = PresetResult(preset, choices)
        for path, brief in briefs:
            n += 1
            print(f"[{n}/{total}] {preset}: running team for '{brief.business_name}'...")
            result = _run_team(client, brief, args, choices, prefix=f"{preset}/{brief.slug}: ")
            folder = save_report(result, out_dir / preset)
            pr.runs.append(result)
            score = judge_with(client, result, judges, source=str(folder))
            status = f"error: {score.error}" if score.error else f"{score.overall:.2f}"
            print(f"  -> score {status}")
            pr.scores.append(score)
        results.append(pr)

    folder = write_compare_report(results, judges, out_dir)
    print(f"\nComparison report: {folder / 'compare_report.md'}")
    for r in sorted(results, key=lambda r: -(r.average() or 0)):
        avg = r.average()
        cost = r.team_cost()
        print(f"  {r.preset:<10} average {'–' if avg is None else f'{avg:.2f}'}"
              f"   cost per run {'–' if cost is None or args.mock else f'${cost:.2f}'}")
    return 1 if all(not r.good for r in results) else 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    try:
        from .dashboard import create_app
    except ImportError as exc:
        print(f"The dashboard needs Flask. Run: pip install -r requirements.txt ({exc})", file=sys.stderr)
        return 2
    _load_env()
    app = create_app(Path.cwd(), mock=args.mock, out_dir=args.out, data_dir=args.data,
                     skills_dir=None if args.no_skills else args.skills_dir)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Dashboard running at {url}  (press Ctrl+C to stop)")
    if args.mock:
        print("Demo mode: answers and numbers are fake, nothing costs money.")
    if not args.no_browser:
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=args.port, threaded=True, use_reloader=False)
    return 0


def cmd_skills(args: argparse.Namespace) -> int:
    folder = Path(args.skills_dir)
    if not (folder / "skills.yaml").is_file():
        print(f"No skills.yaml in {folder}.", file=sys.stderr)
        return 2
    if args.approve:
        try:
            digest = approve(folder, args.approve)
        except (SkillError, OSError) as exc:
            print(exc, file=sys.stderr)
            return 2
        print(f"Approved '{args.approve}' (sha256 {digest[:16]}...). It will be used from the next run.")
        return 0
    lib = load_skills(folder)
    if args.show:
        text = lib.text_for(args.show)
        print(text or f"Agent '{args.show}' gets no skills.")
        return 0
    print(f"Skills folder: {folder}\n")
    if not lib.skills and not lib.agents:
        print("Skills are turned off (enabled: false in skills.yaml).")
    for name, skill in lib.skills.items():
        print(f"  {name:<18} {skill.chars:>6,} chars (~{skill.chars // 4:,} tokens)  "
              f"{skill.source} v{skill.version}  {skill.licence}")
    print("\nPer agent:")
    for agent, names in lib.summary().items():
        size = len(lib.text_for(agent))
        print(f"  {agent:<10} {', '.join(names) or '(none)':<32} ~{size // 4:,} extra input tokens per call")
    for w in lib.warnings:
        print(f"\nWarning: {w}")
    print("\nSee exactly what an agent gets: python -m marketing_team skills --show meta")
    return 1 if lib.warnings else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    commands = {"init": cmd_init, "models": cmd_models, "run": cmd_run, "eval": cmd_eval,
                "compare": cmd_compare, "dashboard": cmd_dashboard, "skills": cmd_skills}
    return commands[args.command](args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
