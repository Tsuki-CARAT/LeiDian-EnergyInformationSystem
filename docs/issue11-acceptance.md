# Issue #11 acceptance record

## Frozen forecast dashboard

The default dashboard now has a separate **冻结预测** mode. It reads a single frame from `/api/forecast` and retrieves post-event labels only through `/api/forecast/verification` with the matching sidecar digest. The page rejects mock or mismatched forecast identities. A missing forecast clears the current frame. A missing or mismatched verification keeps the forecast visible and clears observations and metrics.

The browser run used the local frozen exports and Chrome headless through the DevTools Protocol. For each product, it selected head 1 and the two adjacent Beijing start times, 2026-06-21 21:30 and 21:45.

| Product | Frozen model | Heads shown | Start times exercised | Result |
|---|---|---:|---|---|
| `1h_24` | `1h_24-bcc835f6767da979` | 1 | 21:30, 21:45 | frozen frame and sidecar verification loaded |
| `3h_8` | `3h_8-35826c68f2bdedc4` | 1 | 21:30, 21:45 | frozen frame and sidecar verification loaded |
| `1h_3h` | `1h_3h-12d7e1b660fd3700` | 1 | 21:30, 21:45 | frozen frame and sidecar verification loaded |

Each response contained a 65 × 71 probability grid and 10 ranked lines. The rendered page showed risk levels, line scores, exposed-tower counts, same-window lightning observations, actual count and peak current, and TP/FP/FN, POD, FAR and CSI. The browser changed display threshold to 95%, opacity to 20%, and smoothing to 3. Re-fetching each selected frame produced identical raw probability grids, ranks and metadata.

The adjacent unexported start 21:15 returned HTTP 503 without a probability grid. The UI test also selects an unavailable frame and confirms the old display is cleared without a mock fallback. The screenshot from the successful browser run is kept locally at `results/issue11-dashboard.png` and is ignored by Git because it depicts real derived forecast data.

The line geometries in the export are unavailable. The dashboard therefore shows the ranked line identities, scores and exposed towers without drawing invented route geometry. The grid is 2 km and does not locate individual strikes at a tower.

## Red/orange line-hit diagnostic

`model_training/scripts/line_hits.py` re-runs the frozen validation predictions and uses each head's left-closed, right-open label window. A line alert is counted once per origin, head and line. Any strike in a tower cell counts as one hit for that line, including when several towers share a cell or the window has repeated strokes.

Across 334 validation origins and 10 lines, the three products contributed 113,560 candidate line-head evaluations. No red or orange alerts were emitted. Their rates are therefore undefined and stored as JSON `null`, with “无告警，无法计算” in the report. This is a teaching diagnostic and does not establish operational safety. Synthetic tests cover red/orange hit and miss, no-alert null rates, duplicate cell/stroke counting and the half-open window boundary.

`model_training/results/line_hits.md` and `line_hits.json` include product-and-level totals plus each individual line's red/orange candidate denominator, alert count, hits, misses and nullable rate. Each line has 668 candidate evaluations for `1h_3h`, 2,672 for `3h_8` and 8,016 for `1h_24`.

## Reproduction and checks

From the repository root, start the local API with the course virtual environment and local-only export paths configured, then start Vite from `dashboard`. With Chrome running headlessly on DevTools port 9222, run:

~~~powershell
cd dashboard
npm ci
npm test
npm run build
node scripts/verify_issue11_browser.mjs
~~~

The browser script checks both consecutive frames for all three products, frozen stage and model identity, line-rank presence, display-parameter isolation, and rejection of an unexported frame. `model_training/scripts/verify_issue11.py` independently validated all 68 exported forecast/verification pairs. `python -m unittest model_training.tests.test_line_hits` passed all four synthetic cases.

The dashboard test suite passed 37 tests and the production build passed. The full Python suite passed 523 tests with 13 dependency deprecation warnings and two subtests. Its environment-prefix self-check was excluded because this isolated worktree intentionally reuses the original project virtual environment. The local CSV access check ran with `LIGHTNING_DATA_DIR` set to the user's local data directory, so no test was skipped.

No forecast exports, raw CSV, weights or screenshot are included in this code change.
