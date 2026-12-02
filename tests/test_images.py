from pathlib import Path
from types import SimpleNamespace as NS
import base64

import pytest

from marketing_team.brief import BusinessBrief
from marketing_team.images import (
    MockImageClient, OpenAIImageClient, build_prompt, creative_ideas, make_ad_images,
)
from marketing_team.llm import MockClient
from marketing_team.report import load_result, save_report
from marketing_team.team import MarketingTeam

META = """## Ad concepts
### Concept 1: Everyday ritual
**Angle:** daily use
**Creative:** Ring on a hand holding coffee, soft morning light
- Headline 1: Hi
### Concept 2: Gift ready
**Creative:** Ring box on a table with a ribbon
### Concept 3: No creative line
"""


@pytest.fixture
def photo(tmp_path):
    p = tmp_path / "ring.png"
    p.write_bytes(b"\x89PNG fake")
    return p


def brief_with(photos):
    return BusinessBrief.from_dict({"business_name": "Example Ring Co", "what_you_sell": "Smart ring",
                                    "target_customers": "Adults", "product_images": photos,
                                    "avoid": ["Saying it is waterproof"]})


def test_creative_ideas():
    ideas = creative_ideas(META)
    assert ideas == [("Everyday ritual", "Ring on a hand holding coffee, soft morning light"),
                     ("Gift ready", "Ring box on a table with a ribbon"), ("No creative line", "")]


def test_prompt_keeps_product_exact_and_no_text():
    prompt = build_prompt(brief_with([]), "Gift ready", "Ring box", "story")
    assert "EXACTLY" in prompt and "do not write any words" in prompt and "9:16" in prompt
    assert "Saying it is waterproof" in prompt


def test_make_images_with_photo(photo):
    client = MockImageClient()
    images, warnings = make_ad_images(client, brief_with([photo.name]), META, count=2,
                                      sizes=("square", "story"), base_dir=photo.parent)
    assert not warnings and len(images) == 4
    assert [c["size"] for c in client.calls] == ["1024x1024", "1024x1536"] * 2
    assert client.calls[0]["images"] == [str(photo)] and client.calls[0]["model"] == "gpt-image-2.5-sunburst"
    assert images[0].filename == "01-everyday-ritual-square.png" and images[0].data


def test_no_photo_means_no_images():
    images, warnings = make_ad_images(MockImageClient(), brief_with(["missing.jpg"]), META)
    assert images == [] and "not found" in warnings[0] and "No product photo" in warnings[1]


def test_one_failing_image_does_not_stop_others(photo):
    class Flaky(MockImageClient):
        def edit(self, **kw):
            if "Gift" in kw["prompt"]:
                raise RuntimeError("content policy")
            return super().edit(**kw)

    images, _ = make_ad_images(Flaky(), brief_with([str(photo)]), META, count=2)
    assert images[0].error is None and "content policy" in images[1].error


def test_openai_image_client(photo):
    calls = []
    fake = NS(images=NS(edit=lambda **kw: calls.append(kw) or NS(data=[NS(b64_json=base64.b64encode(b"img").decode())])))
    out = OpenAIImageClient(sdk_client=fake).edit(model="gpt-image-2.5-sunburst", images=[photo], prompt="p",
                                                  size="1024x1024", quality="medium")
    assert out == b"img"
    assert calls[0]["size"] == "1024x1024" and calls[0]["quality"] == "medium" and len(calls[0]["image"]) == 1


def test_team_makes_and_saves_images(photo, tmp_path):
    brief = brief_with([str(photo)])
    image_client = MockImageClient()
    events = []
    team = MarketingTeam(MockClient(), images=2, image_client=image_client,
                         on_event=lambda k, s, i: events.append((k, s)))
    result = team.run(brief)
    assert len(result.images) == 1  # the mock Meta draft has one concept
    assert ("images", "working") in events and ("images", "done") in events
    assert ("research", "working") in events and ("director", "done") in events
    folder = save_report(result, tmp_path / "out", timestamp="i")
    files = list((folder / "images").iterdir())
    assert len(files) == 1 and files[0].suffix == ".png"
    assert "Ad images" in (folder / "07_ad_images.md").read_text()
    assert load_result(folder).images[0].filename == files[0].name


def test_images_need_meta_and_client():
    with pytest.raises(ValueError, match="image_client"):
        MarketingTeam(MockClient(), images=1)
    result = MarketingTeam(MockClient(), roles=["research", "social"], images=1,
                           image_client=MockImageClient()).run(brief_with([]))
    assert result.images == [] and any("Image agent skipped" in w for w in result.warnings)
