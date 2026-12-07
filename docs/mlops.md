# MLOps

## Lifecycle

```mermaid
flowchart LR
    F["04 features (UC feature table)"] --> T["05 train + evaluate"]
    T --> R["Register version in UC"]
    R --> C["alias @challenger"]
    C --> G{"PR-AUC >= champion + 0.01 on same window, event recall not worse?"}
    G -- "yes" --> P["alias @champion"]
    G -- "no" --> K["keep champion, log comparison"]
    P --> S["06 batch scoring hourly"]
    S --> M["Monitoring: drift PSI, event recall, false alerts"]
    M -- "trigger" --> T
```

## MLflow + Unity Catalog registry

| Element | Implementation |
|---|---|
| Tracking | `mlflow.start_run` logs params (horizon, split dates, class weights, n_features), metrics (test PR-AUC, precision, recall, F1, threshold) |
| Lineage | `FeatureEngineeringClient.log_model(training_set=...)` records feature-table versions; scoring uses `score_batch` so features are looked up identically |
| Registry | `mfg.ml.pdm_failure_48h` in Unity Catalog; aliases `@champion`, `@challenger` (no stage transitions - aliases are the UC model) |
| Decision threshold | Stored as a model-version tag (`decision_threshold`), chosen on validation only |
| Serving | Batch (hourly) into `gold.fact_machine_risk_score` with `model_version` and `scored_at` per row |

## Champion / challenger

* Every retrain registers a challenger. Promotion compares challenger and champion **on the same most recent
  test window** (never on each model's own historic test set).
* Promotion criteria: PR-AUC gain >= 0.01 **and** event-level recall for precursor failures not lower **and**
  false alerts per 1,000 running hours not higher by > 20%.
* Optional shadow period: challenger scores written to `ml.challenger_scores` for 2 weeks; planners compare alert lists.
* Rollback = move `@champion` alias back to the previous version (seconds, no redeploy).

## Retraining triggers

| Trigger | Rule |
|---|---|
| Schedule | Monthly (`retrain=true` job parameter) |
| Drift | PSI > 0.2 on any of the top-10 features for 3 consecutive days |
| Performance | Monthly event recall < 0.6 or false-alert rate > 2x the model card value |
| Fleet change | New machine type or major overhaul (SCD2 change on `DimMachine`) |

## Drift monitoring

* **Feature drift** - PSI per feature, last 7 days vs. training window (`06_batch_scoring.py` -> `ml.feature_drift_psi`).
* **Label/concept drift** - labels arrive with CMMS work orders (48 h delay); weekly job computes realised precision/recall.
* **Data drift at source** - sensor replacement or recalibration shows as step changes; the 720 h baseline z-score
  features adapt within ~30 days, and recalibrations are logged as maintenance events.

## Reference run (local, synthetic data)

`python python/predictive_maintenance.py` reproduces the pipeline end to end without Databricks:
PR-AUC 0.738 vs 0.293 for a vibration z-score rule; precision 0.911 / recall 0.646 at the validation threshold 0.734;
event recall 75.3% overall (100% of failures with a degradation precursor, 0% of sudden trips); median lead 38.9 h.
