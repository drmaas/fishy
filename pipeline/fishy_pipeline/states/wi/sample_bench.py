# SPDX-License-Identifier: GPL-3.0-only
"""Rerun the seed-9288 forty-lake georef bench and write/compare its scorecard.

The committed measurement lives in ``fixtures/wi-georef/sample-9288.json``.
``Sample9288FixtureTest`` only checks that file against itself. This module is
the durable way to remeasure those lakes against the live georef path, compare
before/after rows, and rewrite the fixture from an honest run.

PDFs, rasters, and hydro extracts stay under the normal WI cache and work
trees. Nothing under those trees is committed. Selection and WBICs come only
from the fixture; this file has no per-lake constants.
"""

from __future__ import annotations

import argparse
import json
import struct
import time
from pathlib import Path

from fishy_pipeline.states.wi.constants import DEFAULT_IOU_THRESHOLD
from fishy_pipeline.states.wi.wbic import normalize_wbic

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_FIXTURE = REPO_ROOT / "fixtures" / "wi-georef" / "sample-9288.json"
DEFAULT_CACHE = REPO_ROOT / "pipeline" / ".cache" / "wi"
DEFAULT_WORK = REPO_ROOT / "pipeline" / "work" / "wi"
DOC_LINK_BASE = "https://apps.dnr.wi.gov/doclink/lakes_maps"
HYDRO_NAME = "sample-9288-hydro.geojson"
RESULTS_NAME = "sample-9288-results.json"
SAMPLE_SEED = 9288


def load_fixture(path: Path) -> dict:
    body = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(body, dict):
        raise ValueError(f"fixture must be an object: {path}")
    return body


def kept_wbics(fixture: dict) -> list[str]:
    selection = fixture.get("selection") or {}
    kept = selection.get("kept")
    if not isinstance(kept, list) or not kept:
        raise ValueError("fixture selection.kept must be a non-empty list")
    ordered: list[str] = []
    seen: set[str] = set()
    for raw in kept:
        wbic = normalize_wbic(raw)
        if wbic is None:
            raise ValueError(f"invalid wbic in selection.kept: {raw!r}")
        if wbic in seen:
            continue
        seen.add(wbic)
        ordered.append(wbic)
    return ordered


def map_key_for_wbic(wbic: str) -> str:
    """Primary doclink key for a fixture lake. The sample uses the ``a`` sheet."""
    normalized = normalize_wbic(wbic)
    if normalized is None:
        raise ValueError(f"invalid wbic {wbic!r}")
    return f"{normalized}a"


def measurement_from_item(item: dict) -> dict:
    """Fixture row shape from one georef result item."""
    warp = item.get("warp") if isinstance(item.get("warp"), dict) else {}
    reasons = item.get("reasons")
    if not isinstance(reasons, list):
        reasons = []
    iou = item.get("iou")
    qa = item.get("qa_status")
    if qa not in {"auto", "needs_review", "skipped", "error"}:
        qa = "needs_review"
    # Fixture honesty checks only allow auto / needs_review.
    if qa not in {"auto", "needs_review"}:
        qa = "needs_review"
    return {
        "gate_iou": None if iou is None else float(iou),
        "qa_status": qa,
        "reasons": list(reasons),
        "warp_status": str(warp.get("status") or "not_run"),
    }


def lake_rows_by_wbic(fixture: dict) -> dict[str, dict]:
    rows = fixture.get("lakes")
    if not isinstance(rows, list):
        raise ValueError("fixture lakes must be a list")
    by_wbic: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        wbic = normalize_wbic(row.get("wbic"))
        if wbic is None:
            raise ValueError(f"invalid lake wbic: {row.get('wbic')!r}")
        by_wbic[wbic] = row
    return by_wbic


