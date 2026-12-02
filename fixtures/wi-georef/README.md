# WI georef fixture

Synthetic sheet used by `pipeline/tests/test_wi_georef.py` and `python3 -m fishy_pipeline --state wi georef --fixtures`. No DNR raster or hydro extract is stored here.

## seed-9288 forty-lake bench

`sample-9288.json` records before/after gate scores for the forty lakes selected with seed `9288`. `Sample9288FixtureTest` only checks that file against itself. To remeasure against the live georef path:

```bash
# Needs the wi extra (PyMuPDF) and network the first time. PDFs land under
# pipeline/.cache/wi/sources/, hydro under pipeline/.cache/wi/sample-9288-hydro.geojson,
# rasters under pipeline/work/wi/rasters/. None of those are committed.
PYTHONPATH=pipeline python3 -m fishy_pipeline --state wi sample-bench measure \
  --cache-dir pipeline/.cache/wi \
  --work-dir pipeline/work/wi \
  --out pipeline/work/wi/sample-9288-results.json

# Resume a partial measure (keeps lakes already in --out):
PYTHONPATH=pipeline python3 -m fishy_pipeline --state wi sample-bench measure \
  --resume --out pipeline/work/wi/sample-9288-results.json

# Compare measure output to a baseline fixture (usually origin/main's copy):
PYTHONPATH=pipeline python3 -m fishy_pipeline --state wi sample-bench scorecard \
  --results pipeline/work/wi/sample-9288-results.json \
  --baseline path/to/main-sample-9288.json

# Rewrite the committed fixture: before := baseline after, after := measure results
PYTHONPATH=pipeline python3 -m fishy_pipeline --state wi sample-bench write-fixture \
  --results pipeline/work/wi/sample-9288-results.json \
  --baseline path/to/main-sample-9288.json \
  --fixture fixtures/wi-georef/sample-9288.json
```

Use `--no-fetch` when the cache already holds every PDF, raster, and the hydro extract. The harness stays generic: WBICs come only from `selection.kept`. Do not commit PDFs, rasters, hydro extracts, or anything under `pipeline/.cache` / `pipeline/work`.

`known-transform.json` is the whole fixture. The test draws a map (neatline, full-span grid, corner legend, and the shorelines for that sheet) and a matching EPSG:3071 hydro ring from:

```text
theta = radians(theta_deg)
scale = scale_m_per_px
easting  = scale * cos(theta) * col - scale * sin(theta) * row + origin_easting
northing = -scale * sin(theta) * col - scale * cos(theta) * row + origin_northing
```

Row increases south, the same way a PNG does. Cases in the file:

| WBIC | Map key | What it checks |
| --- | --- | --- |
| `0417300` | `0417300a` | Known transform. IoU at least `DEFAULT_IOU_THRESHOLD`, not queued. |
| `0261100` | `0261100a` | Different shoreline on its own sheet. Low IoU, queued. |
| `1403200` | `1403200a` | HYDROTYPE 707 reservoir. Auto-publishes when the fit clears the gate. |
| `1403299` | `1403299a` | Hydro polygon missing. Skipped as `hydro_geometry_missing`. |
| `1403201` | `1403201a` | HYDROTYPE 706 with "flowage" in the name. Same path as any lake. |
| `1403202` | `1403202a` | HYDROTYPE 706, flowage name, missing hydro. Skipped like any other. |
| `2271600` | `2271600a`, `2271600b` | Multi-sheet. Both queued. |
| `1500000`, `1500001` | `1500000a` | Two similar shorelines on one sheet. The smaller lake would score above the gate if the dominant ring were scaled to its box. Both are queued with `shared_sheet`. |
| `0850800` | `0850800b` | Shapefile skip reason kept. |
| `3000001` | `3000001a` | Unknown skip reason kept. |

`map_key` is the document name. `1500000` and `1500001` share `1500000a` and are fitted separately, then queued because the document is shared.
