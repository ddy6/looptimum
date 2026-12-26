# Local stage accounting

Use the ordinary source controller or its portable copy to allocate one trial
at a time. Stage state `0.7.0` and ledger version `1` are provisional. Start
with synthetic data. The full and demo templates do not expose this interface.

Core chooses scheduled points, charges trials and checks returned evidence.
It never starts an evaluator. Every reply includes `live: false` and
`launch_authorized: false`. A separate executor owns any launch and recovery.
When Bridge owns a campaign, use its commands throughout. Direct Core writes
can leave Bridge unable to verify the campaign.

## Start with a read-only check

From the repository root, run

```sh
python3 -BES templates/bo_client/run_bo.py stage --project-root . <<'JSON'
{"operation":"capabilities","version":1}
JSON
```

Pass one UTF-8 JSON object on stdin and read one JSON reply. Use the
[request schema](../templates/_shared/schemas/stage/request.schema.json)
for the commands and the assignment, capture and receipt structures.
The [runnable examples](../templates/tests/test_stage_contract.py) construct
a complete synthetic plan, independent expected settings and captures.
Runtime checks additionally require exact numeric conversions, unique JSON
keys, correct digests and agreement across the documents. Canonical digests
use SHA-256 over compact UTF-8 JSON with sorted keys, ordered arrays,
unescaped Unicode and no nonfinite numbers.

## Choose one policy for the campaign

Keep `parameter_order` identical to the parameter declaration order. A float
point requires a JSON floating-point number and an integer point requires a
JSON integer. Category values retain their types, so `64` and `"64"` are
different choices. Keep searched names separate from fixed settings and the
training seed. The [schedule examples](../templates/tests/test_stage_schedules.py)
show complete requests, replay and failure handling.

| Plan policy | Operation | Plan requirements |
| --- | --- | --- |
| `explicit` | `allocate` | Omit `schedule`. Supply `params`, `training_seed` and `parent` on each allocation. Use `null` for a search parent. |
| `ordinary` | `suggest` | Search with replacement for up to 40 trials. Specify one training seed, warmup length, candidate pool size and `repeat: "allow"`. |
| `finite` | `suggest` | Enumerate a discrete search space using one seed with `repeat: "none"` or multiple distinct seeds with `repeat: "seed_major"`. |
| `confirmation` | `suggest` | Set `purpose` to `confirmation`. Supply a fixed feasible `params` object, exact `parent` and distinct `training_seeds`. Each child costs one trial. |

For example, this `ordinary` schedule uses the controller seed for proposals
and holds the training seed at zero.

```json
{"training_seed":0,"initial_random_trials":6,"candidate_pool_size":600,"repeat":"allow"}
```

The first six suggestions use one random draw each. With usable scores, the
seventh ranks a pool using the proxy model and expected improvement. With no
usable scores, the controller draws randomly and reports
`fallback_reason: "no_usable_observations"`. The warmup range is 1–256 and
the pool range is 1–600. Numeric axes default to linear sampling. Scheduled
float axes may specify `"scale":"log"` with positive bounds.

Finite and confirmation plans allow at most 256 trials. A finite plan uses
integer ranges and categorical choices in declaration order, with the last
axis changing fastest. For A, B and C and a cap of six, a single seed spends
three trials and leaves three unused with zero allocatable. Seeds `[0,1]`
visit A, B and C for seed 0 before repeating them for seed 1. Check
`coverage.scheduled`, `coverage.unique_points` and `coverage.repeated_points`
alongside the cap.

Resolve the parent in the originating system before confirmation. Preserve
its origin, source revision, case ID, attempt, record digest, evidence
references and decision revision. Core checks the supplied reference and
keeps it fixed across children. It cannot attest to an external decision or
promote a successful candidate.

## Record a trial

1. **Validate** the plan with `validate`. Review its digest, domains, fixed
   settings, purpose, references, seeds, unit, bounds, named checks and cap.
   For explicit plans, use `validate_point` with the plan, parameters, seed and
   parent to check feasibility. These commands work without a campaign.
2. **Initialize** a separate empty directory on local POSIX storage with
   `init`, a campaign ID and the same plan. Keep the directory and its
   files together. Existing campaigns cannot be converted in place.
3. **Reserve** with `allocate` or `suggest`. Include the current
   `expected_revision`, `request_id` and six-digit `slot`. Slot numbering
   begins with `000001` for each request. The numeric trial ID is unique
   across the campaign. The reply carries typed parameters and a separate
   versioned assignment. For example, the first scheduled request after
   initialization can be sent as

   ```json
   {"version":1,"operation":"suggest","expected_revision":0,"request_id":"first","slot":"000001"}
   ```

4. **Ingest** using the original request ID, slot, expected revision, exit
   code, capture text and SHA-256 of the exact UTF-8 capture bytes. Preserve
   whitespace in the text. An accepted score stores the declared decimal and
   checked projection separately. Ties favor the lower trial ID. A verified exit
   2 with a nonblank configuration failure reason is unranked. Unverified
   evidence, infrastructure failures, bad cases, signals and unknown exits hold
   the charge pending. A subsequent verified capture can reconcile it once.
5. **Inspect** using `status` for totals, `lookup` for one request slot and
   `history` for the verified sequence. A successful command may report a hold.
   Inspect `decision`, `repair_required` and the counters. Pending
   counts toward spent. A pending assignment or incomplete publication blocks
   new allocations. Lookups and exact replays never grant another attempt.

## Interrupted writes

A canonical state rename commits the transition. A separately synced witness
records the current and prepared identities. Read-only inspection never rewrites
the state. If a reply is lost, check the original request and slot before
continuing. Keep the original request bytes. Exact historical replays work even
at the cap. Reusing an identity for a different point or capture is refused.

Use `repair` only when the controller can verify the ledger and reproduce
the missing or outdated view. It does not create an assignment, replace an
observation or discard a charge. If initialization is incomplete, identities
are uncertain or artifacts cannot be verified, stop and preserve the entire
root for inspection. Do not delete files, switch to an ordinary controller
or reissue the work. The command returns exit 2 on rejected input or invalid
state and exit 3 on operational errors. Either may require reconciliation.
The local request and state limits are reported by `capabilities`.
