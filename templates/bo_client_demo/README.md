# bo_client_demo

Proxy-surrogate optimization harness (`rbf_proxy`) with explicit configuration and restartable state.

For a fresh campaign, follow the [portable quickstart](../../quickstart/README.md).
See the [template map](../README.md) for the complete CLI/backend boundary and
[effective configuration](../../docs/how-it-works.md#effective-and-ignored-configuration)
for ignored sample settings.

## Files

- `run_bo.py`: controller entrypoint; see the [CLI reference](../../docs/quick-reference.md).
- `bo_config.json`: budget, surrogate/acquisition, shared `feature_flags`,
  seed, paths
- `parameter_space.json`: typed parameter bounds
- `constraints.json` (optional): hard-feasibility rules for `suggest`
- `objective_schema.json`: primary objective, optional secondary objectives,
  and optional scalarization policy
- `experiment_interface.md`: async I/O contract
- `examples/`: sample success/failure payloads and run script
- `schemas/`: compatibility copies of shared schemas (`ingest_payload`,
  `search_space`, `suggestion_payload`)
- `scripts/`: synthetic objective helper
- `tests/`: `pytest` CLI and state-flow coverage

## Notes

Contracts are JSON. Mutating commands lock `state/.looptimum.lock`;
`--fail-fast` exits on contention. `suggest --count N --jsonl` allocates
a batch within `max_pending_trials`. With worker leases enabled, pass the
suggestion's `lease_token` to `heartbeat` and `ingest`.

Keep the campaign directory to resume. Consult `experiment_interface.md`
for matching IDs, parameters and result fields. Inspect `state/event_log.jsonl`
and trial manifests for lifecycle events, and `state/acquisition_log.jsonl`
for suggestion decisions. Preview service routes require the corresponding
registry flags. Run `python3 run_bo.py --help` for import/export, reports,
health, archive and recovery commands.

## Example Payloads

- `examples/example_results.json`: success (`status: "ok"`)
- `examples/example_results_timeout.json`: non-`ok` sample
  (`status: "timeout"`, configured objectives `null`, `terminal_reason`,
  `penalty_objective`)
- `examples/example_run.sh [results-file]`: run script; optional arg selects
  which sample payload to ingest
