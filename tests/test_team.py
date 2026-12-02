import json
from pathlib import Path

import pytest

from marketing_team.agents import AGENTS
from marketing_team.brief import load_brief
from marketing_team.llm import MockClient
from marketing_team.report import save_report
from marketing_team.team import MarketingTeam

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def brief():
    return load_brief(EXAMPLES / "perfume_store.yaml")


def test_full_team_runs_in_order(brief, tmp_path):
    client = MockClient()
    result = MarketingTeam(client).run(brief)

    assert list(result.outputs) == ["research", "listing", "social", "ads", "meta", "director"]
    assert not result.failed
    labels = [c["label"] for c in client.calls]
    assert labels[0] == "research" and labels[-1] == "director"

    # Only the research agent uses web search.
    searched = {c["label"] for c in client.calls if c["web_search"]}
    assert searched == {"research"}

    # Specialists see the research; the director sees everyone's work.
    calls = {c["label"]: c for c in client.calls}
    assert "From your teammate: Market & Competitor Research" in calls["social"]["prompt"]
    for title in ("Product Listings", "Social Media", "Ads & Email Campaigns",
                  "Meta Ads (Facebook & Instagram)"):
        assert f"From your teammate: {title}" in calls["director"]["prompt"]

    folder = save_report(result, tmp_path, timestamp="test")
    names = {p.name for p in folder.iterdir()}
    assert {
        "00_campaign_report.md", "01_market_research.md", "02_product_listings.md",
        "03_social_media.md", "04_ads_and_email.md", "05_meta_ads.md", "06_quality_review.md",
        "full_marketing_plan.md", "run_summary.json",
    } <= names
    summary = json.loads((folder / "run_summary.json").read_text())
    assert summary["failed_agents"] == {}
    assert summary["usage"]["web_searches"] == 1
    assert "## Sources" in (folder / "01_market_research.md").read_text()


def test_each_agent_gets_its_own_model_and_effort(brief, tmp_path):
    client = MockClient()
    result = MarketingTeam(client).run(brief)
    used = {c["label"]: (c["model"], c["effort"]) for c in client.calls}
    assert used == {
        "research": ("claude-opus-5-5", "high"),
        "listing": ("claude-sonnet-5-5", "medium"),
        "social": ("claude-sonnet-5-5", "medium"),
        "ads": ("claude-sonnet-5-5", "high"),
        "meta": ("claude-sonnet-5-5", "medium"),
        "reviewer": ("claude-opus-5-5", "medium"),
        "listing_revise": ("claude-sonnet-5-5", "medium"),  # revisions keep the writer's model
        "meta_revise": ("claude-sonnet-5-5", "medium"),
        "director": ("claude-opus-5-5", "high"),
    }
    assert result.outputs["research"].model == "claude-opus-5-5"
    assert result.estimated_cost is not None and result.estimated_cost > 0
    folder = save_report(result, tmp_path, timestamp="m")
    assert "_Model: claude-opus-5-5, effort: high_" in (folder / "01_market_research.md").read_text()


def test_amazon_vs_website_listing_instructions(brief):
    listing = AGENTS["listing"]()
    assert "Amazon listing" in listing.task(brief)
    coffee = load_brief(EXAMPLES / "coffee_shop.json")
    assert "online store product page" in listing.task(coffee)
    assert "Sponsored Products" not in AGENTS["ads"]().task(coffee)


def test_choose_some_agents(brief):
    client = MockClient()
    result = MarketingTeam(client, roles=["social"]).run(brief)
    assert list(result.outputs) == ["social", "director"]


def test_no_director_and_no_web_search(brief):
    client = MockClient()
    result = MarketingTeam(client, include_director=False, web_search=False).run(brief)
    assert "director" not in result.outputs
    assert not any(c["web_search"] for c in client.calls)


def test_unknown_role_rejected():
    with pytest.raises(ValueError, match="Unknown role"):
        MarketingTeam(MockClient(), roles=["seo"])


class FlakyClient(MockClient):
    def complete(self, **kwargs):
        if kwargs.get("label") == "social":
            raise RuntimeError("rate limited")
        return super().complete(**kwargs)


def test_one_agent_failing_does_not_stop_the_team(brief, tmp_path):
    result = MarketingTeam(FlakyClient()).run(brief)
    assert [o.key for o in result.failed] == ["social"]
    assert result.outputs["director"].ok
    folder = save_report(result, tmp_path, timestamp="t")
    assert "This agent failed" in (folder / "03_social_media.md").read_text()
    summary = json.loads((folder / "run_summary.json").read_text())
    assert "social" in summary["failed_agents"]


def test_agents_know_who_else_is_on_the_team(brief):
    client = MockClient()
    MarketingTeam(client).run(brief)
    calls = {c["label"]: c for c in client.calls}
    assert "written by the Meta Ads specialist" in calls["ads"]["prompt"]
    assert "(`meta`)" in calls["reviewer"]["prompt"]
    assert "Do NOT write things like \"Are you" in calls["meta"]["system"]

    client = MockClient()
    MarketingTeam(client, roles=["research", "ads"]).run(brief)
    calls = {c["label"]: c for c in client.calls}
    assert "Meta Ads specialist" not in calls["ads"]["prompt"]
    assert "(`meta`)" not in calls["reviewer"]["prompt"]


def test_meta_agent_bilingual_format(brief):
    task = AGENTS["meta"]().task(brief)  # perfume example is English + Arabic
    assert "(AR)" in task and "max 40 characters" in task
