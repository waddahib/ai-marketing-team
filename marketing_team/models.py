"""Which model (Claude or ChatGPT) and effort level each agent uses.

Sources (checked Nov 2026):
- Anthropic: https://platform.claude.com/docs/en/about-claude/models/choosing-a-model
             https://platform.claude.com/docs/en/build-with-claude/effort
- OpenAI:    https://developers.openai.com/api/docs/models
             https://developers.openai.com/api/docs/guides/reasoning
- Independent comparisons: Artificial Analysis Intelligence Index (GPT-6.2 Astra 62.1 vs
  Claude Opus 5.5 59.1, and cheaper per task), LMArena Creative Writing (Claude Opus 5.5
  ahead of GPT-6 Astra by ~68 points), LMArena Instruction Following (Claude Opus 5.5
  ahead of GPT-6.1 Sol), and a First Page Sage writing test where ChatGPT scored higher on
  marketing copy and emails while Claude scored higher on blog posts and essays.

Claude presets (balanced / budget / premium):
* Research and the Director need the most judgment, so Opus 5.5 at "high": a frontier
  model at the top, cheaper models doing the bulk writing.
* Listings, social posts and Meta ad text are content creation, which Sonnet 5.5 is built
  for; "medium" balances quality with speed and cost.
* Ads & email includes budget planning and test logic, so Sonnet 5.5 at "high".
* The Quality Reviewer needs judgment but writes little: Opus 5.5 at its default "medium".

OpenAI preset (all ChatGPT models). OpenAI's own guidance: Astra for the hardest work,
Sol as the everyday model, Terra for natural writing; effort "medium" is the general
default (including research), "low" suits drafting, "high" only where quality matters
more than cost. OpenAI suggests reserving at least 25,000 output tokens because thinking
counts toward the limit, so every OpenAI agent gets 32,000.

Mixed preset (best of both, from the comparisons above):
* Research -> GPT-6.2 Astra @ medium: highest reasoning score, cheaper per task, and
  OpenAI's recommended model for web search.
* Listings, Ads & Email, Meta ads -> GPT-6.2 Sol @ medium: ChatGPT scored higher on
  marketing copy and emails.
* Social media -> Claude Opus 5.5 @ medium: Claude leads creative writing.
* Reviewer -> Claude Opus 5.5 @ medium: leads instruction following, and a different
  company's model reviews the GPT-written drafts (less "grading its own homework").
* Director -> Claude Opus 5.5 @ high: long-form planning and knowledge work.
* Strategist -> GPT-6.2 Astra @ medium: reads numbers and reasons about causes, where
  Astra has the higher reasoning score.

The Strategist (performance review) uses Opus 5.5 @ high in the Claude presets: it reasons
over real numbers and changes the plan, which is judgment-heavy work.

These are evidence-based starting points, not final answers: benchmarks don't test your
exact job. Run `python -m marketing_team compare` on your own briefs to see which preset
actually scores best for you.

Effort values: low, medium, high, xhigh, max. Not every model supports xhigh or max; if a
model rejects a level, that agent reports the API error and the rest of the team keeps going.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")

OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-5-5"
HAIKU = "claude-haiku-5-5"
FABLE = "claude-fable-5-2"

ASTRA = "gpt-6.2-astra"   # OpenAI flagship
SOL = "gpt-6.2-sol"       # OpenAI everyday model
TERRA = "gpt-6.1-terra"   # OpenAI middle tier, noted for natural writing
LUNA = "gpt-6-luna"       # OpenAI cheapest
OPENAI_TOKENS = 32000     # OpenAI: reserve 25k+ for thinking plus output


@dataclass(frozen=True)
class ModelChoice:
    model: str
    effort: str
    # Hard cap on output tokens. Thinking counts toward it, so it is set well
    # above the length of the written answer.
    max_tokens: int = 16000

    def __post_init__(self) -> None:
        if self.effort not in EFFORT_LEVELS:
            raise ValueError(
                f"Unknown effort '{self.effort}'. Choose from: {', '.join(EFFORT_LEVELS)}"
            )

    def label(self) -> str:
        return f"{self.model} @ {self.effort}"


PRESETS: dict[str, dict[str, ModelChoice]] = {
    # Recommended: strong where judgment matters, efficient for writing.
    "balanced": {
        "research": ModelChoice(OPUS, "high", 32000),
        "listing": ModelChoice(SONNET, "medium"),
        "social": ModelChoice(SONNET, "medium"),
        "ads": ModelChoice(SONNET, "high"),
        "meta": ModelChoice(SONNET, "medium"),
        "reviewer": ModelChoice(OPUS, "medium"),
        "director": ModelChoice(OPUS, "high", 32000),
        "strategist": ModelChoice(OPUS, "high", 32000),
    },
    # Cheapest: Haiku does the writing; Sonnet researches and reviews.
    "budget": {
        "research": ModelChoice(SONNET, "medium", 24000),
        "listing": ModelChoice(HAIKU, "medium"),
        "social": ModelChoice(HAIKU, "medium"),
        "ads": ModelChoice(HAIKU, "medium"),
        "meta": ModelChoice(HAIKU, "medium"),
        "reviewer": ModelChoice(SONNET, "medium"),
        "director": ModelChoice(SONNET, "medium", 24000),
        "strategist": ModelChoice(SONNET, "medium", 24000),
    },
    # Best quality, highest cost: Fable for deep research and the final review.
    "premium": {
        "research": ModelChoice(FABLE, "high", 32000),
        "listing": ModelChoice(OPUS, "high", 24000),
        "social": ModelChoice(OPUS, "high", 24000),
        "ads": ModelChoice(OPUS, "high", 24000),
        "meta": ModelChoice(OPUS, "high", 24000),
        "reviewer": ModelChoice(OPUS, "high", 24000),
        "director": ModelChoice(FABLE, "high", 32000),
        "strategist": ModelChoice(FABLE, "high", 32000),
    },
    # All ChatGPT models, effort set by OpenAI's guidance. Needs OPENAI_API_KEY.
    "openai": {
        "research": ModelChoice(ASTRA, "medium", OPENAI_TOKENS),
        "listing": ModelChoice(SOL, "medium", OPENAI_TOKENS),
        "social": ModelChoice(TERRA, "low", OPENAI_TOKENS),
        "ads": ModelChoice(SOL, "medium", OPENAI_TOKENS),
        "meta": ModelChoice(SOL, "medium", OPENAI_TOKENS),
        "reviewer": ModelChoice(SOL, "medium", OPENAI_TOKENS),
        "director": ModelChoice(ASTRA, "medium", OPENAI_TOKENS),
        "strategist": ModelChoice(ASTRA, "medium", OPENAI_TOKENS),
    },
    # Best of both, by job. Needs both ANTHROPIC_API_KEY and OPENAI_API_KEY.
    "mixed": {
        "research": ModelChoice(ASTRA, "medium", OPENAI_TOKENS),
        "listing": ModelChoice(SOL, "medium", OPENAI_TOKENS),
        "social": ModelChoice(OPUS, "medium", 24000),
        "ads": ModelChoice(SOL, "medium", OPENAI_TOKENS),
        "meta": ModelChoice(SOL, "medium", OPENAI_TOKENS),
        "reviewer": ModelChoice(OPUS, "medium"),
        "director": ModelChoice(OPUS, "high", 32000),
        "strategist": ModelChoice(ASTRA, "medium", OPENAI_TOKENS),
    },
}

DEFAULT_PRESET = "balanced"

DEFAULT_JUDGE = ModelChoice(OPUS, "medium")
# compare uses one judge from each company and averages them, so neither company's
# model is the only one grading its own writing.
COMPARE_JUDGES = (ModelChoice(OPUS, "medium"), ModelChoice(ASTRA, "medium", OPENAI_TOKENS))


def resolve_choices(
    preset: str = DEFAULT_PRESET,
    *,
    model: str | None = None,
    effort: str | None = None,
    overrides: dict[str, ModelChoice | tuple[str | None, str | None]] | None = None,
) -> dict[str, ModelChoice]:
    """Start from a preset, then apply a global model/effort, then per-agent overrides.

    ``overrides`` maps agent key -> ModelChoice, or (model, effort) where either
    part may be None to keep the preset's value.
    """
    if preset not in PRESETS:
        raise ValueError(f"Unknown preset '{preset}'. Choose from: {', '.join(PRESETS)}")
    choices = dict(PRESETS[preset])

    for key, choice in choices.items():
        if model:
            choice = replace(choice, model=model)
        if effort:
            choice = replace(choice, effort=effort)
        choices[key] = choice

    for key, value in (overrides or {}).items():
        if key not in choices:
            raise ValueError(f"Unknown agent '{key}'. Choose from: {', '.join(choices)}")
        if isinstance(value, ModelChoice):
            choices[key] = value
        else:
            m, e = value
            choices[key] = replace(
                choices[key], model=m or choices[key].model, effort=e or choices[key].effort
            )
    return {key: fit_tokens(choice) for key, choice in choices.items()}


def fit_tokens(choice: ModelChoice) -> ModelChoice:
    """Check the model name, and give OpenAI models the 25k+ output room OpenAI recommends."""
    from .llm import provider_for  # raises ValueError for unknown model names

    if provider_for(choice.model) == "openai" and choice.max_tokens < OPENAI_TOKENS:
        return replace(choice, max_tokens=OPENAI_TOKENS)
    return choice


def judge_choice(model: str, effort: str = "medium") -> ModelChoice:
    return fit_tokens(ModelChoice(model, effort))


def parse_override(text: str) -> tuple[str, tuple[str | None, str | None]]:
    """Parse 'agent=model[:effort]' or 'agent=:effort' from the command line."""
    if "=" not in text:
        raise ValueError("Use the form agent=model:effort, e.g. research=claude-fable-5-2:high")
    agent, _, rest = text.partition("=")
    model, _, effort = rest.partition(":")
    agent, model, effort = agent.strip().lower(), model.strip(), effort.strip().lower()
    if not model and not effort:
        raise ValueError(f"No model or effort given in '{text}'.")
    if effort and effort not in EFFORT_LEVELS:
        raise ValueError(f"Unknown effort '{effort}'. Choose from: {', '.join(EFFORT_LEVELS)}")
    return agent, (model or None, effort or None)
