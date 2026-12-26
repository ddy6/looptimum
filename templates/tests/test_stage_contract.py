"""Independent portable stage command vectors. No evaluator is dispatched."""

import importlib.util
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

CLIENT = Path(__file__).resolve().parents[1] / "bo_client" / "run_bo.py"


def encode(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(obj):
    return sha256(encode(obj)).hexdigest()


def plan(**updates):
    return {
        "manifest_version": 3,
        "case_contract_version": 1,
        "state_version": "0.7.0",
        "ledger_version": 1,
        "purpose": "search",
        "parameter_order": ["rate", "width"],
        "controller_seed": 17,
        "policy": "explicit",
        "trial_cap": 7,
        "pending_limit": 1,
        "automatic_retries": 0,
        "storage": "local",
        "environment_digest": digest("offline-fixture"),
        "source_revision": "fixture-a",
        "input_refs": [digest("synthetic-inputs"), digest("development-split")],
        "fixed": {"epochs": 20},
        "required_checks": ["contract", "output"],
        "template_id": "model",
        "parameters": [
            {"name": "rate", "type": "float", "bounds": [0.0001, 0.01]},
            {"name": "width", "type": "categorical", "choices": [48, 64]},
        ],
        "objective": {"direction": "maximize", "unit": "fraction", "inclusive_bounds": [0, 1]},
        "split_digest": digest("development-split"),
        "validator_digest": digest("validator"),
        **updates,
    }


def invoke(root, raw):
    proc = subprocess.run(
        [sys.executable, "-BES", str(CLIENT), "stage", "--project-root", str(root)],
        input=raw,
        capture_output=True,
        timeout=15,
    )
    assert proc.stdout, proc.stderr.decode()
    return proc.returncode, json.loads(proc.stdout)


def call(root, operation, **fields):
    code, reply = invoke(root, encode({"version": 1, "operation": operation, **fields}))
    assert code == 0 and reply["ok"] is True, reply
    return reply


def test_capabilities_without_writes(tmp_path):
    assert call(tmp_path, "capabilities")["live"] is False
    assert not list(tmp_path.iterdir())


def test_validate_typed_plan_without_writes(tmp_path):
    assert call(tmp_path, "validate", plan=plan())["plan_digest"] == digest(plan())
    assert not list(tmp_path.iterdir())


def init(root, **updates):
    return call(root, "init", campaign_id="demo", plan=plan(**updates))


def allocation(revision=0, **updates):
    return {
        "expected_revision": revision,
        "request_id": "request-a",
        "slot": "000001",
        "params": {"rate": 0.006, "width": 64},
        "training_seed": 0,
        "parent": None,
        **updates,
    }


def allocate(root, revision=0, **updates):
    return call(root, "allocate", **allocation(revision, **updates))


def capture(allocated, **updates):
    a = allocated["assignment"]
    p = plan()
    return {
        "case_id": f"{a['template_id']}.{a['request_id']}.{a['slot']}",
        "attempt": 1,
        "assignment_digest": digest(a),
        "resolved": {
            "fixed": p["fixed"],
            "searched": allocated["params"],
            "seed": a["training_seed"],
        },
        "source_revision": p["source_revision"],
        "input_refs": p["input_refs"],
        "parent": a["parent"],
        "environment_digest": p["environment_digest"],
        "split_digest": p["split_digest"],
        "validator_digest": p["validator_digest"],
        "checks": [{"name": key, "passed": True} for key in p["required_checks"]],
        "status": "ok",
        "outcome": "ok",
        "contract_check": {"passed": True},
        "metric_unit": "fraction",
        "metric_decimal": "0.625",
        **updates,
    }


def failed(allocated, **updates):
    doc = capture(allocated)
    for key in ("checks", "contract_check", "metric_unit", "metric_decimal"):
        del doc[key]
    doc.update(status="config_failed", outcome="config_failed", status_reason="infeasible")
    return {**doc, **updates}


def ingestion(allocated, record=None, exit_code=0, **updates):
    a = allocated["assignment"]
    if record is None:
        record = capture(allocated)
    raw = record if isinstance(record, bytes) else encode(record)
    return {
        "request_id": a["request_id"],
        "slot": a["slot"],
        "expected_revision": a["revision"],
        "exit_code": exit_code,
        "capture_digest": sha256(raw).hexdigest(),
        "capture_utf8": raw.decode(),
        **updates,
    }


def snapshot(root):
    return {
        path.relative_to(root): (
            path.stat().st_ino,
            path.stat().st_mtime_ns,
            path.read_bytes() if path.is_file() else None,
        )
        for path in root.rglob("*")
    }


def refuse(root, op, **fields):
    before = snapshot(root)
    code, reply = invoke(root, encode({"version": 1, "operation": op, **fields}))
    assert code and reply["ok"] is False and reply["error"], reply
    assert snapshot(root) == before


def counts(reply, *, spent, pending=0, cap=7):
    assert encode(reply["counts"]) == encode(
        {
            "spent": spent,
            "pending": pending,
            "reserved": 0,
            "unused": cap - spent,
            "unfilled": cap - spent,
            "allocatable": 0 if pending else cap - spent,
        }
    )


def test_six_then_one_exact_replay_and_ties(tmp_path):
    initial = init(tmp_path)
    counts(initial, spent=0)
    assert initial["revision"] == 0
    assert init(tmp_path)["revision"] == 0
    refuse(tmp_path, "init", campaign_id="other", plan=plan())
    refuse(tmp_path, "init", campaign_id="demo", plan=plan(trial_cap=6))

    for trial in range(1, 8):
        request = "request-a" if trial < 7 else "request-b"
        slot = f"{trial:06}" if trial < 7 else "000001"
        fields = allocation(2 * trial - 2, request_id=request, slot=slot)
        row = call(tmp_path, "allocate", **fields)
        counts(row, spent=trial, pending=1)
        assert row["revision"] == 2 * trial - 1
        assert encode(row["params"]) == encode(fields["params"])
        expected = {
            "kind": "stage_assignment",
            "version": 1,
            "campaign_id": "demo",
            "plan_digest": digest(plan()),
            "revision": 2 * trial - 1,
            "request_id": request,
            "slot": slot,
            "trial_id": trial,
            "purpose": "search",
            "parameter_digest": digest(fields["params"]),
            "template_id": "model",
            "training_seed": 0,
            "input_refs": plan()["input_refs"],
            "parent": None,
        }
        assert encode(row["assignment"]) == encode(expected)
        record = capture(row, metric_decimal="0" if trial == 1 else "1")
        # Original bytes, including whitespace, are part of the receipt identity.
        payload = ingestion(row, encode(record) + b"\n")
        result = call(tmp_path, "ingest", **payload)
        assert result["revision"] == 2 * trial
        assert result["decision"] == "score"
        counts(result, spent=trial)
        receipt = {
            **{k: v for k, v in record.items() if k not in {"split_digest", "validator_digest"}},
            "kind": "stage_receipt",
            "version": 1,
            "capture_digest": payload["capture_digest"],
        }
        assert encode(result["receipt"]) == encode(receipt)
        if trial == 1:
            first, first_ingest, first_receipt = row, payload, receipt
    status = call(tmp_path, "status")
    assert status["best"]["trial_id"] == 2
    assert status["best"]["value_decimal"] == "1"
    counts(status, spent=7)
    frozen = snapshot(tmp_path)
    assert allocate(tmp_path)["assignment"] == first["assignment"]
    assert call(tmp_path, "ingest", **first_ingest)["receipt"] == first_receipt
    assert (
        call(tmp_path, "lookup", request_id="request-a", slot="000001")["receipt"] == first_receipt
    )
    assert (
        call(tmp_path, "lookup", request_id="request-b", slot="000001")["assignment"]["trial_id"]
        == 7
    )
    assert snapshot(tmp_path) == frozen
    refuse(tmp_path, "allocate", **allocation(training_seed=1))
    refuse(tmp_path, "allocate", **allocation(14, request_id="third"))
    refuse(tmp_path, "ingest", **ingestion(first, capture(first, metric_decimal="0")))
    refuse(tmp_path, "ingest", **{**first_ingest, "capture_utf8": payload["capture_utf8"]})
    refuse(tmp_path, "lookup", request_id="missing", slot="000001")


def test_hold_evidence_blocks_then_reconciles_once(tmp_path):
    init(tmp_path)
    row = allocate(tmp_path)
    bad = ingestion(row, capture(row, split_digest=digest("other")))
    held = call(tmp_path, "ingest", **bad)
    assert held["decision"] == "hold" and held["receipt"] is None
    assert held["revision"] == 2
    counts(held, spent=1, pending=1)
    frozen = snapshot(tmp_path)
    assert call(tmp_path, "ingest", **bad)["revision"] == 2
    assert allocate(tmp_path)["assignment"] == row["assignment"]
    assert snapshot(tmp_path) == frozen
    assert call(tmp_path, "status")["best"] is None
    refuse(tmp_path, "allocate", **allocation(2, slot="000002"))
    refuse(tmp_path, "ingest", **ingestion(row))
    good = ingestion(row, expected_revision=2)
    accepted = call(tmp_path, "ingest", **good)
    assert accepted["decision"] == "score"
    counts(accepted, spent=1)
    assert call(tmp_path, "ingest", **good)["revision"] == 3
    state = (tmp_path / "state" / "bo_state.json").read_bytes()
    assert all(fields["capture_digest"].encode() in state for fields in (bad, good))


def test_configuration_failure_is_unranked(tmp_path):
    init(tmp_path, trial_cap=1)
    row = allocate(tmp_path)
    fields = ingestion(row, failed(row), 2)
    result = call(tmp_path, "ingest", **fields)
    assert result["decision"] == "failed_unscored"
    assert "metric_decimal" not in result["receipt"]
    assert call(tmp_path, "status")["best"] is None
    counts(result, spent=1, cap=1)
    assert call(tmp_path, "ingest", **fields)["revision"] == 2


def test_two_writers_at_last_slot(tmp_path):
    init(tmp_path, trial_cap=1)

    def attempt(request):
        return invoke(
            tmp_path,
            encode({"operation": "allocate", "version": 1, **allocation(request_id=request)}),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, ("alpha", "beta")))
    assert sorted(bool(code) for code, _ in outcomes) == [False, True], outcomes
    winner = next(reply for code, reply in outcomes if not code)
    assert winner["assignment"]["trial_id"] == 1
    status = call(tmp_path, "status")
    counts(status, spent=1, pending=1, cap=1)
    assert status["revision"] == 1


