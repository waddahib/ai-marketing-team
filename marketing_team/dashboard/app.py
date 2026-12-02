"""The dashboard server (Flask). Runs only on your computer: http://127.0.0.1:8765

Everything the page shows comes from the JSON endpoints below. Long jobs (team runs,
strategy updates) run in background threads, and the page polls /api/jobs/<id>.
API keys are read from .env and never sent to the page.
"""

from __future__ import annotations

import html
import json
import os
import re
import threading
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from flask import Flask, abort, jsonify, request, send_from_directory

from ..agents import AGENTS, SPECIALISTS
from ..brief import BriefError, BusinessBrief, load_brief
from ..checks import META_LIMITS, _META_FIELD, _clean_value
from ..images import SIZES, MockImageClient, OpenAIImageClient
from ..llm import MockClient, RouterClient, provider_for
from ..models import PRESETS, resolve_choices
from ..performance import MetricsStore
from ..performance.analysis import STATUS_TEXT, analyze, to_markdown
from ..performance.connectors import (
    ConnectorError, FacebookPageConnector, InstagramConnector, demo_snapshots, import_csv,
)
from ..performance.strategy import StrategyStore, run_strategist, should_auto_run
from ..report import FILE_NAMES, RESULT_FILE, load_result, save_report
from ..skills import SkillLibrary, load_skills
from ..team import ALL_ROLES, TITLES, MarketingTeam

STATIC = Path(__file__).parent / "static"
SECTION_ORDER = ["director", "research", "listing", "social", "ads", "meta"]


# ----------------------------------------------------------------- helpers
def render_markdown(text: str) -> str:
    """Markdown -> safe HTML. Model output is escaped first, so it can never inject scripts."""
    safe = html.escape(text or "", quote=False)
    safe = re.sub(r"^(\s*)&gt; ", r"\1> ", safe, flags=re.MULTILINE)  # keep Markdown quotes working
    try:
        import markdown
        out = markdown.markdown(safe, extensions=["tables", "fenced_code", "sane_lists"])
    except ImportError:  # pragma: no cover - fallback without the markdown package
        return f"<pre>{safe}</pre>"
    # Only allow web links and links inside the page.
    out = re.sub(r'href="(?!https?://|#|images/)[^"]*"', 'href="#"', out)
    return out.replace("<a href=\"http", "<a target=\"_blank\" rel=\"noopener\" href=\"http")


def parse_meta_ads(text: str) -> list[dict[str, Any]]:
    """Split the Meta Ads section into concepts with each text field and its length."""
    concepts: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (text or "").splitlines():
        head = re.match(r"^#{2,4}\s*Concept\s*\d*\s*:?\s*(.+)$", line, re.IGNORECASE)
        if head:
            current = {"name": head.group(1).strip("* "), "angle": "", "creative": "", "cta": "", "fields": []}
            concepts.append(current)
            continue
        if current is None:
            continue
        m = re.match(r"^\s*\**(Angle|Creative)\**\s*:?\**\s*:?\s*(.+)$", line, re.IGNORECASE)
        if m:
            current[m.group(1).lower()] = m.group(2).strip("* ")
            continue
        cta = re.match(r"^\s*[-*]?\s*\**Call to action\**\s*:?\**\s*:?\s*(.+)$", line, re.IGNORECASE)
        if cta:
            current["cta"] = cta.group(1).strip("* ")
            continue
        f = _META_FIELD.match(line)
        if f:
            kind = f.group(1).lower()
            lang = re.search(r"\(\s*([a-z]{2})\s*\)", line, re.IGNORECASE)
            value = _clean_value(f.group(2))
            limit = META_LIMITS[kind][0]
            current["fields"].append({
                "kind": kind, "lang": (lang.group(1).upper() if lang else "EN"), "text": value,
                "length": len(value), "limit": limit, "over": len(value) > limit,
            })
    return concepts


