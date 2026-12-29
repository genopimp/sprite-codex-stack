# Sprite-Codex Harness

Automated sprite QA harness for the 16-bit dark-surreal RPG sprite project.
It intakes a file of sprite descriptions, renders them with the SDXL
pixel-art baker (GPU-swapped with llama-server), restarts Qwen, visually
QA-scores every sprite, and shows a live ranked leaderboard in a local
dark-mode web UI.

## Launch

```powershell
C:\Users\edwar\development\Sprite-Codex\harness\start-harness.ps1
# or headless:
powershell -ExecutionPolicy Bypass -File C:\Users\edwar\development\Sprite-Codex\harness\start-harness.ps1 -NoBrowser
# or manually:
D:\LLM\art-gen\.venv\Scripts\python.exe harness\server.py
```

Then open **http://127.0.0.1:8095**. (Port 8080 = llama-server, 8090 =
Mission Control; the harness never binds those.)

## Source intake

Upload a file or type a local path. Accepted formats (auto-detected):
JSON arrays (`tiers_test.json`), wrapped JSON objects (`archetypes.json`
with `"archetypes"`), JSONL, Markdown bullet/heading lists, plain text
(one description per line). Quick-pick buttons exist for `archetypes.json`
and `tiers_test.json` in the repo root. Variants: 1-4 (default 2).
Size: default 64x64.

## LLM selection (Local vs Monolith)

The intake panel has an **LLM for prompt prep & visual QA** selector:

- **Local (Alienware · 127.0.0.1:8080)** - default; behaviour is unchanged:
  local llama-server is stopped before SDXL and restarted via
  `D:\LLM\start-qwen4.ps1` before visual QA.
- **Monolith (Remote · 192.168.53.51:8080)** - prompt rewriting and visual
  QA call the Monolith `llama-qwen4` container. A local `llama-server.exe`
  is still stopped before SDXL so the bake gets the full 12 GB VRAM, but
  Alienware's llama-server is **never** started/restarted afterwards.

A live health badge next to the selector shows **Up** (+ model alias /
vision), **Loading**, or **Offline — needs to be started**. It is checked
on page load, whenever the selection changes, every 20 s, and via the
**Check** button. The chosen `llm_target` / `llm_url` are recorded in each
run's `state.json`. CLI: `python runner.py <source> [variants] --monolith`.

## Pipeline stages

1. **Preparing Prompts** - parse + normalize entries (stable snake_case ids,
   baker-valid categories, prompts trimmed to <= 75 CLIP tokens); optionally
   rewrite prompts with local Qwen while it is still up (style boilerplate
   and multiplicity words stripped; falls back to source text on failure).
2. **Stopping Qwen** - stop llama-server cleanly to free the 12 GB GPU
   (same pattern as `run-art-batch.ps1 -SwapLlama`).
