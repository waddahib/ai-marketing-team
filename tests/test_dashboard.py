import io
import shutil
from pathlib import Path

import pytest

from marketing_team.dashboard.app import create_app, parse_meta_ads, render_markdown
from marketing_team.images import MockImageClient
from marketing_team.llm import MockClient
from marketing_team.performance.connectors import ConnectorError
from marketing_team.performance.models import Account, Snapshot

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def workspace(tmp_path):
    shutil.copytree(ROOT / "examples", tmp_path / "examples")
    (tmp_path / "my_briefs").mkdir()
    (tmp_path / "my_briefs" / "ring.png").write_bytes(b"\x89PNG")
    (tmp_path / "my_briefs" / "ring.yaml").write_text(
        'business_name: "Example Ring Co"\nwhat_you_sell: "Smart ring"\ntarget_customers: "Adults"\n'
        'product_images: ["ring.png"]\nsales_channels: ["instagram"]\n')
    return tmp_path


def make(workspace, **kw):
    kw.setdefault("client_factory", lambda mock: MockClient())
    kw.setdefault("image_client_factory", lambda mock: MockImageClient())
    return create_app(workspace, run_sync=True, **kw).test_client()


def test_config_lists_briefs_presets_and_hides_keys(workspace, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    data = make(workspace).get("/api/config").get_json()
    assert {"my_briefs/ring.yaml", "examples/coffee_shop.json"} <= {b["path"] for b in data["briefs"]}
    assert data["presets"]["mixed"]["needs"] == ["anthropic", "openai"]
    assert list(data["presets"]["mixed"]["agents"])[:2] == ["research", "listing"]  # pipeline order
    assert data["keys"]["anthropic"] is True
    assert "sk-secret" not in str(data)


def test_run_job_results_and_images(workspace):
    c = make(workspace)
    job = c.post("/api/run", json={"brief": "my_briefs/ring.yaml", "preset": "mixed", "images": 1,
                                   "image_sizes": ["square"], "revision_rounds": 1}).get_json()
    assert job["status"] == "done", job["error"]
    assert job["agents"]["research"]["state"] == "done" and job["agents"]["research"]["model"] == "gpt-6.2-astra"
    assert job["agents"]["images"]["state"] == "done"
    runs = c.get("/api/runs").get_json()
    assert runs[0]["name"] == job["result"] and runs[0]["business"] == "Example Ring Co"
    run = c.get(f"/api/runs/{job['result']}").get_json()
    assert [s["key"] for s in run["sections"]][:2] == ["director", "research"]
    assert run["meta_ads"][0]["fields"][1] == {"kind": "headline", "lang": "EN", "text": "Your new signature scent",
                                                "length": 24, "limit": 40, "over": False}
    assert run["images"][0]["url"].endswith(".png")
    assert c.get(run["images"][0]["url"]).status_code == 200
    assert run["rounds"][0]["revised"] == ["listing", "meta"]


def test_run_validation_and_path_safety(workspace):
    c = make(workspace)
    assert c.post("/api/run", json={"brief": "../secrets.yaml"}).status_code == 400
    assert c.post("/api/run", json={"brief": "my_briefs/ring.yaml", "agents": ["social"], "images": 1}).status_code == 400
    assert c.get("/api/runs/..%2F..%2Fetc").status_code == 404
    assert c.get("/api/runs/nope").status_code == 404
    assert c.get("/api/jobs/missing").status_code == 404


def test_markdown_is_sanitised():
    out = render_markdown('<script>alert(1)</script>\n\n[x](javascript:alert(1)) [ok](https://a.com)\n\n> quote')
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert 'href="#"' in out and 'target="_blank" rel="noopener" href="https://a.com"' in out
    assert "<blockquote>" in out


def test_parse_meta_ads_flags_over_limit_and_arabic():
    ads = parse_meta_ads("### Concept 1: Gift\n**Angle:** gifting\n- Headline 1: " + "x" * 41 +
                         "\n- Headline 1 (AR): هدية\n- Call to action: Shop now\n")
    f = ads[0]["fields"]
    assert ads[0]["angle"] == "gifting" and ads[0]["cta"] == "Shop now"
    assert f[0]["over"] is True and f[1]["lang"] == "AR"


def test_performance_demo_refresh_and_auto_strategy(workspace):
    c = make(workspace, mock=True)
    empty = c.get("/api/performance").get_json()
    assert empty["status"] == "too_early" and empty["posts"] == []
    first = c.post("/api/performance/refresh", json={}).get_json()
    assert first["saved"] > 1 and first["status"] == "not_working"
    assert first["strategy_job"]  # ran automatically
    strategies = c.get("/api/strategies").get_json()
    assert len(strategies) == 1 and strategies[0]["trigger"] == "auto" and "<h2>" in strategies[0]["html"]
    again = c.post("/api/performance/refresh", json={}).get_json()
    assert again["saved"] == 0 and any("already loaded" in n for n in again["notes"])
    assert (workspace / "data" / "demo" / "metrics").is_dir()  # demo numbers kept apart from real ones


def test_auto_strategy_can_be_turned_off_and_manual_strategy(workspace):
    c = make(workspace, mock=True)
    assert c.post("/api/settings", json={"auto_strategy": False, "strategy_brief": "my_briefs/ring.yaml",
                                         "strategy_preset": "openai"}).get_json()["auto_strategy"] is False
    r = c.post("/api/performance/refresh", json={}).get_json()
    assert r["strategy_job"] is None and any("turned off" in n for n in r["notes"])
    job = c.post("/api/strategy", json={}).get_json()
    assert job["status"] == "done" and job["agents"]["strategist"]["model"] == "gpt-6.2-astra"
    assert c.post("/api/settings", json={"strategy_brief": "../x.yaml"}).status_code == 400


def test_live_connectors_and_csv_import(workspace, monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", "tok")
    good = type("C", (), {"fetch": lambda self: Snapshot("2026-12-01T10:00:00", "instagram", [Account("instagram", "@n", 100)], [])})

    def broken():
        raise ConnectorError("Missing FACEBOOK_PAGE_ID")

    c = make(workspace, connectors={"instagram": good, "facebook": broken})
    r = c.post("/api/performance/refresh", json={"sources": ["instagram", "facebook"]}).get_json()
    assert r["saved"] == 1 and r["accounts"][0]["followers"] == 100
    assert any("FACEBOOK_PAGE_ID" in n for n in r["notes"])

    csv = "platform,account,followers,post_id,date,views,likes\ntiktok,@n,50,,,,\ntiktok,@n,,t1,2026-12-01,400,30\n"
    r = c.post("/api/performance/import", data={"file": (io.BytesIO(csv.encode()), "m.csv")},
               content_type="multipart/form-data").get_json()
    assert {a["platform"] for a in r["accounts"]} == {"instagram", "tiktok"} and r["posts"][0]["views"] == 400
    assert c.post("/api/performance/import", json={"csv": "nope"}).status_code == 400


def test_pages_and_reports(workspace):
    c = make(workspace)
    assert b"AI Marketing Team" in c.get("/").data
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/static/metrics_template.csv").status_code == 200
    out = workspace / "outputs" / "compare-20261201-100000"
    out.mkdir(parents=True)
    (out / "compare_report.md").write_text("# Model comparison\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
    reports = c.get("/api/reports").get_json()
    assert reports[0]["kind"] == "compare" and "<table>" in reports[0]["html"]
