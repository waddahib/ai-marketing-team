"""Collect follower and post numbers from Instagram, Facebook, CSV files, or demo data.

Instagram uses the Instagram API with Instagram Login (graph.instagram.com):
  https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/get-started
  https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media/insights
Facebook Pages use the Graph API (graph.facebook.com). Meta replaced post "impressions"
with "post_media_view" (views):
  https://developers.facebook.com/documentation/pages-api/changelog
Checked Nov 2026. Meta renames metrics from time to time; a metric that fails is left
blank instead of stopping the whole refresh.
"""

from __future__ import annotations

import csv
import io
import os
import random
from datetime import datetime, timedelta
from typing import Any, Callable

from .models import Account, Post, Snapshot, to_int

DEFAULT_API_VERSION = "v26.0"
IG_MEDIA_METRICS = ("views", "reach", "likes", "comments", "shares", "saved")

GetFn = Callable[[str, dict[str, Any]], dict[str, Any]]


class ConnectorError(RuntimeError):
    pass


def _requests_get(url: str, params: dict[str, Any]) -> dict[str, Any]:
    try:
        import requests
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise ConnectorError("The 'requests' package is needed. Run: pip install -r requirements.txt") from exc
    resp = requests.get(url, params=params, timeout=30)
    try:
        data = resp.json()
    except ValueError:
        raise ConnectorError(f"Meta returned a non-JSON reply (HTTP {resp.status_code}).") from None
    if resp.status_code >= 400 or "error" in data:
        message = (data.get("error") or {}).get("message", f"HTTP {resp.status_code}")
        raise ConnectorError(f"Meta API error: {message}")
    return data


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


class InstagramConnector:
    """Followers, posts and per-post insights for an Instagram professional account."""

    platform = "instagram"

    def __init__(self, access_token: str, *, api_version: str = DEFAULT_API_VERSION,
                 get: GetFn | None = None, max_posts: int = 25) -> None:
        if not access_token:
            raise ConnectorError("Missing INSTAGRAM_ACCESS_TOKEN in your .env file.")
        self.token = access_token
        self.base = f"https://graph.instagram.com/{api_version}"
        self.get = get or _requests_get
        self.max_posts = max_posts

    @classmethod
    def from_env(cls, get: GetFn | None = None) -> "InstagramConnector":
        return cls(os.environ.get("INSTAGRAM_ACCESS_TOKEN", ""),
                   api_version=os.environ.get("META_API_VERSION", DEFAULT_API_VERSION), get=get)

    def fetch(self) -> Snapshot:
        me = self.get(f"{self.base}/me", {"fields": "user_id,username,followers_count,media_count",
                                          "access_token": self.token})
        account = Account("instagram", "@" + me.get("username", ""), to_int(me.get("followers_count")))
        media = self.get(f"{self.base}/me/media", {
            "fields": "id,caption,media_type,media_product_type,timestamp,permalink",
            "limit": self.max_posts, "access_token": self.token,
        })
        posts: list[Post] = []
        notes: list[str] = []
        for m in media.get("data", [])[: self.max_posts]:
            post = Post(
                platform="instagram", post_id=str(m["id"]), posted_at=m.get("timestamp", ""),
                caption=(m.get("caption") or "")[:300], url=m.get("permalink", ""),
                media_type=m.get("media_product_type") or m.get("media_type", ""),
            )
            try:
                insights = self.get(f"{self.base}/{m['id']}/insights",
                                    {"metric": ",".join(IG_MEDIA_METRICS), "access_token": self.token})
                values = {row["name"]: _first_value(row) for row in insights.get("data", [])}
                post.views, post.reach = to_int(values.get("views")), to_int(values.get("reach"))
                post.likes, post.comments = to_int(values.get("likes")), to_int(values.get("comments"))
                post.shares, post.saves = to_int(values.get("shares")), to_int(values.get("saved"))
            except ConnectorError as exc:
                notes.append(f"No insights for post {m['id']}: {exc}")
            posts.append(post)
        return Snapshot(_now(), "instagram", [account], posts, note="; ".join(notes[:5]))