def summarize_lakes(lakes: list[dict]) -> dict:
    """Build the fixture summary block from before/after lake rows."""
    pass_before = [row for row in lakes if row["before"]["qa_status"] == "auto"]
    pass_after = [row for row in lakes if row["after"]["qa_status"] == "auto"]
    pass_to_queue: list[str] = []
    passing_score_decreased: list[str] = []
    for row in lakes:
        before = row["before"]
        after = row["after"]
        if before["qa_status"] != "auto":
            continue
        if after["qa_status"] != "auto":
            pass_to_queue.append(row["wbic"])
            continue
        before_iou = before.get("gate_iou")
        after_iou = after.get("gate_iou")
        if before_iou is None or after_iou is None:
            continue
        if float(after_iou) < float(before_iou) - 1e-12:
            passing_score_decreased.append(row["wbic"])
    return {
        "lakes": len(lakes),
        "pass_before": len(pass_before),
        "pass_after": len(pass_after),
        "pass_to_queue": pass_to_queue,
        "passing_score_decreased": passing_score_decreased,
    }


def rebase_fixture(
    fixture: dict,
    *,
    baseline: dict,
    measurements: dict[str, dict],
) -> dict:
    """Return a new fixture body.

    ``before`` is each lake's ``after`` from *baseline* (typically origin/main).
    ``after`` is the live measurement for that WBIC. Contours and selection stay.
    """
    body = json.loads(json.dumps(fixture))
    baseline_rows = lake_rows_by_wbic(baseline)
    lakes: list[dict] = []
    for wbic in kept_wbics(body):
        if wbic not in baseline_rows:
            raise ValueError(f"baseline fixture missing wbic {wbic}")
        if wbic not in measurements:
            raise ValueError(f"measurements missing wbic {wbic}")
        lakes.append(
            {
                "wbic": wbic,
                "before": json.loads(json.dumps(baseline_rows[wbic]["after"])),
                "after": json.loads(json.dumps(measurements[wbic])),
            }
        )
    body["lakes"] = lakes
    body["summary"] = summarize_lakes(lakes)
    body["seed"] = int(body.get("seed") or SAMPLE_SEED)
    return body


def scorecard_report(lakes: list[dict]) -> str:
    """Markdown table of before/after gate scores and the summary counts."""
    summary = summarize_lakes(lakes)
    lines = [
        f"auto {summary['pass_before']} → {summary['pass_after']}",
        f"queued after {summary['lakes'] - summary['pass_after']}",
        f"pass_to_queue {summary['pass_to_queue'] or '[]'}",
        f"passing_score_decreased {summary['passing_score_decreased'] or '[]'}",
        "",
        "| WBIC | before | after | before qa | after qa |",
        "| --- | ---: | ---: | --- | --- |",
    ]
    for row in lakes:
        wbic = row["wbic"]
        before = row["before"]
        after = row["after"]
        lines.append(
            f"| {wbic} | {_fmt_iou(before.get('gate_iou'))} | "
            f"{_fmt_iou(after.get('gate_iou'))} | {before.get('qa_status')} | "
            f"{after.get('qa_status')} |"
        )
    return "\n".join(lines)


