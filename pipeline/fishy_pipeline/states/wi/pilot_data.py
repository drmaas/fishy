# SPDX-License-Identifier: GPL-3.0-only
"""Committed pilot GCPs and depth labels under ``pipeline/data/wi/``."""

from __future__ import annotations

import json
from pathlib import Path

from fishy_pipeline.states.wi.depth_tag import meters_to_feet

REPO_ROOT = Path(__file__).resolve().parents[4]
WI_DATA = REPO_ROOT / "pipeline" / "data" / "wi"
REVIEWED_GCP_DIR = WI_DATA / "gcps"
RECORDED_LABEL_DIR = WI_DATA / "labels"
MIN_REVIEWED_GCPS = 4


def _records_contour_labels(path: Path) -> bool:
    """True when the file digitizes at least one contour depth.

    A manual sheet note can live in the same directory with an empty ``labels``
    list. That note is not a contour-pilot lake.
    """
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    labels = body.get("labels")
    if not isinstance(labels, list):
        return False
    return any(isinstance(item, dict) and isinstance(item.get("value"), (int, float)) for item in labels)


def pilot_wbics() -> list[str]:
    """WBICs whose label files record contour pixels for the contour pilot."""
    if not RECORDED_LABEL_DIR.is_dir():
        return []
    found: list[str] = []
    for path in sorted(RECORDED_LABEL_DIR.glob("*.json")):
        if path.stem.isdigit() and _records_contour_labels(path):
            found.append(path.stem)
    return found


def reviewed_gcp_path(wbic: str) -> Path:
    return REVIEWED_GCP_DIR / f"{wbic}.json"


def recorded_label_path(wbic: str) -> Path:
    return RECORDED_LABEL_DIR / f"{wbic}.json"


def load_reviewed_gcps(wbic: str) -> dict | None:
    path = reviewed_gcp_path(wbic)
    if not path.is_file():
        return None
    body = json.loads(path.read_text(encoding="utf-8"))
    gcps = body.get("gcps")
    if not isinstance(gcps, list) or len(gcps) < MIN_REVIEWED_GCPS:
        return None
    return body


def save_reviewed_gcps(wbic: str, body: dict) -> Path:
    gcps = body.get("gcps")
    if not isinstance(gcps, list) or len(gcps) < MIN_REVIEWED_GCPS:
        raise ValueError(f"reviewed GCP file needs at least {MIN_REVIEWED_GCPS} points")
    path = reviewed_gcp_path(wbic)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**body, "version": 1, "wbic": wbic}, indent=2) + "\n", encoding="utf-8")
    return path


def load_recorded_labels(wbic: str) -> dict | None:
    path = recorded_label_path(wbic)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def recorded_depths_ft(body: dict) -> list[int]:
    """Positive integer depths expected from a label file."""
    depths: list[int] = []
    unit = str(body.get("unit") or "ft")
    for item in body.get("labels") or []:
        value = item.get("value")
        item_unit = str(item.get("unit") or unit)
        if value is None:
            continue
        depth = float(value)
        if item_unit == "m":
            depths.append(int(meters_to_feet(depth)))
        else:
            depths.append(int(round(depth)))
    return sorted(set(depths))


def label_file_unit(body: dict) -> str:
    unit = str(body.get("unit") or "ft")
    for item in body.get("labels") or []:
        if str(item.get("unit") or "").startswith("m"):
            return "m"
    if unit.startswith("m"):
        return "m"
    return "ft"


SHEET_ROLES = frozenset({"bathymetry", "citation", "photograph", "other"})
SHEET_COVERS = frozenset({"whole", "part"})
MANUAL_READ = "manual"


def manual_sheet_notes(body: dict | None) -> list[dict]:
    """Sheet notes a person read off the scan.

    A file opts in with ``read`` = ``manual`` at the root. Each sheet note
    repeats that flag. Lakes without the flag keep the automatic path.
    """
    if not isinstance(body, dict) or body.get("read") != MANUAL_READ:
        return []
    sheets = body.get("sheets")
    if not isinstance(sheets, list):
        return []
    return [sheet for sheet in sheets if isinstance(sheet, dict) and sheet.get("read") == MANUAL_READ]


def load_manual_sheet_notes(wbic: str) -> list[dict]:
    return manual_sheet_notes(load_recorded_labels(wbic))


def _fraction_window(value: object) -> bool:
    if not isinstance(value, list) or len(value) != 4:
        return False
    try:
        left, top, right, bottom = (float(item) for item in value)
    except (TypeError, ValueError):
        return False
    return 0.0 <= left < right <= 1.0 and 0.0 <= top < bottom <= 1.0


