"""Turn raw numbers into a scorecard and a simple 'is it working?' verdict.

The verdict uses plain, adjustable rules of thumb (not industry benchmarks):
it compares your recent posts with your own earlier posts, and checks whether
followers are growing. That way it measures you against yourself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median

from .models import Post, Snapshot


@dataclass
class Rules:
    recent_posts: int = 5           # how many of the newest posts count as "recent"
    min_posts: int = 6              # fewer posts than this on a platform = too early to judge
    views_drop: float = 0.7         # recent median views below 70% of earlier median = not working
    follower_window_days: int = 14  # look at follower change over this many days


@dataclass
class PlatformScore:
    platform: str
    followers: int | None = None
    follower_change: int | None = None
    follower_change_days: int | None = None
    posts: int = 0
    recent_median_views: float | None = None
    earlier_median_views: float | None = None
    median_engagement_rate: float | None = None
    status: str = "too_early"       # working | not_working | too_early
    reasons: list[str] = field(default_factory=list)


@dataclass
class Analysis:
    status: str
    platforms: list[PlatformScore]
    top_posts: list[Post]
    bottom_posts: list[Post]
    taken_at: str = ""

    def to_dict(self) -> dict:
        def post(p: Post) -> dict:
            return {**p.__dict__, "interactions": p.interactions, "engagement_rate": p.engagement_rate}
        return {
            "status": self.status,
            "taken_at": self.taken_at,
            "platforms": [s.__dict__ for s in self.platforms],
            "top_posts": [post(p) for p in self.top_posts],
            "bottom_posts": [post(p) for p in self.bottom_posts],
        }


STATUS_TEXT = {"working": "Working", "not_working": "Not working", "too_early": "Too early to tell"}


def _parse(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None)
    except (ValueError, AttributeError):
        return None


def analyze(current: Snapshot | None, history: list[Snapshot], rules: Rules | None = None) -> Analysis:
    rules = rules or Rules()
    if current is None:
        return Analysis("too_early", [], [], [])

    scores: list[PlatformScore] = []
    platforms = sorted({a.platform for a in current.accounts} | {p.platform for p in current.posts})
    for platform in platforms:
        s = PlatformScore(platform)
        account = next((a for a in current.accounts if a.platform == platform), None)
        s.followers = account.followers if account else None
        _follower_change(s, history, rules)

        posts = sorted((p for p in current.posts if p.platform == platform),
                       key=lambda p: p.posted_at, reverse=True)
        s.posts = len(posts)
        with_views = [p for p in posts if p.views is not None]
        recent, earlier = with_views[: rules.recent_posts], with_views[rules.recent_posts:]
        if recent:
            s.recent_median_views = median(p.views for p in recent)  # type: ignore[misc]
        if earlier:
            s.earlier_median_views = median(p.views for p in earlier)  # type: ignore[misc]
        rates = [p.engagement_rate for p in posts if p.engagement_rate is not None]
        s.median_engagement_rate = median(rates) if rates else None

        problems, wins = [], []
        if s.recent_median_views is not None and s.earlier_median_views:
            ratio = s.recent_median_views / s.earlier_median_views
            change = f"{(ratio - 1):+.0%}"
            if ratio < rules.views_drop:
                problems.append(f"Recent posts get {change} views compared with earlier posts "
                                f"(median {s.recent_median_views:,.0f} vs {s.earlier_median_views:,.0f}).")
            else:
                wins.append(f"Views on recent posts are {change} vs earlier posts.")
        if s.follower_change is not None:
            if s.follower_change < 0:
                problems.append(f"Lost {-s.follower_change} followers in the last {s.follower_change_days} days.")
            elif s.follower_change == 0:
                problems.append(f"No follower growth in the last {s.follower_change_days} days.")
            else:
                wins.append(f"Gained {s.follower_change} followers in the last {s.follower_change_days} days.")

        if problems:
            s.status, s.reasons = "not_working", problems + wins
        elif len(with_views) < rules.min_posts:
            s.status = "too_early"
            s.reasons = [f"Only {len(with_views)} posts with view numbers; need {rules.min_posts} to judge."] + wins
        else:
            s.status, s.reasons = "working", wins or ["No warning signs."]
        scores.append(s)

    if any(s.status == "not_working" for s in scores):
        status = "not_working"
    elif scores and all(s.status == "working" for s in scores):
        status = "working"
    else:
        status = "too_early"

    viewed = [p for p in current.posts if p.views is not None]
    ranked = sorted(viewed, key=lambda p: p.views, reverse=True)  # type: ignore[arg-type,return-value]
    return Analysis(status, scores, ranked[:3], list(reversed(ranked[-3:])) if len(ranked) > 3 else [],
                    taken_at=current.taken_at)


def _follower_change(s: PlatformScore, history: list[Snapshot], rules: Rules) -> None:
    points = [(t, f) for snap in history for a in snap.accounts
              if a.platform == s.platform and a.followers is not None
              for t, f in [(_parse(snap.taken_at), a.followers)] if t is not None]
    if len(points) < 2:
        return
    points.sort()
    latest_time, latest = points[-1]
    cutoff = latest_time - timedelta(days=rules.follower_window_days)
    earlier = [p for p in points if p[0] <= cutoff] or [points[0]]
    then_time, then = earlier[-1]
    days = max(1, (latest_time - then_time).days)
    s.follower_change, s.follower_change_days = latest - then, days


def to_markdown(a: Analysis) -> str:
    """The scorecard as text, for the Strategist agent and reports."""
    if not a.platforms:
        return "No performance data yet."
    lines = [f"**Overall:** {STATUS_TEXT[a.status]} (numbers as of {a.taken_at})", "",
             "| Platform | Followers | Change | Posts | Recent median views | Earlier median views | Median engagement rate | Status |",
             "|---|---|---|---|---|---|---|---|"]
    for s in a.platforms:
        change = "–" if s.follower_change is None else f"{s.follower_change:+d} in {s.follower_change_days} days"
        def n(v: float | None) -> str:
            return "–" if v is None else f"{v:,.0f}"
        rate = "–" if s.median_engagement_rate is None else f"{s.median_engagement_rate:.1%}"
        lines.append(f"| {s.platform} | {n(s.followers)} | {change} | {s.posts} | {n(s.recent_median_views)} | "
                     f"{n(s.earlier_median_views)} | {rate} | {STATUS_TEXT[s.status]} |")
    for s in a.platforms:
        lines.append(f"\n**{s.platform}:** " + " ".join(s.reasons))

    def table(title: str, posts: list[Post]) -> None:
        if not posts:
            return
        lines.extend([f"\n### {title}", "| Date | Platform | Type | Caption | Views | Interactions | Engagement |",
                      "|---|---|---|---|---|---|---|"])
        for p in posts:
            rate = "–" if p.engagement_rate is None else f"{p.engagement_rate:.1%}"
            caption = (p.caption or "").replace("|", "/").replace("\n", " ")[:80]
            lines.append(f"| {p.posted_at[:10]} | {p.platform} | {p.media_type or '–'} | {caption} | "
                         f"{p.views:,} | {p.interactions if p.interactions is not None else '–'} | {rate} |")
    table("Best posts (by views)", a.top_posts)
    table("Weakest posts (by views)", a.bottom_posts)
    lines.append("\n_Rules of thumb used: recent = newest posts; 'not working' if recent median views fall "
                 "below 70% of earlier posts, or followers don't grow. These compare you with yourself, "
                 "not with industry averages._")
    return "\n".join(lines)
