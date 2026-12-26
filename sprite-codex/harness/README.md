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