"""Saves every collection of numbers (a snapshot) so you can see trends over time."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .models import Account, Post, Snapshot


class MetricsStore:
    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder) / "metrics"

    def save(self, snapshot: Snapshot) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromisoformat(snapshot.taken_at).strftime("%Y%m%d-%H%M%S")
        base = self.folder / f"snapshot-{stamp}-{snapshot.source}"
        path, n = base.with_suffix(".json"), 2
        while path.exists():
            path = base.with_name(f"{base.name}-{n}").with_suffix(".json")
            n += 1
        path.write_text(json.dumps(snapshot.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    def history(self) -> list[Snapshot]:
        if not self.folder.is_dir():
            return []
        snaps = []
        for p in self.folder.glob("snapshot-*.json"):
            try:
                snaps.append(Snapshot.from_dict(json.loads(p.read_text(encoding="utf-8"))))
            except (ValueError, KeyError, TypeError):
                continue  # skip a damaged file rather than break the dashboard
        return sorted(snaps, key=lambda s: s.taken_at)

    def current(self) -> Snapshot | None:
        """The newest numbers for every platform, combined into one snapshot.

        Accounts come from the newest snapshot that has each platform; posts are
        merged by (platform, post_id), keeping the newest numbers for each post.
        """
        history = self.history()
        if not history:
            return None
        accounts: dict[str, Account] = {}
        posts: dict[tuple[str, str], Post] = {}
        for snap in history:  # oldest -> newest, so newer values overwrite
            for a in snap.accounts:
                accounts[a.platform] = a
            for p in snap.posts:
                posts[(p.platform, p.post_id)] = p
        return Snapshot(
            taken_at=history[-1].taken_at,
            source="combined",
            accounts=sorted(accounts.values(), key=lambda a: a.platform),
            posts=sorted(posts.values(), key=lambda p: p.posted_at, reverse=True),
        )

    def follower_history(self) -> dict[str, list[tuple[str, int]]]:
        """platform -> [(taken_at, followers), ...] for charts."""
        series: dict[str, list[tuple[str, int]]] = {}
        for snap in self.history():
            for a in snap.accounts:
                if a.followers is not None:
                    series.setdefault(a.platform, []).append((snap.taken_at, a.followers))
        return series
