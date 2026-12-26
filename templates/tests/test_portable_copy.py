from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PORTABLE_COPY_TOOL = REPO_ROOT / "templates" / "_shared" / "vendor_copy.py"
RUNTIME_MODULES = {
    "ax_contract.py",
    "ax_space.py",
    "contract.py",
    "constraints.py",
    "objectives.py",
    "archives.py",
    "governance.py",
    "runtime.py",
    "runtime_paths.py",
    "controller_operations.py",
    "search_space.py",
    "observations_io.py",
    "optimizer_backend.py",
    "optimizer_ax.py",
    "optimizer_ax_worker.py",
    "gp_fit.py",
}
SCHEMAS = {
    "constraints.schema.json",
    "ingest_payload.schema.json",
    "objective_schema.schema.json",
    "search_space.schema.json",
    "suggestion_payload.schema.json",
}


def _run(command: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True)


@pytest.mark.parametrize("variant", ["bo_client", "bo_client_full", "bo_client_demo"])
def test_portable_copy_is_self_contained_and_validates_from_an_empty_destination(
    tmp_path: Path,
    variant: str,
) -> None:
    destination = tmp_path / "controller"
    copied = _run(
        [
            sys.executable,
            str(PORTABLE_COPY_TOOL),
            str(REPO_ROOT / "templates" / variant),
            str(destination),
        ],
        cwd=REPO_ROOT,
    )
    assert copied.returncode == 0, copied.stderr
    assert "Created portable Looptimum controller" in copied.stdout

    vendor_root = destination / "vendor" / "looptimum_shared"
    expected_modules = RUNTIME_MODULES - (
        {"optimizer_ax.py", "optimizer_ax_worker.py", "gp_fit.py"}
        if variant == "bo_client_demo"
        else set()
    )
    if variant == "bo_client":
        expected_modules |= {"stage_protocol.py", "stage_store.py"}
        assert (vendor_root / "schemas/stage/request.schema.json").is_file()
    assert {path.name for path in vendor_root.glob("*.py")} == expected_modules
    assert {path.name for path in (vendor_root / "schemas").glob("*.json")} == SCHEMAS

    controller_source = (destination / "run_bo.py").read_text(encoding="utf-8")
    assert '_TEMPLATE_DIR / "vendor" / "looptimum_shared" / filename' in controller_source
    assert "../_shared" not in controller_source

    config = json.loads((destination / "bo_config.json").read_text(encoding="utf-8"))
    schema_paths = {value for key, value in config["paths"].items() if key.endswith("_schema_file")}
    assert schema_paths == {f"vendor/looptimum_shared/schemas/{schema}" for schema in SCHEMAS}

    validated = _run(
        [
            sys.executable,
            "run_bo.py",
            "validate",
            "--project-root",
            str(destination),
        ],
        cwd=destination,
    )
    assert validated.returncode == 0, validated.stderr
    assert "Validation passed." in validated.stdout
