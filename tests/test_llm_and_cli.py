from pathlib import Path
from types import SimpleNamespace as NS

from marketing_team.cli import main
from marketing_team.llm import WEB_SEARCH_TOOL_TYPE, ClaudeClient, Usage

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class FakeMessages:
    """Mimics anthropic's client.messages, returning queued responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


def _resp(blocks, stop="end_turn", searches=0):
    return NS(
        content=blocks,
        stop_reason=stop,
        usage=NS(input_tokens=100, output_tokens=50,
                 server_tool_use=NS(web_search_requests=searches)),
    )


def test_claude_client_extracts_text_sources_and_handles_pause_turn():
    cite = NS(url="https://a.com", title="A")
    first = _resp(
        [NS(type="server_tool_use", name="web_search"), NS(type="text", text="Part one. ", citations=[cite])],
        stop="pause_turn", searches=2,
    )
    second = _resp(
        [NS(type="web_search_tool_result", content=[]),
         NS(type="text", text="Part two.", citations=[cite, NS(url="https://b.com", title="B")])],
        searches=1,
    )
    fake = NS(messages=FakeMessages([first, second]))
    client = ClaudeClient(sdk_client=fake)

    out = client.complete(
        system="sys", prompt="hi", model="claude-opus-5-5", effort="high",
        max_tokens=100, web_search=True, max_searches=4,
    )

    assert out.text == "Part one. Part two."
    assert [s.url for s in out.sources] == ["https://a.com", "https://b.com"]
    assert out.usage == Usage(200, 100, 3)
    assert not out.truncated

    req1, req2 = fake.messages.requests
    assert req1["tools"][0]["type"] == WEB_SEARCH_TOOL_TYPE
    assert req1["tools"][0]["max_uses"] == 4
    assert req1["system"] == "sys" and req1["model"] == "claude-opus-5-5"
    assert req1["output_config"] == {"effort": "high"}
    assert req2["output_config"] == {"effort": "high"}  # kept on continuation
    # The paused turn is sent back so Claude can continue.
    assert req2["messages"][-1]["role"] == "assistant"


def test_claude_client_without_search_and_truncation():
    fake = NS(messages=FakeMessages([_resp([NS(type="text", text="x", citations=None)], stop="max_tokens")]))
    out = ClaudeClient(sdk_client=fake).complete(
        system="s", prompt="p", model="claude-haiku-5-5", effort="low", max_tokens=10
    )
    req = fake.messages.requests[0]
    assert "tools" not in req
    assert req["model"] == "claude-haiku-5-5" and req["output_config"] == {"effort": "low"}
    assert out.truncated


def test_cost_estimate():
    assert Usage(1_000_000, 1_000_000).estimated_cost("claude-sonnet-5-5") == 12.0
    assert Usage(1, 1).estimated_cost("unknown-model") is None


def test_cli_init_and_mock_run(tmp_path, capsys):
    brief_path = tmp_path / "mine.yaml"
    assert main(["init", str(brief_path)]) == 0
    assert main(["init", str(brief_path)]) == 1  # refuses to overwrite

    out_dir = tmp_path / "out"
    code = main(["run", str(EXAMPLES / "coffee_shop.json"), "--mock", "--out", str(out_dir)])
    assert code == 0
    folders = list(out_dir.iterdir())
    assert len(folders) == 1 and folders[0].name.startswith("northside-roasters-")
    assert "Results saved to" in capsys.readouterr().out


def test_cli_models_command(capsys):
    assert main(["models"]) == 0
    out = capsys.readouterr().out
    assert "claude-opus-5-5" in out and "claude-sonnet-5-5" in out
    assert main(["models", "--preset", "budget", "--set", "social=:low"]) == 0
    out = capsys.readouterr().out
    assert "claude-haiku-5-5" in out and "effort=low" in out


def test_cli_run_records_models_in_summary(tmp_path):
    import json

    out_dir = tmp_path / "o"
    code = main([
        "run", str(EXAMPLES / "coffee_shop.json"), "--mock", "--out", str(out_dir),
        "--set", "research=claude-fable-5-2:xhigh",
    ])
    assert code == 0
    summary = json.loads(next(out_dir.iterdir()).joinpath("run_summary.json").read_text())
    assert summary["agents"]["research"]["model"] == "claude-fable-5-2"
    assert summary["agents"]["research"]["effort"] == "xhigh"
    assert summary["agents"]["listing"]["model"] == "claude-sonnet-5-5"
    assert summary["usage"]["estimated_token_cost_usd"] > 0


def test_cli_rejects_bad_override(capsys):
    import pytest

    with pytest.raises(SystemExit):
        main(["models", "--set", "research=claude-opus-5-5:turbo"])
    assert "Unknown effort" in capsys.readouterr().err


def test_cli_reports_brief_errors(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"business_name": "x"}')
    assert main(["run", str(bad), "--mock"]) == 2
    assert "missing required" in capsys.readouterr().err


def test_cli_without_api_key(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # make sure no .env is picked up
    code = main(["run", str(EXAMPLES / "coffee_shop.json")])
    assert code == 2
    err = capsys.readouterr().err
    assert "anthropic" in err or "API key" in err
