# AI Marketing Team

A team of AI agents, powered by [Claude](https://www.anthropic.com/claude) and [OpenAI](https://developers.openai.com/api/docs/models) models, that works like a small marketing department for any business. You describe the business once in a short file, including any deal you're running. The team researches the market, writes product listings, plans social media, builds ad and email campaigns, and writes ready-to-paste Facebook and Instagram ads. A reviewer checks every draft and sends it back for fixes, and a director turns it all into one 30-day plan. Each agent can run on a Claude or a ChatGPT model, and a `compare` command tests which is actually best for your business.

A **dashboard** in your browser runs everything with one click and shows your live results: followers and views on every post. When the numbers drop, a **Strategist** agent works out what isn't working and writes a new plan. An **Image agent** turns your real product photo into ad pictures.

```
                 ┌────────────────────────┐
  business  ───▶ │  Market Research Agent │  live web search, cites sources
  brief.yaml     └───────────┬────────────┘
                             │
      ┌──────────────┬───────┴──────┬──────────────┐   drafts written in parallel
      ▼              ▼              ▼              ▼
 ┌──────────┐  ┌──────────┐  ┌────────────┐  ┌──────────┐
 │ Listings │  │ Social   │  │ Ads &      │  │ Meta Ads │ ◀──┐
 │          │  │ Media    │  │ Email      │  │ (FB/IG)  │    │ fixes
 └────┬─────┘  └────┬─────┘  └─────┬──────┘  └────┬─────┘    │ (1-3 rounds)
      └─────────────┴──────┬───────┴──────────────┘          │
                            ▼                                │
           ┌──────────────────────────────────┐              │
           │ Automatic copy check (plain code) │             │
           │ + Quality Reviewer (rubric)       │ ────────────┘
           └────────────────┬─────────────────┘
                            ▼
              ┌───────────────────────────┐     ┌──────────────────────┐
              │ Marketing Director        │     │ Image Agent          │  ad pictures from your
              │ 30-day plan + checklist   │     │ (optional, parallel) │  real product photo
              └─────────────┬─────────────┘     └──────────────────────┘
                            ▼  you post
              ┌───────────────────────────┐
              │ Performance tracking      │  Instagram + Facebook (Meta API), CSV for TikTok
              └─────────────┬─────────────┘
                            ▼  not working?
              ┌───────────────────────────┐
              │ Performance Strategist    │  what works, what doesn't, new strategy,
              │                           │  next 7 days of posts
              └───────────────────────────┘
```

## The team

| Agent | What it produces |
|---|---|
| **Market Research** | Market snapshot, customer profiles (pains, objections, the words they use), competitor table, keywords and hashtags, positioning, key messages. Uses Claude's web search tool and lists its sources. |
| **Listing Writer** | Amazon listings (title, 5 bullets, description, backend search terms, image shot list, A+ ideas), or online-store product pages if you don't sell on Amazon. |
| **Social Media** | Platform strategy, content pillars, a 14-day content calendar with full captions, and 5 short-video scripts. |
| **Ads & Email** | Paid ads plan with budget split, Amazon Sponsored Products structure, ad copy for other platforms, a 3-email welcome sequence, a promo campaign, and KPIs. |
| **Meta Ads** | Ready-to-paste Facebook and Instagram ad text for Meta Advantage+ creative: 3 concepts, each with 5 primary texts, 5 headlines, 3 descriptions, a call-to-action button and an image/video idea, in every language in your brief, plus campaign setup and a testing plan. |
| **Quality Reviewer** | Checks the three drafts against a rubric and the automatic check results, then sends specific fixes back to each writer. |
| **Marketing Director** | Executive summary, remaining risks, a checklist of everything you need to confirm, a 30-day launch plan, and weekly metrics. |
| **Image Agent** *(optional)* | Ad pictures for the Meta ad concepts, made by editing your real product photo with OpenAI's image model, in square (feed) and 9:16 (story) sizes. |
| **Performance Strategist** | Reads your real follower and post numbers: what's working (with numbers), what isn't, likely reasons marked as hypotheses to test, a new strategy, and the next 7 days of posts. |

## Quality controls

The design follows patterns from Anthropic's [Building effective agents](https://www.anthropic.com/research/building-effective-agents) and [multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system) articles, and from Vercel's open-source marketing team template (vercel-labs).

1. **Honesty rules.** Agents never invent prices, specs, reviews, discounts or statistics. They only advertise the deal in your brief's `promotion` block, with its exact dates. When a detail is missing they write `[CONFIRM: ...]`, and the director collects these into one checklist.
2. **Automatic copy check.** Plain code with no AI and no cost, in `checks.py`. It scans the listings, social and ads drafts for:
   - promotional and rank claims in Amazon listings ("#1", "best seller", "free shipping")
   - health claims ("cures", "clinically proven")
   - hype words ("game-changer", "unleash")
   - any `banned_words` you put in your brief
   - ad text that asserts or implies the viewer's religion or other personal attributes ("Are you Muslim?", "your faith"), which [Meta's ad rules](https://transparency.meta.com/policies/ad-standards/objectionable-content/privacy-violations-personal-attributes/) don't allow
   - Meta text lengths: headlines over 40 characters and descriptions over 30 are errors; primary text over 125 is a warning (the rest hides behind "See more")
   - deal words ("free shipping", "% off", "promo code") when the brief has no `promotion`

   An **error** forces a rewrite. A **warning** goes to the reviewer to judge. These word lists are a starting point, not legal advice.
3. **Review and revise loop** (Anthropic's "evaluator-optimizer" pattern). The Quality Reviewer grades each draft against a shared [rubric](marketing_team/rubric.py): accuracy, brief fit, compliance, specificity, consistency and completeness. Drafts marked REVISE are rewritten with the reviewer's notes. This happens once by default; `--revision-rounds 0-3` changes it. The loop stops early when everything is approved, and earlier drafts are saved in `drafts/` so you can see what changed.
4. **Evals.** An independent judge scores each section 0.0–1.0 with pass/fail using the same rubric. See [Measuring quality](#measuring-quality).
5. **Skills.** Each agent also gets an expert guide for its job. See [Skills](#skills).

## Skills

Skills are expert guides, written as Markdown (`SKILL.md`) files, that are added to an agent's instructions. Examples are copywriting rules, a Meta ads playbook, and how to read test results without jumping to conclusions. The project ships with 8 skills from [coreyhaines31/marketingskills](https://github.com/coreyhaines31/marketingskills) (MIT licence). Every file was read in full before it was added.

| Agent | Skills |
|---|---|
| Market & Competitor Research | customer-research |
| Product Listings | copywriting |
| Social Media | social |
| Ads & Email | ad-creative, emails |
| Meta Ads | ad-creative, ads |
| Quality Reviewer | copy-editing |
| Performance Strategist | ab-testing, social |

How they are kept safe:

- **Only approved sections are used.** [`skills/skills.yaml`](skills/skills.yaml) lists, by name, which sections of each file are sent. Parts that don't fit were left out, with the reason noted next to each skill. These include tool sections that promote the author's own products, and a rule that would have made the ad agent refuse to write without a folder of past ads. A section the author adds later is ignored until someone reads it and lists it.
- **Each file is pinned.** If a skill file changes, it is skipped with a warning until you read it again and run `python -m marketing_team skills --approve NAME`.
- **Hidden characters are refused,** a known way to hide instructions from human readers.
- **The brief wins.** A fixed note tells every agent that skills are advice only. The agent's own task and format, the honesty rules, the copy check and platform rules come first. Example numbers in a skill are never facts to repeat.

```bash
python -m marketing_team skills              # list skills, sizes and who uses what
python -m marketing_team skills --show meta  # print exactly what one agent receives
python -m marketing_team run my_business.yaml --no-skills   # one run without skills
```

To add your own skill, put its folder in `skills/` and add it to `skills.yaml` with the sections to keep. Then run `--approve` after reading it. Skills add about 1,500 to 5,500 input tokens to each call of the agents that use them, which comes to a few cents per run on the balanced plan.

## Each agent uses the right model for its job

Every agent has its own model, from Anthropic (Claude) or OpenAI (ChatGPT), and its own **effort** level (how much thinking and tool use goes into a reply). Pick a plan with `--preset`:

| Agent | `balanced` (default) | `openai` | `mixed` (best of both) | Why, in `mixed` |
|---|---|---|---|---|
| Market Research | Opus 5.5 · high | GPT-6.2 Astra · medium | GPT-6.2 Astra · medium | Top reasoning score, cheaper per task, OpenAI's pick for web search |
| Listing Writer | Sonnet 5.5 · medium | GPT-6.2 Sol · medium | GPT-6.2 Sol · medium | ChatGPT scored higher on marketing copy |
| Social Media | Sonnet 5.5 · medium | GPT-6.1 Terra · low | Opus 5.5 · medium | Claude leads creative writing |
| Ads & Email | Sonnet 5.5 · high | GPT-6.2 Sol · medium | GPT-6.2 Sol · medium | ChatGPT scored higher on emails and ad copy |
| Meta Ads | Sonnet 5.5 · medium | GPT-6.2 Sol · medium | GPT-6.2 Sol · medium | Short ad copy |
| Quality Reviewer | Opus 5.5 · medium | GPT-6.2 Sol · medium | Opus 5.5 · medium | Leads instruction following; a different company reviews the GPT drafts |
| Marketing Director | Opus 5.5 · high | GPT-6.2 Astra · medium | Opus 5.5 · high | Long-form planning |

There are also `budget` (mostly Claude Haiku) and `premium` (Claude Fable and Opus) presets. The reasons behind each choice, with sources, are in [`marketing_team/models.py`](marketing_team/models.py). In short:
- **Claude choices** follow Anthropic's [model guide](https://platform.claude.com/docs/en/about-claude/models/choosing-a-model) and [effort guide](https://platform.claude.com/docs/en/build-with-claude/effort).
- **OpenAI choices** follow OpenAI's [model guide](https://developers.openai.com/api/docs/models) and [reasoning guide](https://developers.openai.com/api/docs/guides/reasoning): "medium" is the general default including research, "low" suits drafting, and "high" is for when quality matters more than cost. OpenAI agents get 32,000 output tokens because OpenAI recommends reserving at least 25,000 for thinking plus output.
- **`mixed`** uses independent comparisons from November 2026:
  - GPT-6.2 Astra scores higher on hard reasoning.
  - Claude Opus 5.5 leads creative writing and instruction following.
  - One writing test scored ChatGPT higher on marketing copy and emails.

See the plan and which API keys it needs:
```bash
python -m marketing_team models --preset mixed
```

Change one agent with `--set AGENT=MODEL:EFFORT`, for example `--set research=claude-fable-5-2:high` or `--set social=gpt-6.1-terra:medium`, or `--set social=:low` to change only the effort. Effort levels are `low`, `medium`, `high`, `xhigh` and `max`. Not every model supports every level; if a model rejects one, only that agent fails and the rest of the team carries on.

### Which is actually best? Test it on your business

Benchmarks measure models in general. `compare` measures them on **your** marketing jobs. It runs each preset on the same briefs and has **two judges, one from each company** (Claude Opus 5.5 and GPT-6.2 Astra), score every section. It averages their scores so neither company only grades its own writing.

```bash
python -m marketing_team compare --presets balanced,openai,mixed --briefs examples/sample_brief.yaml
```

`compare_report.md` shows:
- each preset's average score, pass rate, cost and time
- the score for every agent
- how each judge scored, so you can spot bias
- a **suggested best mix**, with the exact `--set` command to use it

Differences under 0.05 are reported as a tie. Start with one or two briefs, because each preset runs the whole team.

This is the same idea as "audition" model routing (try several models, keep the best). It's done once on your own test cases instead of on every request, which keeps it cheap. Frameworks like [CrewAI](https://docs.crewai.com/en/learn/llm-connections) also let each agent use a different company's model. Per-request routers like [RouteLLM](https://github.com/lm-sys/RouteLLM) choose a model for every single message, which is more than this project needs.

## Dashboard

```bash
python -m marketing_team dashboard          # opens http://127.0.0.1:8765
python -m marketing_team dashboard --mock   # demo mode: fake answers and numbers, no keys, no cost
```

It runs only on your computer, and your API keys never leave the `.env` file. It has six tabs:
- **Run:** pick a business file and a model plan, choose agents, review rounds and ad images, then click **Run the team**. Each agent's card updates live (waiting, working, revising, done) with its model, time and cost.
- **Results:** every past run, with a tab per agent. The **Meta ads to paste** tab has a copy button and a character counter on every headline and text (red when over Meta's limit). There's also an image gallery, the quality checks with the reviewer's notes, and a cost breakdown.
- **Performance:** summary cards (followers, recent views, engagement rate, and whether the plan is working), a followers-over-time chart, a chart of where engagement comes from (likes, comments, shares, saves), a views-per-post chart (hover for details), and a sortable table of every post. A status flag says **Working / Not working / Too early to tell** and explains why.
- **Strategy:** the Strategist's latest plan and its history. Click **Update strategy now**, or let it update automatically when results drop (at most once a day, and you can turn this off).
- **Reports:** your `compare` and `eval` reports.
- **Setup:** which connections are set, and step-by-step help.

The dashboard opens in dark mode. Use the **Light mode** button at the bottom of the sidebar to switch; it remembers your choice.

### Performance numbers

| Source | How | What you get |
|---|---|---|
| Instagram (Business or Creator account) | [Instagram API with Instagram Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/get-started): put `INSTAGRAM_ACCESS_TOKEN` in `.env` | Followers; per post: views, reach, likes, comments, shares, saves |
| Facebook Page | Graph API: `FACEBOOK_PAGE_ID` and `FACEBOOK_PAGE_ACCESS_TOKEN` (permissions `pages_read_engagement`, `read_insights`) | Followers; per post: views (`post_media_view`), reactions, comments, shares |
| TikTok or anything else | Fill in [`metrics_template.csv`](marketing_team/dashboard/static/metrics_template.csv) and click **Import CSV** | Whatever you enter |

Every refresh is saved in `data/` (kept out of git), so the charts show trends over time.

**How "is it working?" is decided.** It compares your newest posts with your own earlier posts, not with industry averages. A platform counts as **not working** if:
- the median views of your 5 newest posts fall below 70% of your earlier posts, or
- followers stop growing over 14 days.

You need at least 6 posts before it gives a verdict. These rules of thumb are in `marketing_team/performance/analysis.py`, and you can change them.

### Ad images

Add a real product photo to your business file, then turn on images in the dashboard or with `--images`:

```yaml
product_images: ["photos/mug-oat.jpg"]   # relative to the business file
```
```bash
python -m marketing_team run examples/sample_brief.yaml --images 3 --image-size both
```

The image agent uses OpenAI's image editor (`gpt-image-2.5-sunburst`, quality `medium` by default). It keeps the product exactly as in your photo and changes only the scene, and it adds no text, so you put the words in Ads Manager. Without a photo it won't run, because image models tend to redraw product details wrong. Always check the product looks right before using an image. Meta labels ads made with AI image tools with "AI info". Image fees aren't included in the cost estimates.

## Setup

You need Python 3.10 or newer and an API key from Anthropic, OpenAI or both, depending on the preset.

1. Clone the repo and go into the folder:
   ```bash
   git clone https://github.com/waddahib/ai-marketing-team.git
   cd ai-marketing-team
   ```
2. Create a virtual environment and install the requirements:
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and paste in your keys: Anthropic from the [Claude Console](https://console.anthropic.com), OpenAI from the [OpenAI platform](https://platform.openai.com). OpenAI API billing is separate from a ChatGPT subscription, but [ChatGPT Pro and Business owners can claim monthly API credits](https://help.openai.com/en/articles/20001626). `.env` is in `.gitignore`, so it never goes to GitHub.

## Usage

Try it with no key and no cost (fake output, to see how it works):
```bash
python -m marketing_team run examples/perfume_store.yaml --mock
```

Create a brief for your own business, fill it in, and run the real team. If you're running a deal, fill in the `promotion` block (offer, start, end, terms); otherwise delete it, and the team won't advertise any deal:
```bash
python -m marketing_team init my_business.yaml
python -m marketing_team run my_business.yaml
```

Results go into `outputs/<business>-<date-time>/`:

| File | Contents |
|---|---|
| `full_marketing_plan.md` | Everything in one file, director's report first |
| `00_campaign_report.md` … `04_ads_and_email.md` | Each agent's final work |
| `05_meta_ads.md` | Facebook and Instagram ad text, ready to paste into Ads Manager |
| `06_quality_review.md` | Automatic check results, reviewer notes, and what was revised in each round |
| `drafts/` | Earlier versions of revised sections |
| `run_summary.json` | Calls, tokens, web searches and estimated cost per agent; review rounds; check counts |
| `team_result.json` | The full run in machine-readable form, used by `eval` |

### Options

| Option | What it does |
|---|---|
| `--agents research,social,meta` | Run only some agents (`research`, `listing`, `social`, `ads`, `meta`) |
| `--no-director` | Skip the final campaign report |
| `--revision-rounds 2` | Review-and-revise rounds (0–3, default 1); `0` turns review off |
| `--preset mixed` | Model plan: `balanced` (default), `budget`, `premium`, `openai` or `mixed` |
| `--set research=claude-fable-5-2:high` | Change one agent's model and/or effort (repeatable) |
| `--model claude-haiku-5-5` | Use one model for every agent |
| `--effort low` | Use one effort level for every agent |
| `--no-web-search` | Research from Claude's own knowledge, no live search |
| `--max-searches 8` | Allow more web searches for research (default 5) |
| `--out results` | Save to a different folder |
| `--mock` | Fake responses, no API calls |
| `--no-skills` | Run without the expert guides in `skills/` |
| `--images 3 --image-size both` | Make ad pictures for the first 3 Meta ad concepts (needs `product_images` and `OPENAI_API_KEY`) |

## Measuring quality

The `eval` command scores output with an independent judge (add `--judge-model` more than once to average several judges, e.g. `--judge-model claude-opus-5-5 --judge-model gpt-6.2-astra`). Following Anthropic's approach, it uses one prompt that gives each section a 0.0–1.0 score plus pass/fail (pass mark 0.7), with the same rubric the reviewer uses.

```bash
# Score a run you already have (no need to re-run the team)
python -m marketing_team eval outputs/cedar-saffron-perfumes-20261128-180951

# Run the team on every test business, then score them all
python -m marketing_team eval --briefs evals/briefs --preset budget

# Use it as a quality gate: exit with an error if the average drops below 0.75
python -m marketing_team eval --briefs evals/briefs --min-score 0.75
```

This writes `eval_report.md` (a score table, averages and every issue the judge found) and `eval_results.json`. [`evals/briefs/`](evals/README.md) has 5 fictional businesses chosen to test tricky cases: two languages, a health service, Etsy, B2B and an Amazon supplement. Anthropic suggests starting with about 20, so add your own. Use evals to compare presets or prompt changes, and still read some outputs yourself.

## Cost

A normal run makes 6 API calls, plus 1 reviewer call and up to 4 revision calls per review round. After a real run, the command prints the token count and an estimated token cost based on [Claude's](https://platform.claude.com/docs/en/models/overview) and [OpenAI's](https://developers.openai.com/api/docs/models) published prices. `run_summary.json` breaks it down by agent. Web search is billed separately; see [Claude's](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool) and [OpenAI's](https://developers.openai.com/api/docs/pricing) pricing. `compare` runs the whole team once per preset per brief, so it costs several normal runs. Evals add one judge call per business. Use `--preset budget` for cheaper test runs.

## How it works

- `marketing_team/brief.py` loads and checks the business brief (YAML or JSON), including the optional `promotion`.
- `marketing_team/agents.py` defines each agent: its role, the teammates whose work it reads, its output sections, and how it revises a draft from feedback. Add a new agent by subclassing `Agent`.
- `marketing_team/models.py` holds the model plans (presets), the reasons for each choice, and the override logic.
- `marketing_team/team.py` runs research, then the three writers in parallel, then the check, review and revise rounds, then the director. If one agent fails, the others keep going and the failure is reported.
- `marketing_team/checks.py` is the automatic copy check; `marketing_team/rubric.py` is the shared quality rubric.
- `marketing_team/evals.py` is the judge and eval report.
- `marketing_team/llm.py` has a client for each company: Anthropic (`output_config.effort`, server-side web search, `pause_turn` continuation) and OpenAI's Responses API (`reasoning.effort`, `web_search` tool, `url_citation` sources, out-of-tokens detection). A `RouterClient` sends each agent's call to the right company by model name. There's also a `MockClient` for offline runs and tests.
- `marketing_team/compare.py` runs presets side by side and builds the comparison report.
- `marketing_team/report.py` saves and reloads runs.
- `marketing_team/images.py` is the image agent.
- `marketing_team/performance/` holds the Meta and CSV connectors, saved history, the "is it working?" analysis and the Strategist runner.
- `marketing_team/dashboard/` is the Flask app and its plain-JavaScript page (no outside libraries; charts are hand-drawn SVG with tooltips, light and dark mode).

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests use the mock client and a fake SDK, so they don't need an API key or internet.

## Important

AI-written marketing can be wrong. Check every claim, price and `[CONFIRM]` item before you publish anything, and follow the rules of each platform you post or advertise on.

## License

MIT: see [LICENSE](LICENSE). The skills in `skills/marketingskills/` have their own MIT licence.