def validate_recorded_label_file(body: dict, path: Path | None = None) -> list[str]:
    """Return human-readable schema errors, or [] when the file is valid."""
    errors: list[str] = []
    prefix = f"{path}: " if path else ""
    if not isinstance(body, dict):
        return [f"{prefix}root must be an object"]
    for key in ("version", "wbic", "map_key", "page", "unit", "labels"):
        if key not in body:
            errors.append(f"{prefix}missing {key}")
    wbic = body.get("wbic")
    if wbic is not None and (not isinstance(wbic, str) or not wbic.isdigit() or len(wbic) != 7):
        errors.append(f"{prefix}wbic must be seven ASCII digits")
    if "read" in body and body.get("read") != MANUAL_READ:
        errors.append(f"{prefix}read must be {MANUAL_READ}")
    if body.get("read") == MANUAL_READ and not isinstance(body.get("source"), str):
        errors.append(f"{prefix}manual read needs a source")
    labels = body.get("labels")
    if labels is not None:
        if not isinstance(labels, list):
            errors.append(f"{prefix}labels must be a list")
        else:
            for index, label in enumerate(labels):
                if not isinstance(label, dict):
                    errors.append(f"{prefix}labels[{index}] must be an object")
                    continue
                if not isinstance(label.get("pixel"), list) or len(label.get("pixel", [])) != 2:
                    errors.append(f"{prefix}labels[{index}].pixel must be [x, y]")
                if not isinstance(label.get("value"), (int, float)):
                    errors.append(f"{prefix}labels[{index}].value must be a number")
                if label.get("confidence") is not None and not isinstance(label.get("confidence"), (int, float)):
                    errors.append(f"{prefix}labels[{index}].confidence must be a number")
    sheets = body.get("sheets")
    if "sheets" in body:
        if not isinstance(sheets, list):
            errors.append(f"{prefix}sheets must be a list")
        else:
            for index, sheet in enumerate(sheets):
                if not isinstance(sheet, dict):
                    errors.append(f"{prefix}sheets[{index}] must be an object")
                    continue
                if not isinstance(sheet.get("page"), str) or not sheet.get("page"):
                    errors.append(f"{prefix}sheets[{index}].page must be a file name")
                if sheet.get("role") not in SHEET_ROLES:
                    errors.append(f"{prefix}sheets[{index}].role is not a sheet role")
                if sheet.get("covers") not in SHEET_COVERS:
                    errors.append(f"{prefix}sheets[{index}].covers must be whole or part")
                if sheet.get("read") != MANUAL_READ:
                    errors.append(f"{prefix}sheets[{index}].read must be {MANUAL_READ}")
                if not isinstance(sheet.get("source"), str) or not sheet.get("source"):
                    errors.append(f"{prefix}sheets[{index}].source must be a string")
                if "shore_window" in sheet and not _fraction_window(sheet.get("shore_window")):
                    errors.append(f"{prefix}sheets[{index}].shore_window must be four fractions")
                for flag in ("neatline", "shore_closed", "runs_off_page"):
                    if flag in sheet and not isinstance(sheet.get(flag), bool):
                        errors.append(f"{prefix}sheets[{index}].{flag} must be a boolean")
    depths = body.get("depths_read")
    if "depths_read" in body:
        if not isinstance(depths, list):
            errors.append(f"{prefix}depths_read must be a list")
        else:
            for index, item in enumerate(depths):
                if not isinstance(item, dict):
                    errors.append(f"{prefix}depths_read[{index}] must be an object")
                    continue
                if not isinstance(item.get("value"), (int, float)):
                    errors.append(f"{prefix}depths_read[{index}].value must be a number")
                if not isinstance(item.get("unit"), str) or not item.get("unit"):
                    errors.append(f"{prefix}depths_read[{index}].unit must be a string")
                if not isinstance(item.get("where"), str) or not item.get("where"):
                    errors.append(f"{prefix}depths_read[{index}].where must be a string")
                if item.get("read") != MANUAL_READ:
                    errors.append(f"{prefix}depths_read[{index}].read must be {MANUAL_READ}")
                if not isinstance(item.get("source"), str) or not item.get("source"):
                    errors.append(f"{prefix}depths_read[{index}].source must be a string")
    return errors


def validate_committed_label_files() -> list[str]:
    errors: list[str] = []
    if not RECORDED_LABEL_DIR.is_dir():
        return errors
    for path in sorted(RECORDED_LABEL_DIR.glob("*.json")):
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            errors.append(f"{path}: invalid JSON ({error})")
            continue
        errors.extend(validate_recorded_label_file(body, path))
        wbic = str(body.get("wbic", ""))
        if path.stem != wbic:
            errors.append(f"{path}: filename does not match wbic {wbic}")
    return errors


def depths_match_recorded(traced_depths: list[int], body: dict) -> tuple[bool, list[str]]:
    expected = set(recorded_depths_ft(body))
    traced = {int(depth) for depth in traced_depths if int(depth) != 0}
    reasons: list[str] = []
    extra = traced - expected
    if extra:
        reasons.append("depth_not_in_recorded_labels")
    missing = expected - traced
    if missing:
        reasons.append("recorded_depth_missing")
    return (not reasons, reasons)