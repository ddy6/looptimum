"""Pure, serial accounting for explicit and scheduled points. Never dispatch work.

Rebuild the ledger from its initial plan, ordered assignments and original capture
bytes on every open. A replay can recover a receipt at any later revision, but
cannot replace a result or grant permission to launch an evaluator.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from decimal import Decimal, DecimalException
from hashlib import sha256
from typing import Any

Record = dict[str, Any]
Proposer = Callable[[Record, list[Record]], tuple[Record, Record]]
proposer: Proposer | None = None  # Injected by the stage CLI, never by the request.
_proposals: dict[tuple[Proposer, str, str], bytes] = {}
STATE_VERSION = "0.7.0"
OPERATIONS = {
    "validate": "plan",
    "validate_point": "plan params training_seed parent",
    "history": "",
    "init": "campaign_id plan",
    "status": "",
    "repair": "",
    "lookup": "request_id slot",
    "suggest": "expected_revision request_id slot",
    "allocate": "expected_revision request_id slot params training_seed parent",
    "ingest": "expected_revision request_id slot exit_code capture_utf8 capture_digest",
}
_REQUIRED = {
    "manifest_version": 3,
    "case_contract_version": 1,
    "state_version": STATE_VERSION,
    "ledger_version": 1,
    "pending_limit": 1,
    "automatic_retries": 0,
    "storage": "local",
}
_EVIDENCE = (
    "source_revision",
    "environment_digest",
    "input_refs",
    "split_digest",
    "validator_digest",
)
_CAPTURE = ("exit_code", "capture_utf8", "capture_digest")


def _require(test: bool, message: str) -> None:
    if not test:
        raise ValueError(message)


def _fields(value: Any, fields: str) -> None:
    _require(type(value) is dict and set(value) == set(fields.split()), f"Expected fields {fields}")


def _project(raw: str) -> float:
    """Require the original decimal to survive projection and shortest rendering."""
    _require(
        bool(re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", raw)),
        "Invalid decimal",
    )
    try:
        decimal = Decimal(raw)
        value = float(decimal)
        _require(math.isfinite(value) and Decimal(str(value)) == decimal, "Lossy decimal")
        if decimal == decimal.to_integral_value():
            _require(Decimal.from_float(value) == decimal, "Lossy integer")
        return value
    except (OverflowError, DecimalException) as exc:
        raise ValueError("Invalid number") from exc


def _integer(raw: str) -> int:
    value = int(raw)
    try:
        _require(float(value) == value, "Lossy integer")
    except OverflowError as exc:
        raise ValueError("Oversize integer") from exc
    return value


def _unique(items: list[tuple[str, Any]]) -> Record:
    result = dict(items)
    _require(len(items) == len(result), "Duplicate key")
    return result


def encode(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(obj: Any) -> str:
    return sha256(encode(obj)).hexdigest()


def decode(raw: bytes) -> Record:
    try:
        result = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_int=_integer,
            parse_float=_project,
            parse_constant=_project,
        )
        if not isinstance(result, dict):
            raise ValueError("Expected an object")
        encode(result)  # Reject unpaired Unicode surrogates, including in nested keys.
        return result
    except RecursionError as exc:
        raise ValueError("Too many levels in JSON") from exc


def _text(value: Any) -> bool:
    return (
        type(value) is str
        and bool(value.strip())
        and value == value.strip()
        and value.isprintable()
    )


def _id(value: Any) -> None:
    _require(
        _text(value) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value) is not None,
        "Invalid identifier",
    )


def _hash(value: Any) -> None:
    _require(
        type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None, "Invalid digest"
    )


def _refs(items: Any) -> None:
    _require(type(items) is list and bool(items), "Missing evidence")
    for item in items:
        _hash(item)
    _require(len(items) == len(set(items)), "Duplicate reference")


def _nat(value: Any, minimum: int = 0) -> None:
    _require(type(value) is int and value >= minimum, "Invalid integer")


def _number(value: Any) -> bool:
    return type(value) in (int, float)


def _bounds(values: Any) -> None:
    _require(
        type(values) is list
        and len(values) == 2
        and all(map(_number, values))
        and values[0] <= values[1],
        "Invalid inclusive bounds",
    )


def _domain(spec: Record, *, scheduled: bool) -> None:
    _require(type(spec) is dict, "Invalid parameter")
    kind = spec.get("type")
    if kind == "categorical":
        _fields(spec, "name type choices")
        choices = spec["choices"]
        _require(
            type(choices) is list
            and bool(choices)
            and all(_number(v) or _text(v) for v in choices)
            and len(set(choices)) == len(choices),
            "Invalid choices",
        )
    else:
        _fields(spec, "name type bounds" + (" scale" if scheduled and "scale" in spec else ""))
        _require(kind in ("float", "int"), "Unsupported parameter type")
        _bounds(spec["bounds"])
        if scheduled:
            low, high = spec["bounds"]
            scale = spec.get("scale", "linear")
            _require(
                scale == "linear"
                or (
                    kind == "float"
                    and scale == "log"
                    and 0 < low < high
                    and math.log(low) < math.log(high)
                ),
                "Unsupported scale or bounds",
            )
            _require(math.isfinite(high - low), "Invalid parameter span")
            if kind == "int":
                _require(max(abs(low), abs(high)) <= 2**53 - 1, "Unsafe integer range")
        if kind == "int":
            _require(all(type(v) is int for v in spec["bounds"]), "Invalid integer bounds")


def _validate_plan(plan: Record) -> None:
    _require(type(plan) is dict, "Invalid plan")
    policy = plan["policy"]
    _require(policy in ("explicit", "ordinary", "finite", "confirmation"), "Unsupported policy")
    scheduled = policy != "explicit"
    _fields(
        plan,
        " ".join(
            (
                *_REQUIRED,
                "policy schedule" if scheduled else "policy",
                *_EVIDENCE,
                "purpose parameter_order controller_seed trial_cap",
                "fixed required_checks template_id parameters objective",
            )
        ),
    )
    for key, expected in _REQUIRED.items():
        _require(encode(plan[key]) == encode(expected), f"Unsupported {key}")
    _require(plan["purpose"] in ("search", "confirmation"), "Unsupported purpose")
    _id(plan["template_id"])
    _require(_text(plan["source_revision"]), "Missing source revision")
    for key in ("environment_digest", "split_digest", "validator_digest"):
        _hash(plan[key])
    _refs(plan["input_refs"])
    _nat(plan["trial_cap"], 1)
    _nat(plan["controller_seed"])
    checks = plan["required_checks"]
    _require(
        type(checks) is list
        and bool(checks)
        and all(map(_text, checks))
        and len(set(checks)) == len(checks),
        "Invalid required checks",
    )
    objective = plan["objective"]
    _fields(objective, "direction unit inclusive_bounds")
    _require(
        objective["direction"] in ("minimize", "maximize") and _text(objective["unit"]),
        "Invalid objective",
    )
    _bounds(objective["inclusive_bounds"])
    params = plan["parameters"]
    _require(type(params) is list and bool(params), "No parameters")
    names = []
    for spec in params:
        _domain(spec, scheduled=scheduled)
        name = spec["name"]
        _require(
            _text(name) and name not in ("seed", "assignment_file", "params_file", "output_file"),
            "Reserved or empty parameter name",
        )
        names.append(name)
    _require(
        names == plan["parameter_order"] and len(names) == len(set(names)),
        "Invalid parameter order",
    )
    fixed = plan["fixed"]
    _require(
        type(fixed) is dict and "seed" not in fixed and not set(fixed).intersection(names),
        "Fixed field collision",
    )
    for name, value in fixed.items():
        _require(
            _text(name) and (_number(value) or type(value) is bool or _text(value)),
            "Invalid fixed field",
        )

    if scheduled:
        _validate_schedule(plan)


def _validate_schedule(plan: Record) -> None:
    policy, schedule = plan["policy"], plan["schedule"]
    _require((policy == "confirmation") == (plan["purpose"] == "confirmation"), "Wrong purpose")
    _require(plan["trial_cap"] <= (40 if policy == "ordinary" else 256), "Excessive trial cap")
    if policy == "ordinary":
        _fields(schedule, "repeat training_seed initial_random_trials candidate_pool_size")
        _require(schedule["repeat"] == "allow", "Ordinary sampling requires repeats")
        _nat(schedule["training_seed"])
        _nat(schedule["initial_random_trials"], 1)
        _nat(schedule["candidate_pool_size"], 1)
        _require(schedule["initial_random_trials"] <= 256, "Excessive warmup")
        _require(schedule["candidate_pool_size"] <= 600, "Excessive candidate pool")
        return
    fields = "repeat training_seeds" if policy == "finite" else "params parent training_seeds"
    _fields(schedule, fields)
    seeds = schedule["training_seeds"]
    _require(type(seeds) is list and 1 <= len(seeds) <= 256, "Invalid training seeds")
    for seed in seeds:
        _nat(seed)
    _require(len(set(seeds)) == len(seeds), "Duplicate training seed")
    if policy == "finite":
        _require(
            schedule["repeat"] == ("none" if len(seeds) == 1 else "seed_major"),
            "Invalid repeat schedule",
        )
        _require(all(p["type"] != "float" for p in plan["parameters"]), "Not a discrete domain")
    else:
        _point(plan, schedule["params"])
        _parent({"plan": plan, "rows": []}, schedule["parent"], schedule["params"])


def _point(plan: Record, params: Record) -> None:
    _require(
        type(params) is dict and set(params) == set(plan["parameter_order"]), "Wrong parameter keys"
    )
    for spec in plan["parameters"]:
        value = params[spec["name"]]
        if spec["type"] == "categorical":
            feasible = any(encode(value) == encode(item) for item in spec["choices"])
        else:
            kind = int if spec["type"] == "int" else float
            low, high = spec["bounds"]
            feasible = type(value) is kind and low <= value <= high
        _require(feasible, "Point outside declared domain")


def _initial(campaign_id: str, plan: Record) -> Record:
    _id(campaign_id)
    _validate_plan(plan)
    return {
        "state_version": STATE_VERSION,
        "ledger_version": 1,
        "revision": 0,
        "campaign_id": campaign_id,
        "plan": plan,
        "plan_digest": digest(plan),
        "rows": [],
    }


def _parent(state: Record, parent: Record | None, params: Record) -> None:
    if state["plan"]["purpose"] == "search":
        _require(parent is None, "Unexpected parent")
        return
    if parent is None:
        raise ValueError("Missing parent")
    _fields(
        parent,
        "origin source_revision case_id attempt record_digest evidence_refs decision_revision",
    )
    for name in ("origin", "source_revision", "case_id"):
        _require(_text(parent[name]), "Invalid parent reference")
    _nat(parent["attempt"], 1)
    _nat(parent["decision_revision"])
    _hash(parent["record_digest"])
    _refs(parent["evidence_refs"])
    if state["rows"]:
        first = state["rows"][0]
        _require(
            encode(first["assignment"]["parent"]) == encode(parent)
            and encode(first["params"]) == encode(params),
            "Confirmation binding changed",
        )


def _key(request: Record) -> tuple[str, str]:
    request_id, slot = request["request_id"], request["slot"]
    _id(request_id)
    _require(
        type(slot) is str and re.fullmatch("[0-9]{6}", slot) is not None and slot != "000000",
        "Invalid slot",
    )
    return request_id, slot


def _terminal(row: Record) -> bool:
    return bool(row["events"]) and row["events"][-1]["receipt"] is not None


def _reserve(state: Record, source: Record, params: Record, *, prior_slots: int) -> Record:
    plan, rows = state["plan"], state["rows"]
    _require(len(rows) < plan["trial_cap"] and (not rows or _terminal(rows[-1])), "No capacity")
    request_id, slot = _key(source)
    _require(int(slot) == prior_slots + 1, "Expected next request slot")
    _nat(source["training_seed"])
    _point(plan, params)
    _parent(state, source["parent"], params)
    state["revision"] += 1
    assignment = {
        "kind": "stage_assignment",
        "version": 1,
        "campaign_id": state["campaign_id"],
        "plan_digest": state["plan_digest"],
        "revision": state["revision"],
        "request_id": request_id,
        "slot": slot,
        "trial_id": len(rows) + 1,
        "purpose": plan["purpose"],
        "parameter_digest": digest(params),
        "template_id": plan["template_id"],
        "training_seed": source["training_seed"],
        "input_refs": plan["input_refs"],
        "parent": source["parent"],
    }
    row = {"assignment": assignment, "params": params, "events": []}
    rows.append(row)
    return row


def _axis_size(spec: Record) -> int:
    if spec["type"] == "categorical":
        return len(spec["choices"])
    low, high = spec["bounds"]
    return int(high - low + 1)


def _limit(plan: Record) -> int:
    limit = int(plan["trial_cap"])
    if plan["policy"] in ("finite", "confirmation"):
        count = len(plan["schedule"]["training_seeds"])
        if plan["policy"] == "finite":
            for spec in plan["parameters"]:
                count *= _axis_size(spec)
                if count >= limit:
                    return limit
        return min(count, limit)
    return limit


def _enumerate(plan: Record, index: int) -> tuple[Record, int]:
    """Last axis varies fastest. The outermost index selects the replicate seed."""
    params = {}
    for spec in reversed(plan["parameters"]):
        index, offset = divmod(index, _axis_size(spec))
        params[spec["name"]] = (
            spec["choices"][offset] if spec["type"] == "categorical" else spec["bounds"][0] + offset
        )
    return params, plan["schedule"]["training_seeds"][index]


def _ordinary(state: Record) -> tuple[Record, str, str | None]:
    if proposer is None:
        raise ValueError("Native proposal engine unavailable")
    plan, rows = state["plan"], state["rows"]
    # The store validates the same prefixes on load, transition and commit. Reuse
    # only a proposal derived in this process for exactly the same prior history.
    key = (proposer, state["plan_digest"], digest(rows))
    if key in _proposals:
        cached = decode(_proposals[key])
        return cached["params"], cached["strategy"], cached["fallback_reason"]
    params, decision = proposer(plan, rows)
    warmup = len(rows) < plan["schedule"]["initial_random_trials"]
    usable = any(row["events"][-1]["decision"] == "score" for row in rows)
    strategy = "initial_random" if warmup or not usable else "surrogate_acquisition"
    fallback = "no_usable_observations" if not warmup and not usable else None
    backend = "rbf_proxy" if strategy == "surrogate_acquisition" else None
    _require(
        decision["strategy"] == strategy
        and decision["surrogate_backend"] == backend
        and decision.get("fallback_reason") == fallback,
        "Unexpected proposal strategy",
    )
    _point(plan, params)
    if len(_proposals) >= 40:
        _proposals.clear()
    _proposals[key] = encode({"params": params, "strategy": strategy, "fallback_reason": fallback})
    return params, strategy, fallback


def _suggest(state: Record, source: Record, *, prior_slots: int) -> Record:
    plan, rows = state["plan"], state["rows"]
    index = len(rows)
    _require(index < _limit(plan) and (not rows or _terminal(rows[-1])), "No capacity")
    schedule = plan["schedule"]
    parent = fallback = None
    if plan["policy"] == "finite":
        params, seed = _enumerate(plan, index)
        strategy = "enumerate"
    elif plan["policy"] == "confirmation":
        params, parent = schedule["params"], schedule["parent"]
        seed = schedule["training_seeds"][index]
        strategy = "prescribed"
    else:
        params, strategy, fallback = _ordinary(state)
        seed = schedule["training_seed"]
    row = _reserve(
        state,
        {**source, "training_seed": seed, "parent": parent},
        params,
        prior_slots=prior_slots,
    )
    row.update(strategy=strategy, fallback_reason=fallback)
    return row


def _verify_capture(plan: Record, row: Record, capture: Record, code: int) -> float | None:
    assignment = row["assignment"]
    binding = {
        "case_id": f"{assignment['template_id']}.{assignment['request_id']}.{assignment['slot']}",
        "attempt": 1,
        "assignment_digest": digest(assignment),
        "resolved": {
            "fixed": plan["fixed"],
            "searched": row["params"],
            "seed": assignment["training_seed"],
        },
        "parent": assignment["parent"],
        **{key: plan[key] for key in _EVIDENCE},
    }
    for key, expected in binding.items():
        _require(
            key in capture and encode(capture[key]) == encode(expected),
            f"Capture mismatch at {key}",
        )
    if code == 2:
        _fields(capture, " ".join((*binding, "status outcome status_reason")))
        _require(
            capture["status"] == capture["outcome"] == "config_failed"
            and type(capture["status_reason"]) is str
            and bool(capture["status_reason"].strip()),
            "Unverified configuration failure",
        )
        return None

    _fields(
        capture,
        " ".join((*binding, "status outcome checks contract_check metric_unit metric_decimal")),
    )
    _require(
        capture["status"] == capture["outcome"] == "ok"
        and encode(capture["contract_check"]) == encode({"passed": True}),
        "Invalid success",
    )
    checks = capture["checks"]
    _require(type(checks) is list and len(checks) == len(plan["required_checks"]), "Wrong checks")
    remaining = set(plan["required_checks"])
    for item in checks:
        _fields(item, "name passed")
        _require(
            _text(item["name"]) and item["name"] in remaining and item["passed"] is True,
            "Invalid check",
        )
        remaining.remove(item["name"])
    objective = plan["objective"]
    text = capture["metric_decimal"]
    _require(
        capture["metric_unit"] == objective["unit"] and type(text) is str, "Wrong metric or unit"
    )
    projection = _project(text)
    low, high = (Decimal(str(v)) for v in objective["inclusive_bounds"])
    _require(low <= Decimal(text) <= high, "Value outside declared bounds")
    return projection


def _classify(plan: Record, row: Record, source: Record) -> Record:
    code, text, fingerprint = (source[key] for key in _CAPTURE)
    _require(type(code) is int and type(text) is str, "Invalid capture envelope")
    raw = text.encode()
    _require(sha256(raw).hexdigest() == fingerprint, "Capture digest mismatch")
    event = {key: source[key] for key in _CAPTURE}
    event.update(decision="hold", reason=None, receipt=None, value_projection=None)
    if code not in (0, 2):
        event["reason"] = {3: "infrastructure_failure", 4: "bad_case"}.get(
            code, "signal" if code < 0 else "unknown_exit"
        )
        return event
    try:
        capture = decode(raw)
    except ValueError:
        # Python's parser diagnostics can change between minor versions.
        event["reason"] = "invalid_capture"
        return event
    try:
        projection = _verify_capture(plan, row, capture, code)
    except ValueError as exc:
        event["reason"] = str(exc)
        return event
    # The v1 receipt exposes the original evidence references. The exact capture
    # still binds the validated split and validator through its byte digest.
    capture.pop("split_digest")
    capture.pop("validator_digest")
    event.update(
        decision="score" if code == 0 else "failed_unscored",
        receipt={**capture, "kind": "stage_receipt", "version": 1, "capture_digest": fingerprint},
        value_projection=projection,
    )
    return event


def _append(state: Record, row: Record, event: Record) -> None:
    _require(not _terminal(row), "Observation already committed")
    state["revision"] += 1
    row["events"].append(event)


def _rebuild(ledger: Record) -> Record:
    """Never infer a missing debit, skip an old event or trust a derived value."""
    state = _initial(ledger["campaign_id"], ledger["plan"])
    _require(type(ledger["rows"]) is list, "Invalid rows")
    slots: dict[str, int] = {}
    for stored in ledger["rows"]:
        request_id, _ = _key(stored["assignment"])
        count = slots.get(request_id, 0)
        if state["plan"]["policy"] == "explicit":
            row = _reserve(state, stored["assignment"], stored["params"], prior_slots=count)
        else:
            row = _suggest(state, stored["assignment"], prior_slots=count)
        slots[request_id] = count + 1
        seen: set[str] = set()
        for source in stored["events"]:
            event = _classify(state["plan"], row, source)
            key = digest(event)
            _require(key not in seen, "Duplicate capture event")
            seen.add(key)
            _append(state, row, event)
    _require(encode(state) == encode(ledger), "Inconsistent stage history")
    return state


def _summary(state: Record) -> Record:
    plan, rows = state["plan"], state["rows"]
    spent = len(rows)
    unused = plan["trial_cap"] - spent
    pending = int(bool(rows) and not _terminal(rows[-1]))
    best, latest = None, None
    for row in rows:
        if not _terminal(row):
            continue
        event = row["events"][-1]
        latest = {
            "trial_id": row["assignment"]["trial_id"],
            "decision": event["decision"],
            "value_decimal": event["receipt"].get("metric_decimal"),
            "value_projection": event["value_projection"],
        }
        if event["decision"] == "score":
            # Strict comparison preserves the lowest trial ID on an exact tie.
            if best is None:
                best = latest
            else:
                a, b = Decimal(latest["value_decimal"]), Decimal(best["value_decimal"])
                better = a > b if plan["objective"]["direction"] == "maximize" else a < b
                if better:
                    best = latest
    limit = _limit(plan)
    details: Record = {}
    if plan["policy"] != "explicit":
        unique = len({row["assignment"]["parameter_digest"] for row in rows})
        details = {
            "policy": plan["policy"],
            "coverage": {
                "unique_points": unique,
                "repeated_points": spent - unique,
                "scheduled": limit,
            },
        }
    return {
        **details,
        "campaign_id": state["campaign_id"],
        "plan_digest": state["plan_digest"],
        "purpose": plan["purpose"],
        "revision": state["revision"],
        "best": best,
        "latest": latest,
        "live": False,
        "launch_authorized": False,
        "counts": {
            "spent": spent,
            "pending": pending,
            "reserved": 0,
            "unused": unused,
            "allocatable": 0 if pending else limit - spent,
            "unfilled": unused,
        },
    }


def _apply(state: Record, request: Record, operation: str) -> Record:
    rows = state["rows"]
    key = _key(request)
    row = next((item for item in rows if _key(item["assignment"]) == key), None)
    if operation != "lookup":
        revision = request["expected_revision"]
        _nat(revision)
        _require(revision <= state["revision"], "Future revision")
    if operation in ("allocate", "suggest"):
        _require(
            (operation == "allocate") == (state["plan"]["policy"] == "explicit"),
            "Operation does not match policy",
        )
        if row is None:
            _require(revision == state["revision"], "Stale revision")
            count = sum(item["assignment"]["request_id"] == key[0] for item in rows)
            if operation == "suggest":
                row = _suggest(state, request, prior_slots=count)
            else:
                row = _reserve(state, request, request["params"], prior_slots=count)
        elif operation == "allocate":
            assignment = row["assignment"]
            _require(
                encode(request["params"]) == encode(row["params"])
                and all(
                    encode(request[k]) == encode(assignment[k]) for k in ("training_seed", "parent")
                ),
                "Assignment conflict",
            )
    if row is None:
        raise ValueError("Unknown assignment")
    events = row["events"]
    if operation == "ingest":
        event = _classify(state["plan"], row, request)
        if not any(encode(previous) == encode(event) for previous in events):
            _require(revision == state["revision"], "Stale revision")
            _append(state, row, event)
    else:
        event = events[-1] if events else {}
    return {
        **{k: row[k] for k in ("assignment", "params", "strategy", "fallback_reason") if k in row},
        **{k: event.get(k) for k in ("decision", "receipt", "reason", "value_projection")},
    }


def transition(ledger: Record | None, request: Record) -> tuple[Record | None, Record]:
    """Validate, reconstruct and decide one serial operation without mutating the inputs."""
    try:
        # The same exact numeric and Unicode checks apply to in-process callers.
        request = decode(encode(request))
        op = request.get("operation")
        if not isinstance(op, str) or op not in OPERATIONS:
            raise ValueError("Unsupported operation")
        _fields(request, "version operation " + OPERATIONS[op])
        _require(type(request["version"]) is int and request["version"] == 1, "Unsupported version")
        state = None if ledger is None else _rebuild(decode(encode(ledger)))
        if op == "validate_point":
            probe = _initial("probe", request["plan"])
            _require(probe["plan"]["policy"] == "explicit", "Scheduled plan requires suggest")
            _reserve(
                probe,
                {**request, "request_id": "probe", "slot": "000001"},
                request["params"],
                prior_slots=0,
            )
            return state, {"plan_digest": probe["plan_digest"], "live": False}
        if op == "validate":
            _validate_plan(request["plan"])
            return state, {"plan_digest": digest(request["plan"]), "live": False}
        if op == "init":
            proposed = _initial(request["campaign_id"], request["plan"])
            if state is None:
                state = proposed
            else:
                _require(
                    state["campaign_id"] == proposed["campaign_id"]
                    and state["plan_digest"] == proposed["plan_digest"],
                    "Initialization conflict",
                )
        if state is None:
            raise ValueError("Stage has not been initialized")
        result = (
            _apply(state, request, op) if op in ("allocate", "suggest", "ingest", "lookup") else {}
        )
        if op == "history":
            result["history"] = [
                {
                    **{
                        k: row[k]
                        for k in ("assignment", "params", "strategy", "fallback_reason")
                        if k in row
                    },
                    **{
                        k: (row["events"][-1] if row["events"] else {}).get(k)
                        for k in ("decision", "receipt", "reason", "value_projection")
                    },
                }
                for row in state["rows"]
            ]
        return state, {**_summary(state), **result}
    except (KeyError, TypeError, OverflowError, RecursionError, DecimalException) as exc:
        raise ValueError("Malformed stage ledger or request") from exc
