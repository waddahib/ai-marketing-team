import pytest

from marketing_team.models import (
    HAIKU, OPUS, PRESETS, SONNET, ModelChoice, parse_override, resolve_choices,
)


def test_balanced_preset_matches_the_plan():
    c = resolve_choices()
    assert (c["research"].model, c["research"].effort) == (OPUS, "high")
    assert (c["director"].model, c["director"].effort) == (OPUS, "high")
    assert (c["listing"].model, c["listing"].effort) == (SONNET, "medium")
    assert (c["social"].model, c["social"].effort) == (SONNET, "medium")
    assert (c["ads"].model, c["ads"].effort) == (SONNET, "high")
    assert (c["meta"].model, c["meta"].effort) == (SONNET, "medium")


def test_every_preset_covers_every_agent():
    for name, plan in PRESETS.items():
        assert set(plan) == {"research", "listing", "social", "ads", "meta", "reviewer", "director", "strategist"}, name


def test_global_then_per_agent_overrides():
    c = resolve_choices(
        "budget", effort="low",
        overrides={"research": (OPUS, None), "social": (None, "high")},
    )
    assert c["listing"] == ModelChoice(HAIKU, "low")
    assert (c["research"].model, c["research"].effort) == (OPUS, "low")
    assert (c["social"].model, c["social"].effort) == (HAIKU, "high")


def test_errors():
    with pytest.raises(ValueError, match="preset"):
        resolve_choices("cheap")
    with pytest.raises(ValueError, match="agent"):
        resolve_choices(overrides={"seo": (OPUS, None)})
    with pytest.raises(ValueError, match="effort"):
        ModelChoice(OPUS, "adaptive")


def test_parse_override():
    assert parse_override("research=claude-fable-5-2:high") == ("research", ("claude-fable-5-2", "high"))
    assert parse_override("Social=:low") == ("social", (None, "low"))
    assert parse_override("ads=claude-opus-5-5") == ("ads", ("claude-opus-5-5", None))
    for bad in ("research", "research=", "research=x:turbo"):
        with pytest.raises(ValueError):
            parse_override(bad)