def _env_status() -> dict[str, bool]:
    return {
        "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "openai": bool(os.environ.get("OPENAI_API_KEY")),
        "instagram": bool(os.environ.get("INSTAGRAM_ACCESS_TOKEN")),
        "facebook": bool(os.environ.get("FACEBOOK_PAGE_ID") and os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN")),
    }


@dataclass
class Job:
    id: str
    kind: str                      # "run" | "strategy"
    title: str
    status: str = "running"        # running | done | failed
    agents: dict[str, dict] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    result: str | None = None      # run folder name, or strategy file name
    error: str | None = None
    started: str = field(default_factory=lambda: datetime.now().replace(microsecond=0).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()

    def start(self, kind: str, title: str, work: Callable[[Job], str | None]) -> Job:
        job = Job(uuid.uuid4().hex[:10], kind, title)
        with self.lock:
            self.jobs[job.id] = job

        def runner() -> None:
            try:
                job.result = work(job)
                job.status = "done"
            except Exception as exc:  # report, never crash the server
                job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"
                job.log.append(traceback.format_exc(limit=3))

        threading.Thread(target=runner, daemon=True).start()
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def running(self, kind: str) -> Job | None:
        return next((j for j in self.jobs.values() if j.kind == kind and j.status == "running"), None)


# --------------------------------------------------------------------- app
def create_app(
    root: str | Path = ".",
    *,
    mock: bool = False,
    out_dir: str = "outputs",
    data_dir: str = "data",
    brief_dirs: tuple[str, ...] = ("my_briefs", "examples", "evals/briefs"),
    connectors: dict[str, Callable[[], Any]] | None = None,
    client_factory: Callable[[bool], Any] | None = None,
    image_client_factory: Callable[[bool], Any] | None = None,
    run_sync: bool = False,
    skills_dir: str | None = "skills",
) -> Flask:
    root = Path(root).resolve()
    outputs = (root / out_dir).resolve()
    data = (root / data_dir / ("demo" if mock else "")).resolve()
    metrics, strategies = MetricsStore(data), StrategyStore(data)
    settings_file = data / "settings.json"
    jobs = JobManager()
    connectors = connectors or {
        "instagram": InstagramConnector.from_env,
        "facebook": FacebookPageConnector.from_env,
    }

    def skill_library() -> SkillLibrary | None:
        """Read skills.yaml fresh each time, so edits apply without restarting."""
        if not skills_dir or not (root / skills_dir / "skills.yaml").is_file():
            return None
        return load_skills(root / skills_dir)

    def make_client(use_mock: bool) -> Any:
        if client_factory is not None:
            return client_factory(use_mock)
        return MockClient() if use_mock else RouterClient()

    def make_image_client(use_mock: bool) -> Any:
        if image_client_factory is not None:
            return image_client_factory(use_mock)
        return MockImageClient() if use_mock else OpenAIImageClient()

    def start(kind: str, title: str, work: Callable[[Job], str | None]) -> Job:
        if run_sync:  # tests: run inline
            job = Job(uuid.uuid4().hex[:10], kind, title)
            jobs.jobs[job.id] = job
            try:
                job.result, job.status = work(job), "done"
            except Exception as exc:
                job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"
            return job
        return jobs.start(kind, title, work)

    def load_settings() -> dict[str, Any]:
        try:
            return {"auto_strategy": True, "strategy_brief": "", **json.loads(settings_file.read_text())}
        except (OSError, ValueError):
            return {"auto_strategy": True, "strategy_brief": ""}

    def brief_files() -> list[dict[str, str]]:
        found = []
        for d in brief_dirs:
            folder = root / d
            if folder.is_dir():
                for p in sorted(folder.iterdir()):
                    if p.suffix.lower() in {".yaml", ".yml", ".json"}:
                        found.append({"path": str(p.relative_to(root)).replace("\\", "/"), "folder": d})
        return found

    def resolve_brief(rel: str) -> Path:
        allowed = {b["path"] for b in brief_files()}
        if rel not in allowed:
            abort(400, "Unknown brief file.")
        return root / rel

    def run_dirs() -> list[Path]:
        if not outputs.is_dir():
            return []
        dirs = [p.parent for p in outputs.glob(f"*/{RESULT_FILE}")]
        return sorted(dirs, key=lambda p: p.stat().st_mtime, reverse=True)

    def run_dir(name: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            abort(404)
        folder = outputs / name
        if not (folder / RESULT_FILE).is_file():
            abort(404)
        return folder

    app = Flask(__name__, static_folder=None)
    app.json.sort_keys = False  # keep agents in pipeline order

    @app.errorhandler(400)
    @app.errorhandler(404)
    def _err(e):  # JSON errors for the page
        return jsonify(error=getattr(e, "description", str(e))), e.code

    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/static/<path:name>")
    def static_file(name: str):
        return send_from_directory(STATIC, name)

    # ----------------------------------------------------------- config
    def skills_payload() -> dict[str, Any]:
        lib = skill_library()
        if lib is None:
            return {"enabled": False, "agents": {}, "skills": [], "warnings": []}
        return {
            "enabled": bool(lib.agents),
            "agents": lib.summary(),
            "skills": [{"name": n, "source": sk.source, "version": sk.version, "licence": sk.licence,
                        "chars": sk.chars, "sections": sk.keep_sections} for n, sk in lib.skills.items()],
            "warnings": lib.warnings,
        }

    @app.get("/api/config")
    def config():
        presets = {}
        for name in PRESETS:
            plan = resolve_choices(name)
            presets[name] = {
                "agents": {k: {"model": c.model, "effort": c.effort} for k, c in plan.items()},
                "needs": sorted({provider_for(c.model) for c in plan.values()}),
            }
        return jsonify(
            mock=mock,
            presets=presets,
            agents=[{"key": k, "title": TITLES[k]} for k in (*ALL_ROLES, "reviewer", "director")],
            specialists=list(SPECIALISTS),
            briefs=brief_files(),
            keys=_env_status(),
            image_sizes=list(SIZES),
            skills=skills_payload(),
            settings=load_settings(),
        )

    @app.post("/api/settings")
    def save_settings():
        body = request.get_json(force=True, silent=True) or {}
        current = load_settings()
        if "auto_strategy" in body:
            current["auto_strategy"] = bool(body["auto_strategy"])
        if body.get("strategy_preset") in PRESETS:
            current["strategy_preset"] = body["strategy_preset"]
        if "strategy_brief" in body:
            if body["strategy_brief"]:
                resolve_brief(body["strategy_brief"])
            current["strategy_brief"] = body["strategy_brief"]
        data.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(json.dumps(current, indent=2))
        return jsonify(current)

    # -------------------------------------------------------------- runs
    @app.post("/api/run")
    def start_run():
        body = request.get_json(force=True, silent=True) or {}
        brief_path = resolve_brief(body.get("brief", ""))
        try:
            brief = load_brief(brief_path)
            choices = resolve_choices(body.get("preset", "balanced"))
        except (BriefError, ValueError) as exc:
            abort(400, str(exc))
        roles = [r for r in body.get("agents") or ALL_ROLES if r in ALL_ROLES]
        if not roles:
            abort(400, "Pick at least one agent.")
        rounds = max(0, min(3, int(body.get("revision_rounds", 1))))
        images = max(0, min(6, int(body.get("images", 0))))
        sizes = tuple(s for s in body.get("image_sizes") or ["square"] if s in SIZES) or ("square",)
        use_mock = mock or bool(body.get("mock"))
        if images and "meta" not in roles:
            abort(400, "The image agent needs the Meta Ads agent turned on.")

        def work(job: Job) -> str:
            keys = [*roles, *(["reviewer"] if rounds else []), "director"]
            skills = skill_library()
            for k in keys:
                job.agents[k] = {"title": TITLES[k], "state": "waiting",
                                 "model": choices[k].model, "effort": choices[k].effort,
                                 "skills": skills.names_for(k) if skills else []}
            if images:
                job.agents["images"] = {"title": "Image Agent", "state": "waiting"}
            client = make_client(use_mock)
            if isinstance(client, RouterClient):
                client.check_ready([choices[k].model for k in keys])
            image_client = make_image_client(use_mock) if images else None

            def on_event(key: str, state: str, info: dict) -> None:
                entry = job.agents.setdefault(key, {"title": TITLES.get(key, key)})
                entry.update(info)
                entry["state"] = state

            team = MarketingTeam(
                client, roles=roles, revision_rounds=rounds, choices=choices,
                progress=lambda title, msg: job.log.append(f"[{title}] {msg}"),
                on_event=on_event, images=images, image_client=image_client, image_sizes=sizes,
                image_base_dir=brief_path.parent, skills=skills,
            )
            result = team.run(brief)
            folder = save_report(result, outputs)
            job.log.append(f"Saved to {folder.name}")
            return folder.name

        mode = "practice" if use_mock else body.get("preset", "balanced")
        job = start("run", f"{brief.business_name} ({mode})", work)
        return jsonify(job.to_dict())

    @app.get("/api/jobs/<job_id>")
    def job_status(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            abort(404, "No such job.")
        return jsonify(job.to_dict())

    @app.get("/api/runs")
    def list_runs():
        items = []
        for folder in run_dirs():
            try:
                summary = json.loads((folder / "run_summary.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                summary = {}
            items.append({
                "name": folder.name,
                "business": summary.get("business", folder.name),
                "created": datetime.fromtimestamp(folder.stat().st_mtime).isoformat(timespec="minutes"),
                "cost": (summary.get("usage") or {}).get("estimated_token_cost_usd"),
                "failed": list((summary.get("failed_agents") or {}).keys()),
                "checks": summary.get("final_checks"),
            })
        return jsonify(items)

    @app.get("/api/runs/<name>")
    def get_run(name: str):
        folder = run_dir(name)
        result = load_result(folder)
        summary = json.loads((folder / "run_summary.json").read_text(encoding="utf-8"))
        sections = []
        for key in SECTION_ORDER:
            out = result.outputs.get(key)
            if out is None:
                continue
            sections.append({
                "key": key, "title": out.title, "model": out.model, "effort": out.effort,
                "version": out.version, "ok": out.ok, "error": out.error, "markdown": out.content,
                "html": render_markdown(out.content),
                "sources": [{"title": s.title, "url": s.url} for s in out.sources],
            })
        meta = result.outputs.get("meta")
        return jsonify(
            name=name,
            business=result.brief.business_name,
            promotion=result.brief.promotion.__dict__ if result.brief.promotion else None,
            sections=sections,
            meta_ads=parse_meta_ads(meta.content) if meta and meta.ok else [],
            findings=[f.__dict__ for f in result.findings],
            rounds=[{"number": r.number, "revised": r.revised, "approved": r.approved,
                     "notes_html": render_markdown(r.review.content) if r.review.ok else "",
                     "error": r.review.error} for r in result.rounds],
            warnings=result.warnings,
            images=[{**i.to_dict(), "url": f"/api/runs/{name}/images/{i.filename}" if not i.error else None}
                    for i in result.images],
            agents=summary.get("agents", {}),
            usage=summary.get("usage", {}),
            seconds=summary.get("seconds"),
            skills=result.skills,
            files={k: v for k, v in FILE_NAMES.items() if (folder / v).exists()},
        )

    @app.get("/api/runs/<name>/images/<filename>")
    def run_image(name: str, filename: str):
        folder = run_dir(name) / "images"
        if not re.fullmatch(r"[A-Za-z0-9._-]+\.png", filename):
            abort(404)
        return send_from_directory(folder, filename)

    # ------------------------------------------------------- performance
    def performance_payload(extra: dict[str, Any] | None = None) -> dict[str, Any]:
        current = metrics.current()
        analysis = analyze(current, metrics.history())
        latest = strategies.latest()
        payload = {
            "status": analysis.status,
            "status_text": STATUS_TEXT[analysis.status],
            "analysis": analysis.to_dict(),
            "posts": [{**p.__dict__, "interactions": p.interactions, "engagement_rate": p.engagement_rate}
                      for p in (current.posts if current else [])],
            "accounts": [a.__dict__ for a in (current.accounts if current else [])],
            "followers": metrics.follower_history(),
            "snapshots": len(metrics.history()),
            "latest_strategy": ({**latest.__dict__, "html": render_markdown(latest.content)} if latest else None),
            "settings": load_settings(),
            "connected": {k: v for k, v in _env_status().items() if k in ("instagram", "facebook")},
            "demo": mock,
        }
        if extra:
            payload.update(extra)
        return payload

    @app.get("/api/performance")
    def performance():
        return jsonify(performance_payload())

    def maybe_auto_strategy(notes: list[str]) -> str | None:
        settings = load_settings()
        analysis = analyze(metrics.current(), metrics.history())
        run, why = should_auto_run(analysis, strategies.latest(), enabled=settings.get("auto_strategy", True))
        notes.append(why)
        if not run or jobs.running("strategy"):
            return None
        brief_rel = settings.get("strategy_brief") or (brief_files()[0]["path"] if brief_files() else "")
        if not brief_rel:
            notes.append("Pick a business file for the Strategist first.")
            return None
        return start_strategy(brief_rel, trigger="auto").id

    @app.post("/api/performance/refresh")
    def refresh():
        body = request.get_json(force=True, silent=True) or {}
        sources = body.get("sources") or (["demo"] if mock else
                                         [k for k, v in _env_status().items() if k in connectors and v])
        notes: list[str] = []
        saved = 0
        for source in sources:
            try:
                if source == "demo":
                    if metrics.history():
                        notes.append("Demo numbers are already loaded (they don't change).")
                        continue
                    for snap in demo_snapshots():
                        metrics.save(snap)
                        saved += 1
                elif source in connectors:
                    snap = connectors[source]().fetch()
                    metrics.save(snap)
                    saved += 1
                    if snap.note:
                        notes.append(f"{source}: {snap.note}")
                else:
                    notes.append(f"Unknown source: {source}")
            except ConnectorError as exc:
                notes.append(f"{source}: {exc}")
        if not sources:
            notes.append("Nothing is connected yet. Add your Meta tokens to .env, import a CSV, or start "
                         "the dashboard with --mock to see demo data.")
        job_id = maybe_auto_strategy(notes) if saved else None
        return jsonify(performance_payload({"notes": notes, "saved": saved, "strategy_job": job_id}))

    @app.post("/api/performance/import")
    def import_metrics():
        if "file" in request.files:
            text = request.files["file"].read().decode("utf-8", errors="replace")
        else:
            text = (request.get_json(force=True, silent=True) or {}).get("csv", "")
        try:
            snap = import_csv(text)
        except ConnectorError as exc:
            abort(400, str(exc))
        metrics.save(snap)
        notes = [f"Imported {len(snap.posts)} posts and {len(snap.accounts)} account(s)."]
        job_id = maybe_auto_strategy(notes)
        return jsonify(performance_payload({"notes": notes, "saved": 1, "strategy_job": job_id}))

    # ---------------------------------------------------------- strategy
    def start_strategy(brief_rel: str, trigger: str = "manual") -> Job:
        brief_path = resolve_brief(brief_rel)
        brief = load_brief(brief_path)
        preset = load_settings().get("strategy_preset", "balanced")
        choice = resolve_choices(preset)["strategist"]

        def work(job: Job) -> str:
            skills = skill_library()
            job.agents["strategist"] = {"title": TITLES["strategist"], "state": "working",
                                        "model": choice.model, "effort": choice.effort,
                                        "skills": skills.names_for("strategist") if skills else []}
            client = make_client(mock)
            if isinstance(client, RouterClient):
                client.check_ready([choice.model])
            analysis = analyze(metrics.current(), metrics.history())
            plan = _latest_plan(brief)
            saved = run_strategist(client, brief, analysis, choice, plan_text=plan,
                                   previous=strategies.latest(), trigger=trigger, skills=skills)
            path = strategies.save(saved)
            job.agents["strategist"]["state"] = "failed" if saved.error else "done"
            if saved.error:
                raise RuntimeError(saved.error)
            return path.name

        return start("strategy", f"New strategy for {brief.business_name}", work)

    def _latest_plan(brief: BusinessBrief) -> str:
        for folder in run_dirs():
            try:
                result = load_result(folder)
            except (OSError, ValueError, KeyError):
                continue
            if result.brief.business_name == brief.business_name:
                parts = [f"## {o.title}\n{o.content}" for k in ("director", "social", "meta")
                         if (o := result.outputs.get(k)) and o.ok]
                return "\n\n".join(parts)
        return ""

    @app.post("/api/strategy")
    def new_strategy():
        body = request.get_json(force=True, silent=True) or {}
        brief_rel = body.get("brief") or load_settings().get("strategy_brief") or ""
        if not brief_rel:
            abort(400, "Pick a business file first.")
        if jobs.running("strategy"):
            abort(400, "A strategy update is already running.")
        return jsonify(start_strategy(brief_rel).to_dict())

    @app.get("/api/strategies")
    def list_strategies():
        return jsonify([{**s.__dict__, "html": render_markdown(s.content)} for s in strategies.all()])

    # ----------------------------------------------------------- reports
    @app.get("/api/reports")
    def reports():
        found = []
        for kind, pattern, name in (("compare", "compare-*", "compare_report.md"),
                                    ("eval", "eval-*", "eval_report.md")):
            for folder in sorted(outputs.glob(pattern), reverse=True)[:5] if outputs.is_dir() else []:
                path = folder / name
                if path.is_file():
                    found.append({"kind": kind, "name": folder.name,
                                  "html": render_markdown(path.read_text(encoding="utf-8"))})
        return jsonify(found)

    return app


assert set(SECTION_ORDER) <= set(AGENTS)
