# FAQ

## What is this repository?

Looptimum selects settings for expensive evaluations and saves each trial in a
local campaign. Start with the [portable quickstart](../quickstart/README.md).

## What kinds of problems is this for?

Use it for costly simulations, model calibration, training runs, process tuning
or scheduling with measurable outcomes. See [use cases and fit](use-cases.md).

## What does "file-based" mean?

The loop communicates through JSON files and local state, rather than requiring a hosted service.

Typical flow:

1. `suggest` writes a pending trial into local state
2. your system runs an evaluation
3. your system writes a result JSON
4. `ingest` updates local state

## What is the repo path versus the preview path?

Run a portable controller directly to keep a campaign in local files. The
[preview service](service-api-preview.md) adds a self-run API and optional
dashboard, authentication and coordination. See [installation routes](packages.md#installation-routes).

## Where is the algorithm behavior documented clearly?

[How it works](how-it-works.md) describes acquisition policies, constraints,
noise, and reproducibility for each backend.

## Can this run fully offline / air-gapped?

The default proxy and local evaluator can run offline. For optional Ax,
prepare the [CPU wheelhouse](ax-installation.md) for your target platform.
See [data handling](security-data-handling.md) for the local artifact boundary.

## Which template should I start with?

Start with:

- `templates/bo_client_demo` if you want the lightest dependency path and quickest integration validation
- `templates/bo_client` for the default baseline template in most client setups

Use `templates/bo_client_full` if you specifically want the optional feature-flag GP path in that variant.

## How do I validate the full loop in under a minute?

Use the dedicated tiny end-to-end objective example:

```bash
python3 examples/toy_objectives/03_tiny_quadratic_loop/run_tiny_loop.py --steps 6
```

This runs `suggest -> evaluate -> ingest -> status` on an isolated temp copy of
`templates/bo_client_demo`.

References:

- `examples/toy_objectives/03_tiny_quadratic_loop/README.md`
- [Portable quickstart](../quickstart/README.md) for a fresh ordinary campaign

## Where can I find a golden acquisition log sample?

Use the decision-trace example artifacts:

- `docs/examples/decision_trace/golden_acquisition_log.jsonl`
- `docs/examples/decision_trace/golden_acquisition_log.md`
- `docs/examples/decision_trace/cli_transcript.md`

These provide a deterministic sample plus field annotations and a text
command/output transcript.

## What is the difference between proxy-only and GP-backed variants?

### Proxy-only (`rbf_proxy`)

- lightweight
- easy to run in constrained environments
- good for onboarding and process validation

### GP-backed (`gp` in `bo_client`, optional BoTorch GP in `bo_client_full`)

- can be more expressive for some objective landscapes
- requires heavier dependencies (PyTorch/BoTorch/GPyTorch)
- may be less convenient in restricted or air-gapped environments

A practical approach:

1. validate the integration with proxy-only
2. switch to GP mode later if it is useful for the problem and environment

## How many iterations do I need?

It depends on:

- parameter dimensionality
- objective noise
- evaluation cost
- constraint severity
- how broad the bounds are

For a pilot:

- 10-30 evaluations can be enough to validate the integration and learn something
- 30-100+ evaluations may be needed for stronger optimization gains on harder problems

Treat early runs as a learning phase for refining bounds and the objective definition.

## What if my objective is noisy or stochastic?

This is pretty common. Start by documenting:

- noise sources
- expected variance
- whether repeated runs at the same params are possible

Then choose a simple policy:

- single measurement per trial
- repeated measurement + average
- repeated measurement + robust summary

Recommended default: median-of-3 repeats with a re-eval budget policy (for
example repeat only for top-N or near-tie candidates). See
`docs/how-it-works.md` and `docs/integration-guide.md`.

## How reproducible are runs?

Practical reproducibility comes from controlling both optimizer state and
evaluator behavior.

Designed to be reproducible with stable inputs:

- persisted seed in optimizer state
- trial id progression and pending/observation state transitions
- suggestion sequence for a fixed config/state/backend path

Common nondeterminism sources:

- wall-clock timestamps in artifacts
- external evaluator randomness not tied to fixed seeds
- optional GP backend behavior across dependency/runtime changes

For best results, record:

- config/parameter/objective versions used
- evaluator seed policy
- dependency/runtime versions
- retained state artifacts (`bo_state.json`, `acquisition_log.jsonl`)

## What if an evaluation fails?

- return a canonical non-`ok` status (`failed`, `killed`, or `timeout`)
- set all configured objective values to `null`
- include `terminal_reason` (short string)
- optionally include `penalty_objective` for non-`ok` statuses
- keep `trial_id` and `params` unchanged

## What if `ingest` rejects my result payload?

Common causes:

- wrong `trial_id`
- `params` mismatch (does not match the pending suggestion exactly)
- missing configured objective keys
- non-numeric or NaN/Inf objective
- schema mismatch

For [Ax contract 2](./ax-contract2.md#measurements-and-standard-errors), also
check declared measurement names/values, finite nonnegative SEMs and consistent
known-versus-unknown SEM coverage for each modeled metric across successful
history. Do not invent missing measurements or errors to make ingest pass.

Fix the payload and re-run `ingest`. Do not mutate the original suggested params.

## Can I use this with a CLI tool instead of Python code?

Yes. If your local command reports a numeric score in JSON, use
[Looptimum Bridge](https://github.com/ddy6/looptimum_bridge#install-bridge-and-check-a-saved-result)
to run trials and read that score.

For bespoke scoring, use `client_harness_template/run_one_eval.py` with a custom
`objective.py` that launches the command, computes a scalar objective from the
output, and returns `{objective, status}`. The
[subprocess example](../examples/toy-objectives/02_subprocess_cli/README.md)
shows this pattern.

## Can I use this with a scheduler or cluster?

Submit and monitor one evaluation per suggestion in your scheduler, then
ingest its completed result. The [starter kit](integration-starter-kit.md)
includes queue, Airflow and Slurm examples.

## Does this store sensitive data?

Local files retain parameters, results, and any accepted metadata, including
failure reasons and artifact paths. Inspect them before sharing. See
[data handling](security-data-handling.md) and [security reporting](../SECURITY.MD).

## Is this a hosted product / SaaS?

You run the controller and optional preview service in your own environment.

## When should I not use this?

Examples of poor fit:

- gradient-friendly smooth problems with standard solvers
- very high-dimensional problems without structure
- real-time optimization loops with very tight latency requirements

See `docs/integration-guide.md` for a short "When Not To Use This" section.
