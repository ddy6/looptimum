# Client Harness Template

Use [the integration guide](../docs/integration-guide.md) to define your evaluator
boundary, then follow [adapter setup](./README_INTEGRATION.md) to implement it.
Supply an `evaluate(params)` implementation in place of the default stub.

## Files by task

| Task | Files |
| --- | --- |
| Run one local evaluation and write an ingest payload | `objective.py`, `run_one_eval.py` |
| Use AWS Batch | `objective_aws_batch_example.py`, `aws_config.py`, `aws_executor.py`, `aws_models.py`, `aws_batch_config.example.json` |
| Dispatch queue, Airflow or Slurm work | `starterkit_scheduler.py`, `starterkit_queue_worker.py`, `starterkit_airflow.py`, `starterkit_slurm.py` |
| Deliver event webhooks | `starterkit_config.py`, `starterkit_events.py` |
| Export observations to optional trackers | `starterkit_tracking.py`, `starterkit_mlflow.py`, `starterkit_wandb.py` |

See [AWS Batch](../docs/aws-batch-integration.md) and the
[integration starter kit](../docs/integration-starter-kit.md) for optional dependencies.

Tracking uses the controller's configured artifact paths, including custom
state, reports and trial manifests. A complete portable controller provides the
shared path helper. When copying the harness alone to read an artifact-only
campaign, also copy `templates/_shared/runtime_paths.py` beside
`starterkit_tracking.py`. A zero event limit returns no events; malformed event
history still raises an error.

## Extended Ax results (v1.1.0)

`run_one_eval.py` accepts a callback dictionary containing a complete `objectives`
map and named `objective_sems`, `measurements`, `measurement_sems` and optional
`scalarized_sem`. It forwards these fields and the suggestion's payload version;
an `objective` alias must agree with the primary map entry. The controller
validates configured names, score-SEM rules and per-modeled-metric campaign
coverage. A scalar callback supplies the primary objective. Non-ok results use
null objective values. See [Ax contract 2](../docs/ax-contract2.md).
