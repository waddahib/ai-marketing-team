"""The business brief: everything the team needs to know about the business.

A brief is a small YAML or JSON file you fill in once per business or campaign.
See ``examples/`` for complete samples.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


class BriefError(ValueError):
    """Raised when a brief file is missing, unreadable or incomplete."""


@dataclass
class Product:
    name: str
    description: str = ""
    price: str = ""
    key_features: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Any, index: int) -> "Product":
        if isinstance(data, str):
            return cls(name=data)
        if not isinstance(data, dict) or not str(data.get("name", "")).strip():
            raise BriefError(f"products[{index}] needs at least a 'name'.")
        features = data.get("key_features") or []
        if isinstance(features, str):
            features = [features]
        return cls(
            name=str(data["name"]).strip(),
            description=str(data.get("description", "")).strip(),
            price=str(data.get("price", "")).strip(),
            key_features=[str(f).strip() for f in features if str(f).strip()],
        )


@dataclass
class Promotion:
    """A real, time-limited offer. Agents may only advertise what is written here."""

    offer: str
    starts: str = ""
    ends: str = ""
    terms: str = ""

    @classmethod
    def from_value(cls, data: Any) -> "Promotion | None":
        if data in (None, "", {}):
            return None
        if isinstance(data, str):
            return cls(offer=data.strip()) if data.strip() else None
        if isinstance(data, dict) and not any(str(v or "").strip() for v in data.values()):
            return None  # the blank template block
        if not isinstance(data, dict) or not str(data.get("offer", "") or "").strip():
            raise BriefError("'promotion' needs at least an 'offer', e.g. offer: \"Free shipping in Canada\".")
        return cls(
            offer=str(data["offer"]).strip(),
            starts=str(data.get("starts", "") or "").strip(),
            ends=str(data.get("ends", "") or "").strip(),
            terms=str(data.get("terms", "") or "").strip(),
        )

    def to_markdown(self) -> str:
        lines = [f"- Offer: {self.offer}"]
        if self.starts:
            lines.append(f"- Starts: {self.starts}")
        if self.ends:
            lines.append(f"- Ends: {self.ends}")
        if self.terms:
            lines.append(f"- Terms: {self.terms}")
        lines.append(
            "- Use this offer exactly as written, with these dates. Do not add any other "
            "discount, price cut, gift or deadline."
        )
        return "\n".join(lines)


REQUIRED_FIELDS = ("business_name", "what_you_sell", "target_customers")


@dataclass
class BusinessBrief:
    business_name: str
    what_you_sell: str
    target_customers: str
    products: list[Product] = field(default_factory=list)
    markets: list[str] = field(default_factory=list)
    sales_channels: list[str] = field(default_factory=list)
    brand_voice: str = ""
    languages: list[str] = field(default_factory=lambda: ["English"])
    competitors: list[str] = field(default_factory=list)
    goals: str = ""
    monthly_ad_budget: str = ""
    website: str = ""
    avoid: list[str] = field(default_factory=list)
    banned_words: list[str] = field(default_factory=list)
    promotion: Promotion | None = None
    product_images: list[str] = field(default_factory=list)  # real product photos for the image agent
    extra_notes: str = ""

    # ------------------------------------------------------------------ loading
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BusinessBrief":
        if not isinstance(data, dict):
            raise BriefError("The brief must be a mapping of field names to values.")

        missing = [f for f in REQUIRED_FIELDS if not str(data.get(f, "") or "").strip()]
        if missing:
            raise BriefError(
                "The brief is missing required field(s): " + ", ".join(missing)
            )

        def as_list(key: str, default: list[str] | None = None) -> list[str]:
            value = data.get(key)
            if value in (None, "", []):
                return list(default or [])
            if isinstance(value, str):
                return [v.strip() for v in value.split(",") if v.strip()]
            if isinstance(value, list):
                return [str(v).strip() for v in value if str(v).strip()]
            raise BriefError(f"'{key}' should be a list or a comma-separated string.")

        raw_products = data.get("products") or []
        if not isinstance(raw_products, list):
            raise BriefError("'products' should be a list.")

        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = sorted(set(data) - known)
        extra = str(data.get("extra_notes", "") or "").strip()
        if unknown:
            # Keep anything the user added rather than silently dropping it.
            additions = "\n".join(f"- {k}: {data[k]}" for k in unknown)
            extra = (extra + "\n" + additions).strip()

        return cls(
            business_name=str(data["business_name"]).strip(),
            what_you_sell=str(data["what_you_sell"]).strip(),
            target_customers=str(data["target_customers"]).strip(),
            products=[Product.from_dict(p, i) for i, p in enumerate(raw_products)],
            markets=as_list("markets"),
            sales_channels=[c.lower() for c in as_list("sales_channels")],
            brand_voice=str(data.get("brand_voice", "") or "").strip(),
            languages=as_list("languages", ["English"]),
            competitors=as_list("competitors"),
            goals=str(data.get("goals", "") or "").strip(),
            monthly_ad_budget=str(data.get("monthly_ad_budget", "") or "").strip(),
            website=str(data.get("website", "") or "").strip(),
            avoid=as_list("avoid"),
            banned_words=as_list("banned_words"),
            promotion=Promotion.from_value(data.get("promotion")),
            product_images=as_list("product_images"),
            extra_notes=extra,
        )

    # --------------------------------------------------------------- helpers
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def sells_on_amazon(self) -> bool:
        return any("amazon" in c for c in self.sales_channels)

    @property
    def slug(self) -> str:
        cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in self.business_name)
        return "-".join(part for part in cleaned.split("-") if part) or "business"

    def to_markdown(self) -> str:
        """Render the brief as a readable block that every agent receives."""
        lines = [
            f"# Business brief: {self.business_name}",
            f"**What we sell:** {self.what_you_sell}",
            f"**Target customers:** {self.target_customers}",
        ]
        optional = [
            ("Markets / regions", ", ".join(self.markets)),
            ("Sales channels", ", ".join(self.sales_channels)),
            ("Brand voice", self.brand_voice),
            ("Languages to write in", ", ".join(self.languages)),
            ("Known competitors", ", ".join(self.competitors)),
            ("Goals", self.goals),
            ("Monthly ad budget", self.monthly_ad_budget),
            ("Website", self.website),
            ("Avoid / do not say", "; ".join(self.avoid)),
            ("Banned words (never use)", ", ".join(self.banned_words)),
        ]
        lines += [f"**{label}:** {value}" for label, value in optional if value]

        if self.products:
            lines.append("\n## Products")
            for p in self.products:
                lines.append(f"### {p.name}")
                if p.description:
                    lines.append(p.description)
                if p.price:
                    lines.append(f"- Price: {p.price}")
                for feat in p.key_features:
                    lines.append(f"- {feat}")
        lines.append("\n## Current promotion")
        if self.promotion:
            lines.append(self.promotion.to_markdown())
        else:
            lines.append("None. Do not advertise any sale, discount, free shipping or deadline.")
        if self.extra_notes:
            lines.append("\n## Extra notes from the owner")
            lines.append(self.extra_notes)
        return "\n".join(lines)


def load_brief(path: str | Path) -> BusinessBrief:
    """Load a brief from a .yaml/.yml or .json file."""
    path = Path(path)
    if not path.is_file():
        raise BriefError(f"Brief file not found: {path}")
    text = path.read_text(encoding="utf-8")

    if path.suffix.lower() in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise BriefError(
                "Reading YAML needs PyYAML. Run: pip install pyyaml (or use a .json brief)."
            ) from exc
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise BriefError(f"Could not read YAML in {path}: {exc}") from exc
    elif path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BriefError(f"Could not read JSON in {path}: {exc}") from exc
    else:
        raise BriefError("Brief must be a .yaml, .yml or .json file.")

    return BusinessBrief.from_dict(data or {})


BRIEF_TEMPLATE = """\
# Business brief for the AI marketing team.
# Fill in the three REQUIRED fields; everything else is optional but helps a lot.

