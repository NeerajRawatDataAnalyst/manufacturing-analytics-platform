# AI Governance

Scope: the predictive-maintenance classifier, the production forecast, and the optional LLM shift-summary module.

## Risk tiering

| Use case | Decision supported | Human in the loop | Risk tier | Controls |
|---|---|---|---|---|
| Failure-risk score (48 h) | Prioritise inspections in the maintenance plan | Maintenance planner decides; model never creates work orders automatically in phase 1 | Medium | Validation-chosen threshold, champion/challenger, event-level recall monitoring, model card |
| Production forecast | Capacity / material planning input | Planner reviews vs. MPS | Low | MAPE/WAPE tracked monthly vs. naive baseline |
| Shift summary (LLM) | Handover note for supervisors | Supervisor reads and edits | Low-medium | Facts-first grounding, numeric guardrail, no write actions, logging |

No AI component can send commands to OT systems. Outputs are advisory and read-only.

## Model card (predictive maintenance, demo run)

| Item | Value |
|---|---|
| Intended use | Rank RUNNING machine-hours by probability of a corrective work order in the next 48 h |
| Not intended for | Safety-critical trips, operator performance evaluation, automatic shutdown |
| Training data | Synthetic 2025 sensor + CMMS data; train Jan-Jul, validation Aug-Sep, test Oct-Dec with 48 h embargo |
| Measured (synthetic test set) | PR-AUC 0.738, precision 0.911, recall 0.646 (hourly); 100% of failures with a degradation precursor alerted, 0% of sudden trips; median lead 38.9 h |
| Known limitations | Sudden trips (~20% of failures) have no precursor and are undetectable from hourly data; synthetic degradation is cleaner than real plants, so expect lower real-world precision |
| Fairness / harm | No personal data; harm mode is wasted inspections (false alerts) or missed failures - both tracked |

## Lifecycle gates

1. **Design review** - use case, tier, success metric, fallback when the model is unavailable (calendar PM continues).
2. **Pre-production** - metrics on a time-based holdout; comparison with a simple rule baseline (vibration z-score PR-AUC 0.293 in the demo); model card signed by maintenance owner.
3. **Shadow run** - 4-8 weeks scoring without alerts; planners label alert usefulness.
4. **Production** - champion alias; monthly review of event recall, false-alert rate and drift (`docs/mlops.md`).
5. **Retirement** - alias removed, scores retained for audit.

## LLM-specific policy

* Approved endpoints only (Azure-hosted, private networking, no training on customer prompts); model + version pinned.
* Inputs limited to a gold-derived **fact pack** (`python/shift_summary.py`) - no raw tables, no free-text from operators.
* Every number in the output must exist in the fact pack (`numbers_grounded`); otherwise the deterministic template is used.
* Prompts, fact packs, outputs and guardrail results are logged for 90 days for audit.
