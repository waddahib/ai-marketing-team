import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from marketing_team.cli import main
from marketing_team.evals import EvalScore, SectionScore, combine_scores, judge_with
from marketing_team.llm import LLMResponse, MockClient, OpenAIClient, RouterClient, provider_for
from marketing_team.models import COMPARE_JUDGES, OPENAI_TOKENS, PRESETS, ModelChoice, resolve_choices

ROOT = Path(__file__).resolve().parent.parent


class FakeResponses:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.response


def openai_response(text="Hello", status="completed", reason=None, searches=0, citations=()):
    annotations = [NS(type="url_citation", url=u, title=t) for u, t in citations]
    output = [NS(type="web_search_call") for _ in range(searches)]
    output.append(NS(type="message", content=[NS(type="output_text", text=text, annotations=annotations)]))
    return NS(
        output_text=text, output=output, status=status,
        incomplete_details=NS(reason=reason) if reason else None,
        usage=NS(input_tokens=1000, output_tokens=500),
    )


def test_provider_for():
    assert provider_for("claude-opus-5-5") == "anthropic"
    assert provider_for("gpt-6.2-astra") == "openai"
    with pytest.raises(ValueError, match="claude-"):
        provider_for("gemini-4")


def test_openai_client_request_and_parsing():
    resp = openai_response(
        "Research text", searches=2,
        citations=[("https://a.com", "A"), ("https://a.com", "A"), ("https://b.com", "B")],
    )
    fake = NS(responses=FakeResponses(resp))
    out = OpenAIClient(sdk_client=fake).complete(
        system="sys", prompt="hi", model="gpt-6.2-astra", effort="medium",
        max_tokens=32000, web_search=True,
    )
    req = fake.responses.requests[0]
    assert req["model"] == "gpt-6.2-astra"
    assert req["instructions"] == "sys" and req["input"] == "hi"
    assert req["reasoning"] == {"effort": "medium"}
    assert req["max_output_tokens"] == 32000
    assert req["tools"] == [{"type": "web_search"}]
    assert out.text == "Research text"
    assert [s.url for s in out.sources] == ["https://a.com", "https://b.com"]
    assert (out.usage.input_tokens, out.usage.output_tokens, out.usage.web_searches) == (1000, 500, 2)
    assert not out.truncated


def test_openai_client_no_search_and_truncation():
    fake = NS(responses=FakeResponses(openai_response("partial", "incomplete", "max_output_tokens")))
    out = OpenAIClient(sdk_client=fake).complete(
        system="s", prompt="p", model="gpt-6.2-sol", effort="low", max_tokens=100)
    assert "tools" not in fake.responses.requests[0]
    assert out.truncated and out.text == "partial"

    empty = NS(responses=FakeResponses(openai_response("", "incomplete", "max_output_tokens")))
    with pytest.raises(RuntimeError, match="while thinking"):
        OpenAIClient(sdk_client=empty).complete(
            system="s", prompt="p", model="gpt-6.2-sol", effort="high", max_tokens=100)


class Recorder:
    def __init__(self, name):
        self.name = name
        self.models = []

    def complete(self, **kwargs):
        self.models.append(kwargs["model"])
        return LLMResponse(text=self.name)


def test_router_sends_each_model_to_its_company():
    created = []
    claude, openai = Recorder("claude"), Recorder("openai")

    def make(provider, client):
        def factory():
            created.append(provider)
            return client
        return factory

    router = RouterClient({"anthropic": make("anthropic", claude), "openai": make("openai", openai)})
    assert router.complete(model="gpt-6.2-sol", system="", prompt="").text == "openai"
    assert router.complete(model="claude-opus-5-5", system="", prompt="").text == "claude"
    router.complete(model="gpt-6.2-astra", system="", prompt="")
    assert openai.models == ["gpt-6.2-sol", "gpt-6.2-astra"] and claude.models == ["claude-opus-5-5"]
    assert created == ["openai", "anthropic"]  # each client made once


def test_router_fails_fast_on_missing_key(monkeypatch):
    def no_key():
        raise RuntimeError("No OpenAI API key found.")

    router = RouterClient({"anthropic": lambda: Recorder("c"), "openai": no_key})
    router.check_ready(["claude-opus-5-5"])  # fine: no OpenAI model needed
    with pytest.raises(RuntimeError, match="OpenAI API key"):
        router.check_ready(["claude-opus-5-5", "gpt-6.2-sol"])


def test_openai_and_mixed_presets():
    for name in ("openai", "mixed"):
        plan = resolve_choices(name)
        assert set(plan) == {"research", "listing", "social", "ads", "meta", "reviewer", "director", "strategist"}
        for key, c in plan.items():
            if provider_for(c.model) == "openai":
                assert c.max_tokens >= 25000, (name, key)  # OpenAI's recommendation
    assert all(provider_for(c.model) == "openai" for c in resolve_choices("openai").values())
    mixed = resolve_choices("mixed")
    assert {provider_for(c.model) for c in mixed.values()} == {"openai", "anthropic"}
    assert mixed["research"] == ModelChoice("gpt-6.2-astra", "medium", OPENAI_TOKENS)
    assert mixed["social"].model == "claude-opus-5-5"
    assert mixed["reviewer"].model == "claude-opus-5-5"


def test_switching_to_openai_model_raises_token_cap_and_checks_names():
    plan = resolve_choices("balanced", overrides={"listing": ("gpt-6.2-sol", None)})
    assert plan["listing"].max_tokens == OPENAI_TOKENS
    assert resolve_choices("balanced", model="gpt-6-luna")["social"].max_tokens == OPENAI_TOKENS
    with pytest.raises(ValueError, match="which company"):
        resolve_choices("balanced", overrides={"listing": ("llama-4", None)})


