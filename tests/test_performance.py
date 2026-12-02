from datetime import datetime, timedelta

import pytest

from marketing_team.brief import BusinessBrief
from marketing_team.llm import MockClient
from marketing_team.models import resolve_choices
from marketing_team.performance import MetricsStore
from marketing_team.performance.analysis import Rules, analyze, to_markdown
from marketing_team.performance.connectors import (
    ConnectorError, FacebookPageConnector, InstagramConnector, demo_snapshots, import_csv,
)
from marketing_team.performance.models import Account, Post, Snapshot
from marketing_team.performance.strategy import (
    SavedStrategy, StrategyStore, run_strategist, should_auto_run,
)


class FakeGet:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, params):
        self.calls.append((url, params))
        for suffix, reply in self.routes.items():
            if url.endswith(suffix):
                if isinstance(reply, Exception):
                    raise reply
                return reply
        raise AssertionError(f"unexpected URL {url}")


def test_instagram_connector():
    get = FakeGet({
        "/me": {"user_id": "1", "username": "examplering", "followers_count": 1500, "media_count": 2},
        "/me/media": {"data": [
            {"id": "m1", "caption": "Ring reel", "media_product_type": "REELS", "timestamp": "2026-12-01T10:00:00+0000", "permalink": "https://ig/p/1"},
            {"id": "m2", "caption": "Album", "media_type": "CAROUSEL_ALBUM", "timestamp": "2026-11-30T10:00:00+0000"},
        ]},
        "/m1/insights": {"data": [{"name": "views", "values": [{"value": 4200}]}, {"name": "likes", "values": [{"value": 300}]},
                                   {"name": "comments", "values": [{"value": 20}]}, {"name": "shares", "values": [{"value": 15}]},
                                   {"name": "saved", "values": [{"value": 40}]}, {"name": "reach", "values": [{"value": 3000}]}]},
        "/m2/insights": ConnectorError("Meta API error: not supported for albums"),
    })
    snap = InstagramConnector("TOKEN", get=get).fetch()
    assert snap.source == "instagram"
    assert snap.accounts[0].followers == 1500 and snap.accounts[0].handle == "@examplering"
    p1, p2 = snap.posts
    assert (p1.views, p1.likes, p1.comments, p1.shares, p1.saves, p1.reach) == (4200, 300, 20, 15, 40, 3000)
    assert p1.media_type == "REELS" and p1.engagement_rate == pytest.approx(375 / 4200)
    assert p2.views is None and "albums" in snap.note  # one failing post doesn't stop the refresh
    assert get.calls[0][0] == "https://graph.instagram.com/v26.0/me"
    assert "views" in get.calls[2][1]["metric"]


def test_facebook_connector():
    get = FakeGet({
        "/PAGE": {"name": "Example Ring Co", "followers_count": 800},
        "/PAGE/posts": {"data": [{"id": "PAGE_1", "message": "Free shipping", "created_time": "2026-12-01T10:00:00+0000",
                                  "reactions": {"summary": {"total_count": 50}}, "comments": {"summary": {"total_count": 4}},
                                  "shares": {"count": 3}}]},
        "/PAGE_1/insights": {"data": [{"name": "post_media_view", "values": [{"value": 2100}]}]},
    })
    snap = FacebookPageConnector("PAGE", "TOKEN", get=get).fetch()
    post = snap.posts[0]
    assert snap.accounts[0].followers == 800
    assert (post.views, post.likes, post.comments, post.shares) == (2100, 50, 4, 3)


def test_connectors_need_credentials():
    with pytest.raises(ConnectorError, match="INSTAGRAM_ACCESS_TOKEN"):
        InstagramConnector("")
    with pytest.raises(ConnectorError, match="FACEBOOK_PAGE_ID"):
        FacebookPageConnector("", "x")


def test_csv_import():
    text = ("﻿Platform,Account,Followers,Post_ID,Date,Caption,URL,Views,Reach,Likes,Comments,Shares,Saves\n"
            "tiktok,@me,1,250,,,,,,,,,\n".replace("1,250", "\"1,250\"") +
            "tiktok,@me,,t1,2026-12-01,Unboxing,,4200,,310,24,18,40\n"
            "tiktok,@me,,t2,2026-12-03,Scent test,,,,10,,,\n")
    snap = import_csv(text)
    assert snap.accounts[0].followers == 1250
    assert [p.post_id for p in snap.posts] == ["t1", "t2"]
    assert snap.posts[0].views == 4200 and snap.posts[1].views is None
    with pytest.raises(ConnectorError, match="platform"):
        import_csv("a,b\n1,2\n")
    with pytest.raises(ConnectorError, match="No usable rows"):
        import_csv("platform,views\n,\n")


