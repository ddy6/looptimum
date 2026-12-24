from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[4]


class PublicCampaignAssetTests(unittest.TestCase):
    maxDiff = None

    def test_tracked_public_package_excludes_cache_artifacts(self) -> None:
        tracked = subprocess.run(
            [
                "git",
                "ls-files",
                "-z",
                "--",
                "docs/examples/gpt_training_campaign",
            ],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
        ).stdout.split(b"\0")
        tracked = [entry for entry in tracked if entry]
        self.assertTrue(tracked)
        for relative_bytes in tracked:
            relative = Path(relative_bytes.decode("utf-8"))
            self.assertNotIn("__pycache__", relative.parts)
            self.assertNotEqual(relative.suffix, ".pyc")
        for path in PACKAGE_ROOT.rglob("*"):
            self.assertNotIn("__pycache__", path.parts)
            self.assertNotEqual(path.suffix, ".pyc")

    def test_mesh_campaign_figures_are_accessible(self) -> None:
        plots = PACKAGE_ROOT.parent / "snappyhexmesh_campaign" / "validation" / "plots"
        for name in (
            "aggregate_pressure_drift.svg",
            "campaign_objective_progression.svg",
            "fine_vs_coarse_cell_count.svg",
            "fine_vs_coarse_solver_runtime.svg",
            "outlet_flow_relative_drift.svg",
        ):
            text = (plots / name).read_text(encoding="utf-8")
            self.assertIn('role="img"', text)
            self.assertIn("<title", text)
            self.assertIn("<desc", text)
            self.assertIn('viewBox="', text)

    def test_summary_has_exact_schema_and_values(self) -> None:
        summary = json.loads((PACKAGE_ROOT / "campaign_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(summary),
            {"campaign", "limitations", "schema_version", "selected_result"},
        )
        self.assertEqual(
            set(summary["campaign"]),
            {
                "evaluations",
                "guided_evaluations",
                "initialization_evaluations",
                "successful_evaluations",
                "tunable_control_count",
            },
        )
        self.assertEqual(
            set(summary["selected_result"]),
            {
                "baseline_loss_index",
                "baseline_parameter_index",
                "held_out_loss_improvement_percent",
                "parameter_reduction_percent_approx",
                "selected_loss_index",
                "selected_parameter_index",
            },
        )
        self.assertEqual(summary["schema_version"], "anonymized-gpt-campaign-v1")
        self.assertEqual(
            summary["campaign"],
            {
                "evaluations": 10,
                "guided_evaluations": 6,
                "initialization_evaluations": 4,
                "successful_evaluations": 10,
                "tunable_control_count": 4,
            },
        )
        self.assertEqual(
            summary["selected_result"],
            {
                "baseline_loss_index": 100.0,
                "baseline_parameter_index": 100.0,
                "held_out_loss_improvement_percent": 1.02,
                "parameter_reduction_percent_approx": 25,
                "selected_loss_index": 98.98,
                "selected_parameter_index": 75.4,
            },
        )
        self.assertEqual(
            summary["limitations"],
            ["single_seed", "small_budget", "observed_result_not_global_optimum"],
        )

    def test_progression_has_exact_schema_arithmetic_and_rounding(self) -> None:
        with (PACKAGE_ROOT / "campaign_progression.csv").open(
            newline="", encoding="utf-8"
        ) as handle:
            reader = csv.DictReader(handle)
            rows = list(reader)
        self.assertEqual(
            reader.fieldnames,
            ["evaluation", "phase", "loss_index", "best_so_far_loss_index"],
        )
        self.assertEqual(len(rows), 10)
        self.assertEqual([int(row["evaluation"]) for row in rows], list(range(1, 11)))
        self.assertEqual([row["phase"] for row in rows[:4]], ["initialization"] * 4)
        self.assertEqual([row["phase"] for row in rows[4:]], ["guided"] * 6)
        for row in rows:
            self.assertRegex(row["loss_index"], r"^\d+\.\d{2}$")
            self.assertRegex(row["best_so_far_loss_index"], r"^\d+\.\d{2}$")
            self.assertTrue(Decimal(row["loss_index"]).is_finite())
            self.assertTrue(Decimal(row["best_so_far_loss_index"]).is_finite())
        best = [Decimal(row["best_so_far_loss_index"]) for row in rows]
        self.assertTrue(all(current <= previous for previous, current in zip(best, best[1:])))
        self.assertEqual(best[-1], Decimal("98.98"))
        guided_losses = [Decimal(row["loss_index"]) for row in rows[4:]]
        all_losses = [Decimal(row["loss_index"]) for row in rows]
        self.assertEqual(sorted(guided_losses)[:2], sorted(all_losses)[:2])

    def test_comparison_has_exact_schema_and_values(self) -> None:
        with (PACKAGE_ROOT / "baseline_vs_selected.csv").open(
            newline="", encoding="utf-8"
        ) as handle:
            reader = csv.DictReader(handle)
            rows = list(reader)
        self.assertEqual(reader.fieldnames, ["candidate", "loss_index", "parameter_index"])
        self.assertEqual(
            rows,
            [
                {"candidate": "baseline", "loss_index": "100.00", "parameter_index": "100.0"},
                {"candidate": "selected", "loss_index": "98.98", "parameter_index": "75.4"},
            ],
        )

    def test_figure_regeneration_is_deterministic_and_mirroring_is_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            campaign = root / PACKAGE_ROOT.relative_to(REPO_ROOT)
            shutil.copytree(PACKAGE_ROOT, campaign, ignore=shutil.ignore_patterns("*.svg", "tests"))
            command = [sys.executable, str(campaign / "generate_assets.py")]
            subprocess.run(command, cwd=root, check=True)
            self.assertFalse((root / "site").exists())
            names = ("campaign_objective_progression.svg", "baseline_vs_selected.svg")
            for name in names:
                self.assertEqual((campaign / name).read_bytes(), (PACKAGE_ROOT / name).read_bytes())

            subprocess.run(
                [*command, "--output-dir", "output", "--site-proof-dir", "proof"],
                cwd=root,
                check=True,
            )
            for name in names:
                expected = (PACKAGE_ROOT / name).read_bytes()
                self.assertEqual((root / "output" / name).read_bytes(), expected)
                self.assertEqual((root / "proof" / f"gpt_{name}").read_bytes(), expected)

    def test_figures_are_accessible_and_metadata_free(self) -> None:
        for path in (
            PACKAGE_ROOT / "campaign_objective_progression.svg",
            PACKAGE_ROOT / "baseline_vs_selected.svg",
        ):
            text = path.read_text(encoding="utf-8")
            self.assertIn('role="img"', text)
            self.assertIn("<title id=", text)
            self.assertIn("<desc id=", text)
            self.assertIn('viewBox="0 0 ', text)
            self.assertNotIn("<!--", text)
            self.assertNotRegex(text, r"/(?:Users|srv|opt)/")
            self.assertNotRegex(text, r"\b[0-9a-f]{40}\b|\b[0-9a-f]{64}\b")
            self.assertNotRegex(text, r"\b\d{4}-\d{2}-\d{2}(?:T|\b)")

    def test_limitations_are_adjacent_to_public_results(self) -> None:
        readme = (PACKAGE_ROOT / "README.md").read_text(encoding="utf-8").lower()
        self.assertIn("single-seed", readme)
        self.assertIn("small-budget", readme)
        self.assertIn("global optimality", readme)
        self.assertIn("statistical significance", readme)


if __name__ == "__main__":
    unittest.main()