def make_score(model, overall, listing, error=None, passed=True):
    s = EvalScore("Biz", "src", model=model, error=error, cost=0.01)
    if error is None:
        s.overall, s.passed, s.summary = overall, passed, f"{model} says ok"
        s.sections = {"listing": SectionScore(listing, listing >= 0.7, [f"{model} issue"], [])}
        s.by_judge = {model: overall}
    return s


def test_combine_scores_averages_judges():
    c = combine_scores([make_score("claude", 0.8, 0.9), make_score("gpt", 0.6, 0.5)])
    assert c.overall == pytest.approx(0.7) and c.sections["listing"].score == pytest.approx(0.7)
    assert not c.sections["listing"].passed  # one judge failed it
    assert c.by_judge == {"claude": 0.8, "gpt": 0.6}
    assert "[gpt] gpt issue" in c.sections["listing"].issues
    assert c.cost == pytest.approx(0.02)

    one_failed = combine_scores([make_score("claude", 0.8, 0.9), make_score("gpt", 0, 0, error="boom")])
    assert one_failed.error is None and one_failed.overall == 0.8 and "gpt failed" in one_failed.summary
    assert combine_scores([make_score("a", 0, 0, error="x"), make_score("b", 0, 0, error="y")]).error


def test_judge_with_two_judges_uses_both_models():
    from marketing_team.brief import load_brief
    from marketing_team.team import MarketingTeam

    result = MarketingTeam(MockClient()).run(load_brief(ROOT / "examples" / "coffee_shop.json"))
    client = MockClient()
    score = judge_with(client, result, list(COMPARE_JUDGES))
    assert [c["model"] for c in client.calls] == ["claude-opus-5-5", "gpt-6.2-astra"]
    assert score.model == "claude-opus-5-5 + gpt-6.2-astra" and score.overall == pytest.approx(0.78)


def test_models_command_lists_keys(capsys):
    assert main(["models", "--preset", "mixed"]) == 0
    out = capsys.readouterr().out
    assert "gpt-6.2-astra" in out and "Needs: ANTHROPIC_API_KEY and OPENAI_API_KEY" in out
    assert main(["models", "--preset", "openai"]) == 0
    assert "Needs: OPENAI_API_KEY" in capsys.readouterr().out


def test_compare_command(tmp_path, capsys):
    out = tmp_path / "o"
    code = main(["compare", "--presets", "balanced,openai,mixed", "--briefs",
                 str(ROOT / "examples" / "coffee_shop.json"), str(ROOT / "evals" / "briefs" / "02_dental_clinic.yaml"),
                 "--mock", "--out", str(out)])
    assert code == 0
    folder = next(out.iterdir())
    assert {p.name for p in folder.iterdir()} >= {"balanced", "openai", "mixed", "compare_report.md", "compare_results.json"}
    assert len(list((folder / "openai").iterdir())) == 2
    data = json.loads((folder / "compare_results.json").read_text())
    assert data["judges"] == ["claude-opus-5-5", "gpt-6.2-astra"]
    assert set(data["presets"]) == {"balanced", "openai", "mixed"}
    assert data["presets"]["openai"]["choices"]["research"]["model"] == "gpt-6.2-astra"
    assert set(data["best_mix"]) == {"research", "listing", "social", "ads", "meta", "director"}
    md = (folder / "compare_report.md").read_text()
    assert "## Suggested best mix" in md and "How each judge scored" in md
    assert "treat it as a tie" in md  # mock scores are identical
    assert "run my_brief.yaml --preset balanced\n" in md  # nothing to change from the winner
    assert "Comparison report" in capsys.readouterr().out


def test_compare_needs_two_presets(capsys):
    assert main(["compare", "--presets", "balanced", "--mock"]) == 2
    assert "at least two presets" in capsys.readouterr().err


def test_eval_with_two_judges(tmp_path):
    out = tmp_path / "e"
    assert main(["eval", "--briefs", str(ROOT / "examples" / "coffee_shop.json"), "--mock", "--out", str(out),
                 "--judge-model", "claude-opus-5-5", "--judge-model", "gpt-6.2-astra"]) == 0
    data = json.loads((next(out.iterdir()) / "eval_results.json").read_text())
    assert data["results"][0]["judge_model"] == "claude-opus-5-5 + gpt-6.2-astra"


def test_every_preset_uses_known_models():
    for name in PRESETS:
        for c in resolve_choices(name).values():
            provider_for(c.model)


def test_best_mix_picks_winner_per_agent(tmp_path):
    from marketing_team.compare import PresetResult, best_mix, write_compare_report

    def scored(listing, social, overall):
        s = EvalScore("Biz", "src", overall=overall, passed=True, model="judge")
        s.sections = {"listing": SectionScore(listing, True), "social": SectionScore(social, True)}
        s.by_judge = {"judge": overall}
        return s

    a = PresetResult("balanced", resolve_choices("balanced"), scores=[scored(0.70, 0.90, 0.80)])
    b = PresetResult("openai", resolve_choices("openai"), scores=[scored(0.90, 0.60, 0.70)])
    mix = best_mix([a, b])
    assert mix["listing"][0] == "openai" and mix["listing"][1].model == "gpt-6.2-sol"
    assert mix["social"][0] == "balanced"
    md = (write_compare_report([a, b], [ModelChoice("judge", "medium")], tmp_path) / "compare_report.md").read_text()
    assert "**Best overall:** `balanced`" in md and "tie" not in md.split("## Overall")[0]
    assert "--preset balanced --set listing=gpt-6.2-sol:medium" in md
    assert "--set social=" not in md  # already the winner's choice
