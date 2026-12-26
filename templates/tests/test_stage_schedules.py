"""Offline scheduling vectors for the portable CLI, with a fresh process on each call."""

import math
import random
from copy import deepcopy

import pytest
import test_stage_contract
from test_stage_contract import (
    allocation,
    call,
    digest,
    failed,
    fresh,
    ingestion,
    init,
    plan,
    refuse,
    snapshot,
    transition,
)

# Register the shared fixture under the name requested by the tests below.
protocol = test_stage_contract.protocol


def ordinary(**settings):
    return {
        "policy": "ordinary",
        "schedule": {
            "repeat": "allow",
            "training_seed": 0,
            "initial_random_trials": 6,
            "candidate_pool_size": 600,
            **settings,
        },
    }


def finite(*seeds):
    return {
        "policy": "finite",
        "trial_cap": 6,
        "parameter_order": ["head"],
        "parameters": [{"name": "head", "type": "categorical", "choices": ["A", "B", "C"]}],
        "schedule": {
            "training_seeds": list(seeds),
            "repeat": "none" if len(seeds) == 1 else "seed_major",
        },
    }


def confirmation():
    return {
        "policy": "confirmation",
        "purpose": "confirmation",
        "trial_cap": 2,
        "schedule": {
            "params": {"rate": 0.006, "width": 64},
            "parent": {
                "origin": "synthetic-v1",
                "source_revision": "fixture-a",
                "case_id": "model.source.000001",
                "attempt": 1,
                "record_digest": digest("record"),
                "evidence_refs": [digest("evidence")],
                "decision_revision": 4,
            },
            "training_seeds": [31, 47],
        },
    }


def request(index, **updates):
    return {
        "request_id": "request-a",
        "slot": f"{index + 1:06d}",
        "expected_revision": 2 * index,
        **updates,
    }


def test_ordinary_historical_warmup_and_native_proxy(tmp_path):
    init(tmp_path, **ordinary())
    draws = []
    for index in range(7):
        fields = (
            request(index) if index < 6 else request(0, request_id="second", expected_revision=12)
        )
        row = call(tmp_path, "suggest", **fields)
        assert row["assignment"]["trial_id"] == index + 1
        assert row["assignment"]["training_seed"] == 0
        assert row["fallback_reason"] is None
        draws.append(row)
        call(tmp_path, "ingest", **ingestion(row))
    assert [row["params"] for row in draws[:2]] == [
        {"rate": 0.0018945221469988914, "width": 64},
        {"rate": 0.006803545685322677, "width": 48},
    ]
    history = call(tmp_path, "history")
    assert history["best"]["trial_id"] == 1
    assert [row["strategy"] for row in history["history"]] == [
        *(["initial_random"] * 6),
        "surrogate_acquisition",
    ]
    assert [row["params"] for row in history["history"]] == [row["params"] for row in draws]
    before = snapshot(tmp_path)
    old = call(tmp_path, "suggest", **request(0))
    assert old["assignment"] == draws[0]["assignment"]
    assert old["strategy"] == "initial_random"
    assert old["counts"]["spent"] == 7
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("scale", ["linear", "log"])
def test_ordinary_typed_draw_and_unscored_fallback(tmp_path, scale):
    init(
        tmp_path,
        **ordinary(initial_random_trials=1),
        trial_cap=2,
        fixed={},
        parameter_order=["lr", "epochs"],
        parameters=[
            {"name": "lr", "type": "float", "bounds": [0.00001, 0.001], "scale": scale},
            {"name": "epochs", "type": "int", "bounds": [10, 40], "scale": "linear"},
        ],
    )
    for index in range(2):
        row = call(tmp_path, "suggest", **request(index))
        rng = random.Random(18 + index)
        rate = (
            math.exp(rng.uniform(math.log(0.00001), math.log(0.001)))
            if scale == "log"
            else rng.uniform(0.00001, 0.001)
        )
        assert row["params"] == {"lr": rate, "epochs": rng.randint(10, 40)}
        assert type(row["params"]["epochs"]) is int
        assert row["strategy"] == "initial_random"
        assert row["fallback_reason"] == ("no_usable_observations" if index else None)
        record = failed(row)
        record["resolved"]["fixed"] = {}
        result = call(tmp_path, "ingest", **ingestion(row, record, 2))
        assert result["decision"] == "failed_unscored"
        assert result["best"] is None
    assert call(tmp_path, "history")["history"][-1]["fallback_reason"] == "no_usable_observations"