def _fmt_iou(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{float(value):.6f}"


def png_size(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:24]
    return struct.unpack(">II", header[16:24])


def missing_measure_inputs(
    fixture: dict,
    *,
    sources_dir: Path,
    work_dir: Path,
    hydro_path: Path,
) -> list[str]:
    """Paths that must exist before a no-fetch measure can run."""
    missing: list[str] = []
    if not hydro_path.is_file():
        missing.append(str(hydro_path))
    rasters = work_dir / "rasters"
    for wbic in kept_wbics(fixture):
        map_key = map_key_for_wbic(wbic)
        source = sources_dir / f"{map_key}.pdf"
        if not source.is_file():
            missing.append(str(source))
            continue
        page0 = rasters / f"{map_key}-p0.png"
        single = rasters / f"{map_key}.png"
        if page0.is_file() or single.is_file():
            continue
        missing.append(str(page0))
    return missing


def build_manifest_entries(
    fixture: dict,
    *,
    sources_dir: Path,
    work_dir: Path,
) -> list[dict]:
    """Manifest rows for the fixture lakes from cached sources and rasters."""
    rasters = work_dir / "rasters"
    entries: list[dict] = []
    for wbic in kept_wbics(fixture):
        map_key = map_key_for_wbic(wbic)
        source = sources_dir / f"{map_key}.pdf"
        if not source.is_file():
            raise FileNotFoundError(f"missing source PDF: {source}")
        pages = _raster_pages_for_map(map_key, rasters, source)
        if not pages:
            raise FileNotFoundError(f"missing rasters for {map_key} under {rasters}")
        primary = max(pages, key=lambda page: page["pixels"][0] * page["pixels"][1])
        entries.append(
            {
                "wbic": wbic,
                "map_key": map_key,
                "raster_path": primary["path"],
                "raster_pages": pages,
                "source_media_type": "pdf",
                "source_path": str(source),
            }
        )
    return entries


def _raster_pages_for_map(map_key: str, rasters: Path, source: Path) -> list[dict]:
    """Build raster_pages from on-disk renders.

    Prefer ``{map_key}-pN.png`` when those exist. ``render_map_with_pymupdf``
    also writes ``{map_key}.png`` as a copy of the largest pixel page, and a
    letter citation upsampled to the request DPI can win that copy even when
    the bathymetry scan is the real sheet. Reading the per-page files keeps
    every sheet so georef can drop citations by size and ink.
    """
    pages: list[dict] = []
    index = 0
    while True:
        path = rasters / f"{map_key}-p{index}.png"
        if not path.is_file():
            break
        width, height = png_size(path)
        pages.append(
            {
                "path": str(path),
                "page": index,
                "dpi": _dpi_for_page(source, index, width, height),
                "pixels": [width, height],
            }
        )
        index += 1
    if pages:
        if len(pages) > 1:
            largest = max(page["pixels"][0] * page["pixels"][1] for page in pages)
            pages = [
                page
                for page in pages
                if page["pixels"][0] * page["pixels"][1] >= 0.08 * largest
            ]
        return pages
    single = rasters / f"{map_key}.png"
    if not single.is_file():
        return []
    width, height = png_size(single)
    return [
        {
            "path": str(single),
            "page": 0,
            "dpi": _dpi_for_page(source, 0, width, height),
            "pixels": [width, height],
        }
    ]


def _dpi_for_page(source: Path, index: int, width: int, height: int) -> float:
    """Best-effort DPI from the PDF page size. Falls back when PyMuPDF is absent."""
    try:
        import pymupdf  # type: ignore[import-not-found]
    except ImportError:
        return 0.0
    try:
        doc = pymupdf.open(source)
    except Exception:  # noqa: BLE001
        return 0.0
    try:
        if index >= doc.page_count:
            return 0.0
        rect = doc.load_page(index).rect
        inches = max(rect.width, rect.height) / 72.0
        if inches <= 0:
            return 0.0
        return round(max(width, height) / inches, 2)
    finally:
        doc.close()


def ensure_hydro(path: Path, wbics: list[str], *, force: bool = False) -> Path:
    from fishy_pipeline.states.wi.hydro_fetch import fetch_pilot_hydro, pilot_hydro_complete

    if pilot_hydro_complete(path, wbics) and not force:
        return path
    fetch_pilot_hydro(path, wbics)
    return path


def ensure_sources(
    fixture: dict,
    sources_dir: Path,
    *,
    force: bool = False,
) -> None:
    from fishy_pipeline.states.wi import catalog, documents
    from fishy_pipeline.states.wi.catalog import CatalogRow
    from fishy_pipeline.states.wi.dnr_fetch import build_dnr_opener

    rows: list[CatalogRow] = []
    for wbic in kept_wbics(fixture):
        map_key = map_key_for_wbic(wbic)
        cached = documents.find_cached_source(sources_dir, map_key)
        if cached is not None and not force:
            continue
        rows.append(
            CatalogRow(
                map_key=map_key,
                wbic=wbic,
                sheet_suffix="a",
                name=wbic,
                county="",
                acres=None,
                max_depth_ft=None,
                location="",
                pdf_url=f"{DOC_LINK_BASE}/{map_key}.pdf",
            )
        )
    if not rows:
        return
    documents.download_sources(
        rows,
        sources_dir,
        user_agent=catalog.DEFAULT_USER_AGENT,
        rate_limit_seconds=catalog.DEFAULT_RATE_LIMIT_SECONDS,
        opener=build_dnr_opener(),
    )


def ensure_rasters(
    fixture: dict,
    *,
    sources_dir: Path,
    work_dir: Path,
    dpi: int,
    force: bool = False,
) -> None:
    from fishy_pipeline.states.wi import raster

    entries: list[dict] = []
    for wbic in kept_wbics(fixture):
        map_key = map_key_for_wbic(wbic)
        source = sources_dir / f"{map_key}.pdf"
        if not source.is_file():
            raise FileNotFoundError(f"missing source PDF: {source}")
        dest = raster.raster_path_for_map(work_dir, map_key)
        page0 = work_dir / "rasters" / f"{map_key}-p0.png"
        if not force and (dest.is_file() or page0.is_file()):
            continue
        entries.append(
            {
                "wbic": wbic,
                "map_key": map_key,
                "source_path": str(source),
                "source_media_type": "pdf",
            }
        )
    if not entries:
        return
    updated, skip_count = raster.render_manifest_rasters(
        entries,
        sources_dir=sources_dir,
        work_dir=work_dir,
        dpi=dpi,
    )
    failed = [row for row in updated if row.get("raster_skip_reason")]
    if failed or skip_count:
        reasons = ", ".join(
            f"{row['map_key']}:{row.get('raster_skip_reason')}" for row in failed[:8]
        )
        raise RuntimeError(f"raster render failed for {skip_count} sheet(s): {reasons}")


def _load_partial_results(path: Path | None) -> list[dict]:
    if path is None or not path.is_file():
        return []
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = body.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and normalize_wbic(item.get("wbic"))]