class FacebookPageConnector:
    """Followers and post numbers for a Facebook Page."""

    platform = "facebook"

    def __init__(self, page_id: str, access_token: str, *, api_version: str = DEFAULT_API_VERSION,
                 get: GetFn | None = None, max_posts: int = 25) -> None:
        if not page_id or not access_token:
            raise ConnectorError("Missing FACEBOOK_PAGE_ID or FACEBOOK_PAGE_ACCESS_TOKEN in your .env file.")
        self.page_id, self.token = page_id, access_token
        self.base = f"https://graph.facebook.com/{api_version}"
        self.get = get or _requests_get
        self.max_posts = max_posts

    @classmethod
    def from_env(cls, get: GetFn | None = None) -> "FacebookPageConnector":
        return cls(os.environ.get("FACEBOOK_PAGE_ID", ""), os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", ""),
                   api_version=os.environ.get("META_API_VERSION", DEFAULT_API_VERSION), get=get)

    def fetch(self) -> Snapshot:
        page = self.get(f"{self.base}/{self.page_id}", {"fields": "name,followers_count", "access_token": self.token})
        account = Account("facebook", page.get("name", ""), to_int(page.get("followers_count")))
        feed = self.get(f"{self.base}/{self.page_id}/posts", {
            "fields": "id,message,created_time,permalink_url,shares,"
                      "reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0)",
            "limit": self.max_posts, "access_token": self.token,
        })
        posts: list[Post] = []
        notes: list[str] = []
        for p in feed.get("data", [])[: self.max_posts]:
            post = Post(
                platform="facebook", post_id=str(p["id"]), posted_at=p.get("created_time", ""),
                caption=(p.get("message") or "")[:300], url=p.get("permalink_url", ""),
                likes=to_int(((p.get("reactions") or {}).get("summary") or {}).get("total_count")),
                comments=to_int(((p.get("comments") or {}).get("summary") or {}).get("total_count")),
                shares=to_int((p.get("shares") or {}).get("count")) if p.get("shares") else 0,
            )
            try:
                insights = self.get(f"{self.base}/{p['id']}/insights",
                                    {"metric": "post_media_view", "access_token": self.token})
                values = {row["name"]: _first_value(row) for row in insights.get("data", [])}
                post.views = to_int(values.get("post_media_view"))
            except ConnectorError as exc:
                notes.append(f"No views for post {p['id']}: {exc}")
            posts.append(post)
        return Snapshot(_now(), "facebook", [account], posts, note="; ".join(notes[:5]))


def _first_value(row: dict[str, Any]) -> Any:
    values = row.get("values") or []
    if values:
        return values[0].get("value")
    return row.get("total_value", {}).get("value")


CSV_COLUMNS = ("platform", "account", "followers", "post_id", "date", "caption", "url",
               "views", "reach", "likes", "comments", "shares", "saves")


def import_csv(text: str) -> Snapshot:
    """Read numbers you track yourself (e.g. TikTok). One row per post; a row with
    no post_id but a followers number sets the account's follower count.

    Columns (header row, any order, case doesn't matter):
    platform, account, followers, post_id, date, caption, url, views, reach, likes, comments, shares, saves
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames or "platform" not in [f.strip().lower() for f in reader.fieldnames]:
        raise ConnectorError("The CSV needs a header row with at least a 'platform' column.")
    accounts: dict[str, Account] = {}
    posts: list[Post] = []
    for i, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        platform = row.get("platform", "").lower()
        if not platform:
            continue
        if row.get("followers"):
            accounts[platform] = Account(platform, row.get("account", ""), to_int(row["followers"]))
        if row.get("post_id"):
            posts.append(Post(
                platform=platform, post_id=row["post_id"], posted_at=row.get("date", ""),
                caption=row.get("caption", ""), url=row.get("url", ""),
                views=to_int(row.get("views")), reach=to_int(row.get("reach")),
                likes=to_int(row.get("likes")), comments=to_int(row.get("comments")),
                shares=to_int(row.get("shares")), saves=to_int(row.get("saves")),
            ))
    if not accounts and not posts:
        raise ConnectorError("No usable rows found in the CSV.")
    return Snapshot(_now(), "csv", list(accounts.values()), posts)


def demo_snapshots(days: int = 28, seed: int = 7) -> list[Snapshot]:
    """Made-up numbers for trying the dashboard. Recent posts get fewer views,
    so the 'is it working?' check flags a problem and the Strategist has work to do."""
    rng = random.Random(seed)
    end = datetime.now().replace(microsecond=0, second=0, minute=0)
    start = end - timedelta(days=days)
    themes = ["Scent of the week", "Gift guide", "Behind the scenes", "Customer favourite",
              "How long does it last?", "Unboxing", "Layering tips", "New arrival"]
    posts: list[Post] = []
    for i in range(12):
        when = start + timedelta(days=2 + i * 2.2)
        fading = 1.0 if i < 6 else 0.55  # second half performs worse
        platform = "instagram" if i % 3 else "facebook"
        views = int(rng.randint(900, 2400) * fading)
        likes = int(views * rng.uniform(0.03, 0.07))
        posts.append(Post(
            platform=platform, post_id=f"demo-{i + 1}", posted_at=when.isoformat(),
            caption=f"[DEMO] {themes[i % len(themes)]}", url="",
            media_type="REELS" if i % 2 == 0 else "FEED",
            views=views, reach=int(views * 0.8), likes=likes,
            comments=int(likes * rng.uniform(0.05, 0.2)), shares=int(likes * rng.uniform(0.05, 0.15)),
            saves=int(likes * rng.uniform(0.05, 0.2)),
        ))
    snaps: list[Snapshot] = []
    ig, fb = 1180, 640
    for d in range(0, days + 1, 4):
        ig += rng.randint(5, 25) if d < days / 2 else rng.randint(-8, 4)
        fb += rng.randint(1, 8) if d < days / 2 else rng.randint(-5, 2)
        taken = (start + timedelta(days=d)).isoformat()
        visible = [p for p in posts if p.posted_at <= taken]
        snaps.append(Snapshot(taken, "demo", [Account("instagram", "@demo_store", ig),
                                              Account("facebook", "Demo Store", fb)],
                              visible, note="Demo data: not your real numbers."))
    return snaps
