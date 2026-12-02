"""Image agent: turns the Meta Ads creative ideas into ad pictures with OpenAI's image models.

It edits YOUR real product photo (listed under `product_images` in the brief), so the
product stays as it really is and only the scene around it changes. Without a photo it
won't run, because image models tend to redraw product details wrong.

API: https://developers.openai.com/api/docs/guides/image-generation (checked Nov 2026).
Recommended sizes: 1024x1024 (square feed) and 1024x1536 (portrait, for Stories/Reels).
Meta labels ads made with third-party AI image tools with "AI info".
"""

from __future__ import annotations

import base64
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .brief import BusinessBrief

DEFAULT_IMAGE_MODEL = "gpt-image-2.5-sunburst"  # OpenAI: most capable for generation and editing
DEFAULT_QUALITY = "medium"
SIZES = {"square": "1024x1024", "story": "1024x1536"}

# Smallest valid PNG (1x1), used by the offline mock.
_PLACEHOLDER_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class ImageClient(Protocol):
    def edit(self, *, model: str, images: list[Path], prompt: str, size: str, quality: str) -> bytes: ...


class OpenAIImageClient:
    def __init__(self, api_key: str | None = None, sdk_client: Any | None = None) -> None:
        if sdk_client is not None:
            self._client = sdk_client
            return
        try:
            import openai
        except ImportError as exc:
            raise RuntimeError("The 'openai' package is not installed. Run: pip install -r requirements.txt") from exc
        key = api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("The image agent needs OPENAI_API_KEY in your .env file.")
        self._client = openai.OpenAI(api_key=key)

    def edit(self, *, model: str, images: list[Path], prompt: str, size: str, quality: str) -> bytes:
        handles = [open(p, "rb") for p in images]
        try:
            result = self._client.images.edit(
                model=model, image=handles, prompt=prompt, size=size, quality=quality,
            )
        finally:
            for h in handles:
                h.close()
        return base64.b64decode(result.data[0].b64_json)


class MockImageClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def edit(self, *, model: str, images: list[Path], prompt: str, size: str, quality: str) -> bytes:
        with self._lock:
            self.calls.append({"model": model, "images": [str(p) for p in images], "prompt": prompt,
                               "size": size, "quality": quality})
        return _PLACEHOLDER_PNG


@dataclass
class AdImage:
    concept: str
    size_name: str
    size: str
    prompt: str
    filename: str
    data: bytes | None = field(default=None, repr=False)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if k != "data"}


_CONCEPT = re.compile(r"^#{2,4}\s*Concept\s*\d*\s*:?\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_CREATIVE = re.compile(r"^\s*\**Creative:?\**\s*:?\s*(.+)$", re.IGNORECASE | re.MULTILINE)


def creative_ideas(meta_text: str) -> list[tuple[str, str]]:
    """[(concept name, creative idea), ...] from the Meta Ads section."""
    ideas = []
    heads = list(_CONCEPT.finditer(meta_text or ""))
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(meta_text)
        block = meta_text[head.end():end]
        creative = _CREATIVE.search(block)
        ideas.append((head.group(1).strip("* "), creative.group(1).strip("* ") if creative else ""))
    return ideas


def build_prompt(brief: BusinessBrief, concept: str, creative: str, size_name: str) -> str:
    shape = ("a square 1:1 social media feed ad" if size_name == "square"
             else "a vertical 9:16-style ad for Instagram Stories and Reels")
    avoid = "; ".join(brief.avoid) if brief.avoid else "none"
    return (
        f"Create {shape} for {brief.business_name}, using the attached product photo(s).\n"
        f"Ad concept: {concept}.\nScene idea: {creative or 'a clean, premium lifestyle setting'}.\n"
        f"Brand voice: {brief.brand_voice or 'clean and premium'}.\n"
        "Keep the product EXACTLY as it appears in the photo: same shape, colours, logo, screen, "
        "text and proportions. Do not add, remove or redesign any part of the product. "
        "Change only the background, setting, lighting and props around it. "
        "Photorealistic. Leave clear space for ad text but do not write any words, prices, "
        "offers or logos into the image. "
        f"Things to avoid for this brand: {avoid}."
    )


def resolve_photos(brief: BusinessBrief, base_dir: Path | None = None) -> tuple[list[Path], list[str]]:
    """Find the brief's product photos. Relative paths are relative to ``base_dir`` (the brief's folder)."""
    found, missing = [], []
    for item in brief.product_images:
        path = Path(item)
        if not path.is_absolute() and base_dir is not None:
            path = base_dir / path
        (found if path.is_file() else missing).append(path if path.is_file() else item)  # type: ignore[arg-type]
    return found, [str(m) for m in missing]


def make_ad_images(
    client: ImageClient,
    brief: BusinessBrief,
    meta_text: str,
    *,
    count: int = 3,
    sizes: tuple[str, ...] = ("square",),
    model: str = DEFAULT_IMAGE_MODEL,
    quality: str = DEFAULT_QUALITY,
    base_dir: Path | None = None,
) -> tuple[list[AdImage], list[str]]:
    """Returns (images, warnings). Never raises for one bad image; it records the error."""
    warnings: list[str] = []
    photos, missing = resolve_photos(brief, base_dir)
    if missing:
        warnings.append("Product photo(s) not found: " + ", ".join(missing))
    if not photos:
        warnings.append("No product photo, so no ad images were made. Add `product_images:` with the "
                        "path to a real photo of the product in your brief.")
        return [], warnings
    ideas = creative_ideas(meta_text)[:count]
    if not ideas:
        warnings.append("No ad concepts found in the Meta Ads section, so no images were made.")
        return [], warnings

    results: list[AdImage] = []
    for i, (concept, creative) in enumerate(ideas, start=1):
        for size_name in sizes:
            slug = re.sub(r"[^a-z0-9]+", "-", concept.lower()).strip("-")[:40] or f"concept-{i}"
            img = AdImage(concept, size_name, SIZES[size_name], build_prompt(brief, concept, creative, size_name),
                          f"{i:02d}-{slug}-{size_name}.png")
            try:
                img.data = client.edit(model=model, images=photos, prompt=img.prompt,
                                       size=img.size, quality=quality)
            except Exception as exc:  # keep going with the other images
                img.error = f"{type(exc).__name__}: {exc}"
            results.append(img)
    return results, warnings
