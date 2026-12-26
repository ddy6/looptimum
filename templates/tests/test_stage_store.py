"""Publication boundaries, recoverable views and refusal of redirected storage."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_stage_contract import (
    CLIENT,
    allocate,
    allocation,
    call,
    encode,
    ingestion,
    init,
    plan,
    refuse,
    snapshot,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Requires local POSIX storage")
MARKER = ".looptimum-stage.json"
STATE = "state/bo_state.json"
VIEW = "state/stage_view.json"

# Exit in another process so that file descriptors, Python cleanup and unwinding
# cannot hide the effects of interruption before or after a real rename.
CHILD = """
import os, runpy, sys
script, root, phase = sys.argv[1:]
replace, mkdir = os.replace, os.mkdir

def crash_mkdir(path, *args, **kwargs):
    if phase == "init" and path == "state":
        os._exit(77)
    mkdir(path, *args, **kwargs)

committed = False
def crash_replace(src, dst, **kwargs):
    global committed
    if phase == "before_view" and dst == "stage_view.json":
        os._exit(77)
    if phase == "unwitnessed" and dst == ".looptimum-stage.json" and not committed:
        os._exit(77)
    if phase == "before_marker" and dst == ".looptimum-stage.json" and committed:
        os._exit(77)
    if phase == "before" and dst == "bo_state.json":
        os._exit(77)
    replace(src, dst, **kwargs)
    if dst == "bo_state.json":
        committed = True
    if (phase == "committed" and dst == "bo_state.json") or (phase == "projected" and dst == "stage_view.json"):
        os._exit(77)

