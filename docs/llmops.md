# LLMOps - optional shift-summary module (design)

Status: **design + local deterministic fallback**. `python/shift_summary.py` builds the fact pack, the prompt, a
template summary and the grounding guardrail. No LLM API client ships in this repo.

## Pattern: facts first, words second

```mermaid
flowchart LR
    G["Gold tables"] --> FP["build_shift_facts: JSON fact pack (OEE, A/P/Q, top loss, worst line, failures)"]
    FP --> PR["build_prompt: system rules + fact pack"]
    PR --> LLM["Approved LLM endpoint (private networking)"]
    LLM --> GR{"numbers_grounded?"}
    GR -- "yes" --> OUT["Summary to Teams / report tooltip"]
    GR -- "no" --> TPL["template_summary (deterministic)"] --> OUT
    OUT --> LOG["Log: prompt, fact pack, output, guardrail result"]
```

## Design decisions

| Decision | Reason |
|---|---|
| The LLM never queries data | All numbers are computed by governed code; the model only verbalises |
| Numeric grounding check | Every number in the output must exist in the fact pack, else fallback - catches hallucinated KPIs (tested in `test_shift_summary.py`) |
| Template fallback | Summaries always arrive at shift change, even if the endpoint is down |
| No operator free text in context | Removes prompt-injection surface and personal data |
| Endpoint choice | Any approved, regionally hosted model with private networking and no training on prompts; model + version pinned |

## Evaluation

| Metric | Method | Gate |
|---|---|---|
| Grounding rate | % outputs passing `numbers_grounded` | >= 98% before go-live |
| Faithfulness | Weekly sample of 20 summaries reviewed by supervisors (1-5 rubric: correct, complete, actionable) | Mean >= 4 |
| Latency | p95 end-to-end | < 10 s |
| Cost | tokens per summary x summaries per day (3 plants x 3 shifts x lines) | Budget alert |

Prompt changes are versioned in Git, evaluated against a fixed set of 50 historical fact packs (golden set) before
release, and rolled out per plant.

## Operations

* Prompt + model version stored with every output for audit (90 days).
* Rate limiting and retries with exponential backoff; circuit breaker falls back to template.
* Monthly review of the fallback rate - a rising rate signals model or prompt regression.
