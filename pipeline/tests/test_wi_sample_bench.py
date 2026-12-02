# SPDX-License-Identifier: GPL-3.0-only
"""Stdlib checks for the seed-9288 sample bench harness.

These tests never touch DNR PDFs, rasters, or hydro extracts. The live measure
path needs the ``wi`` extra and local cache; CI stays on ``pnpm run pipeline:test``.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fishy_pipeline.states.wi.sample_bench import (
    DEFAULT_FIXTURE,
    SAMPLE_SEED,
    _load_partial_results,
    _raster_pages_for_map,
    contour_bench_wbics,
    contour_row_from_item,
    kept_wbics,
    load_fixture,
    map_key_for_wbic,
    measurement_from_item,
    missing_measure_inputs,
    rebase_fixture,
    scorecard_report,
    summarize_lakes,
)


def _row(gate: float | None, qa: str, *, reasons: list[str] | None = None) -> dict:
    return {
        "gate_iou": gate,
        "qa_status": qa,
        "reasons": list(reasons or []),
        "warp_status": "ok" if gate is not None else "not_run",
    }


class SampleBenchHarnessTest(unittest.TestCase):
    def test_fixture_seed_and_kept_replay(self):
        fixture = load_fixture(DEFAULT_FIXTURE)
        self.assertEqual(fixture["seed"], SAMPLE_SEED)
        kept = kept_wbics(fixture)
        self.assertEqual(len(kept), 40)
        self.assertEqual(kept, sorted(set(kept), key=kept.index))
        self.assertEqual(map_key_for_wbic(kept[0]), f"{kept[0]}a")

    def test_measurement_from_item_maps_georef_fields(self):
        row = measurement_from_item(
            {
                "wbic": "0000001",
                "iou": 0.812345,
                "qa_status": "auto",
                "reasons": [],
                "warp": {"status": "ok"},
            }
        )
        self.assertEqual(row["gate_iou"], 0.812345)
        self.assertEqual(row["qa_status"], "auto")
        self.assertEqual(row["warp_status"], "ok")
        skipped = measurement_from_item(
            {
                "wbic": "0000002",
                "iou": None,
                "qa_status": "skipped",
                "skip_reason": "hydro_geometry_missing",
                "reasons": [],
            }
        )
        self.assertEqual(skipped["qa_status"], "needs_review")
        self.assertIsNone(skipped["gate_iou"])
        self.assertEqual(skipped["reasons"], [])

    def test_summarize_detects_pass_to_queue_and_score_drop(self):
        lakes = [
            {
                "wbic": "0000001",
                "before": _row(0.90, "auto"),
                "after": _row(0.91, "auto"),
            },
            {
                "wbic": "0000002",
                "before": _row(0.80, "auto"),
                "after": _row(0.70, "needs_review", reasons=["iou_below_threshold"]),
            },
            {
                "wbic": "0000003",
                "before": _row(0.88, "auto"),
                "after": _row(0.87, "auto"),
            },
            {
                "wbic": "0000004",
                "before": _row(0.40, "needs_review"),
                "after": _row(0.50, "needs_review"),
            },
        ]
        summary = summarize_lakes(lakes)
        self.assertEqual(summary["lakes"], 4)
        self.assertEqual(summary["pass_before"], 3)
        self.assertEqual(summary["pass_after"], 2)
        self.assertEqual(summary["pass_to_queue"], ["0000002"])
        self.assertEqual(summary["passing_score_decreased"], ["0000003"])

    def test_rebase_uses_baseline_after_as_before(self):
        fixture = {
            "seed": SAMPLE_SEED,
            "selection": {"kept": ["0000001", "0000002"]},
            "lakes": [
                {"wbic": "0000001", "before": _row(0.1, "needs_review"), "after": _row(0.2, "needs_review")},
                {"wbic": "0000002", "before": _row(0.9, "auto"), "after": _row(0.91, "auto")},
            ],
            "summary": {},
        }
        baseline = {
            "seed": SAMPLE_SEED,
            "selection": {"kept": ["0000001", "0000002"]},
            "lakes": [
                {"wbic": "0000001", "before": _row(0.0, "needs_review"), "after": _row(0.55, "needs_review")},
                {"wbic": "0000002", "before": _row(0.9, "auto"), "after": _row(0.92, "auto")},
            ],
        }
        measured = {
            "0000001": _row(0.60, "needs_review"),
            "0000002": _row(0.93, "auto"),
        }
        updated = rebase_fixture(fixture, baseline=baseline, measurements=measured)
        self.assertEqual(updated["lakes"][0]["before"]["gate_iou"], 0.55)
        self.assertEqual(updated["lakes"][0]["after"]["gate_iou"], 0.60)
        self.assertEqual(updated["lakes"][1]["before"]["gate_iou"], 0.92)
        self.assertEqual(updated["lakes"][1]["after"]["gate_iou"], 0.93)
        self.assertEqual(updated["summary"]["pass_before"], 1)
        self.assertEqual(updated["summary"]["pass_after"], 1)
        self.assertEqual(updated["summary"]["pass_to_queue"], [])

    def test_scorecard_report_lists_summary(self):
        lakes = [
            {
                "wbic": "0000001",
                "before": _row(0.9, "auto"),
                "after": _row(0.9, "auto"),
            }
        ]
        text = scorecard_report(lakes)
        self.assertIn("auto 1 → 1", text)
        self.assertIn("pass_to_queue []", text)
        self.assertIn("0000001", text)

    def test_missing_measure_inputs_lists_cache_gaps(self):
        fixture = {
            "seed": SAMPLE_SEED,
            "selection": {"kept": ["0000001"]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sources = root / "sources"
            work = root / "work"
            hydro = root / "hydro.geojson"
            sources.mkdir()
            work.mkdir()
            missing = missing_measure_inputs(
                fixture,
                sources_dir=sources,
                work_dir=work,
                hydro_path=hydro,
            )
            self.assertTrue(any(path.endswith("hydro.geojson") for path in missing))
            self.assertTrue(any(path.endswith("0000001a.pdf") for path in missing))

            hydro.write_text("{}", encoding="utf-8")
            (sources / "0000001a.pdf").write_bytes(b"%PDF")
            missing = missing_measure_inputs(
                fixture,
                sources_dir=sources,
                work_dir=work,
                hydro_path=hydro,
            )
            self.assertTrue(any("0000001a-p0.png" in path or "0000001a.png" in path for path in missing))

            rasters = work / "rasters"
            rasters.mkdir()
            # Minimal PNG header with 1x1 IHDR so png_size is not required here.
            (rasters / "0000001a.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
            missing = missing_measure_inputs(
                fixture,
                sources_dir=sources,
                work_dir=work,
                hydro_path=hydro,
            )
            self.assertEqual(missing, [])

    def test_raster_pages_prefer_per_page_files_over_stem_copy(self):
        # A letter page can win the stem.png copy on pixel count. The harness
        # must still hand georef every per-page render.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rasters = root / "rasters"
            rasters.mkdir()
            source = root / "lake.pdf"
            source.write_bytes(b"%PDF")

            def write_png(path: Path, width: int, height: int) -> None:
                # IHDR width/height only; harness reads those 8 bytes.
                path.write_bytes(
                    b"\x89PNG\r\n\x1a\n"
                    + b"\x00\x00\x00\rIHDR"
                    + width.to_bytes(4, "big")
                    + height.to_bytes(4, "big")
                    + b"\x00" * 8
                )

            write_png(rasters / "0000001a-p0.png", 100, 80)
            write_png(rasters / "0000001a-p1.png", 200, 200)
            write_png(rasters / "0000001a.png", 200, 200)
            pages = _raster_pages_for_map("0000001a", rasters, source)
            self.assertEqual([page["page"] for page in pages], [0, 1])
            self.assertTrue(all(Path(page["path"]).name.startswith("0000001a-p") for page in pages))

    def test_contour_bench_wbics_skips_note(self):
        fixture = load_fixture(DEFAULT_FIXTURE)
        wbics = contour_bench_wbics(fixture)
        self.assertEqual(wbics, ["0980900", "2323000"])

    def test_contour_row_from_item_requires_unassigned_count(self):
        with self.assertRaises(ValueError):
            contour_row_from_item({"depths_ft": [5, 10], "qa_status": "auto"}, before_unassigned=3)
        row = contour_row_from_item(
            {"depths_ft": [10, 0], "qa_status": "needs_review", "reasons": ["unassigned_fragment"], "unassigned_count": 4},
            before_unassigned=7,
        )
        self.assertEqual(row["before_unassigned"], 7)
        self.assertEqual(row["after_unassigned"], 4)
        self.assertEqual(row["depths_ft"], [0, 10])

    def test_partial_results_round_trip_for_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [
                            {
                                "wbic": "0000001",
                                "iou": 0.9,
                                "qa_status": "auto",
                                "reasons": [],
                                "warp": {"status": "ok"},
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            items = _load_partial_results(path)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["wbic"], "0000001")
            self.assertEqual(_load_partial_results(Path(tmp) / "missing.json"), [])


if __name__ == "__main__":
    unittest.main()
