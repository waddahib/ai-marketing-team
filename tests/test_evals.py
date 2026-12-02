import json
from pathlib import Path

import pytest

from marketing_team.brief import load_brief
from marketing_team.cli import main
from marketing_team.evals import judge_result, parse_judgement, write_eval_report
from marketing_team.llm import LLMResponse, MockClient
from marketing_team.models import ModelChoice
from marketing_team.report import save_report
from marketing_team.team import MarketingTeam

ROOT = Path(__file__).resolve().parent.parent
PRESENT = ["listing", "social"]


def judgement(**sections):
    return json.dumps({
        "overall_score": 0.8, "pass": True, "summary": "ok",
        "sections": {k: {"score": v, "pass": True, "issues": [], "strengths": []} for k, v in sections.items()},
    })


def test_parse_raw_and_fenced_json():
    overall, passed, _, secs = parse_judgement(judgement(listing=0.9, social=0.6), PRESENT)
    assert overall == 0.8 and passed
    assert secs["listing"].passed and not secs["social"].passed  # 0.6 < pass mark
    fenced = "Here you go:\n```json\n" + judgement(listing=1.5, social=-1) + "\n```"
    _, _, _, secs = parse_judgement(fenced, PRESENT)
    assert secs["listing"].score == 1.0 and secs["social"].score == 0.0  # clamped


def test_parse_errors():
    with pytest.raises(ValueError, match="no score for section 'social'"):
        parse_judgement(judgement(listing=0.9), PRESENT)
    with pytest.raises(ValueError):
        parse_judgement("I think it's good", PRESENT)
    with pytest.raises(ValueError, match="not a number"):
        parse_judgement(judgement(listing="high", social=0.5), PRESENT)


class SequenceJudge(MockClient):
    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)

    def complete(self, **kwargs):
        if kwargs["label"] != "judge":
            return super().complete(**kwargs)
        with self._lock:
            self.calls.append(dict(kwargs))
        return LLMResponse(text=self.replies.pop(0))


@pytest.fixture
def result():
    brief = load_brief(ROOT / "examples" / "coffee_shop.json")
    return MarketingTeam(MockClient()).run(brief)


def test_judge_uses_rubric_and_scores(result):
    client = MockClient()
    score = judge_result(client, result, ModelChoice("claude-opus-5-5", "medium"))
    assert score.error is None and score.overall == 0.78 and score.passed
    assert set(score.sections) == {"research", "listing", "social", "ads", "meta", "director"}
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["effort"] == "medium"
    assert "Rubric" in call["system"] and "accuracy" in call["system"]
    assert "Rules for everyone on the team" not in call["system"]  # judge has its own rules


def test_judge_retries_once_then_reports_error(result):
    good = json.dumps({"overall_score": 0.9, "pass": True, "summary": "", "sections": {
        k: {"score": 0.9, "pass": True} for k in ["research", "listing", "social", "ads", "meta", "director"]}})
    client = SequenceJudge(["not json", good])
    score = judge_result(client, result)
    assert score.error is None and score.overall == 0.9 and len(client.calls) == 2
    assert "not valid JSON" in client.calls[1]["prompt"]

    bad = judge_result(SequenceJudge(["nope", "still nope"]), result)
    assert bad.error and "could not read judge reply" in bad.error


def test_eval_report(result, tmp_path):
    good = judge_result(MockClient(), result, source="run-a")
    broken = judge_result(SequenceJudge(["x", "y"]), result, source="run-b")
    folder = write_eval_report([good, broken], tmp_path / "ev")
    md = (folder / "eval_report.md").read_text()
    assert "**Average overall score:** 0.78" in md and "Pass rate:** 100% (1/1)" in md
    assert "| Northside Roasters | error |" in md
    data = json.loads((folder / "eval_results.json").read_text())
    assert data["average_by_section"]["listing"] == 0.85
    assert data["results"][1]["error"]


def test_eval_cli_runs_briefs_and_scores_saved_runs(tmp_path, result):
    out = tmp_path / "o"
    assert main(["eval", "--briefs", str(ROOT / "evals" / "briefs"), "--mock",
                 "--out", str(out), "--preset", "budget"]) == 0
    eval_dir = next(out.iterdir())
    assert len(list((eval_dir / "runs").iterdir())) == 5
    data = json.loads((eval_dir / "eval_results.json").read_text())
    assert len(data["results"]) == 5 and data["pass_rate"] == 1.0

    saved = save_report(result, tmp_path / "saved")
    assert main(["eval", str(saved), "--mock", "--out", str(tmp_path / "o2")]) == 0
    assert main(["eval", str(saved), "--mock", "--out", str(tmp_path / "o3"), "--min-score", "0.95"]) == 1


def test_eval_cli_needs_input(capsys):
    assert main(["eval", "--mock"]) == 2
    assert "results folders" in capsys.readouterr().err