os.replace, os.mkdir = crash_replace, crash_mkdir
sys.path.insert(0, os.path.dirname(script))
sys.argv = [script, "stage", "--project-root", root]
runpy.run_path(script, run_name="__main__")
"""


def interrupt(root, phase, operation, **fields):
    child = subprocess.run(
        [sys.executable, "-IB", "-c", CHILD, str(CLIENT), str(root), phase],
        input=encode({"version": 1, "operation": operation, **fields}),
        capture_output=True,
        timeout=15,
    )
    assert child.returncode == 77 and not child.stdout, child.stderr


@pytest.mark.parametrize(
    "phase", ["before", "committed", "before_view", "projected", "before_marker"]
)
@pytest.mark.parametrize("operation", ["allocate", "ingest"])
def test_recover_exactly_one_commit(tmp_path, operation, phase):
    init(tmp_path)
    fields = allocation() if operation == "allocate" else ingestion(allocate(tmp_path))
    interrupt(tmp_path, phase, operation, **fields)
    interrupted = snapshot(tmp_path)
    prior = int(operation == "ingest")
    committed = phase != "before"
    status = call(tmp_path, "status")
    assert status["revision"] == prior + int(committed)
    assert status["counts"]["spent"] == int(prior or committed)
    assert status["counts"]["pending"] == int(prior != int(committed))
    assert status["counts"]["allocatable"] == 0
    assert status["repair_required"] is True
    assert status["view_status"] == (
        "stale" if phase in ("committed", "before_view") else "current"
    )
    if committed:
        replay = call(tmp_path, operation, **fields)
        assert replay["revision"] == status["revision"]
        assert replay["launch_authorized"] is False
    else:
        refuse(tmp_path, operation, **fields)
    assert snapshot(tmp_path) == interrupted

    canonical = (tmp_path / STATE).stat().st_ino
    fixed = call(tmp_path, "repair")
    assert fixed["repair_required"] is False
    assert fixed["view_status"] == "current"
    assert (tmp_path / STATE).stat().st_ino == canonical
    assert not list(tmp_path.rglob(".stage-tmp-*"))
    assert call(tmp_path, operation, **fields)["revision"] == prior + 1
    finished = snapshot(tmp_path)
    call(tmp_path, operation, **fields)
    call(tmp_path, "repair")
    assert snapshot(tmp_path) == finished


def test_init_does_not_resume_from_a_partial_root(tmp_path):
    request = {"campaign_id": "demo", "plan": plan()}
    interrupt(tmp_path, "init", "init", **request)
    assert (tmp_path / MARKER).is_file()
    refuse(tmp_path, "status")
    refuse(tmp_path, "repair")
    refuse(tmp_path, "init", **request)


@pytest.mark.parametrize("fault", ["missing", "stale", "conflict"])
def test_explicit_repair_only_of_derivable_projections(tmp_path, fault):
    init(tmp_path)
    view = tmp_path / VIEW
    old = view.read_bytes()
    allocated = allocate(tmp_path)
    latest = view.read_bytes()
    if fault == "missing":
        view.unlink()
    elif fault == "stale":
        view.write_bytes(old)
    else:
        overlay = json.loads(latest)
        overlay["revision"] = 0
        view.write_bytes(encode(overlay))
        refuse(tmp_path, "repair")
        refuse(tmp_path, "status")
        return
    before = snapshot(tmp_path)
    assert call(tmp_path, "status")["view_status"] == fault
    assert allocate(tmp_path)["assignment"] == allocated["assignment"]
    assert snapshot(tmp_path) == before
    refuse(tmp_path, "ingest", **ingestion(allocated))
    call(tmp_path, "repair")
    assert view.read_bytes() == latest
    assert snapshot(tmp_path)[Path(STATE)] == before[Path(STATE)]


@pytest.mark.parametrize("artifact", [MARKER, STATE, VIEW])
@pytest.mark.parametrize("alias", ["symbolic", "hard"])
def test_refuse_file_aliases(tmp_path, artifact, alias):
    root = tmp_path / "root"
    root.mkdir()
    init(root)
    path = root / artifact
    external = tmp_path / "external"
    if alias == "symbolic":
        path.rename(external)
        path.symlink_to(external)
    else:
        os.link(path, external)
    original = external.read_bytes()
    refuse(root, "repair")
    refuse(root, "allocate", **allocation())
    assert external.read_bytes() == original


@pytest.mark.parametrize("fault", ["root", "state", "nested", "legacy", "debris"])
def test_root_ownership(tmp_path, fault):
    root = tmp_path / "root"
    root.mkdir()
    if fault == "legacy":
        (root / "bo_config.json").write_bytes(b"{}")
    else:
        init(root)
        if fault == "root":
            alias = tmp_path / "alias"
            alias.symlink_to(root, target_is_directory=True)
            root = alias
        elif fault == "state":
            state = root / "state"
            state.rename(tmp_path / "redirect")
            state.symlink_to(tmp_path / "redirect", target_is_directory=True)
        elif fault == "nested":
            root = root / "nested"
            root.mkdir()
        else:
            (root / "state" / (".stage-tmp-" + "f" * 32)).write_text("unowned")
    refuse(root, "init", campaign_id="demo", plan=plan())
    refuse(root, "repair")


@pytest.mark.parametrize("artifact", [MARKER, STATE])
@pytest.mark.parametrize("fault", ["missing", "replaced", "modified"])
def test_missing_or_changed_witnessed_content_refuses(tmp_path, artifact, fault):
    init(tmp_path)
    allocate(tmp_path)
    path = tmp_path / artifact
    if fault == "missing":
        path.unlink()
    elif fault == "replaced":
        other = path.with_suffix(".new")
        other.write_bytes(path.read_bytes())
        other.replace(path)
    else:
        path.write_bytes(path.read_bytes() + b" ")
    refuse(tmp_path, "status")
    refuse(tmp_path, "repair")
    refuse(tmp_path, "init", campaign_id="demo", plan=plan())


@pytest.mark.parametrize("phase", ["before", "before_view", "before_marker"])
def test_prepared_temp_tamper_does_not_delete_or_charge(tmp_path, phase):
    init(tmp_path)
    interrupt(tmp_path, phase, "allocate", **allocation())
    (intent,) = tmp_path.rglob(".stage-tmp-*")
    intent.write_bytes(b"other bytes")
    refuse(tmp_path, "repair")
    refuse(tmp_path, "allocate", **allocation())
    assert intent.read_bytes() == b"other bytes"


def test_missing_view_with_unused_budget_cannot_advertise_capacity(tmp_path):
    init(tmp_path)
    (tmp_path / VIEW).unlink()
    status = call(tmp_path, "status")
    assert status["counts"]["allocatable"] == 0
    assert status["counts"]["unused"] == 7
    assert call(tmp_path, "repair")["counts"]["allocatable"] == 7


def test_unpublished_prepare_cannot_establish_ownership_of_temporary_state(tmp_path):
    init(tmp_path)
    original = (tmp_path / STATE).read_bytes()
    interrupt(tmp_path, "unwitnessed", "allocate", **allocation())
    # Neither the proposed state nor its witness was published. Preserve both
    # for investigation and never infer the debit from an untrusted artifact.
    assert len(list(tmp_path.rglob(".stage-tmp-*"))) == 2
    assert (tmp_path / STATE).read_bytes() == original
    refuse(tmp_path, "status")
    refuse(tmp_path, "repair")
    refuse(tmp_path, "allocate", **allocation())