business_name: "My Business"                     # REQUIRED
what_you_sell: "Describe your products or service in one or two sentences"   # REQUIRED
target_customers: "Who buys from you? Age, location, interests, problems"   # REQUIRED

products:
  - name: "Product one"
    description: "What it is and why people want it"
    price: "$29.99"
    key_features:
      - "Feature or benefit"
      - "Another feature"

markets: ["Canada"]                 # countries or cities you sell to
sales_channels: ["amazon", "instagram", "tiktok", "website"]
brand_voice: "Friendly, confident, premium"
languages: ["English"]              # e.g. ["English", "Arabic"]
competitors: []                     # brand names you compete with, if you know them
goals: "What should marketing achieve? e.g. first 100 sales in 60 days"
monthly_ad_budget: "$300 CAD"
website: ""
avoid:                              # claims or topics the team must not use
  - "Medical or health claims"
banned_words: []                    # exact words to block, checked automatically, e.g. ["cheap", "dupe"]
product_images: []                  # paths to real product photos, used by the image agent (--images)
promotion:                          # a real deal you are running; delete this block if none
  offer: ""                         # e.g. "Free shipping on all orders in Canada"
  starts: ""                        # e.g. "December 1, 2026"
  ends: ""                          # e.g. "December 10, 2026 at 11:59 PM ET"
  terms: ""                         # e.g. "No minimum order"
extra_notes: ""
"""