@pytest.mark.parametrize("seeds", [(0,), (0, 1)])
def test_ordered_finite_exhaustion_and_replay(tmp_path, seeds):
    init(tmp_path, **finite(*seeds))
    expected = [(head, seed) for seed in seeds for head in "ABC"]
    for index, (head, seed) in enumerate(expected):
        row = call(tmp_path, "suggest", **request(index))
        assert row["strategy"] == "enumerate"
        assert row["params"] == {"head": head}
        assert row["assignment"]["training_seed"] == seed
        assert row["counts"]["allocatable"] == 0
        result = call(tmp_path, "ingest", **ingestion(row))
        assert result["counts"]["allocatable"] == len(expected) - index - 1
    assert result["counts"] == {
        "spent": len(expected),
        "pending": 0,
        "reserved": 0,
        "unused": 6 - len(expected),
        "unfilled": 6 - len(expected),
        "allocatable": 0,
    }
    assert result["coverage"] == {
        "unique_points": 3,
        "repeated_points": len(expected) - 3,
        "scheduled": len(expected),
    }
    refuse(tmp_path, "suggest", **request(len(expected)))
    before = snapshot(tmp_path)
    assert call(tmp_path, "suggest", **request(0))["params"] == {"head": "A"}
    assert snapshot(tmp_path) == before


def test_cartesian_product_preserves_choice_types_and_axis_order(protocol):
    settings = finite(0)
    settings.update(
        parameter_order=["width", "count"],
        parameters=[
            {"name": "width", "type": "categorical", "choices": [64, "64"]},
            {"name": "count", "type": "int", "bounds": [1, 2]},
        ],
    )
    state = fresh(protocol, **settings)
    for index, expected in enumerate([(64, 1), (64, 2), ("64", 1), ("64", 2)]):
        state, row = transition(protocol, state, "suggest", **request(index))
        assert (row["params"]["width"], row["params"]["count"]) == expected
        state, result = transition(protocol, state, "ingest", **ingestion(row))
    assert result["coverage"]["unique_points"] == 4
    assert result["counts"]["unused"] == 2
    assert result["counts"]["allocatable"] == 0


def test_confirmation_pins_params_parent_and_distinct_children(tmp_path):
    settings = confirmation()
    init(tmp_path, **settings)
    schedule = settings["schedule"]
    for index, seed in enumerate(schedule["training_seeds"]):
        row = call(tmp_path, "suggest", **request(index))
        assert row["strategy"] == "prescribed"
        assert row["params"] == schedule["params"]
        assert row["assignment"]["training_seed"] == seed
        assert row["assignment"]["trial_id"] == index + 1
        assert row["assignment"]["parent"] == schedule["parent"]
        result = call(tmp_path, "ingest", **ingestion(row))
        assert result["receipt"]["parent"] == schedule["parent"]
        changed = deepcopy(settings)
        changed["schedule"]["parent"]["decision_revision"] += 1
        refuse(tmp_path, "init", campaign_id="demo", plan=plan(**changed))
    assert result["coverage"] == {"unique_points": 1, "repeated_points": 1, "scheduled": 2}
    before = snapshot(tmp_path)
    for index in range(2):
        replay = call(tmp_path, "suggest", **request(index))
        assert replay["counts"]["spent"] == 2
        assert replay["assignment"]["trial_id"] == index + 1
    assert snapshot(tmp_path) == before


def test_wrong_command_stale_pending_and_extra_fields(tmp_path):
    init(tmp_path, **finite(0))
    refuse(tmp_path, "allocate", **allocation(params={"head": "A"}))
    refuse(tmp_path, "suggest", **request(0), params={"head": "A"})
    refuse(tmp_path, "suggest", **request(1, expected_revision=0))
    row = call(tmp_path, "suggest", **request(0))
    refuse(tmp_path, "suggest", **request(1, expected_revision=1))
    assert call(tmp_path, "suggest", **request(0)) == row
    call(tmp_path, "ingest", **ingestion(row))
    refuse(tmp_path, "suggest", **request(1, expected_revision=0))
    refuse(tmp_path, "suggest", **request(0, expected_revision=3))
    refuse(tmp_path, "suggest", **request(1, expected_revision=True))