def test_store_history_and_current(tmp_path):
    store = MetricsStore(tmp_path)
    assert store.current() is None
    for snap in demo_snapshots():
        store.save(snap)
    store.save(Snapshot("2026-12-15T09:00:00", "csv", [Account("tiktok", "@me", 900)],
                        [Post("tiktok", "t1", "2026-12-14", views=100)]))
    current = store.current()
    assert {a.platform for a in current.accounts} == {"instagram", "facebook", "tiktok"}
    assert any(p.post_id == "t1" for p in current.posts)
    series = store.follower_history()
    assert len(series["instagram"]) == len(demo_snapshots()) and series["tiktok"] == [("2026-12-15T09:00:00", 900)]
    # A broken file is skipped, not fatal.
    (store.folder / "snapshot-bad.json").write_text("{oops")
    assert len(store.history()) == len(demo_snapshots()) + 1


def _posts(platform, views):
    base = datetime(2026, 11, 1)
    return [Post(platform, f"{platform}{i}", (base + timedelta(days=i)).isoformat(), views=v, likes=v // 20)
            for i, v in enumerate(views)]


def _snap(taken, followers, posts):
    return Snapshot(taken, "test", [Account("instagram", "@x", followers)], posts)


def test_analysis_not_working_when_views_drop():
    posts = _posts("instagram", [2000, 2100, 1900, 2000, 2200, 900, 800, 1000, 950, 850])  # newest last
    history = [_snap("2026-11-01T00:00:00", 1000, []), _snap("2026-11-20T00:00:00", 1010, posts)]
    a = analyze(history[-1], history)
    s = a.platforms[0]
    assert a.status == "not_working" and s.status == "not_working"
    assert s.recent_median_views == 900 and s.earlier_median_views == 2000
    assert any("views" in r for r in s.reasons) and s.follower_change == 10
    assert a.top_posts[0].views == 2200 and a.bottom_posts[0].views == 800
    md = to_markdown(a)
    assert "Not working" in md and "Best posts" in md and "1,010" in md


def test_analysis_working_and_too_early_and_follower_loss():
    steady = _posts("instagram", [1000] * 10)
    history = [_snap("2026-11-01T00:00:00", 1000, []), _snap("2026-11-20T00:00:00", 1050, steady)]
    assert analyze(history[-1], history).status == "working"

    few = _posts("instagram", [1000, 1100])
    assert analyze(_snap("2026-11-20T00:00:00", 1000, few), []).status == "too_early"

    losing = [_snap("2026-11-01T00:00:00", 1000, []), _snap("2026-11-20T00:00:00", 980, steady)]
    a = analyze(losing[-1], losing)
    assert a.status == "not_working" and "Lost 20 followers" in a.platforms[0].reasons[0]
    assert analyze(None, []).status == "too_early"
    assert analyze(history[-1], history, Rules(views_drop=2.0)).status == "not_working"  # rules are adjustable


def test_should_auto_run():
    bad = analyze(*(lambda h: (h[-1], h))([_snap("2026-11-01T00:00:00", 1000, []), _snap("2026-11-20T00:00:00", 990, _posts("instagram", [1000] * 10))]))
    now = datetime(2026, 12, 1, 12)
    assert should_auto_run(bad, None, enabled=False, now=now)[0] is False
    assert should_auto_run(bad, None, enabled=True, now=now)[0] is True
    recent = SavedStrategy("2026-12-01T06:00:00", "not_working", "B", "m", "e", "x", "")
    run, why = should_auto_run(bad, recent, enabled=True, now=now)
    assert run is False and "next automatic update" in why
    old = SavedStrategy("2026-11-29T06:00:00", "not_working", "B", "m", "e", "x", "")
    assert should_auto_run(bad, old, enabled=True, now=now)[0] is True
    good = analyze(_snap("2026-11-20T00:00:00", 1000, _posts("instagram", [1000] * 10)), [])
    assert should_auto_run(good, None, enabled=True, now=now)[0] is False


def test_run_strategist_and_store(tmp_path):
    brief = BusinessBrief.from_dict({"business_name": "Example Ring Co", "what_you_sell": "Rings", "target_customers": "Adults"})
    posts = _posts("instagram", [2000] * 5 + [500] * 5)
    analysis = analyze(_snap("2026-11-20T00:00:00", 1000, posts), [])
    client = MockClient()
    choice = resolve_choices("mixed")["strategist"]
    prev = SavedStrategy("2026-11-10T00:00:00", "too_early", "Example Ring Co", "m", "e", "Post more reels.", "")
    saved = run_strategist(client, brief, analysis, choice, plan_text="## Plan\nPost 3 reels a week.", previous=prev, trigger="auto")
    call = client.calls[0]
    assert call["label"] == "strategist" and call["model"] == "gpt-6.2-astra" and call["web_search"] is False
    assert "Performance scorecard" in call["prompt"] and "Post 3 reels a week" in call["prompt"]
    assert "Previous strategy" in call["prompt"] and "Post more reels." in call["prompt"]
    assert "## Verdict" in saved.content and saved.trigger == "auto" and saved.error is None

    store = StrategyStore(tmp_path)
    store.save(prev)
    store.save(saved)
    assert store.latest().content == saved.content and len(store.all()) == 2