def test_duplicate_and_invalid_wire_data(tmp_path):
    encoded = encode({"version": 1, "operation": "init", "campaign_id": "demo", "plan": plan()})
    for raw in (
        encoded.replace(b'"epochs":20', b'"epochs":20,"epochs":20'),
        encoded.replace(b"0.0001", b"0.00010000000000000000001"),
        encoded.replace(b"0.0001", b"1e-500"),
        encoded.replace(b"0.0001", b"NaN"),
        b"{}{}",
        b"\xff",
    ):
        code, response = invoke(tmp_path, raw)
        assert code and response["ok"] is False, raw
        assert not list(tmp_path.iterdir())
    refuse(tmp_path, "init", campaign_id="demo", plan=plan(), extra=None)
    refuse(tmp_path, "validate", plan=plan(), version=True)
    refuse(tmp_path, "suggest", plan=plan())


@pytest.fixture(scope="module")
def protocol():
    spec = importlib.util.spec_from_file_location(
        "stage_protocol", CLIENT.parents[1] / "_shared" / "stage_protocol.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def transition(protocol, state, op, **fields):
    original = encode(state)
    request = {"version": 1, "operation": op, **fields}
    try:
        return protocol.transition(state, request)
    finally:
        assert encode(state) == original


def fresh(protocol, **updates):
    state, _ = transition(protocol, None, "init", campaign_id="demo", plan=plan(**updates))
    return state


@pytest.mark.parametrize(
    "updates",
    [
        {"case_contract_version": True},
        {"manifest_version": 2},
        {"ledger_version": 2},
        {"state_version": "0.6.0"},
        {"required_checks": ["contract", "contract"]},
        {"parameter_order": ["width", "rate"]},
        {"parameters": plan()["parameters"][:1]},
        {"fixed": {"rate": 0.006}},
        {"fixed": {"epochs": 9007199254740993}},
        {"storage": "remote"},
        {"automatic_retries": 1},
        {"pending_limit": 2},
        {"pending_limit": True},
        {"policy": "ordinary"},
        {"expires_after": 10},
        {"hard_timeout": 0},
        {"install_dependencies": False},
        {"split_digest": "development"},
        {"source_revision": ""},
        {"trial_cap": True},
        {"trial_cap": 0},
        {"objective": {**plan()["objective"], "direction": "ascending"}},
        {"objective": {**plan()["objective"], "inclusive_bounds": [1, 0]}},
    ],
)
def test_bad_plan(protocol, updates):
    with pytest.raises(ValueError):
        fresh(protocol, **updates)


@pytest.mark.parametrize(
    "updates",
    [
        {"expected_revision": 1},
        {"expected_revision": False},
        {"slot": "000000"},
        {"slot": "000002"},
        {"slot": 1},
        {"slot": "1"},
        {"slot": "１２３４５６"},
        {"request_id": ""},
        {"request_id": "../a"},
        {"params": {"rate": 0.1, "width": 64}},
        {"params": {"rate": True, "width": 64}},
        {"params": {"rate": 0.006, "width": 64.0}},
        {"params": {"rate": 0.006, "width": "64"}},
        {"params": {"rate": 0.006, "width": 64, "epochs": 20}},
        {"params": {"rate": 0.006}},
        {"training_seed": True},
        {"training_seed": -1},
        {"parent": {}},
        {"retry": 1},
    ],
)
def test_bad_allocation(protocol, updates):
    with pytest.raises(ValueError):
        transition(protocol, fresh(protocol), "allocate", **allocation(**updates))


def test_check_all_capture_claims(protocol):
    pending, row = transition(protocol, fresh(protocol), "allocate", **allocation())
    original = capture(row)
    checks = original["checks"]
    broken = [
        {"case_id": "model.request-b.000001"},
        {"attempt": True},
        {"attempt": 2},
        {"assignment_digest": digest("other")},
        {"source_revision": "other"},
        {"environment_digest": digest("other")},
        {"input_refs": list(reversed(original["input_refs"]))},
        {"parent": {}},
        {"split_digest": digest("other")},
        {"validator_digest": digest("other")},
        {"status": "failed"},
        {"outcome": "config_failed"},
        {"contract_check": {"passed": 1}},
        {"metric_unit": "percent"},
        {"checks": checks[:1]},
        {"checks": checks + checks},
        {"checks": [*checks[:1], {"name": "output", "passed": 1}]},
        {"checks": [*checks[:1], {"name": "output", "passed": False}]},
        *[
            {"resolved": {**original["resolved"], key: value}}
            for key, value in (
                ("fixed", {"epochs": 21}),
                ("searched", {"width": 64.0, "rate": 0.006}),
                ("seed", False),
            )
        ],
        *[
            {"metric_decimal": value}
            for value in (
                "1.01",
                "-0.0001",
                "1e-400",
                "0.90000000000000001",
                "9007199254740993",
                "NaN",
                "Infinity",
                True,
                None,
                0.9,
            )
        ],
    ]
    duplicated = encode(original).replace(
        b'"metric_decimal":', b'"metric_decimal":"0.25","metric_decimal":'
    )
    examples = [
        *(ingestion(row, {**original, **changes}) for changes in broken),
        ingestion(row, duplicated),
        ingestion(row, b"not-json"),
        ingestion(row, failed(row, status_reason=" \t "), 2),
        ingestion(row, failed(row, case_id="someone.else.000001"), 2),
        ingestion(row, failed(row, outcome="error"), 2),
        ingestion(row, original, 2),
        *(ingestion(row, original, code) for code in (3, 4, -9, 99)),
    ]
    for fields in examples:
        held, reply = transition(protocol, pending, "ingest", **fields)
        assert reply["decision"] == "hold" and reply["receipt"] is None, fields
        assert reply["revision"] == 2
        counts(reply, spent=1, pending=1)
        _, result = transition(protocol, held, "status")
        assert result["best"] is None
    with pytest.raises(ValueError):
        transition(protocol, pending, "ingest", **ingestion(row, capture_digest=digest("tampered")))


def test_revalidate_historical_evidence_before_replay(protocol):
    pending, row = transition(protocol, fresh(protocol), "allocate", **allocation())
    accepted, _ = transition(protocol, pending, "ingest", **ingestion(row))
    for path, value in [
        (("revision",), 3),
        (("plan", "controller_seed"), 18),
        (("rows", 0, "assignment", "trial_id"), 8),
        (("rows", 0, "assignment", "slot"), "000002"),
        (("rows", 0, "params", "width"), 64.0),
        (
            ("rows", 0, "events", 0, "capture_utf8"),
            encode(capture(row, metric_decimal="1")).decode(),
        ),
        (("rows", 0, "events", 0, "capture_digest"), digest("alternate")),
        (("rows", 0, "events", 0, "receipt", "metric_decimal"), "1"),
        (("rows", 0, "events", 0, "value_projection"), 1.0),
    ]:
        broken = deepcopy(accepted)
        target = broken
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = value
        for op, fields in (
            ("status", {}),
            ("allocate", allocation()),
            ("ingest", ingestion(row)),
            ("repair", {}),
        ):
            with pytest.raises(ValueError):
                transition(protocol, broken, op, **fields)


def test_exact_parent_and_prescribed_point(protocol):
    parent = {
        "origin": "synthetic-v1",
        "source_revision": "fixture-a",
        "case_id": "model.source.000001",
        "attempt": 1,
        "record_digest": digest("record"),
        "evidence_refs": [digest("evidence")],
        "decision_revision": 4,
    }
    start = fresh(protocol, purpose="confirmation", trial_cap=2)
    with pytest.raises(ValueError):
        transition(protocol, start, "allocate", **allocation())
    first = allocation(parent=parent, training_seed=31, request_id="child-1")
    state, row = transition(protocol, start, "allocate", **first)
    accepted, result = transition(protocol, state, "ingest", **ingestion(row))
    assert result["receipt"]["parent"] == parent
    second = allocation(2, parent=parent, training_seed=47, request_id="child-2")
    for changes in (
        {"parent": {**parent, "record_digest": digest("later")}},
        {"parent": {**parent, "decision_revision": 5}},
        {"params": {"rate": 0.005, "width": 64}},
    ):
        with pytest.raises(ValueError):
            transition(protocol, accepted, "allocate", **{**second, **changes})
    state, row = transition(protocol, accepted, "allocate", **second)
    final, result = transition(protocol, state, "ingest", **ingestion(row))
    assert result["receipt"]["resolved"]["seed"] == 47
    counts(result, spent=2, cap=2)
    for fields in (first, second):
        replayed, _ = transition(protocol, final, "allocate", **fields)
        assert encode(replayed) == encode(final)


def test_preserve_types_and_direction(protocol):
    p = plan()
    p["parameters"][1]["choices"] = [64, "64"]
    p["objective"]["direction"] = "minimize"
    state = fresh(protocol, **p)
    ids = []
    for trial, (width, value) in enumerate(((64, "0.5"), ("64", "0.125")), 1):
        fields = allocation(
            2 * trial - 2, slot=f"{trial:06}", params={"rate": 0.006, "width": width}
        )
        state, row = transition(protocol, state, "allocate", **fields)
        ids.append(row["assignment"]["parameter_digest"])
        state, _ = transition(
            protocol, state, "ingest", **ingestion(row, capture(row, metric_decimal=value))
        )
    assert len(set(ids)) == 2
    _, status = transition(protocol, state, "status")
    assert status["best"]["trial_id"] == 2
    assert status["best"]["value_decimal"] == "0.125"
