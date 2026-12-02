"""Social media performance: followers, post views and engagement, over time.

Sources:
- Instagram (professional account) via Instagram API with Instagram Login
- Facebook Page via the Graph API
- CSV files (TikTok, or anything you track by hand)
- Demo data, for trying the dashboard without connecting anything
"""

from .models import Account, Post, Snapshot
from .store import MetricsStore

__all__ = ["Account", "Post", "Snapshot", "MetricsStore"]