3. **Rendering Sprites (X/N)** - run `bake_art.py` on a run-scoped manifest
   (`harness\runs\<run_id>\`), streaming progress from baker stdout.
4. **Starting Qwen** - ALWAYS restart via `D:\LLM\start-qwen4.ps1` and wait
   for `/health {"status":"ok"}` - even if baking failed or the run was
   cancelled.
5. **Visual QA (X/N)** - each snapped PNG is upscaled 4x nearest-neighbour
   onto a checkerboard and scored by local Qwen vision; results persist
   incrementally to `results.json` / `state.json` so the UI updates live.
6. **Done** (or **Failed** / **Cancelled**).

Cancel Run kills the baker child process and restores llama-server.

## Pipeline progress & Mini Neural Core

The **Pipeline** panel shows a 4-step stepper (**1. Prompt Prep -> 2. SDXL Render
-> 3. Visual QA -> 4. Done**; completed = emerald check, active = pulsing stage
colour). The GPU-swap stages appear as a small amber pill (*Stopping Qwen*,
*Starting Qwen* / *Checking Monolith LLM*). Below it: the active stage line with
`X/N`, percentage and current sprite (e.g. `Rewriting 4/10 · 40% ·
orchid_crowned_pilgrim on Monolith`), a progress bar, elapsed `MM:SS` (ticks every
second while running), `ETA ~Xm Ys` and throughput `N/min`.

Beside it sits a 150 px **Mini Neural Core** whose visuals bind 1-to-1 to the
run's `state.json` telemetry:

| Core element | Driven by |
|---|---|
| Glow & hue | stage: idle slate, prep cyan, stopping/starting Qwen amber, rendering orange-magenta, visual QA violet, done emerald, failed/cancelled crimson |
| Orbital ring speed | `items_per_min` while a stage is active (faster = higher throughput); slow drift when idle/done |
| Outer progress arc | active stage `done / total` |
| Center readout | phase % during prep/render; live `avg_score` (e.g. `6.7★`) during QA/done |
| Sprite pips (one per rendered sprite, two rings above 40) | `sprite_pips`: dim slate queued, white pulsing active, cyan/blue rendered, scored: emerald >= 8.0, cyan 6.5-7.9, amber 4.5-6.4, red < 4.5. Hover a pip for its id + score |

Click the core, the **?** button or **Core Key** for a popup legend (Mission
Control style) showing each binding's live value.

New `state.json` fields: `prep_done`, `prep_total`, `current_item`,
`started_at`, `stage_started_at`, `finished_at`, `items_per_min`,
`eta_seconds`, `avg_score`, `best_score`, `scored_count`, `last_sprite`,
`sprite_pips` (`[{id, status, score}]`; pip ids are `<id>_v<k>` when the run
has more than one variant). Older runs without these fields still display.

## Parallel render + remote QA (Monolith)

When a **remote** LLM (Monolith or a custom non-local URL) is selected **and**
its `/health` check is OK before rendering starts, visual QA runs in parallel
with SDXL:

- `state.json` gets `"parallel_qa": true` and `qa_total = entries x variants`.
- One background worker thread (`parallel-qa`) reads finished sprites from a
  queue. `bake_art.py` prints `[n/N] <category>/<id>_v<k> seed=...` only
  **after** it has saved `output/snapped/<category>/<id>_v<k>.png`, so each
  progress line queues that PNG (each path at most once). Before queueing, the
  file must exist and end with the PNG `IEND` chunk; if it exists but is still
  being written, the harness waits up to 5 s.
- As Monolith scores each sprite, `results.json` is updated (sorted by overall
  score), and `qa_done`, `avg_score`, `best_score`, `scored_count`,
  `last_sprite` and the sprite's pip (`scored`) update live. The log shows
  `QA [k/N] <id>_v<n>: <score>/10`.
- When the baker exits cleanly, a catch-up scan queues any rendered PNG that
  never showed up in stdout (for example variants skipped by `--resume`), then
  the worker is stopped. If Monolith is still scoring, the stage moves to
  **Visual QA** while the remaining sprites drain.
- Afterwards a short catch-up QA pass scores anything still unscored, or
  retries sprites whose QA call failed. If the remote LLM was unreachable at
  the start, the normal post-render QA scores everything.
- On cancel or baker failure, queued-but-unstarted sprites are dropped and the
  worker thread is joined before the run finishes.
- **Local** mode is unchanged and strictly sequential (render all, restart
  local llama-server, QA all), so the RTX 4070 SUPER never shares VRAM.

UI: during a parallel run the Pipeline panel shows a violet **PARALLEL** pill
and the status line reads `Rendering 12/40 on Alienware · QA'd 9/40 on
Monolith`. The ranked list and the Mini Neural Core pips refresh while SDXL is
still rendering, and the core's center shows the live average score with
`<rendered>R / <QA'd>Q`.

## Scoring rubric (1-10 integers, from Qwen vision)

| Metric          | Weight | Meaning                                                        |
|-----------------|--------|----------------------------------------------------------------|
| accuracy        | 0.30   | accuracy to the description and key visual motifs              |
| render_quality  | 0.25   | silhouette clarity, pixel readability, cutout cleanliness      |
| anchor_ease     | 0.20   | ease of defining attachment/socket anchors (limbs, head, core) |
| style_cohesion  | 0.25   | fits a crisp 16-bit RPG pixel-art sprite aesthetic             |

`overall` is the weighted composite (rounded to 0.1). A sprite **passes**
at overall >= 6.0 (or the model's own `pass_flag` when present), plus a
1-2 sentence critique note. Model JSON is parsed robustly (markdown fences
stripped, values clamped to 1-10); a failed QA call is recorded per sprite
without aborting the run.

## Tile & backdrop mode (per-entry render_mode)

Entries may carry a `render_mode` (plus `asset_kind` / `batch_group` /
`size`); these fields flow through `entries.json` into the manifest and
into each result record so post-processing can branch per entry:

- `transparent_cutout` (or no `render_mode`): the classic path, unchanged -
  background removal, tight crop + transparent pad, grid snap.
- `opaque_full_bleed_tile` (64x64): the full raw frame is kept - no
  background removal, no crop, no transparent padding - and downscaled
  whole-square with nearest-neighbour to the entry size. Fully opaque.
- `opaque_full_frame` (256x144): the square render is centre-cropped to
  16:9 (equal strips removed from top and bottom), then downscaled with
  nearest-neighbour - never stretched. The crop box is recorded in the
  result metadata (`crop`).

The FLUX.2 prompt wrapper drops the `sprite` framing and the `transparent
background` demand for these entries (`pixel art, <prompt>, game asset`);
normal sprites keep the exact previous wrapper. For SDXL, `bake_art.py`
still cuts out and snaps everything (it is never edited); the harness
re-derives the tile/backdrop outputs from the raw frames bake_art.py saved
(`output/raw/<cat>/<id>_v<k>.png`) after the baker finishes. QA composites
tile/backdrop results as opaque and scores them with a rubric variant that
does not penalise the absence of transparency.

Note: truly seamless tiling would need new ComfyUI nodes/models (tiling
samplers or offset tricks); that is out of scope here.

## Refinement loop, pool curation & lineage

Every scored sprite (run_id + variant) is recorded in harness/runs/pool.json
(written with the Windows-safe atomic writer). Past runs are backfilled when
the pool is read, so earlier batches show up as Gen 1.

Each sprite card has Loop, Final and Drop buttons (click again to clear back
to unreviewed). Loop remembers the exact variant card you clicked and shows
an optional guidance note. Filter tabs: Active, In Loop, Final, Dropped, All.
Current Run shows the selected run's cards; Full Pool shows one card per
sprite across all runs.

Run Refinement Loop (N) re-runs only sprites marked In Loop (Final and
Dropped are excluded) on the selected LLM. Qwen rewrites each previous SDXL
prompt using the QA sub-scores, QA notes and your optional note (thinking
off). The same render + QA pipeline runs, including parallel Monolith QA.
New results are stored as Gen N+1 linked to the parent variant, with a score
delta. When the loop finishes, looped sprites return to unreviewed and show
"Gen N - Ready to review". The Lineage (N) strip on each card shows
Gen 1 -> Gen 2 -> ... with thumbnails, scores, deltas, prompts and QA notes.

- GET /api/pool - pool sprites, statuses, generations, counts
- GET /api/lineage/<sprite_id> - ordered generation chain
- POST /api/curation - {id, status, run_id?, variant?, user_note?}
- POST /api/refine - {sprite_ids?, variants?, size?, llm_target?, llm_url?};
  400 when no sprite is in the loop, 409 when a run is active

## API

- `GET /api/health` - liveness + active-run flag
- `GET /api/llm-health` - `?target=local|monolith` (default `local`) or
  `?url=http(s)://...`; returns `{ok, target, url, status, vision,
  model_alias, message}` where `status` is `ok`, `loading` or `offline`
- `GET /api/runs` - past + current runs, newest first
- `GET /api/runs/<id>` - state, log tail, ranked results (404 unknown)
- `POST /api/start` - `{source, variants, size, rewrite?, llm_target?,
  llm_url?}`; `llm_target` defaults to `local`; 409 if busy, 400 if the
  target/url is invalid
- `POST /api/cancel` - cancel the active run
- `POST /api/upload` - multipart or raw body with `X-Filename`
- `GET /api/sources` - quick-picks, repo files, uploads
- `GET /media/<run_id>/...` - sprite PNGs from `harness\runs\<id>\output\`
  (path-traversal safe: `..`, absolute paths and non-PNG are rejected)

## Tests

```powershell
cd C:\Users\edwar\development\Sprite-Codex
D:\LLM\art-gen\.venv\Scripts\python.exe -m unittest discover -s harness/tests
```

All tests use temporary runs directories, ephemeral ports, and fake
managers - they never touch llama-server or run a real SDXL bake.

## Layout

```
harness\
  server.py            web UI + JSON API (stdlib http.server, port 8095)
  runner.py            run manager: GPU swap -> bake -> restart -> QA
  parser.py            description intake / normalization
  clip_trim.py         CLIP token counting + prompt trimming (<= 75 tokens)
  manifest_builder.py  baker-compatible manifest builder
  prompts.py           Qwen prompt rewriting + HTTP helpers
  qa.py                vision QA rubric call + robust score parsing
  start-harness.ps1    launcher
  static\index.html    single-file dark-mode UI
  tests\               unit tests
  runs\<run_id>\       per-run manifest / output / results / state
  uploads\             uploaded source files
```