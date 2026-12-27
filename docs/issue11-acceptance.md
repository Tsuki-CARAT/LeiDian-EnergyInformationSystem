# Issue #11 acceptance record

## Frozen forecast dashboard

The default dashboard now has a separate **冻结预测** mode. It reads a single frame from `/api/forecast` and retrieves post-event labels only through `/api/forecast/verification` with the matching sidecar digest. The page rejects mock or mismatched forecast identities. A missing forecast clears the current frame. A missing or mismatched verification keeps the forecast visible and clears observations and metrics.

This branch is based on GitHub `main@65138bb` and keeps its default dashboard entry, direct `/#atlas` entry, observation replay and agent changes. Vite development and preview proxy the complete `/api` namespace to the configured local gateway.

The browser run used the local frozen exports and Chrome headless through the DevTools Protocol. For each product, it selected the first and last available prediction head and the two adjacent Beijing start times, 2026-06-21 21:30 and 21:45. This exercised 12 product/head/start combinations and compared the rendered product, head, start, model version, valid window, raw cell values, grades, line ranking, same-window counts and metrics with the forecast and verification APIs. The same cell, 2307, was compared with `query_grid_probability`.

| Product | Frozen model | Heads shown | Start times exercised | Result |
|---|---|---:|---|---|
| `1h_24` | frozen | 1 and 24 | 21:30, 21:45 | all four frame selections matched |
| `3h_8` | frozen | 1 and 8 | 21:30, 21:45 | all four frame selections matched |
| `1h_3h` | frozen | 1 and 2 | 21:30, 21:45 | all four frame selections matched |

Each response contained a 65 × 71 probability grid and 10 ranked lines. The rendered page showed risk levels, line scores, exposed-tower counts, same-window lightning observations, actual count and peak current, and TP/FP/FN, POD, FAR and CSI. A clicked grid cell showed the original probability, conditional count and conditional maximum absolute current with the grades and lower bounds returned by the verification API. The browser changed display threshold to 95%, opacity to 20%, and smoothing to 3. The displayed cell values, line ranking and metrics remained identical.

The adjacent unexported start 21:15 returned HTTP 503 without a probability grid. The browser intercepted only `/api/forecast/verification` to return 503, confirmed the prediction remained visible, event absence was not asserted, a cell could still be selected, and the selected cell recovered when verification returned. Unit tests cover a mismatched verification sidecar, successful nonzero observations, a real zero-observation frame and a subsequent successful reload. Changing start, head or product preserves a valid selected line and cell. A real browser run also preserved 3D/flat mode, base map mode, loupe, camera angle and zoom. Late responses do not replace the newest requested frame. Grouped lightning counts remain available. Individual event mode uses separate positive, negative and zero-current colors, current-magnitude marker sizing, separated same-cell points and a matching legend in both map views. Tests cover those event styles in 3D and flat rendering.

The browser cycled through all four dashboard navigation entries, returned directly from frozen forecast to dynamic demo and checked that the MOCK badge and timeline returned. A fresh browser target confirmed the default dashboard at `/` and the merged Atlas page at `/#atlas`. `/api/capabilities`, `/api/forecast`, `/api/forecast/verification`, `query_grid_probability`, observation capabilities, chat, replay SSE and observation replay SSE returned expected responses through Vite. With a selected cell, sidebars fit without internal scrolling at 1920×1080, 1366×768 and 2560×1440. The screenshot is captured while the frozen dashboard and selected cell are visible and kept locally at `results/issue11-dashboard-acceptance.png`. It is ignored by Git because it depicts real derived forecast data.

The line geometries in the export are unavailable. The dashboard therefore shows the ranked line identities, scores and exposed towers without drawing invented route geometry. The grid is 2 km and does not locate individual strikes at a tower.

## Red/orange line-hit diagnostic

`model_training/scripts/line_hits.py` re-runs the frozen validation predictions and uses each head's left-closed, right-open label window. A line alert is counted once per origin, head and line. Any strike in a tower cell counts as one hit for that line, including when several towers share a cell or the window has repeated strokes.

Across 334 validation origins and 10 lines, the three products contributed 113,560 candidate line-head evaluations. No red or orange alerts were emitted. Their rates are therefore undefined and stored as JSON `null`, with “无告警，无法计算” in the report. This is a teaching diagnostic and does not establish operational safety. Synthetic tests cover red/orange hit and miss, no-alert null rates, duplicate cell/stroke counting and the half-open window boundary.

`model_training/results/line_hits.md` and `line_hits.json` include product-and-level totals plus each individual line's red/orange candidate denominator, alert count, hits, misses and nullable rate. Each line has 668 candidate evaluations for `1h_3h`, 2,672 for `3h_8` and 8,016 for `1h_24`.

## Reproduction and checks

From the repository root, start the local API with the course virtual environment and local-only export paths configured. Set `LIGHTNING_DATA_SOURCE=local`, `LIGHTNING_AGENT_PLANNER=rule`, `LIGHTNING_DATA_DIR` to the local `02_原始数据` directory and `LIGHTNING_FORECAST_DIR` to the local `results/forecast_exports` directory. Start the API on port 8765 with `python -m uvicorn realtime.replay_gateway:app --host 127.0.0.1 --port 8765`. Then start Vite from `dashboard` and Chrome headless with DevTools port 9222. Run:

~~~powershell
cd dashboard
npm ci
npm test
npm run build
node scripts/verify_issue11_browser.mjs http://127.0.0.1:5173/ ../results/issue11-dashboard-acceptance.png
~~~

The browser script checks two adjacent frames for the first and last available head of all three products, exact displayed cell/API/tool agreement for each frame, selected-frame and line-ranking agreement, display-parameter isolation, verification 503 and post-503 selection/recovery, rejection of an unexported frame, direct mode switching, map-state retention, both main entries and the three viewport layouts. Its latest run checked 12 frame combinations. `model_training/scripts/verify_issue11.py` independently validated all 68 exported forecast/verification pairs.

After merging the latest main, the frontend suite passed 59 tests, including Atlas tests, and the production build passed. The full Python suite passed 433 tests with 12 dependency deprecation warnings. One virtual-environment prefix self-check was deselected because this worktree intentionally reuses the original project's virtual environment. The local CSV access check ran with `LIGHTNING_DATA_DIR` set and was not skipped.

No forecast exports, raw CSV, weights or screenshot are included in this code change.
