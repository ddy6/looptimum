# bo_client

Minimal single-stage optimization harness with explicit config, a swappable
surrogate backend, and restartable JSON state.

For a fresh campaign, follow the [portable quickstart](../../quickstart/README.md).
See the [template map](../README.md) for the complete CLI/backend boundary and
[effective configuration](../../docs/how-it-works.md#effective-and-ignored-configuration)
for ignored sample settings.

## Files

- `run_bo.py`: controller entrypoint; see the [CLI reference](../../docs/quick-reference.md).
- `bo_config.json`: run budget, surrogate/acquisition choices, shared
  `feature_flags`, seed, and state paths.
- `parameter_space.json`: explicit parameter types and bounds.
- `constraints.json` (optional): hard-feasibility rules for `suggest`.
- `objective_schema.json`: primary objective, optional secondary objectives,
  and optional scalarization policy.
- `experiment_interface.md`: async experiment I/O contract.
- `examples/`: sample success/failure result payloads and runnable command sequence.
- `schemas/`: compatibility copies of shared schemas (`ingest_payload`,
  `search_space`, `suggestion_payload`).
- `scripts/`: synthetic objective helper.
- `surrogate_proxy.py`: proxy backend scoring.
- `surrogate_gp.py`: BoTorch/GPyTorch backend scoring.
- `acquisition.py`: acquisition scoring (`ei` default, `ucb` optional).

## Notes

For the optional native Ax backend, see
[CPU installation and offline wheelhouses](../../docs/ax-installation.md).
Portable copies include `ax_install.py`, `ax-constraints.txt` and
`requirements-ax.txt`; only suggestion generation and optimizer rebuild require
the numerical stack.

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

## Surrogate Selection

Set `surrogate.type` in `bo_config.json`:

- `rbf_proxy` (default): no heavy dependencies.
- `gp`: BoTorch `SingleTaskGP` with Matern 2.5 kernel.

No CLI changes are needed when switching backend.

## Reproducibility

- Random candidate generation is seeded from config/state.
- State and trial IDs are resumable via `state/bo_state.json`.
- Acquisition decisions are logged in `state/acquisition_log.jsonl`.
- Lifecycle and ops events are logged in `state/event_log.jsonl`, including
  `governance_override_used` and `governance_violations_detected`.

## Example Payloads

- `examples/example_results.json`: success (`status: "ok"`)
- `examples/example_results_timeout.json`: non-`ok` sample
  (`status: "timeout"`, configured objectives `null`, `terminal_reason`,
  `penalty_objective`)
- `examples/example_run.sh [results-file]`: run script; optional arg selects
  which sample payload to ingest

## Dependencies

- Core/demo mode: Python standard library + `pytest` for tests.
- GP mode: install `torch`, `botorch`, `gpytorch`.

## Tests

```bash
pytest -q
```

Test files are split by behavior:

- `tests/test_suggest.py`
- `tests/test_ingest.py`
- `tests/test_resume.py`

Run GP-specific coverage explicitly:

```bash
RUN_GP_TESTS=1 pytest -q tests/test_suggest.py::test_suggest_works_with_gp_backend
```
