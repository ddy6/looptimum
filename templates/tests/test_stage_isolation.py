"""A stage is a separate local protocol, never a legacy optimizer backend."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import test_stage_contract as vectors

TEMPLATES = Path(__file__).resolve().parents[1]
COPY = TEMPLATES / "_shared/vendor_copy.py"


def command(script, *args, raw=b""):
    return subprocess.run(
        [sys.executable, "-BES", str(script), *map(str, args)],
        input=raw,
        capture_output=True,
        timeout=15,
    )


@pytest.mark.parametrize("variant", ["bo_client", "bo_client_demo", "bo_client_full"])
def test_ordinary_commands_refuse_stage_roots_before_writes(tmp_path, variant):
    vectors.init(tmp_path)
    vectors.allocate(tmp_path)
    before = vectors.snapshot(tmp_path)
    for verb in ("status", "suggest", "validate", "reset", "restore", "prune-archives"):
        result = command(TEMPLATES / variant / "run_bo.py", verb, "--project-root", tmp_path)
        assert result.returncode and b"stage protocol" in result.stderr, (verb, result.stderr)
        assert before == vectors.snapshot(tmp_path)


def test_missing_markers_do_not_allow_normalization(tmp_path):
    vectors.init(tmp_path)
    for path in (".looptimum-stage.json", "state/stage_view.json"):
        (tmp_path / path).unlink()
    before = vectors.snapshot(tmp_path)
    result = command(vectors.CLIENT, "suggest", "--project-root", tmp_path)
    assert result.returncode and b"Stage ledger" in result.stderr
    assert before == vectors.snapshot(tmp_path)


def test_redirected_legacy_writes_and_copy_refused(tmp_path):
    legacy = tmp_path / "ordinary"
    root = tmp_path / "separate"
    root.mkdir()
    vectors.init(root)
    shutil.copytree(TEMPLATES / "bo_client", legacy)
    shutil.copytree(TEMPLATES / "_shared/schemas", tmp_path / "_shared/schemas")
    path = legacy / "bo_config.json"
    cfg = json.loads(path.read_bytes())
    cfg["paths"]["state_file"] = str(root / "state/bo_state.json")
    path.write_text(json.dumps(cfg))
    before = vectors.snapshot(tmp_path)
    for verb in ("suggest", "reset", "status"):
        result = command(vectors.CLIENT, verb, "--project-root", legacy)
        assert result.returncode and b"stage protocol" in result.stderr
    result = command(COPY, TEMPLATES / "bo_client", root / "new")
    assert result.returncode and b"stage protocol" in result.stderr
    assert before == vectors.snapshot(tmp_path)


def test_stage_refuses_ordinary_project(tmp_path):
    shutil.copytree(TEMPLATES / "bo_client", tmp_path, dirs_exist_ok=True)
    vectors.refuse(tmp_path, "init", campaign_id="demo", plan=vectors.plan())
    vectors.refuse(tmp_path, "status")


def test_generated_controller_uses_same_assignments_and_receipts(tmp_path, monkeypatch):
    controller = tmp_path / "controller"
    root = tmp_path / "stage"
    root.mkdir()
    copied = command(COPY, TEMPLATES / "bo_client", controller)
    assert not copied.returncode, copied.stderr
    vectors.init(root)
    assignment = vectors.allocate(root)
    monkeypatch.setattr(vectors, "CLIENT", controller / "run_bo.py")
    assert vectors.allocate(root) == assignment
    receipt = vectors.call(root, "ingest", **vectors.ingestion(assignment))
    assert receipt["decision"] == "score"
    before = vectors.snapshot(root)
    monkeypatch.setattr(vectors, "CLIENT", TEMPLATES / "bo_client/run_bo.py")
    assert vectors.call(root, "ingest", **vectors.ingestion(assignment)) == receipt
    assert vectors.snapshot(root) == before


def test_copy_refuses_nested_stage_evidence(tmp_path):
    legacy = tmp_path / "ordinary"
    root = tmp_path / "stage"
    root.mkdir()
    vectors.init(root)
    shutil.copytree(TEMPLATES / "bo_client", legacy)
    root.rename(legacy / "nested")
    before = vectors.snapshot(tmp_path)
    result = command(COPY, legacy, tmp_path / "new")
    assert result.returncode and b"stage evidence" in result.stderr
    assert before == vectors.snapshot(tmp_path)


@pytest.mark.parametrize("redirect", [False, True])
def test_derived_trial_path_cannot_enter_another_stage(tmp_path, redirect):
    legacy = tmp_path / "ordinary"
    shutil.copytree(TEMPLATES / "bo_client", legacy)
    shutil.copytree(TEMPLATES / "_shared/schemas", tmp_path / "_shared/schemas")
    trials = tmp_path / "trials"
    trials.mkdir()
    target = trials / "trial_1"
    stage = tmp_path / "separate" if redirect else target
    stage.mkdir()
    vectors.init(stage)
    if redirect:
        target.symlink_to(stage, target_is_directory=True)
    path = legacy / "bo_config.json"
    config = json.loads(path.read_bytes())
    config["paths"]["trials_dir"] = str(trials)
    path.write_text(json.dumps(config))
    before = vectors.snapshot(tmp_path)
    result = command(vectors.CLIENT, "suggest", "--project-root", legacy)
    assert result.returncode and b"stage protocol" in result.stderr, result.stderr
    assert vectors.snapshot(tmp_path) == before


def test_damaged_nested_stage_cannot_be_copied_or_reset(tmp_path):
    legacy = tmp_path / "ordinary"
    stage = tmp_path / "separate"
    stage.mkdir()
    vectors.init(stage)
    (stage / ".looptimum-stage.json").unlink()
    (stage / "state/stage_view.json").unlink()
    shutil.copytree(TEMPLATES / "bo_client", legacy)
    parent = legacy / "state/trials/unknown"
    parent.parent.mkdir(exist_ok=True, parents=True)
    stage.rename(parent)
    before = vectors.snapshot(tmp_path)
    for result in (
        command(COPY, legacy, tmp_path / "fresh"),
        command(vectors.CLIENT, "reset", "--yes", "--project-root", legacy),
    ):
        assert result.returncode and b"Stage ledger" in result.stderr, result.stderr
    assert vectors.snapshot(tmp_path) == before