def _write_results(path: Path, items: list[dict], *, seed) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = [{k: v for k, v in item.items() if k != "_sheet_rings"} for item in items]
    path.write_text(
        json.dumps(
            {"items": cleaned, "gate": DEFAULT_IOU_THRESHOLD, "seed": seed},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def run_measure(
    fixture: dict,
    *,
    sources_dir: Path,
    work_dir: Path,
    hydro_path: Path,
    fetch_roads: bool = False,
    out_path: Path | None = None,
    resume: bool = False,
) -> dict:
    """Georeference every fixture lake and return ``{"items": [...]}``."""
    from fishy_pipeline.states.wi.constants import DEFAULT_IOU_THRESHOLD as gate
    from fishy_pipeline.states.wi.georef import (
        _fail_closed_multi_sheet,
        _georeference_entry,
        gdal_tools_available,
    )
    from fishy_pipeline.states.wi.hydro import load_hydro_polygons

    if abs(gate - DEFAULT_IOU_THRESHOLD) > 1e-15:
        raise RuntimeError("sample bench refuses a non-default IoU gate")

    entries = build_manifest_entries(fixture, sources_dir=sources_dir, work_dir=work_dir)
    polygons = load_hydro_polygons(hydro_path)
    missing_hydro = [entry["wbic"] for entry in entries if entry["wbic"] not in polygons]
    if missing_hydro:
        raise RuntimeError(f"hydro missing for: {', '.join(missing_hydro)}")

    manifest_path = work_dir / "sample-9288-manifest.json"
    manifest_path.write_text(json.dumps({"entries": entries}, indent=2) + "\n", encoding="utf-8")
    tools = gdal_tools_available()

    items: list[dict] = _load_partial_results(out_path) if resume else []
    done = {normalize_wbic(item.get("wbic")) for item in items}
    done.discard(None)
    if resume and done:
        print(f"resume: keeping {len(done)} measured lake(s)", flush=True)

    for entry in entries:
        if entry["wbic"] in done:
            continue
        started = time.time()
        try:
            item = _georeference_entry(
                entry,
                manifest_path=manifest_path,
                polygons=polygons,
                multi_wbics=set(),
                shared_map_keys=set(),
                work_dir=work_dir,
                iou_threshold=DEFAULT_IOU_THRESHOLD,
                gcp_count=8,
                gdal_available=tools,
                fetch_roads=fetch_roads,
            )
        except Exception as error:  # noqa: BLE001
            item = {
                "wbic": entry["wbic"],
                "map_key": entry["map_key"],
                "qa_status": "error",
                "error": str(error)[:300],
                "iou": None,
                "reasons": [],
                "warp": {"status": "not_run"},
            }
        items.append(item)
        print(
            f"{entry['wbic']} iou={item.get('iou')} {item.get('qa_status')} "
            f"{item.get('reasons')} {time.time() - started:.0f}s",
            flush=True,
        )
        if out_path is not None:
            _write_results(out_path, items, seed=fixture.get("seed"))

    _fail_closed_multi_sheet(items, polygons, DEFAULT_IOU_THRESHOLD)
    for item in items:
        item.pop("_sheet_rings", None)
    if out_path is not None:
        _write_results(out_path, items, seed=fixture.get("seed"))
    return {"items": items, "gate": DEFAULT_IOU_THRESHOLD, "seed": fixture.get("seed")}


def measurements_from_results(results: dict) -> dict[str, dict]:
    items = results.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("results must contain a non-empty items list")
    measured: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        wbic = normalize_wbic(item.get("wbic"))
        if wbic is None:
            raise ValueError(f"invalid results wbic: {item.get('wbic')!r}")
        measured[wbic] = measurement_from_item(item)
    return measured


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fishy_pipeline --state wi sample-bench",
        description="Rerun or compare the seed-9288 forty-lake georef bench",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    measure = sub.add_parser("measure", help="Georeference every fixture lake")
    measure.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    measure.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    measure.add_argument("--work-dir", type=Path, default=DEFAULT_WORK)
    measure.add_argument("--hydro", type=Path, default=None)
    measure.add_argument("--out", type=Path, default=None)
    measure.add_argument("--dpi", type=int, default=350)
    measure.add_argument(
        "--no-fetch",
        action="store_true",
        help="refuse to download; require cached PDFs, rasters, and hydro",
    )
    measure.add_argument("--force", action="store_true", help="re-fetch and re-render")
    measure.add_argument(
        "--fetch-roads",
        action="store_true",
        help="enable road-mask clear during georef (default off for offline-friendly runs)",
    )
    measure.add_argument(
        "--resume",
        action="store_true",
        help="keep lakes already present in --out and measure only the rest",
    )

    scorecard = sub.add_parser("scorecard", help="Print the before/after scorecard")
    scorecard.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    scorecard.add_argument(
        "--results",
        type=Path,
        default=None,
        help="optional measure output; when set, after rows come from results",
    )
    scorecard.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="optional baseline fixture; its after rows become the before column",
    )

    write = sub.add_parser(
        "write-fixture",
        help="Rewrite sample-9288.json from a baseline after + measure results",
    )
    write.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    write.add_argument("--results", type=Path, required=True)
    write.add_argument(
        "--baseline",
        type=Path,
        required=True,
        help="fixture whose after rows become the new before rows (usually origin/main)",
    )
    write.add_argument("--dry-run", action="store_true")
    return parser


def _cmd_measure(args: argparse.Namespace) -> None:
    fixture = load_fixture(args.fixture)
    if int(fixture.get("seed") or 0) != SAMPLE_SEED:
        raise SystemExit(f"fixture seed must be {SAMPLE_SEED}")
    cache_dir: Path = args.cache_dir
    work_dir: Path = args.work_dir
    sources_dir = cache_dir / "sources"
    hydro_path = args.hydro or (cache_dir / HYDRO_NAME)
    out_path = args.out or (work_dir / RESULTS_NAME)
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    wbics = kept_wbics(fixture)
    if args.no_fetch:
        missing = missing_measure_inputs(
            fixture,
            sources_dir=sources_dir,
            work_dir=work_dir,
            hydro_path=hydro_path,
        )
        if missing:
            preview = "\n".join(f"  {path}" for path in missing[:20])
            raise SystemExit(
                f"missing {len(missing)} cached input(s); re-run without --no-fetch "
                f"or place files under {cache_dir} / {work_dir}:\n{preview}"
            )
    else:
        print(f"hydro ({len(wbics)} lakes) → {hydro_path}", flush=True)
        ensure_hydro(hydro_path, wbics, force=args.force)
        print(f"sources → {sources_dir}", flush=True)
        ensure_sources(fixture, sources_dir, force=args.force)
        print(f"rasters @ {args.dpi} dpi → {work_dir / 'rasters'}", flush=True)
        ensure_rasters(
            fixture,
            sources_dir=sources_dir,
            work_dir=work_dir,
            dpi=args.dpi,
            force=args.force,
        )

    print("georef measure …", flush=True)
    results = run_measure(
        fixture,
        sources_dir=sources_dir,
        work_dir=work_dir,
        hydro_path=hydro_path,
        fetch_roads=bool(args.fetch_roads),
        out_path=out_path,
        resume=bool(args.resume),
    )
    print(f"wrote {out_path}", flush=True)

    measured = measurements_from_results(results)
    lakes = []
    baseline_rows = lake_rows_by_wbic(fixture)
    for wbic in wbics:
        before = baseline_rows[wbic]["after"] if wbic in baseline_rows else measured[wbic]
        lakes.append({"wbic": wbic, "before": before, "after": measured[wbic]})
    print(scorecard_report(lakes), flush=True)


def _lakes_for_scorecard(
    fixture: dict,
    *,
    results_path: Path | None,
    baseline_path: Path | None,
) -> list[dict]:
    if results_path is None and baseline_path is None:
        return list(fixture["lakes"])
    baseline = load_fixture(baseline_path) if baseline_path is not None else fixture
    baseline_rows = lake_rows_by_wbic(baseline)
    if results_path is None:
        lakes = []
        for wbic in kept_wbics(fixture):
            row = lake_rows_by_wbic(fixture)[wbic]
            lakes.append(
                {
                    "wbic": wbic,
                    "before": baseline_rows[wbic]["after"],
                    "after": row["after"],
                }
            )
        return lakes
    measured = measurements_from_results(json.loads(results_path.read_text(encoding="utf-8")))
    lakes = []
    for wbic in kept_wbics(fixture):
        lakes.append(
            {
                "wbic": wbic,
                "before": baseline_rows[wbic]["after"],
                "after": measured[wbic],
            }
        )
    return lakes


def _cmd_scorecard(args: argparse.Namespace) -> None:
    fixture = load_fixture(args.fixture)
    lakes = _lakes_for_scorecard(
        fixture,
        results_path=args.results,
        baseline_path=args.baseline,
    )
    print(scorecard_report(lakes))


def _cmd_write_fixture(args: argparse.Namespace) -> None:
    fixture = load_fixture(args.fixture)
    baseline = load_fixture(args.baseline)
    measured = measurements_from_results(json.loads(args.results.read_text(encoding="utf-8")))
    for wbic in kept_wbics(fixture):
        if wbic not in measured:
            raise SystemExit(f"results missing wbic {wbic}")
    updated = rebase_fixture(fixture, baseline=baseline, measurements=measured)
    text = json.dumps(updated, indent=2) + "\n"
    report = scorecard_report(updated["lakes"])
    print(report)
    if args.dry_run:
        print("dry-run: fixture not written")
        return
    args.fixture.write_text(text, encoding="utf-8")
    print(f"wrote {args.fixture}")


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.action == "measure":
        _cmd_measure(args)
        return
    if args.action == "scorecard":
        _cmd_scorecard(args)
        return
    if args.action == "write-fixture":
        _cmd_write_fixture(args)
        return
    raise SystemExit(f"unknown action {args.action!r}")


if __name__ == "__main__":
    main()
