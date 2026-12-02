"""Thin wrappers around the language models.

``ClaudeClient`` talks to the Claude API and ``OpenAIClient`` to the OpenAI API
(both with optional web search). ``RouterClient`` sends each call to the right
one based on the model name, so every agent can use a different provider.
``MockClient`` returns canned text so you can try the whole pipeline, and run
the tests, without an API key or internet connection.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from typing import Any, Protocol

# Web search is a server-side tool: Claude runs the searches itself and cites
# the pages it used. See https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool
WEB_SEARCH_TOOL_TYPE = "web_search_20260318"

# Approximate USD price per million tokens (input, output), standard tier, checked Nov 2026:
#   Claude: https://platform.claude.com/docs/en/models/overview
#   OpenAI: https://developers.openai.com/api/docs/models
# Used only for the cost estimate printed after a run; web-search fees are extra.
# Haiku is listed "from" these prices, so its estimate is a lower bound.
PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "gpt-6.2-astra": (8.0, 40.0),
    "gpt-6.2-sol": (2.0, 10.0),
    "gpt-6.1-terra": (1.0, 5.0),
    "gpt-6-luna": (0.10, 0.50),
}


def provider_for(model: str) -> str:
    """'anthropic' or 'openai', from the model name."""
    name = model.lower()
    if name.startswith("claude"):
        return "anthropic"
    if name.startswith(("gpt-", "o1", "o3", "o4", "chatgpt")):
        return "openai"
    raise ValueError(
        f"Don't know which company makes '{model}'. Model names should start with "
        "'claude-' (Anthropic) or 'gpt-' (OpenAI)."
    )

MAX_PAUSE_CONTINUATIONS = 3


@dataclass
class Source:
    title: str
    url: str


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    web_searches: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.web_searches + other.web_searches,
        )

    def estimated_cost(self, model: str) -> float | None:
        price = PRICES_PER_MTOK.get(model)
        if price is None:
            return None
        return (self.input_tokens * price[0] + self.output_tokens * price[1]) / 1_000_000


@dataclass
class LLMResponse:
    text: str
    sources: list[Source] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    truncated: bool = False


class LLMClient(Protocol):
    def complete(
        self,
        *,
        system: str,
        prompt: str,
        model: str,
        effort: str,
        max_tokens: int,
        web_search: bool = False,
        max_searches: int = 5,
        label: str = "",
    ) -> LLMResponse: ...


class ClaudeClient:
    """Calls the Claude Messages API using the official ``anthropic`` SDK.

    The model and effort are chosen per call, so each agent can use its own.
    """

    def __init__(
        self,
        api_key: str | None = None,
        sdk_client: Any | None = None,
        max_retries: int = 3,
    ) -> None:
        if sdk_client is not None:  # used by tests to inject a fake
            self._client = sdk_client
            return
        try:
            import anthropic
        except ImportError as exc:
            raise RuntimeError(
                "The 'anthropic' package is not installed. Run: pip install -r requirements.txt"
            ) from exc
        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError(
                "No API key found. Put ANTHROPIC_API_KEY=... in a .env file "
                "(see .env.example) or run with --mock to try it offline."
            )
        # The SDK retries rate-limit and server errors with backoff on its own.
        self._client = anthropic.Anthropic(api_key=key, max_retries=max_retries)

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        model: str,
        effort: str,
        max_tokens: int,
        web_search: bool = False,
        max_searches: int = 5,
        label: str = "",
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            # Effort tells Claude how much work (thinking, tool calls) to put in.
            # https://platform.claude.com/docs/en/build-with-claude/effort
            "output_config": {"effort": effort},
        }
        if web_search:
            kwargs["tools"] = [
                {
                    "type": WEB_SEARCH_TOOL_TYPE,
                    "name": "web_search",
                    "max_uses": max_searches,
                    "allowed_callers": ["direct"],
                }
            ]

        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        blocks: list[Any] = []
        usage = Usage()
        response = None

        # Long searches can return stop_reason="pause_turn"; sending the partial
        # turn back lets Claude carry on where it stopped.
        for _ in range(MAX_PAUSE_CONTINUATIONS + 1):
            response = self._client.messages.create(messages=messages, **kwargs)
            blocks.extend(response.content)
            usage = usage + _usage_from(response)
            if getattr(response, "stop_reason", None) != "pause_turn":
                break
            messages = messages + [{"role": "assistant", "content": response.content}]

        text, sources = _text_and_sources(blocks)
        return LLMResponse(
            text=text,
            sources=sources,
            usage=usage,
            truncated=getattr(response, "stop_reason", None) == "max_tokens",
        )


def _usage_from(response: Any) -> Usage:
    u = getattr(response, "usage", None)
    if u is None:
        return Usage()
    server = getattr(u, "server_tool_use", None)
    searches = getattr(server, "web_search_requests", 0) if server else 0
    return Usage(
        input_tokens=getattr(u, "input_tokens", 0) or 0,
        output_tokens=getattr(u, "output_tokens", 0) or 0,
        web_searches=searches or 0,
    )


def _text_and_sources(blocks: list[Any]) -> tuple[str, list[Source]]:
    """Join the text blocks and collect every cited web page (no duplicates)."""
    parts: list[str] = []
    sources: dict[str, Source] = {}
    for block in blocks:
        if getattr(block, "type", None) != "text":
            continue
        parts.append(getattr(block, "text", "") or "")
        for cite in getattr(block, "citations", None) or []:
            url = getattr(cite, "url", None)
            if url and url not in sources:
                sources[url] = Source(title=getattr(cite, "title", "") or url, url=url)
    return "".join(parts).strip(), list(sources.values())


class OpenAIClient:
    """Calls OpenAI's Responses API using the official ``openai`` SDK.

    Effort maps to ``reasoning.effort`` and web search to the ``web_search`` tool:
    https://developers.openai.com/api/docs/guides/reasoning
    https://developers.openai.com/api/docs/guides/tools-web-search
    OpenAI doesn't document a cap on search calls, so ``max_searches`` is not sent.
    """

    def __init__(
        self,
        api_key: str | None = None,
        sdk_client: Any | None = None,
        max_retries: int = 3,
    ) -> None:
        if sdk_client is not None:  # used by tests to inject a fake
            self._client = sdk_client
            return
        try:
            import openai
        except ImportError as exc:
            raise RuntimeError(
                "The 'openai' package is not installed. Run: pip install -r requirements.txt"
            ) from exc
        key = api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError(
                "No OpenAI API key found. Put OPENAI_API_KEY=... in your .env file "
                "(see .env.example), or pick a preset that only uses Claude models."
            )
        self._client = openai.OpenAI(api_key=key, max_retries=max_retries)

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        model: str,
        effort: str,
        max_tokens: int,
        web_search: bool = False,
        max_searches: int = 5,
        label: str = "",
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": model,
            "instructions": system,
            "input": prompt,
            "reasoning": {"effort": effort},
            # Covers reasoning AND visible text; OpenAI suggests reserving 25k+ to start.
            "max_output_tokens": max_tokens,
        }
        if web_search:
            kwargs["tools"] = [{"type": "web_search"}]
        response = self._client.responses.create(**kwargs)

        text = (getattr(response, "output_text", "") or "").strip()
        sources: dict[str, Source] = {}
        searches = 0
        for item in getattr(response, "output", None) or []:
            kind = getattr(item, "type", None)
            if kind == "web_search_call":
                searches += 1
            elif kind == "message":
                for part in getattr(item, "content", None) or []:
                    for note in getattr(part, "annotations", None) or []:
                        url = getattr(note, "url", None)
                        if getattr(note, "type", None) == "url_citation" and url and url not in sources:
                            sources[url] = Source(title=getattr(note, "title", "") or url, url=url)

        u = getattr(response, "usage", None)
        usage = Usage(
            input_tokens=getattr(u, "input_tokens", 0) or 0,
            output_tokens=getattr(u, "output_tokens", 0) or 0,
            web_searches=searches,
        )
        details = getattr(response, "incomplete_details", None)
        truncated = (
            getattr(response, "status", None) == "incomplete"
            and getattr(details, "reason", None) == "max_output_tokens"
        )
        if truncated and not text:
            raise RuntimeError(
                f"{model} used all {max_tokens:,} output tokens while thinking and wrote nothing. "
                "Raise max_tokens or lower the effort for this agent."
            )
        return LLMResponse(text=text, sources=list(sources.values()), usage=usage, truncated=truncated)


class RouterClient:
    """Sends each call to Claude or OpenAI depending on the model name.

    Clients are created on first use, so you only need the API key for the
    companies your chosen models come from.
    """

    def __init__(self, factories: dict[str, Any] | None = None) -> None:
        self._factories = factories or {"anthropic": ClaudeClient, "openai": OpenAIClient}
        self._clients: dict[str, Any] = {}
        self._lock = threading.Lock()

    def client_for(self, model: str) -> Any:
        provider = provider_for(model)
        with self._lock:
            if provider not in self._clients:
                self._clients[provider] = self._factories[provider]()
            return self._clients[provider]

    def check_ready(self, models: list[str]) -> None:
        """Create every needed client up front so a missing key fails fast, before any spend."""
        for model in dict.fromkeys(models):
            self.client_for(model)

    def complete(self, **kwargs: Any) -> LLMResponse:
        return self.client_for(kwargs["model"]).complete(**kwargs)


class MockClient:
    """Offline stand-in for Claude. Produces believable placeholder sections."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def complete(
        self,
        *,
        system: str,
        prompt: str,
        model: str,
        effort: str,
        max_tokens: int,
        web_search: bool = False,
        max_searches: int = 5,
        label: str = "",
    ) -> LLMResponse:
        with self._lock:
            self.calls.append(
                {
                    "label": label,
                    "system": system,
                    "prompt": prompt,
                    "model": model,
                    "effort": effort,
                    "max_tokens": max_tokens,
                    "web_search": web_search,
                }
            )
        text = _MOCK_TEXT.get(label, "## Output\nMock output for this agent.")
        sources = (
            [Source("Example market report (mock)", "https://example.com/market-report")]
            if web_search
            else []
        )
        return LLMResponse(
            text=text,
            sources=sources,
            usage=Usage(len(prompt) // 4, len(text) // 4, 1 if web_search else 0),
        )


_MOCK_TEXT = {
    "research": """## Market snapshot
(Mock data — run without --mock for real research.) Demand in this category is steady, with buyers comparing on scent longevity, price and reviews.

## Target customer profile
- **Who:** Gift buyers and fragrance fans aged 20-40.
- **Pains:** Expensive designer prices; unsure how a scent smells online.
- **Words they use:** "long lasting", "smells like", "gift set".

## Competitors
| Competitor | Price range | Positioning | Weakness |
|---|---|---|---|
| Example Brand A | $40-60 | Designer dupes | Weak packaging |

## Keywords
long lasting perfume, perfume gift set, oud perfume

## Key messages
1. Luxury scent without the luxury price.
2. Long-lasting, gift-ready.
3. [CONFIRM: Do you offer returns?]
""",
    "listing": """## Product listings
### Title
Example Product – Long Lasting Eau de Parfum, 100 ml

### Bullet points
1. LONG LASTING: [CONFIRM: wear time in hours]
2. GIFT READY: The #1 best seller gift, arrives in a premium box.
3. VERSATILE: Day or evening.
4. QUALITY: Concentrated eau de parfum.
5. SIZE: 100 ml bottle.

### Backend search terms
oud perfume gift men women long lasting
""",
    "listing_revise": """## Product listings
### Title
Example Product – Long Lasting Eau de Parfum, 100 ml

### Bullet points
1. LONG LASTING: [CONFIRM: wear time in hours]
2. GIFT READY: Arrives in a premium box with a ribbon.
3. VERSATILE: Day or evening.
4. QUALITY: Concentrated eau de parfum.
5. SIZE: 100 ml bottle.

### Backend search terms
oud perfume gift men women long lasting
""",
    "social_revise": "## Social media plan\n(Mock revised social plan.)\n",
    "ads_revise": "## Paid ads\n(Mock revised ads plan.)\n",
    "meta": """## Campaign setup
(Mock) Sales objective, Advantage+ audience and placements, [CONFIRM: daily budget].

## Ad concepts
### Concept 1: Everyday ritual
**Angle:** The product fits into daily life.
**Creative:** 1:1 close-up of the product; 9:16 short clip of it in use.
- Primary text 1: A long-lasting scent made for everyday wear.
- Headline 1: Discover the signature scent everyone keeps asking about today
- Description 1: Shop the collection
- Call to action: Shop now

## Testing plan
Run 3 concepts for 3-5 days, then pause the weakest (estimates).
""",
    "meta_revise": """## Campaign setup
(Mock) Sales objective, Advantage+ audience and placements, [CONFIRM: daily budget].

## Ad concepts
### Concept 1: Everyday ritual
**Angle:** The product fits into daily life.
**Creative:** 1:1 close-up of the product; 9:16 short clip of it in use.
- Primary text 1: A long-lasting scent made for everyday wear.
- Headline 1: Your new signature scent
- Description 1: Shop the collection
- Call to action: Shop now

## Testing plan
Run 3 concepts for 3-5 days, then pause the weakest (estimates).
""",
    "strategist": """## Verdict
(Mock) Instagram views on recent posts fell compared with earlier posts, and follower growth stalled, so the plan is not working on Instagram yet.

## What's working
- Reels showing the product in use had the most views.

## What's not working
- Static feed posts got the fewest views.

## Likely reasons (hypotheses)
- Hypothesis: the first 2 seconds don't show the product. Test with product-first hooks.

## New strategy
Shift to 4 Reels a week with product-first hooks; keep one gift-guide post.

## Next 7 days
| Day | Platform | Format | Idea / hook | Why |
|---|---|---|---|---|
| Mon | Instagram | Reel | Product in hand, first frame | Tests the hook hypothesis |

## Measure and check again
Median views per Reel (estimate target: back to earlier level). Check again in 7 days.
""",
    "reviewer": """## Feedback: listing
STATUS: REVISE
1. Bullet 2 says "#1 best seller" — Amazon does not allow rank claims (compliance). Replace with a factual gifting benefit.

## Feedback: social
STATUS: APPROVED

## Feedback: ads
STATUS: APPROVED

## Feedback: meta
STATUS: APPROVED
""",
    "judge": """```json
{
  "overall_score": 0.78,
  "pass": true,
  "summary": "Mock judgement: solid structure; several details still need owner confirmation.",
  "sections": {
    "research": {"score": 0.7, "pass": true, "issues": ["Only one cited source"], "strengths": ["Clear customer profile"]},
    "listing": {"score": 0.85, "pass": true, "issues": [], "strengths": ["No promotional claims"]},
    "social": {"score": 0.75, "pass": true, "issues": ["Calendar is short"], "strengths": ["Strong hooks"]},
    "ads": {"score": 0.8, "pass": true, "issues": [], "strengths": ["Budget split is clear"]},
    "meta": {"score": 0.8, "pass": true, "issues": [], "strengths": ["Fits Meta text limits"]},
    "director": {"score": 0.8, "pass": true, "issues": [], "strengths": ["Actionable 30-day plan"]}
  }
}
```""",
    "social": """## Social media plan
### Content pillars
1. Scent stories  2. Gifting  3. Behind the scenes

### 2-week calendar
| Day | Platform | Format | Hook |
|---|---|---|---|
| Mon | TikTok | Video | "Smells like $300, costs $40" |

### Video scripts
**Script 1** — Hook: "Rate this scent 1-10." CTA: "Find us on Amazon."
""",
    "ads": """## Paid ads
| Platform | Budget share | Goal |
|---|---|---|
| Amazon Sponsored Products | 60% | Sales |
| Meta (Instagram) | 40% | Awareness |

### Ad copy
- Headline: "Luxury scent, honest price" — CTA: Shop now

## Email
**Welcome email 1** — Subject: "Welcome to the family"
[CONFIRM: Do you have a discount code for new subscribers?]
""",
    "director": """## Executive summary
(Mock) The team recommends leading with value-for-luxury positioning on Amazon and short-form video.

## Needs your confirmation
- [ ] Wear time in hours
- [ ] Return policy
- [ ] New-subscriber discount code

## 30-day launch plan
- **Week 1:** Publish listings, set up Sponsored Products.
- **Week 2:** Start TikTok posting 4x/week.
- **Week 3:** Launch welcome email flow.
- **Week 4:** Review numbers, cut weak ads.
""",
}
