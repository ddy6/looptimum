# ETL pipeline knob-tuning quickstart

## Scenario goal

Choose bounds for batch size, worker count and retry backoff in an expensive
ETL job. For example, minimize cost per GB plus a penalty for missing the
latency target. Define units, weights, a budget and a fixed comparison baseline
before evaluating candidates.

## Run sequence (canonical)

1. Run the [portable quickstart](README.md) to verify a suggest, evaluate and
   ingest cycle in a fresh campaign. Its synthetic evaluator uses the stock
   `x1` and `x2` parameters.
2. Generate a separate fresh campaign for ETL. Set your job's knobs and bounds
   in `parameter_space.json` and configure the objective in `objective_schema.json`.
3. Implement one evaluation with the [adapter](../client_harness_template/README_INTEGRATION.md)
   or [connect a command-line evaluator](../docs/integration-guide.md#connect-an-evaluator).
   Run the job with the suggested settings and record the measured cost and latency.
4. Return the trial's exact ID and parameters with the configured objective.
   On timeout, failure or cancellation use the matching terminal status and a
   null objective. An optional `terminal_reason` describes the outcome and
   `penalty_objective` records a finite penalty when your policy calls for one.
5. Ingest the result, inspect status, and continue within the budget. Keep one
   controller writer per state directory.

## Noise and robustness defaults

Use cold runs as the baseline. Repeat the leading candidates under the same
conditions and compare their medians. Keep the measurement protocol with the
results. See the [CI tuning playbook](../docs/ci-knob-tuning.md),
[result contract](../docs/quick-reference.md), and
[recovery playbook](../docs/recovery-playbook.md).
