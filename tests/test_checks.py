from marketing_team.brief import BusinessBrief
from marketing_team.checks import (
    CheckSummary, count_confirms, has_errors, render_findings, run_checks,
)


def make_brief(**extra):
    data = {"business_name": "Shop", "what_you_sell": "Perfume", "target_customers": "Adults"}
    data.update(extra)
    return BusinessBrief.from_dict(data)


def test_amazon_rules_only_apply_to_amazon_listings():
    text = "Bullet: The #1 best seller, now with free shipping."
    amazon = run_checks(make_brief(sales_channels=["amazon"]), {"listing": text})
    phrases = {f.phrase for f in amazon}
    assert {"#1", "best seller", "free shipping"} <= phrases
    assert "best" not in phrases  # overlapping shorter match is dropped
    assert has_errors(amazon, "listing")

    website = run_checks(make_brief(sales_channels=["website"]), {"listing": text})
    assert not website
    # Amazon rules don't touch social posts even for Amazon sellers.
    social = run_checks(make_brief(sales_channels=["amazon"]), {"social": text})
    assert not any(f.rule.startswith("amazon") for f in social)


def test_health_claims_and_hype_everywhere():
    findings = run_checks(make_brief(), {
        "social": "This scent cures stress. Unleash your power!",
        "ads": "Clinically proven to last.",
    })
    by = {(f.section, f.phrase, f.severity) for f in findings}
    assert ("social", "cures", "error") in by
    assert ("social", "unleash", "warning") in by
    assert ("ads", "clinically proven", "error") in by


def test_word_boundaries_and_case():
    findings = run_checks(make_brief(sales_channels=["amazon"]), {
        "listing": "Wholesale pricing. Treat yourself. SALE today.",
    })
    assert [f.phrase for f in findings] == ["sale"]  # not "wholesale"; "treat" is allowed
    assert findings[0].line == 1


def test_brief_banned_words_and_confirm_placeholders_ignored():
    brief = make_brief(banned_words=["dupe", "cheap"])
    findings = run_checks(brief, {
        "social": "Not a dupe.\n[CONFIRM: is it cheap to ship?]\nGreat value.",
    })
    assert [(f.phrase, f.line, f.severity) for f in findings] == [("dupe", 1, "error")]


def test_deal_words_need_a_promotion_in_the_brief():
    text = "Free shipping across Canada! Get 20% off with promo code RING."
    no_deal = run_checks(make_brief(), {"meta": text, "social": text, "listing": text})
    assert {f.phrase for f in no_deal if f.rule == "promotion-not-in-brief"} == {
        "free shipping", "% off", "promo code"}
    assert {f.section for f in no_deal} == {"meta", "social"}  # listings handled by Amazon rules
    with_deal = make_brief(promotion={"offer": "Free shipping on all orders in Canada",
                                      "starts": "Dec 1", "ends": "Dec 10"})
    assert not run_checks(with_deal, {"meta": "Free shipping across Canada until Dec 10."})


def test_personal_attributes_in_ads():
    findings = run_checks(make_brief(), {
        "meta": "- Primary text 1: Are you Muslim? Strengthen your deen daily.",
        "ads": "A smart water bottle that reminds you to drink.",
        "social": "Strengthen your deen",  # organic posts aren't ads; not checked by this rule
    })
    assert {(f.section, f.phrase) for f in findings} == {("meta", "are you muslim"), ("meta", "your deen")}
    assert all(f.severity == "error" for f in findings)


def test_meta_length_limits():
    text = "\n".join([
        "- Primary text 1: " + "a" * 125,
        "- Primary text 2: " + "a" * 126,
        "- **Headline 1:** " + "b" * 40,
        "- Headline 2 (AR): " + "ب" * 41,
        "- Description 1: \"" + "c" * 30 + "\" (30 chars)",
        "**Description 2**: " + "c" * 31,
        "- Call to action: Shop now",
    ])
    findings = run_checks(make_brief(), {"meta": text})
    got = {(f.line, f.phrase, f.severity) for f in findings}
    assert got == {(2, "primary text 126/125", "warning"), (4, "headline 41/40", "error"),
                   (6, "description 31/30", "error")}
    # The same lines in another section are not length-checked.
    assert not run_checks(make_brief(), {"ads": text})


def test_research_and_director_are_not_checked():
    assert not run_checks(make_brief(), {"research": "cures", "director": "cures"})


def test_render_and_summary():
    assert "No issues" in render_findings([])
    findings = run_checks(make_brief(), {"ads": "cures | heals", "social": "unleash"})
    md = render_findings(findings, {"ads": "Ads"})
    assert "2 error(s), 1 warning(s)" in md and "| Ads |" in md and "\\|" in md
    s = CheckSummary.from_findings(findings)
    assert (s.errors, s.warnings, s.by_section) == (2, 1, {"ads": 2, "social": 1})
    assert count_confirms("a [CONFIRM: x] b [confirm: y]") == 2