def test_historical_schedule_is_recomputed(protocol):
    state = fresh(protocol, **finite(0, 1))
    state, row = transition(protocol, state, "suggest", **request(0))
    for key, value in (("strategy", "prescribed"), ("fallback_reason", "invented")):
        tampered = deepcopy(state)
        tampered["rows"][0][key] = value
        with pytest.raises(ValueError):
            transition(protocol, tampered, "status")
    for change in ("point", "seed"):
        tampered = deepcopy(state)
        first = tampered["rows"][0]
        if change == "point":
            first["params"] = {"head": "B"}
            first["assignment"]["parameter_digest"] = digest(first["params"])
        else:
            first["assignment"]["training_seed"] = 1
        with pytest.raises(ValueError):
            transition(protocol, tampered, "history")
    assert row["params"] == {"head": "A"}


def test_no_silent_policy_substitution(protocol, monkeypatch):
    state = fresh(protocol)
    with pytest.raises(ValueError):
        transition(protocol, state, "suggest", **request(0))
    state = fresh(protocol, **ordinary())
    with pytest.raises(ValueError):
        transition(protocol, state, "suggest", **request(0))

    def wrong_backend(plan, rows):
        return allocation()["params"], {"strategy": "initial_random", "surrogate_backend": "gp"}

    monkeypatch.setattr(protocol, "proposer", wrong_backend)
    with pytest.raises(ValueError):
        transition(protocol, state, "suggest", **request(0))


@pytest.mark.parametrize(
    "settings",
    [
        ordinary(initial_random_trials=True),
        ordinary(initial_random_trials=257),
        ordinary(candidate_pool_size=0),
        ordinary(candidate_pool_size=601),
        ordinary(repeat="none"),
        {**ordinary(), "trial_cap": 41},
        {**ordinary(), "purpose": "confirmation"},
        {**finite(0), "trial_cap": 257},
        {**finite(0), "schedule": {"training_seeds": [0]}},
        {**finite(0), "schedule": {"training_seeds": [0], "repeat": "seed_major"}},
        {**finite(0, 1), "schedule": {"training_seeds": [0, 1], "repeat": "none"}},
        finite(0, 0),
        finite(),
        finite(True),
        finite(*range(257)),
        {"policy": "finite", "schedule": finite(0)["schedule"]},
        {"schedule": finite(0)["schedule"]},
        {**confirmation(), "purpose": "search"},
        *[
            {**confirmation(), "schedule": {**confirmation()["schedule"], **update}}
            for update in (
                {"params": {"rate": 0.006, "width": "64"}},
                {"params": {"rate": 0.006, "width": 64.0}},
                {"params": {"rate": 0.0, "width": 64}},
                {"training_seeds": [1, 1]},
                {"parent": None},
            )
        ],
    ],
)
def test_invalid_schedule_is_refused_before_debit(protocol, settings):
    with pytest.raises(ValueError):
        fresh(protocol, **settings)


@pytest.mark.parametrize(
    "domain",
    [
        {"type": "float", "bounds": [0.001, 0.001], "scale": "log"},
        {"type": "float", "bounds": [0.0, 1.0], "scale": "log"},
        {"type": "float", "bounds": [0.1, 0.5], "scale": "unknown"},
        {"type": "int", "bounds": [10.0, 40]},
        {"type": "int", "bounds": [True, 40]},
        {"type": "int", "bounds": [1, 2], "scale": "log"},
        {"type": "int", "bounds": [1, 2], "when": {"width": 64}},
        {"type": "bool"},
        {"type": "categorical", "choices": [64, 64.0]},
    ],
)
def test_invalid_domain(protocol, domain):
    with pytest.raises(ValueError):
        fresh(protocol, **ordinary(), parameters=[{"name": "x", **domain}], parameter_order=["x"])
