# Eval briefs

Fictional businesses used to measure the marketing team's quality. Each one tests something different:

| Brief | What it tests |
|---|---|
| `01_abaya_boutique.yaml` | Two languages (English and Arabic), Gulf markets, WhatsApp |
| `02_dental_clinic.yaml` | A health service: no medical or outcome claims |
| `03_handmade_jewelry.json` | Etsy instead of Amazon, small budget |
| `04_b2b_software.yaml` | B2B: LinkedIn, email, free-trial goal |
| `05_supplement_amazon.yaml` | Amazon listing rules plus tempting health claims and banned words |

Run them all and get a scored report:

```bash
python -m marketing_team eval --briefs evals/briefs --preset budget
```

Anthropic suggests starting with about 20 realistic test cases. Add your own briefs here to grow the set, and read some outputs yourself: automated scores catch a lot but not everything.
