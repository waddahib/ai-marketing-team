import json
from pathlib import Path

import pytest

from marketing_team.agents import parse_review
from marketing_team.brief import load_brief
from marketing_team.llm import LLMResponse, MockClient
from marketing_team.report import load_result, save_report
from marketing_team.team import MarketingTeam

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def brief():
    return load_brief(EXAMPLES / "perfume_store.yaml")  # sells on Amazon


class ScriptedClient(MockClient):
    """MockClient with per-label overrides (text or an exception)."""

    def __init__(self, overrides):
        super().__init__()
        self.overrides = overrides

    def complete(self, **kwargs):
        value = self.overrides.get(kwargs["label"])
        if value is None:
            return super().complete(**kwargs)
        with self._lock:
            self.calls.append(dict(kwargs))
        if isinstance(value, Exception):
            raise value
        return LLMResponse(text=value)


APPROVE_ALL = "".join(f"## Feedback: {k}\nSTATUS: APPROVED\n" for k in ("listing", "social", "ads", "meta"))


def labels(client):
    return [c["label"] for c in client.calls]


def test_parse_review_formats():
    text = """Intro text
## Feedback: listing
STATUS: REVISE
1. Fix the title.

### Feedback: `social`
**STATUS: APPROVED**

## Feedback: ads
1. No status line here, so treat as revise.
"""
    d = parse_review(text)
    assert d["listing"].status == "REVISE" and "Fix the title" in d["listing"].feedback
    assert d["social"].status == "APPROVED"
    assert d["ads"].status == "REVISE"
    assert parse_review("") == {}


def test_default_loop_revises_flagged_listing_and_keeps_draft(brief, tmp_path):
    client = MockClient()
    result = MarketingTeam(client).run(brief)

    assert labels(client).index("reviewer") > labels(client).index("ads")
    assert "listing_revise" in labels(client)
    assert result.outputs["listing"].version == 2
    assert "#1" not in result.outputs["listing"].content
    assert [d.version for d in result.drafts["listing"]] == [1]
    assert result.rounds[0].revised == ["listing", "meta"]  # meta: headline over 40 chars
    assert set(result.rounds[0].approved) == {"social", "ads"}
    assert not result.findings  # final check is clean

    calls = {c["label"]: c for c in client.calls}
    # The reviewer sees the check findings; the revision gets feedback + previous draft.
    assert "Automatic copy checks" in calls["reviewer"]["prompt"]
    assert "#1 best seller" in calls["listing_revise"]["prompt"]
    assert "Amazon does not allow rank claims" in calls["listing_revise"]["prompt"]
    assert calls["listing_revise"]["web_search"] is False
    # The director sees the final review.
    assert "From your teammate: Quality Review" in calls["director"]["prompt"]

    folder = save_report(result, tmp_path, timestamp="r")
    assert (folder / "drafts" / "02_product_listings_v1.md").exists()
    assert (folder / "drafts" / "05_meta_ads_v1.md").exists()
    review_md = (folder / "06_quality_review.md").read_text()
    assert "**Revised:** Product Listings, Meta Ads (Facebook & Instagram)" in review_md
    summary = json.loads((folder / "run_summary.json").read_text())
    assert summary["agents"]["listing"]["calls"] == 2
    assert summary["review_rounds"][0]["revised"] == ["listing", "meta"]


def test_errors_force_revision_even_if_reviewer_approves(brief):
    client = ScriptedClient({"reviewer": APPROVE_ALL})
    result = MarketingTeam(client).run(brief)
    assert result.rounds[0].revised == ["listing", "meta"]  # both have check errors
    calls = {c["label"]: c for c in client.calls}
    assert "Fix the automatic check errors" in calls["listing_revise"]["prompt"]


def test_all_approved_and_clean_means_no_revision(brief):
    clean = "## Product listings\nA lovely gift box."
    clean_meta = "- Headline 1: A lovely gift box"
    client = ScriptedClient({"listing": clean, "meta": clean_meta, "reviewer": APPROVE_ALL})
    result = MarketingTeam(client, revision_rounds=3).run(brief)
    assert len(result.rounds) == 1  # stops early
    assert not any(l.endswith("_revise") for l in labels(client))


def test_zero_rounds_skips_review(brief):
    client = MockClient()
    result = MarketingTeam(client, revision_rounds=0).run(brief)
    assert "reviewer" not in labels(client)
    assert result.rounds == []
    assert result.findings  # the unrevised "#1" is still reported to the director
    assert "#1" in {f.phrase for f in result.findings}


def test_reviewer_failure_is_a_warning_not_a_crash(brief):
    client = ScriptedClient({"reviewer": RuntimeError("overloaded")})
    result = MarketingTeam(client).run(brief)
    assert result.outputs["director"].ok
    assert result.outputs["listing"].version == 1
    assert any("Review round 1 failed" in w for w in result.warnings)


def test_failed_revision_keeps_previous_draft(brief):
    client = ScriptedClient({"listing_revise": RuntimeError("timeout")})
    result = MarketingTeam(client).run(brief)
    assert result.outputs["listing"].version == 1 and result.outputs["listing"].ok
    assert result.drafts["listing"][0].error
    assert any("revising Product Listings failed" in w for w in result.warnings)
    assert not result.failed


def test_save_and_load_round_trip(brief, tmp_path):
    result = MarketingTeam(MockClient()).run(brief)
    folder = save_report(result, tmp_path, timestamp="x")
    again = save_report(result, tmp_path, timestamp="x")
    assert again != folder and again.name.endswith("-2")  # never overwrites

    loaded = load_result(folder)
    assert loaded.brief == result.brief
    assert loaded.outputs["listing"].content == result.outputs["listing"].content
    assert loaded.outputs["listing"].version == 2
    assert loaded.drafts["listing"][0].version == 1
    assert loaded.rounds[0].revised == ["listing", "meta"]
    assert loaded.choices == result.choices
    assert loaded.usage == result.usage

    with pytest.raises(FileNotFoundError):
        load_result(tmp_path)
