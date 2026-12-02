import json
from pathlib import Path

import pytest

from marketing_team.brief import BRIEF_TEMPLATE, BriefError, BusinessBrief, load_brief

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_loads_yaml_example():
    brief = load_brief(EXAMPLES / "perfume_store.yaml")
    assert brief.business_name == "Cedar & Saffron Perfumes"
    assert brief.sells_on_amazon
    assert brief.languages == ["English", "Arabic"]
    assert len(brief.products) == 2
    assert brief.slug == "cedar-saffron-perfumes"


def test_loads_json_example():
    brief = load_brief(EXAMPLES / "coffee_shop.json")
    assert not brief.sells_on_amazon
    assert brief.products[0].price == "$19 / 340 g"
    assert brief.languages == ["English"]  # default


def test_template_is_a_valid_brief(tmp_path):
    path = tmp_path / "b.yaml"
    path.write_text(BRIEF_TEMPLATE)
    assert load_brief(path).business_name == "My Business"


def test_missing_required_fields(tmp_path):
    path = tmp_path / "b.json"
    path.write_text(json.dumps({"business_name": "X"}))
    with pytest.raises(BriefError, match="what_you_sell, target_customers"):
        load_brief(path)


def test_bad_file_type_and_missing_file(tmp_path):
    with pytest.raises(BriefError, match="not found"):
        load_brief(tmp_path / "nope.yaml")
    txt = tmp_path / "b.txt"
    txt.write_text("hi")
    with pytest.raises(BriefError, match=".yaml"):
        load_brief(txt)


def test_comma_strings_and_unknown_fields_are_kept():
    brief = BusinessBrief.from_dict(
        {
            "business_name": "Shop",
            "what_you_sell": "Hats",
            "target_customers": "Everyone",
            "sales_channels": "Amazon, Etsy",
            "favourite_colour": "green",
        }
    )
    assert brief.sales_channels == ["amazon", "etsy"]
    assert "favourite_colour: green" in brief.extra_notes
    md = brief.to_markdown()
    assert "Hats" in md and "favourite_colour" in md


def test_product_without_name_is_rejected():
    with pytest.raises(BriefError, match=r"products\[0\]"):
        BusinessBrief.from_dict(
            {"business_name": "a", "what_you_sell": "b", "target_customers": "c",
             "products": [{"price": "$5"}]}
        )


def test_promotion_field():
    base = {"business_name": "a", "what_you_sell": "b", "target_customers": "c"}
    brief = BusinessBrief.from_dict({**base, "promotion": {
        "offer": "Free shipping on all orders in Canada", "starts": "December 1, 2026",
        "ends": "December 10, 2026 at 11:59 PM ET", "terms": "No minimum order"}})
    md = brief.to_markdown()
    assert "Offer: Free shipping on all orders in Canada" in md
    assert "Ends: December 10, 2026 at 11:59 PM ET" in md
    assert "Do not add any other discount" in md

    assert BusinessBrief.from_dict({**base, "promotion": "10% off"}).promotion.offer == "10% off"
    none = BusinessBrief.from_dict({**base, "promotion": {"offer": "", "starts": ""}})
    assert none.promotion is None
    assert "Do not advertise any sale" in none.to_markdown()
    with pytest.raises(BriefError, match="offer"):
        BusinessBrief.from_dict({**base, "promotion": {"starts": "Dec 1"}})
    # Round-trips through save/load.
    assert BusinessBrief.from_dict(brief.to_dict()) == brief
