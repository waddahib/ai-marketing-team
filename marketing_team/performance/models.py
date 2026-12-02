"""Plain data types for social media numbers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

INTERACTIONS = ("likes", "comments", "shares", "saves")


@dataclass
class Account:
    platform: str          # "instagram", "facebook", "tiktok", ...
    handle: str = ""
    followers: int | None = None


@dataclass
class Post:
    platform: str
    post_id: str
    posted_at: str = ""    # ISO date or datetime
    caption: str = ""
    url: str = ""
    media_type: str = ""   # e.g. REELS, FEED, VIDEO, IMAGE
    views: int | None = None
    reach: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None

    @property
    def interactions(self) -> int | None:
        values = [getattr(self, k) for k in INTERACTIONS]
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    @property
    def engagement_rate(self) -> float | None:
        """Interactions per view (None if views are unknown or zero)."""
        if not self.views or self.interactions is None:
            return None
        return self.interactions / self.views


@dataclass
class Snapshot:
    taken_at: str          # ISO datetime when the numbers were collected
    source: str            # "instagram", "facebook", "csv", "demo"
    accounts: list[Account] = field(default_factory=list)
    posts: list[Post] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Snapshot":
        return cls(
            taken_at=d["taken_at"],
            source=d.get("source", ""),
            accounts=[Account(**a) for a in d.get("accounts", [])],
            posts=[Post(**p) for p in d.get("posts", [])],
            note=d.get("note", ""),
        )


def to_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(str(value).replace(",", "").strip()))
    except ValueError:
        return None
