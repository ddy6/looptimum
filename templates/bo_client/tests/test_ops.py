from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from ordinary_test_helpers import parse_suggestion, run_cmd

_LOCK_HOLDER_SCRIPT = "\n".join(
    [
        "import fcntl",
        "import pathlib",
        "import sys",
        "import time",
        "path = pathlib.Path(sys.argv[1])",
        "path.parent.mkdir(parents=True, exist_ok=True)",
        "handle = path.open('a+', encoding='utf-8')",
        "fcntl.flock(handle.fileno(), fcntl.LOCK_EX)",
        "print('LOCKED', flush=True)",
        "time.sleep(30)",
    ]
)


def _start_lock_holder(lock_path: Path) -> subprocess.Popen[str]:
    holder = subprocess.Popen(
        [sys.executable, "-c", _LOCK_HOLDER_SCRIPT, str(lock_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    ready = holder.stdout.readline().strip()
    assert ready == "LOCKED"
    return holder


def _stop_lock_holder(holder: subprocess.Popen[str]) -> None:
    if holder.poll() is None:
        holder.terminate()
        try:
            holder.wait(timeout=5)
        except subprocess.TimeoutExpired:
            holder.kill()
            holder.wait(timeout=5)


def _conditional_parameter_space() -> dict:
    return {
        "parameters": [
            {
                "name": "momentum",
                "type": "float",
                "bounds": [0.0, 0.99],
                "when": {"gate": 1},
            },
            {"name": "x", "type": "float", "bounds": [0.0, 1.0]},
            {"name": "gate", "type": "int", "bounds": [0, 1]},
        ]
    }


def _write_weighted_sum_objective_schema(project_root: Path) -> None:
    (project_root / "objective_schema.json").write_text(
        json.dumps(
            {
                "primary_objective": {"name": "loss", "direction": "minimize"},
                "secondary_objectives": [{"name": "throughput", "direction": "maximize"}],
                "scalarization": {
                    "policy": "weighted_sum",
                    "weights": {"loss": 1.0, "throughput": 1.0},
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def _write_import_csv(
    path: Path,
    *,
    fieldnames: list[str],
    rows: list[dict[str, object]],
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_import_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def _read_event_log(project_root: Path) -> list[dict[str, object]]:
    path = project_root / "state" / "event_log.jsonl"
    assert path.exists()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_report_generates_json_and_markdown(template_copy) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": 0.25},
        "status": "ok",
    }
    path = template_copy / "examples" / "_report_result.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(path))

    out = run_cmd(template_copy, "report", "--top-n", "3")
    assert "Generated report files:" in out.stdout

    report_json = template_copy / "state" / "report.json"
    report_md = template_copy / "state" / "report.md"
    assert report_json.exists()
    assert report_md.exists()

    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["objective"]["name"] == "loss"
    assert report["counts"]["observations"] == 1
    assert report["best"]["trial_id"] == suggestion["trial_id"]
    assert report["top_trials"][0]["trial_id"] == suggestion["trial_id"]
    assert isinstance(report["top_trials"][0]["suggested_at"], float)
    assert isinstance(report["top_trials"][0]["completed_at"], float)
    assert isinstance(report["top_trials"][0]["artifact_path"], str)
    assert report["terminal_trials"] == []
    assert report["objective_trace"][0]["artifact_path"] == report["top_trials"][0]["artifact_path"]
    assert "Looptimum Report" in report_md.read_text(encoding="utf-8")


def test_report_includes_multi_objective_pareto_and_manifest_metadata(template_copy) -> None:
    _write_weighted_sum_objective_schema(template_copy)

    first = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    first_payload = {
        "trial_id": first["trial_id"],
        "params": first["params"],
        "objectives": {"loss": 0.3, "throughput": 2.0},
        "status": "ok",
    }
    first_path = template_copy / "examples" / "_report_multi_objective_first.json"
    first_path.write_text(json.dumps(first_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(first_path))

    second = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    second_payload = {
        "trial_id": second["trial_id"],
        "params": second["params"],
        "objectives": {"loss": 0.2, "throughput": 1.0},
        "status": "ok",
    }
    second_path = template_copy / "examples" / "_report_multi_objective_second.json"
    second_path.write_text(json.dumps(second_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(second_path))

    run_cmd(template_copy, "report", "--top-n", "5")
    report = json.loads((template_copy / "state" / "report.json").read_text(encoding="utf-8"))
    report_md = (template_copy / "state" / "report.md").read_text(encoding="utf-8")

    assert report["objective"]["best_objective_name"] == "scalarized"
    assert report["objective"]["scalarization_policy"] == "weighted_sum"
    assert report["objective_config"]["objective_names"] == ["loss", "throughput"]
    assert report["best"]["trial_id"] == first["trial_id"]
    assert report["best"]["objective_vector"] == first_payload["objectives"]

    top_by_trial = {int(row["trial_id"]): row for row in report["top_trials"]}
    assert top_by_trial[first["trial_id"]]["objective_value"] == 0.3
    assert top_by_trial[first["trial_id"]]["scalarized_objective"] == pytest.approx(-0.85)
    assert top_by_trial[first["trial_id"]]["objective_vector"] == first_payload["objectives"]
    assert top_by_trial[second["trial_id"]]["objective_vector"] == second_payload["objectives"]

    assert report["pareto_front"]["trial_ids"] == [first["trial_id"], second["trial_id"]]
    trace_by_trial = {int(row["trial_id"]): row for row in report["objective_trace"]}
    assert trace_by_trial[first["trial_id"]]["objective_vector"] == first_payload["objectives"]
    assert trace_by_trial[second["trial_id"]]["objective_vector"] == second_payload["objectives"]

    manifest = json.loads(
        (
            template_copy / "state" / "trials" / f"trial_{first['trial_id']}" / "manifest.json"
        ).read_text(encoding="utf-8")
    )
    assert manifest["objective_name"] == "loss"
    assert manifest["objective_vector"] == first_payload["objectives"]
    assert manifest["scalarization_policy"] == "weighted_sum"
    assert manifest["scalarized_objective"] == pytest.approx(-0.85)

    assert "Pareto Front" in report_md
    assert "weighted_sum" in report_md


def test_report_carries_traceability_for_failed_or_ejected_trials(template_copy) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": None},
        "status": "timeout",
        "penalty_objective": 1234.0,
    }
    path = template_copy / "examples" / "_report_timeout_result.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(path))

    run_cmd(template_copy, "report", "--top-n", "3")
    report = json.loads((template_copy / "state" / "report.json").read_text(encoding="utf-8"))

    assert len(report["terminal_trials"]) == 1
    terminal = report["terminal_trials"][0]
    assert terminal["trial_id"] == suggestion["trial_id"]
    assert terminal["status"] == "timeout"
    assert terminal["terminal_reason"] == "status=timeout"
    assert isinstance(terminal["suggested_at"], float)
    assert isinstance(terminal["completed_at"], float)
    assert terminal["penalty_objective"] == 1234.0
    assert isinstance(terminal["artifact_path"], str)


def test_report_and_csv_handle_conditional_param_omission_across_trials(template_copy) -> None:
    (template_copy / "parameter_space.json").write_text(
        json.dumps(_conditional_parameter_space(), indent=2), encoding="utf-8"
    )
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["seed"] = 3
    cfg["initial_random_trials"] = 2
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    first = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    assert first["params"]["gate"] == 0
    first_payload = {
        "trial_id": first["trial_id"],
        "params": {**first["params"], "momentum": 0.41},
        "objectives": {"loss": 0.3},
        "status": "ok",
    }
    first_path = template_copy / "examples" / "_report_conditional_first.json"
    first_path.write_text(json.dumps(first_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(first_path))

    second = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    assert second["params"]["gate"] == 1
    assert set(second["params"]) == {"gate", "momentum", "x"}
    second_payload = {
        "trial_id": second["trial_id"],
        "params": second["params"],
        "objectives": {"loss": 0.2},
        "status": "ok",
    }
    second_path = template_copy / "examples" / "_report_conditional_second.json"
    second_path.write_text(json.dumps(second_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(second_path))

    run_cmd(template_copy, "report", "--top-n", "3")

    with (template_copy / "state" / "observations.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        rows = {int(row["trial_id"]): row for row in csv.DictReader(handle)}
    assert rows[first["trial_id"]]["param_momentum"] == ""
    assert rows[second["trial_id"]]["param_momentum"] != ""

    report = json.loads((template_copy / "state" / "report.json").read_text(encoding="utf-8"))
    top_by_trial = {int(row["trial_id"]): row for row in report["top_trials"]}
    assert top_by_trial[first["trial_id"]]["params"] == first["params"]
    assert top_by_trial[second["trial_id"]]["params"] == second["params"]


def _seed_runtime_artifacts_for_reset(template_copy: Path) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": 0.42},
        "status": "ok",
    }
    result_path = template_copy / "examples" / "_reset_seed_result.json"
    result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(result_path))
    run_cmd(template_copy, "report", "--top-n", "3")
    (template_copy / "examples" / "_demo_result.json").write_text("{}", encoding="utf-8")


def _seed_legacy_archive_for_listing(template_copy: Path, archive_id: str = "reset-legacy") -> Path:
    archive_root = template_copy / "state" / "reset_archives" / archive_id
    (archive_root / "state" / "trials" / "trial_legacy").mkdir(parents=True, exist_ok=True)
    (archive_root / "state" / "bo_state.json").write_text("{}", encoding="utf-8")
    (archive_root / "state" / "trials" / "trial_legacy" / "manifest.json").write_text(
        "{}",
        encoding="utf-8",
    )
    (archive_root / "examples").mkdir(parents=True, exist_ok=True)
    (archive_root / "examples" / "_demo_result.json").write_text("{}", encoding="utf-8")
    return archive_root


def _copy_runtime_artifacts_to_legacy_archive(
    template_copy: Path,
    archive_id: str = "reset-legacy",
) -> Path:
    archive_root = template_copy / "state" / "reset_archives" / archive_id
    for rel in (
        "state/bo_state.json",
        "state/observations.csv",
        "state/acquisition_log.jsonl",
        "state/event_log.jsonl",
        "state/report.json",
        "state/report.md",
        "state/trials",
        "examples/_demo_result.json",
    ):
        src = template_copy / rel
        if not src.exists():
            continue
        dst = archive_root / rel
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    return archive_root


def _write_runtime_marker_state(template_copy: Path, *, marker: str) -> None:
    state_dir = template_copy / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "bo_state.json").write_text(
        json.dumps({"schema_version": "0.3.0", "marker": marker}, indent=2),
        encoding="utf-8",
    )
    (state_dir / "report.json").write_text(
        json.dumps({"marker": marker}, indent=2), encoding="utf-8"
    )
    (state_dir / "report.md").write_text(f"marker={marker}\n", encoding="utf-8")
    trials_dir = state_dir / "trials"
    if trials_dir.exists():
        shutil.rmtree(trials_dir)
    (trials_dir / "trial_current").mkdir(parents=True, exist_ok=True)
    (trials_dir / "trial_current" / "manifest.json").write_text(
        json.dumps({"marker": marker}, indent=2),
        encoding="utf-8",
    )
    examples_dir = template_copy / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    (examples_dir / "_demo_result.json").write_text(
        json.dumps({"marker": marker}, indent=2),
        encoding="utf-8",
    )


def _set_archive_manifest_created_at(archive_root: Path, *, created_at: float) -> None:
    manifest_path = archive_root / "archive_manifest.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["created_at"] = created_at
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def test_reset_requires_yes_in_non_interactive_mode(template_copy) -> None:
    run_cmd(template_copy, "suggest")
    out = run_cmd(template_copy, "reset", expect_ok=False)
    assert out.returncode != 0
    assert "re-run with --yes" in out.stderr
    assert (template_copy / "state" / "bo_state.json").exists()


def test_import_observations_strict_csv_recomputes_best_and_writes_manifests(
    template_copy,
) -> None:
    import_path = template_copy / "examples" / "_import_seed.csv"
    _write_import_csv(
        import_path,
        fieldnames=[
            "source_trial_id",
            "status",
            "suggested_at",
            "completed_at",
            "param_x1",
            "param_x2",
            "objective_loss",
            "terminal_reason",
            "penalty_objective",
            "artifact_path",
        ],
        rows=[
            {
                "source_trial_id": "legacy-1",
                "status": "ok",
                "suggested_at": "100.0",
                "completed_at": "125.0",
                "param_x1": "0.25",
                "param_x2": "0.75",
                "objective_loss": "0.12",
                "terminal_reason": "",
                "penalty_objective": "",
                "artifact_path": "legacy/trial-1",
            },
            {
                "source_trial_id": "legacy-2",
                "status": "failed",
                "suggested_at": "200.0",
                "completed_at": "",
                "param_x1": "0.9",
                "param_x2": "0.1",
                "objective_loss": "",
                "terminal_reason": "",
                "penalty_objective": "",
                "artifact_path": "",
            },
        ],
    )

    out = run_cmd(template_copy, "import-observations", "--input-file", str(import_path))
    assert "Imported 2 observation(s) from examples/_import_seed.csv." in out.stdout
    assert "Format: csv. Observations=2 Next trial id=3" in out.stdout

    status = json.loads(run_cmd(template_copy, "status").stdout)
    assert status["observations"] == 2
    assert status["pending"] == 0
    assert status["next_trial_id"] == 3
    assert status["best"]["trial_id"] == 1

    state = json.loads((template_copy / "state" / "bo_state.json").read_text(encoding="utf-8"))
    assert [obs["trial_id"] for obs in state["observations"]] == [1, 2]
    assert state["observations"][0]["source_trial_id"] == "legacy-1"
    assert state["observations"][1]["source_trial_id"] == "legacy-2"

    manifest_one = json.loads(
        (template_copy / "state" / "trials" / "trial_1" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest_one["import_source"] == "examples/_import_seed.csv"
    assert manifest_one["import_format"] == "csv"
    assert manifest_one["source_trial_id"] == "legacy-1"

    manifest_two = json.loads(
        (template_copy / "state" / "trials" / "trial_2" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest_two["status"] == "failed"
    assert manifest_two["terminal_reason"] == "status=failed"
    assert isinstance(manifest_two["completed_at"], float)
    assert manifest_two["source_trial_id"] == "legacy-2"

    with (template_copy / "state" / "observations.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        rows = {int(row["trial_id"]): row for row in csv.DictReader(handle)}
    assert rows[1]["source_trial_id"] == "legacy-1"
    assert rows[2]["source_trial_id"] == "legacy-2"

    event_lines = (
        (template_copy / "state" / "event_log.jsonl").read_text(encoding="utf-8").splitlines()
    )
    import_events = [
        json.loads(line) for line in event_lines if '"event": "observations_imported"' in line
    ]
    assert len(import_events) == 1
    assert import_events[0]["accepted_count"] == 2
    assert import_events[0]["rejected_count"] == 0


def test_import_observations_rejects_when_pending_trials_exist(template_copy) -> None:
    parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    import_path = template_copy / "examples" / "_import_pending_block.jsonl"
    _write_import_jsonl(
        import_path,
        [
            {
                "source_trial_id": "legacy-3",
                "status": "ok",
                "params": {"x1": 0.5, "x2": 0.5},
                "objectives": {"loss": 0.4},
            }
        ],
    )

    out = run_cmd(
        template_copy,
        "import-observations",
        "--input-file",
        str(import_path),
        expect_ok=False,
    )
    assert out.returncode != 0
    assert "requires zero pending trials" in out.stderr

    status = json.loads(run_cmd(template_copy, "status").stdout)
    assert status["observations"] == 0
    assert status["pending"] == 1


def test_import_observations_permissive_writes_reject_report(template_copy) -> None:
    import_path = template_copy / "examples" / "_import_permissive.jsonl"
    _write_import_jsonl(
        import_path,
        [
            {
                "source_trial_id": "legacy-1",
                "status": "ok",
                "params": {"x1": 0.2, "x2": 0.8},
                "objectives": {"loss": 0.15},
            },
            {
                "source_trial_id": "legacy-2",
                "status": "ok",
                "params": {"bogus": 1.0},
                "objectives": {"loss": 0.4},
            },
        ],
    )

    out = run_cmd(
        template_copy,
        "import-observations",
        "--input-file",
        str(import_path),
        "--import-mode",
        "permissive",
    )
    assert "Imported 1 observation(s) from examples/_import_permissive.jsonl." in out.stdout
    assert "Rejected rows=1" in out.stdout

    report_line = next(
        line for line in out.stdout.splitlines() if line.startswith("Import report: ")
    )
    report_rel = report_line.split("Import report: ", 1)[1]
    report = json.loads((template_copy / report_rel).read_text(encoding="utf-8"))
    assert report["mode"] == "permissive"
    assert report["accepted_count"] == 1
    assert report["rejected_count"] == 1
    assert report["accepted_trial_ids"] == [1]
    assert report["rejected_rows"][0]["row_number"] == 2
    assert report["rejected_rows"][0]["source_trial_id"] == "legacy-2"

    status = json.loads(run_cmd(template_copy, "status").stdout)
    assert status["observations"] == 1
    assert status["pending"] == 0
    assert status["next_trial_id"] == 2

    event_lines = (
        (template_copy / "state" / "event_log.jsonl").read_text(encoding="utf-8").splitlines()
    )
    import_event = next(
        json.loads(line)
        for line in reversed(event_lines)
        if '"event": "observations_imported"' in line
    )
    assert import_event["import_mode"] == "permissive"
    assert import_event["accepted_count"] == 1
    assert import_event["rejected_count"] == 1
    assert import_event["import_report_path"] == report_rel
    assert import_event["reject_report_path"] == report_rel


def test_export_observations_jsonl_round_trips_after_reset(template_copy) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": 0.2},
        "status": "ok",
    }
    result_path = template_copy / "examples" / "_export_roundtrip_seed.json"
    result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(result_path))

    export_path = template_copy / "examples" / "_observations_roundtrip.jsonl"
    out = run_cmd(template_copy, "export-observations", "--output-file", str(export_path))
    assert "Exported 1 observation(s) to examples/_observations_roundtrip.jsonl." in out.stdout
    assert "Format: jsonl." in out.stdout

    exported_rows = [
        json.loads(line)
        for line in export_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(exported_rows) == 1
    assert exported_rows[0]["trial_id"] == 1
    assert exported_rows[0]["params"] == suggestion["params"]
    assert exported_rows[0]["objectives"] == {"loss": 0.2}
    assert exported_rows[0]["status"] == "ok"
    assert isinstance(exported_rows[0]["completed_at"], float)
    assert isinstance(exported_rows[0]["suggested_at"], float)
    assert isinstance(exported_rows[0]["artifact_path"], str)

    run_cmd(template_copy, "reset", "--yes", "--no-archive")
    run_cmd(template_copy, "import-observations", "--input-file", str(export_path))

    status = json.loads(run_cmd(template_copy, "status").stdout)
    assert status["observations"] == 1
    assert status["pending"] == 0
    assert status["next_trial_id"] == 2
    assert status["best"]["trial_id"] == 1


def test_reset_archives_by_default_and_clears_runtime_artifacts(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)

    out = run_cmd(template_copy, "reset", "--yes")
    assert "Campaign reset completed." in out.stdout
    assert "Archive:" in out.stdout
    assert "Restore hint:" in out.stdout

    assert not (template_copy / "state" / "bo_state.json").exists()
    assert not (template_copy / "state" / "observations.csv").exists()
    assert not (template_copy / "state" / "acquisition_log.jsonl").exists()
    assert not (template_copy / "state" / ".looptimum.lock").exists()
    assert not (template_copy / "state" / "report.json").exists()
    assert not (template_copy / "state" / "report.md").exists()
    assert not (template_copy / "state" / "trials").exists()
    assert not (template_copy / "examples" / "_demo_result.json").exists()

    event_log = template_copy / "state" / "event_log.jsonl"
    assert event_log.exists()
    lines = event_log.read_text(encoding="utf-8").splitlines()
    assert any('"event": "campaign_reset"' in line for line in lines)

    archives_root = template_copy / "state" / "reset_archives"
    archives = sorted(path for path in archives_root.iterdir() if path.is_dir())
    assert len(archives) == 1
    archive_dir = archives[0]
    manifest = json.loads((archive_dir / "archive_manifest.json").read_text(encoding="utf-8"))
    assert manifest["archive_id"] == archive_dir.name
    assert manifest["archive_type"] == "reset"
    assert {entry["source_rel"] for entry in manifest["entries"]} == {
        "state/bo_state.json",
        "state/observations.csv",
        "state/acquisition_log.jsonl",
        "state/event_log.jsonl",
        "state/.looptimum.lock",
        "state/report.json",
        "state/report.md",
        "state/trials",
        "examples/_demo_result.json",
    }
    assert (archive_dir / "state" / "bo_state.json").exists()
    assert (archive_dir / "state" / "trials").exists()
    assert (archive_dir / "examples" / "_demo_result.json").exists()


def test_reset_no_archive_skips_archive_creation(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)

    out = run_cmd(template_copy, "reset", "--yes", "--no-archive")
    assert "Campaign reset completed." in out.stdout
    assert "Archive: disabled" in out.stdout
    assert not (template_copy / "state" / "reset_archives").exists()


def test_list_archives_reports_empty_state(template_copy) -> None:
    out = run_cmd(template_copy, "list-archives")
    assert out.stdout.strip() == "No reset archives found under state/reset_archives."


def test_list_archives_reports_manifest_and_legacy_archives(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)
    legacy_archive = _seed_legacy_archive_for_listing(template_copy)

    run_cmd(template_copy, "reset", "--yes")
    archives_root = template_copy / "state" / "reset_archives"
    manifest_archives = sorted(
        path
        for path in archives_root.iterdir()
        if path.is_dir() and path.name != legacy_archive.name
    )
    assert len(manifest_archives) == 1
    manifest_archive = manifest_archives[0]

    out = run_cmd(template_copy, "list-archives")

    assert "Found 2 reset archive(s) under state/reset_archives:" in out.stdout
    assert f"- {manifest_archive.name} | status=ok | kind=manifest | created_at=" in out.stdout
    assert f"  path: state/reset_archives/{manifest_archive.name}" in out.stdout
    assert "  inventory: examples/_demo_result.json, state/.looptimum.lock" in out.stdout
    assert (
        f"- {legacy_archive.name} | status=legacy | kind=legacy | created_at=unknown" in out.stdout
    )
    assert f"  path: state/reset_archives/{legacy_archive.name}" in out.stdout
    assert "state/trials" in out.stdout


def test_restore_restores_manifest_archive_over_existing_runtime_state(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)

    run_cmd(template_copy, "reset", "--yes")
    archives_root = template_copy / "state" / "reset_archives"
    archive_dir = next(path for path in archives_root.iterdir() if path.is_dir())
    archived_state_text = (archive_dir / "state" / "bo_state.json").read_text(encoding="utf-8")
    archived_report_text = (archive_dir / "state" / "report.json").read_text(encoding="utf-8")

    _write_runtime_marker_state(template_copy, marker="current")

    out = run_cmd(
        template_copy,
        "restore",
        "--archive-id",
        archive_dir.name,
        "--yes",
    )
    assert "Campaign restore completed." in out.stdout
    assert f"Archive: state/reset_archives/{archive_dir.name}" in out.stdout
    assert "Overwritten artifacts:" in out.stdout
    assert "Ignored archived artifacts:" in out.stdout
    assert (template_copy / "state" / "bo_state.json").read_text(
        encoding="utf-8"
    ) == archived_state_text
    assert (template_copy / "state" / "report.json").read_text(
        encoding="utf-8"
    ) == archived_report_text

    status = json.loads(run_cmd(template_copy, "status").stdout)
    assert status["observations"] == 1
    event_log_lines = (
        (template_copy / "state" / "event_log.jsonl").read_text(encoding="utf-8").splitlines()
    )
    assert any('"event": "campaign_restored"' in line for line in event_log_lines)


def test_restore_restores_manifestless_legacy_archive(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)
    legacy_archive = _copy_runtime_artifacts_to_legacy_archive(template_copy)
    archived_state_text = (legacy_archive / "state" / "bo_state.json").read_text(encoding="utf-8")

    run_cmd(template_copy, "reset", "--yes", "--no-archive")
    out = run_cmd(
        template_copy,
        "restore",
        "--archive-id",
        legacy_archive.name,
        "--yes",
    )

    assert "Campaign restore completed." in out.stdout
    assert "Archive kind: legacy" in out.stdout
    assert (template_copy / "state" / "bo_state.json").read_text(
        encoding="utf-8"
    ) == archived_state_text
    assert (template_copy / "state" / "trials" / "trial_1" / "manifest.json").exists()
    assert (template_copy / "examples" / "_demo_result.json").exists()


def test_restore_rejects_broken_archive_without_mutating_runtime_state(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)

    run_cmd(template_copy, "reset", "--yes")
    archives_root = template_copy / "state" / "reset_archives"
    archive_dir = next(path for path in archives_root.iterdir() if path.is_dir())
    (archive_dir / "state" / "bo_state.json").unlink()

    _write_runtime_marker_state(template_copy, marker="current")
    current_state_text = (template_copy / "state" / "bo_state.json").read_text(encoding="utf-8")
    current_report_text = (template_copy / "state" / "report.json").read_text(encoding="utf-8")

    out = run_cmd(
        template_copy,
        "restore",
        "--archive-id",
        archive_dir.name,
        "--yes",
        expect_ok=False,
    )

    assert out.returncode != 0
    assert "integrity_status=missing_files" in out.stderr
    assert (template_copy / "state" / "bo_state.json").read_text(
        encoding="utf-8"
    ) == current_state_text
    assert (template_copy / "state" / "report.json").read_text(
        encoding="utf-8"
    ) == current_report_text


def test_prune_archives_requires_yes_in_non_interactive_mode(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)
    run_cmd(template_copy, "reset", "--yes")

    out = run_cmd(
        template_copy,
        "prune-archives",
        "--keep-last",
        "0",
        expect_ok=False,
    )
    assert out.returncode != 0
    assert "re-run with --yes" in out.stderr


def test_prune_archives_applies_keep_last_and_age_rules(template_copy) -> None:
    _seed_runtime_artifacts_for_reset(template_copy)
    run_cmd(template_copy, "reset", "--yes")
    archives_root = template_copy / "state" / "reset_archives"
    old_archive = next(path for path in archives_root.iterdir() if path.is_dir())
    _set_archive_manifest_created_at(old_archive, created_at=100.0)

    _seed_runtime_artifacts_for_reset(template_copy)
    run_cmd(template_copy, "reset", "--yes")
    new_archive = next(
        path for path in archives_root.iterdir() if path.is_dir() and path.name != old_archive.name
    )
    _set_archive_manifest_created_at(new_archive, created_at=200.0)

    legacy_archive = _seed_legacy_archive_for_listing(
        template_copy, archive_id="reset-legacy-prune"
    )

    out = run_cmd(
        template_copy,
        "prune-archives",
        "--keep-last",
        "1",
        "--older-than-seconds",
        "1",
        "--yes",
    )

    assert "Pruned 1 reset archive(s)." in out.stdout
    assert "Criteria:" in out.stdout
    assert f"- state/reset_archives/{old_archive.name}" in out.stdout
    assert "Kept due to unknown age:" in out.stdout
    assert f"- {new_archive.name}" in out.stdout
    assert f"- {legacy_archive.name}" in out.stdout
    assert not old_archive.exists()
    assert new_archive.exists()
    assert legacy_archive.exists()

    event_log_lines = (
        (template_copy / "state" / "event_log.jsonl").read_text(encoding="utf-8").splitlines()
    )
    assert any('"event": "archives_pruned"' in line for line in event_log_lines)


def test_validate_warnings_exit_zero_and_strict_nonzero(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["max_pending_age_seconds"] = 60
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    state_path = template_copy / "state" / "bo_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["pending"][0]["suggested_at"] = time.time() - 3600
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate")
    assert out.returncode == 0
    assert "WARNING:" in out.stdout

    strict = run_cmd(template_copy, "validate", "--strict", expect_ok=False)
    assert strict.returncode != 0
    assert "WARNING:" in strict.stdout

    # Keep pending state intact for this assertion context.
    state_after = json.loads(state_path.read_text(encoding="utf-8"))
    assert state_after["pending"][0]["trial_id"] == suggestion["trial_id"]


def test_validate_warns_when_pending_exceeds_max_pending_trials(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["max_pending_trials"] = 2
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    run_cmd(template_copy, "suggest", "--count", "2", "--json-only")

    cfg["max_pending_trials"] = 1
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate")
    assert out.returncode == 0
    assert "WARNING: 2 pending trial(s) exceed max_pending_trials=1" in out.stdout

    strict = run_cmd(template_copy, "validate", "--strict", expect_ok=False)
    assert strict.returncode != 0
    assert "WARNING: 2 pending trial(s) exceed max_pending_trials=1" in strict.stdout


def test_validate_hard_failure_for_invalid_max_pending_trials(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["max_pending_trials"] = 0
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: config validation failure: max_pending_trials must be >= 1" in out.stdout


def test_validate_hard_failure_for_invalid_worker_leases_config(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["worker_leases"] = {"enabled": "yes"}
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: config validation failure: worker_leases.enabled must be a boolean" in out.stdout


def test_validate_hard_failure_for_invalid_governance_allowed_statuses(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["governance"]["allowed_statuses"] = ["ok", "paused"]
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert (
        "ERROR: config validation failure: governance.allowed_statuses must stay within canonical statuses"
        in out.stdout
    )


def test_validate_hard_failure_for_invalid_retention_log_limit(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["retention"]["logs"]["event_log_max_bytes"] = 0
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert (
        "ERROR: config validation failure: retention.logs.event_log_max_bytes must be >= 1"
        in out.stdout
    )


def test_heartbeat_requires_matching_lease_token_when_enabled(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["worker_leases"]["enabled"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    lease_token = suggestion["lease_token"]

    status = json.loads(run_cmd(template_copy, "status").stdout)
    assert status["worker_leases_enabled"] is True
    assert status["leased_pending"] == 1

    missing = run_cmd(
        template_copy,
        "heartbeat",
        "--trial-id",
        str(suggestion["trial_id"]),
        expect_ok=False,
    )
    assert missing.returncode != 0
    assert (
        f"trial_id {suggestion['trial_id']} requires --lease-token for heartbeat" in missing.stderr
    )

    wrong = run_cmd(
        template_copy,
        "heartbeat",
        "--trial-id",
        str(suggestion["trial_id"]),
        "--lease-token",
        "wrong-token",
        expect_ok=False,
    )
    assert wrong.returncode != 0
    assert f"trial_id {suggestion['trial_id']} lease token mismatch for heartbeat" in wrong.stderr

    ok = run_cmd(
        template_copy,
        "heartbeat",
        "--trial-id",
        str(suggestion["trial_id"]),
        "--lease-token",
        lease_token,
        "--heartbeat-note",
        "alive",
    )
    assert f"Heartbeat recorded for trial_id={suggestion['trial_id']}." in ok.stdout

    manifest_path = (
        template_copy / "state" / "trials" / f"trial_{suggestion['trial_id']}" / "manifest.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["lease_token"] == lease_token
    assert manifest["heartbeat_count"] == 1


@pytest.mark.parametrize(("command", "extra_args"), [("cancel", []), ("retire", [])])
def test_operator_commands_bypass_worker_lease_tokens(
    template_copy, command: str, extra_args: list[str]
) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["worker_leases"]["enabled"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    out = run_cmd(template_copy, command, "--trial-id", str(suggestion["trial_id"]), *extra_args)

    assert out.returncode == 0
    state = json.loads((template_copy / "state" / "bo_state.json").read_text(encoding="utf-8"))
    assert state["pending"] == []
    assert state["observations"][0]["lease_token"] == suggestion["lease_token"]


def test_validate_hard_failure_for_corrupt_state_file(template_copy) -> None:
    state_path = template_copy / "state" / "bo_state.json"
    state_path.write_text("{not valid json", encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: state load failure:" in out.stdout


def test_validate_hard_failure_for_malformed_bo_config(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg_path.write_text("{not valid json", encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: config load failure:" in out.stdout


def test_validate_hard_failure_for_malformed_parameter_space(template_copy) -> None:
    space_path = template_copy / "parameter_space.json"
    space_path.write_text("{}", encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: parameter_space validation failure:" in out.stdout
    assert "field=$.parameters" in out.stdout


def test_validate_accepts_conditional_parameter_space(template_copy) -> None:
    space_path = template_copy / "parameter_space.json"
    space_path.write_text(
        json.dumps(
            {
                "parameters": [
                    {"name": "optimizer", "type": "categorical", "choices": ["adam", "sgd"]},
                    {
                        "name": "momentum",
                        "type": "float",
                        "bounds": [0.0, 0.99],
                        "when": {"optimizer": "sgd"},
                    },
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out = run_cmd(template_copy, "validate")
    assert "Validation passed." in out.stdout


def test_validate_accepts_multi_objective_schema_with_weighted_sum(template_copy) -> None:
    objective_path = template_copy / "objective_schema.json"
    objective_path.write_text(
        json.dumps(
            {
                "primary_objective": {"name": "loss", "direction": "minimize"},
                "secondary_objectives": [{"name": "runtime", "direction": "minimize"}],
                "scalarization": {
                    "policy": "weighted_sum",
                    "weights": {"loss": 3.0, "runtime": 1.0},
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out = run_cmd(template_copy, "validate")
    assert "Validation passed." in out.stdout


def test_validate_rejects_invalid_multi_objective_scalarization(template_copy) -> None:
    objective_path = template_copy / "objective_schema.json"
    objective_path.write_text(
        json.dumps(
            {
                "primary_objective": {"name": "loss", "direction": "minimize"},
                "secondary_objectives": [{"name": "runtime", "direction": "minimize"}],
                "scalarization": {
                    "policy": "weighted_sum",
                    "weights": {"loss": 1.0},
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: objective_schema validation failure:" in out.stdout
    assert (
        "objective_schema.scalarization.weights must match declared objective names exactly"
        in out.stdout
    )


def test_validate_accepts_well_formed_constraints_contract(template_copy) -> None:
    constraints_path = template_copy / "constraints.json"
    constraints_path.write_text(
        json.dumps(
            {
                "bound_tightening": [{"param": "x1", "min": 0.2, "max": 0.8}],
                "linear_inequalities": [
                    {
                        "terms": [
                            {"param": "x1", "coefficient": 1.0},
                            {"param": "x2", "coefficient": 1.0},
                        ],
                        "operator": "<=",
                        "rhs": 1.5,
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out = run_cmd(template_copy, "validate")
    assert "Validation passed." in out.stdout


def test_validate_rejects_conditional_dependency_cycle(template_copy) -> None:
    space_path = template_copy / "parameter_space.json"
    space_path.write_text(
        json.dumps(
            {
                "parameters": [
                    {"name": "a", "type": "int", "bounds": [0, 1], "when": {"b": 1}},
                    {"name": "b", "type": "int", "bounds": [0, 1], "when": {"a": 1}},
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: parameter_space validation failure:" in out.stdout
    assert "conditional dependency cycle: a -> b -> a" in out.stdout


def test_validate_rejects_invalid_constraints_contract(template_copy) -> None:
    constraints_path = template_copy / "constraints.json"
    constraints_path.write_text(
        json.dumps(
            {
                "linear_inequalities": [
                    {
                        "terms": [{"param": "x1", "coefficient": 1.0}],
                        "operator": "<=",
                        "rhs": 0.4,
                    }
                ],
                "forbidden_combinations": [{"when": {"x1": []}}],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "ERROR: constraints validation failure:" in out.stdout
    assert "constraints.forbidden_combinations[0].when.x1 must not be empty" in out.stdout


def test_validate_hard_failure_for_duplicate_observation_trial_ids(template_copy) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": 0.25},
        "status": "ok",
    }
    path = template_copy / "examples" / "_dup_obs_validate.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(path))

    state_path = template_copy / "state" / "bo_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["observations"].append(dict(state["observations"][0]))
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "state.observations contains duplicate trial_id values" in out.stdout


def test_validate_hard_failure_for_inconsistent_best_ranking(template_copy) -> None:
    first = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    first_payload = {
        "trial_id": first["trial_id"],
        "params": first["params"],
        "objectives": {"loss": 0.1},
        "status": "ok",
    }
    first_path = template_copy / "examples" / "_best_rank_first.json"
    first_path.write_text(json.dumps(first_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(first_path))

    second = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    second_payload = {
        "trial_id": second["trial_id"],
        "params": second["params"],
        "objectives": {"loss": 0.3},
        "status": "ok",
    }
    second_path = template_copy / "examples" / "_best_rank_second.json"
    second_path.write_text(json.dumps(second_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(second_path))

    state_path = template_copy / "state" / "bo_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["best"] = {
        "trial_id": second["trial_id"],
        "objective_name": "loss",
        "objective_value": 0.3,
        "updated_at": state["best"]["updated_at"],
    }
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert (
        "state.best.trial_id must reference the optimal ok trial for the configured scalarization policy"
        in out.stdout
    )


def test_validate_hard_failure_for_corrupt_event_log_jsonl(template_copy) -> None:
    event_log_path = template_copy / "state" / "event_log.jsonl"
    event_log_path.parent.mkdir(parents=True, exist_ok=True)
    event_log_path.write_text("{invalid json\n", encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "event_log_file line 1 invalid JSON:" in out.stdout


def test_validate_hard_failure_for_missing_trial_manifest(template_copy) -> None:
    trial_dir_path = template_copy / "state" / "trials" / "trial_123"
    trial_dir_path.mkdir(parents=True, exist_ok=True)

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "missing manifest for trial directory:" in out.stdout


def test_metrics_reports_empty_campaign_state(template_copy) -> None:
    out = run_cmd(template_copy, "metrics")
    payload = json.loads(out.stdout)

    assert payload["counts"]["observations"] == 0
    assert payload["counts"]["pending"] == 0
    assert payload["counts"]["failure_rate"] == 0.0
    assert payload["counts"]["observations_by_status"] == {
        "ok": 0,
        "failed": 0,
        "killed": 0,
        "timeout": 0,
    }
    assert payload["suggestion_latency"]["count"] == 0
    assert payload["suggestion_latency"]["entry_count"] == 0
    assert payload["pending_age"]["pending_count"] == 0


def test_metrics_reports_mixed_status_counts_pending_age_and_latency_summary(template_copy) -> None:
    first = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    first_payload = {
        "trial_id": first["trial_id"],
        "params": first["params"],
        "objectives": {"loss": 0.2},
        "status": "ok",
    }
    first_path = template_copy / "examples" / "_metrics_first.json"
    first_path.write_text(json.dumps(first_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(first_path))

    second = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    second_payload = {
        "trial_id": second["trial_id"],
        "params": second["params"],
        "objectives": {"loss": None},
        "status": "failed",
        "penalty_objective": 99.0,
    }
    second_path = template_copy / "examples" / "_metrics_second.json"
    second_path.write_text(json.dumps(second_payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(second_path))

    third = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    parse_suggestion(run_cmd(template_copy, "suggest").stdout)

    state_path = template_copy / "state" / "bo_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    pending_by_id = {int(row["trial_id"]): row for row in state["pending"]}
    pending_by_id[third["trial_id"]]["suggested_at"] = time.time() - 400.0
    state["pending"] = list(sorted(pending_by_id.values(), key=lambda row: int(row["trial_id"])))
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "metrics")
    payload = json.loads(out.stdout)

    assert payload["counts"]["observations"] == 2
    assert payload["counts"]["pending"] == 2
    assert payload["counts"]["failure_rate"] == 0.5
    assert payload["counts"]["observations_by_status"] == {
        "ok": 1,
        "failed": 1,
        "killed": 0,
        "timeout": 0,
    }
    pending_buckets = {
        bucket["bucket_id"]: bucket["count"] for bucket in payload["pending_age"]["buckets"]
    }
    assert pending_buckets["bucket_0"] == 1
    assert pending_buckets["bucket_2"] == 1
    assert payload["suggestion_latency"]["count"] == 4
    assert payload["suggestion_latency"]["missing_telemetry_count"] == 0
    assert payload["suggestion_latency"]["mean_seconds"] >= 0.0
    assert payload["suggestion_latency"]["latest_seconds"] is not None


def test_metrics_derives_suggestion_latency_summary_from_explicit_telemetry(template_copy) -> None:
    acquisition_log_path = template_copy / "state" / "acquisition_log.jsonl"
    acquisition_log_path.parent.mkdir(parents=True, exist_ok=True)
    acquisition_log_path.write_text(
        "\n".join(
            [
                json.dumps({"trial_id": 1, "decision": {"strategy": "random"}, "timestamp": 1.0}),
                json.dumps(
                    {
                        "trial_id": 2,
                        "decision": {"strategy": "random"},
                        "timestamp": 2.0,
                        "telemetry": {"suggest_latency_seconds": 0.1},
                    }
                ),
                json.dumps(
                    {
                        "trial_id": 3,
                        "decision": {"strategy": "proxy"},
                        "timestamp": 3.0,
                        "telemetry": {"suggest_latency_seconds": 0.4},
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    out = run_cmd(template_copy, "metrics")
    payload = json.loads(out.stdout)

    assert payload["suggestion_latency"] == {
        "field": "telemetry.suggest_latency_seconds",
        "source_path": "state/acquisition_log.jsonl",
        "entry_count": 3,
        "count": 2,
        "missing_telemetry_count": 1,
        "min_seconds": 0.1,
        "max_seconds": 0.4,
        "mean_seconds": 0.25,
        "total_seconds": 0.5,
        "latest_seconds": 0.4,
    }


def test_suggest_records_latency_telemetry_in_acquisition_log(template_copy) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    acquisition_log_path = template_copy / "state" / "acquisition_log.jsonl"
    entries = [
        json.loads(line)
        for line in acquisition_log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert entries[-1]["trial_id"] == suggestion["trial_id"]
    assert entries[-1]["telemetry"]["suggest_latency_seconds"] >= 0.0


def test_health_reports_clean_campaign_state(template_copy) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": 0.25},
        "status": "ok",
    }
    result_path = template_copy / "examples" / "_health_ok.json"
    result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(result_path))

    out = run_cmd(template_copy, "health")
    health = json.loads(out.stdout)

    assert health["health_state"] == "ok"
    assert health["hard_errors"] == []
    assert health["warnings"] == []
    assert health["status"]["observations"] == 1
    assert health["path_presence"]["acquisition_log_file"]["exists"] is True
    assert health["path_presence"]["trials_dir"]["exists"] is True
    assert health["lock"]["exists"] is True
    assert health["lock"]["exclusive_lock_held"] is False
    assert health["governance"]["violations"] == []
    assert health["governance"]["warnings"] == []


def test_health_reports_warning_state_for_governance_violation(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["governance"]["allowed_statuses"] = ["ok"]
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": None},
        "status": "failed",
        "penalty_objective": 123.0,
    }
    result_path = template_copy / "examples" / "_health_failed.json"
    result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(result_path))

    out = run_cmd(template_copy, "health")
    health = json.loads(out.stdout)

    assert health["health_state"] == "warning"
    assert health["hard_errors"] == []
    assert health["status"]["observations_by_status"]["failed"] == 1
    assert any(
        violation["policy_id"] == "governance.allowed_statuses"
        for violation in health["governance"]["violations"]
    )

    strict = run_cmd(template_copy, "health", "--strict", expect_ok=False)
    strict_health = json.loads(strict.stdout)
    assert strict.returncode != 0
    assert strict_health["health_state"] == "warning"


def test_cancel_emits_governance_override_and_violation_events(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["governance"]["allowed_statuses"] = ["ok"]
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    run_cmd(
        template_copy,
        "cancel",
        "--trial-id",
        str(suggestion["trial_id"]),
        "--reason",
        "manual_stop",
    )

    events = _read_event_log(template_copy)
    override_events = [
        event for event in events if event.get("event") == "governance_override_used"
    ]
    assert len(override_events) == 1
    override_event = override_events[0]
    assert override_event["command"] == "cancel"
    assert override_event["trial_id"] == suggestion["trial_id"]
    assert override_event["status"] == "killed"
    assert override_event["source"] == "manual_cancel"
    assert override_event["terminal_reason"] == "manual_stop"
    assert override_event["allowed_statuses"] == ["ok"]

    violation_events = [
        event for event in events if event.get("event") == "governance_violations_detected"
    ]
    assert len(violation_events) == 1
    assert violation_events[0]["command"] == "cancel"
    assert "governance.allowed_statuses" in violation_events[0]["policy_ids"]


def test_suggest_emits_governance_violation_event_for_log_retention_breach(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["retention"]["logs"]["event_log_max_bytes"] = 1
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    run_cmd(template_copy, "suggest")

    events = _read_event_log(template_copy)
    violation_events = [
        event for event in events if event.get("event") == "governance_violations_detected"
    ]
    assert len(violation_events) == 1
    assert violation_events[0]["command"] == "suggest"
    assert "retention.logs.event_log_max_bytes" in violation_events[0]["policy_ids"]


def test_reset_emits_governance_violation_event_for_archive_retention_breach(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["retention"]["archives"]["max_count"] = 1
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    run_cmd(template_copy, "reset", "--yes")
    run_cmd(template_copy, "reset", "--yes")

    events = _read_event_log(template_copy)
    violation_events = [
        event for event in events if event.get("event") == "governance_violations_detected"
    ]
    assert len(violation_events) == 1
    assert violation_events[0]["command"] == "reset"
    assert "retention.archives.max_count" in violation_events[0]["policy_ids"]


def test_health_reports_error_state_for_corrupt_event_log(template_copy) -> None:
    event_log_path = template_copy / "state" / "event_log.jsonl"
    event_log_path.parent.mkdir(parents=True, exist_ok=True)
    event_log_path.write_text("{invalid json\n", encoding="utf-8")

    out = run_cmd(template_copy, "health", expect_ok=False)
    health = json.loads(out.stdout)

    assert out.returncode != 0
    assert health["health_state"] == "error"
    assert any("event_log_file line 1 invalid JSON:" in error for error in health["hard_errors"])


def test_validate_hard_failure_for_manifest_missing_traceability_field(template_copy) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": 0.21},
        "status": "ok",
    }
    result_path = template_copy / "examples" / "_manifest_traceability.json"
    result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    run_cmd(template_copy, "ingest", "--results-file", str(result_path))

    manifest_path = (
        template_copy / "state" / "trials" / f"trial_{suggestion['trial_id']}" / "manifest.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.pop("artifact_path", None)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "manifest missing required field 'artifact_path'" in out.stdout


def test_validate_hard_failure_for_manifest_invalid_lease_token(template_copy) -> None:
    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["worker_leases"]["enabled"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    manifest_path = (
        template_copy / "state" / "trials" / f"trial_{suggestion['trial_id']}" / "manifest.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["lease_token"] = 5
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    out = run_cmd(template_copy, "validate", expect_ok=False)
    assert out.returncode != 0
    assert "manifest lease_token" in out.stdout


def test_doctor_json_reports_backend_and_status(template_copy) -> None:
    out = run_cmd(template_copy, "doctor", "--json")
    payload = json.loads(out.stdout)

    assert payload["backend"]["configured"] in {"rbf_proxy", "gp"}
    assert payload["status"]["observations"] == 0
    assert payload["status"]["pending"] == 0
    assert "paths" in payload["status"]


def test_ingest_atomic_write_injection_preserves_last_good_state(
    template_copy, monkeypatch
) -> None:
    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    payload = {
        "trial_id": suggestion["trial_id"],
        "params": suggestion["params"],
        "objectives": {"loss": 0.31},
        "status": "ok",
    }
    result_path = template_copy / "examples" / "_atomic_fail_ingest.json"
    result_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    state_path = template_copy / "state" / "bo_state.json"
    before = json.loads(state_path.read_text(encoding="utf-8"))
    monkeypatch.setenv("LOOPTIMUM_TEST_ATOMIC_FAIL_BASENAME", "bo_state.json")

    out = run_cmd(template_copy, "ingest", "--results-file", str(result_path), expect_ok=False)
    assert out.returncode != 0
    assert "Injected atomic write failure" in out.stderr

    after = json.loads(state_path.read_text(encoding="utf-8"))
    assert after == before

    monkeypatch.delenv("LOOPTIMUM_TEST_ATOMIC_FAIL_BASENAME", raising=False)
    run_cmd(template_copy, "ingest", "--results-file", str(result_path))
    replay = run_cmd(template_copy, "ingest", "--results-file", str(result_path))
    assert "No-op:" in replay.stdout
    status = json.loads(run_cmd(template_copy, "status").stdout)
    assert status["observations"] == 1
    assert status["pending"] == 0


def test_suggest_fail_fast_on_lock_contention_reports_clean_error(template_copy) -> None:
    if sys.platform == "win32":
        pytest.skip("fcntl lock semantics are POSIX-only")

    holder = _start_lock_holder(template_copy / "state" / ".looptimum.lock")
    try:
        out = run_cmd(
            template_copy,
            "suggest",
            "--fail-fast",
            "--lock-timeout-seconds",
            "0",
            expect_ok=False,
        )
    finally:
        _stop_lock_holder(holder)

    assert out.returncode != 0
    assert "Could not acquire lock" in out.stderr
    assert "Traceback" not in out.stderr


def test_suggest_timeout_on_lock_contention_reports_clean_error(template_copy) -> None:
    if sys.platform == "win32":
        pytest.skip("fcntl lock semantics are POSIX-only")

    holder = _start_lock_holder(template_copy / "state" / ".looptimum.lock")
    try:
        out = run_cmd(
            template_copy,
            "suggest",
            "--lock-timeout-seconds",
            "0.1",
            expect_ok=False,
        )
    finally:
        _stop_lock_holder(holder)

    assert out.returncode != 0
    assert "Could not acquire lock (timeout)" in out.stderr
    assert "Traceback" not in out.stderr


def test_batched_suggest_fail_fast_on_lock_contention_has_no_side_effects(
    template_copy,
) -> None:
    if sys.platform == "win32":
        pytest.skip("fcntl lock semantics are POSIX-only")

    holder = _start_lock_holder(template_copy / "state" / ".looptimum.lock")
    try:
        out = run_cmd(
            template_copy,
            "suggest",
            "--count",
            "3",
            "--jsonl",
            "--fail-fast",
            "--lock-timeout-seconds",
            "0",
            expect_ok=False,
        )
    finally:
        _stop_lock_holder(holder)

    assert out.returncode != 0
    assert "Could not acquire lock (fail-fast)" in out.stderr
    assert not (template_copy / "state" / "bo_state.json").exists()
    assert not (template_copy / "state" / "acquisition_log.jsonl").exists()
    assert not (template_copy / "state" / "event_log.jsonl").exists()
    assert not (template_copy / "state" / "trials").exists()


def test_lease_heartbeat_fail_fast_on_lock_contention_preserves_pending_state(
    template_copy,
) -> None:
    if sys.platform == "win32":
        pytest.skip("fcntl lock semantics are POSIX-only")

    cfg_path = template_copy / "bo_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["worker_leases"]["enabled"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    suggestion = parse_suggestion(run_cmd(template_copy, "suggest").stdout)
    trial_id = suggestion["trial_id"]
    lease_token = suggestion["lease_token"]
    state_path = template_copy / "state" / "bo_state.json"
    manifest_path = template_copy / "state" / "trials" / f"trial_{trial_id}" / "manifest.json"
    before_state = json.loads(state_path.read_text(encoding="utf-8"))
    before_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    holder = _start_lock_holder(template_copy / "state" / ".looptimum.lock")
    try:
        out = run_cmd(
            template_copy,
            "heartbeat",
            "--trial-id",
            str(trial_id),
            "--lease-token",
            lease_token,
            "--heartbeat-note",
            "lock-contended",
            "--fail-fast",
            "--lock-timeout-seconds",
            "0",
            expect_ok=False,
        )
    finally:
        _stop_lock_holder(holder)

    assert out.returncode != 0
    assert "Could not acquire lock (fail-fast)" in out.stderr
    after_state = json.loads(state_path.read_text(encoding="utf-8"))
    after_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert after_state == before_state
    assert after_manifest == before_manifest


def test_read_commands_work_while_mutation_lock_is_held(template_copy) -> None:
    if sys.platform == "win32":
        pytest.skip("fcntl lock semantics are POSIX-only")

    holder = _start_lock_holder(template_copy / "state" / ".looptimum.lock")
    try:
        status = run_cmd(template_copy, "status")
        validate = run_cmd(template_copy, "validate")
        health = run_cmd(template_copy, "health")
        metrics = run_cmd(template_copy, "metrics")
        doctor = run_cmd(template_copy, "doctor", "--json")
    finally:
        _stop_lock_holder(holder)

    status_payload = json.loads(status.stdout)
    health_payload = json.loads(health.stdout)
    metrics_payload = json.loads(metrics.stdout)
    doctor_payload = json.loads(doctor.stdout)
    assert status_payload["observations"] == 0
    assert "Validation passed." in validate.stdout
    assert health_payload["status"]["observations"] == 0
    assert health_payload["lock"]["exclusive_lock_held"] is True
    assert metrics_payload["counts"]["observations"] == 0
    assert metrics_payload["suggestion_latency"]["count"] == 0
    assert doctor_payload["status"]["observations"] == 0


@pytest.mark.parametrize(
    ("command", "extra_args"),
    [
        ("suggest", []),
        ("ingest", []),
        ("cancel", ["--trial-id", "1"]),
        ("retire", ["--trial-id", "1"]),
        ("heartbeat", ["--trial-id", "1"]),
        ("report", []),
    ],
)
def test_all_mutating_commands_fail_fast_when_lock_is_held(
    template_copy, command: str, extra_args: list[str]
) -> None:
    if sys.platform == "win32":
        pytest.skip("fcntl lock semantics are POSIX-only")

    holder = _start_lock_holder(template_copy / "state" / ".looptimum.lock")
    try:
        out = run_cmd(
            template_copy,
            command,
            "--fail-fast",
            "--lock-timeout-seconds",
            "0",
            *extra_args,
            expect_ok=False,
        )
    finally:
        _stop_lock_holder(holder)

    assert out.returncode != 0
    assert "Could not acquire lock (fail-fast)" in out.stderr
    assert "Traceback" not in out.stderr
