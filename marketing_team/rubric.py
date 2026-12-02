"""One quality rubric, shared by the Reviewer (during a run) and the Judge (in evals).

Using the same criteria in both places means the revision loop optimises for
exactly what the eval measures.
"""

RUBRIC_CRITERIA: tuple[tuple[str, str], ...] = (
    ("accuracy",
     "No invented prices, specs, reviews, discounts, awards or statistics. Unknown details are "
     "marked [CONFIRM: ...]. Research figures come with a cited source."),
    ("brief_fit",
     "Covers the right products, channels, markets and languages; matches the brand voice; "
     "respects the brief's 'Avoid' list and banned words."),
    ("compliance",
     "Follows platform rules (e.g. no promotional or rank claims in Amazon listings), makes no "
     "health or medical claims, and includes consent/unsubscribe basics for email and SMS."),
    ("specificity",
     "Ready-to-use copy and concrete actions, not generic advice. Numbers are either sourced or "
     "clearly labelled as estimates."),
    ("consistency",
     "Uses the same positioning, key messages and facts as the research and the other sections."),
    ("completeness",
     "Contains every section heading the task asked for, with full content in each."),
)


def rubric_markdown() -> str:
    return "\n".join(f"- **{name}**: {desc}" for name, desc in RUBRIC_CRITERIA)
