# bo_client_full

For the optional native Ax backend, see
[CPU installation and offline wheelhouses](../../docs/ax-installation.md).
Portable copies include `ax_install.py`, `ax-constraints.txt` and
`requirements-ax.txt`; only suggestion generation and optimizer rebuild require
the numerical stack.

Single-stage optimization harness with an optional BoTorch GP backend behind a feature flag.

For a fresh campaign, follow the [portable quickstart](../../quickstart/README.md).
See the [template map](../README.md) for the complete CLI/backend boundary and
[effective configuration](../../docs/how-it-works.md#effective-and-ignored-configuration)
for ignored sample settings.

## Backends

- `rbf_proxy`: always available, no extra dependencies
- `botorch_gp`: optional (`SingleTaskGP`, default training via `fit_gpytorch_mll`)

## Files

- `run_bo.py`: controller entrypoint; see the [CLI reference](../../docs/quick-reference.md).
- `bo_config.json`: includes shared `feature_flags`; `enable_botorch_gp` and
  `fallback_to_proxy_if_unavailable` control its optional direct-GP path.
  Preview flags are consumed by the service registry
- `parameter_space.json`: typed parameter bounds
- `constraints.json` (optional): hard-feasibility rules for `suggest`
- `objective_schema.json`: primary objective, optional secondary objectives,
  and optional scalarization policy
- `schemas/`: compatibility copies of shared schemas (`ingest_payload`,
  `search_space`, `suggestion_payload`)
- `experiment_interface.md`: async I/O contract
- `examples/`: sample success/failure result payloads and run script
- `tests/`: `pytest` suite for CLI/state behavior

## Portable Campaign Copy

From the Looptimum source checkout, create a campaign-local controller bundle
with:

```bash
python3 templates/_shared/vendor_copy.py templates/bo_client_full /path/to/campaign/controller
```

The output loads shared runtime modules and schemas from its own
`vendor/looptimum_shared/` directory, so it does not depend on a sibling
`templates/_shared` directory from the source checkout.

## Enable BoTorch GP

```bash
python3 run_bo.py suggest --enable-botorch-gp
```

Or set `feature_flags.enable_botorch_gp` to `true` in config.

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
