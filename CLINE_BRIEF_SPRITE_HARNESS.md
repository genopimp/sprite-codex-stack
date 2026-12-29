# Cline brief: Sprite-Codex harness, tile/backdrop mode, rewrite switch, subset runs, completion notice

Work location: this git clone, C:\Users\edwar\development\sprite-codex-stack, branch harness-tile-mode.
Edit only files under sprite-codex/harness in this clone (plus this brief only if you must, never its rules).
The live harness at C:\Users\edwar\development\Sprite-Codex\harness (port 8095) is NOT a git checkout and must not be edited, copied over, or restarted.
Do not edit anything outside this clone, including D:\LLM\art-gen\bake_art.py, D:\LLM\run-milestone-queue.ps1 and D:\LLM\run-harness-queue.ps1.
Do not restart or stop the live harness on port 8095, do not start an art run, do not start or stop llama-server or ComfyUI, do not push, do not switch branches.
runs/, uploads/ and concepts.json are live data: never create them in git and never commit them.

Test command (pytest is NOT installed in this Python; the tests are unittest):
  cd C:\Users\edwar\development\sprite-codex-stack\sprite-codex\harness
  & 'D:\LLM\art-gen\.venv\Scripts\python.exe' -m unittest discover -s tests -p 'test_*.py'
Baseline on this branch before any change: 179 tests, OK.
Tests use fakes only: no image generation, no ComfyUI launch, no llama-server start/stop, no real notifications, no network calls.

Smoke test of the server, only if you need one: start the clone's server on a free port other than 8095, for example
  & 'D:\LLM\art-gen\.venv\Scripts\python.exe' server.py --port 8096 --runs-dir <a temp folder>
and stop only the process you started. Never bind 8095 and never point --runs-dir at the live harness.

First consumer: C:\Users\edwar\development\cancellith-design\sprite_batch_terrain_objects.json (read only; root object with "concepts", 91 entries, all prompt_preoptimized: true).
Fields: batch_group terrain (58) / object (23) / background (10); render_mode opaque_full_bleed_tile (58, size 64x64), transparent_cutout (23, 64x64), opaque_full_frame (10, size 256x144).

## Current behaviour (verified 2026-12-29)
- UI Start Run (static/index.html, btnstart) posts source, variants, size, llm_target, generator. It never sends rewrite.
- POST /api/start defaults rewrite to True when the field is missing. So a UI file start rewrites prompts.
- POST /api/concepts/render already defaults rewrite off when every entry has prompt_preoptimized. The "using optimized prompts" toast belongs to that Concepts path only.
- runner.py: for FLUX, a non-empty flux_prompt is used as-is only when rewrite is off.
- comfy_backend.format_flux_prompt wraps every prompt as "pixel art sprite, ..., game asset, transparent background" (TRIGGER_SUFFIX).
- comfy_backend.postprocess_sprite always does background removal, tight crop + transparent pad (crop_and_fit), snap. No opaque/tile path.
- The SDXL path renders through D:\LLM\art-gen\bake_art.py, which is outside this clone and must not be edited. bake_art.py saves the raw frame to output/raw/<category>/<id>_v<k>.png before it cuts out and snaps. If SDXL tile handling is needed, do it inside this clone by post-processing those saved raw frames after the baker finishes.
- manifest_builder honours per-entry size.
- No entry subset for file starts. No completion notification. Terminal stages: done, failed, cancelled (interrupted runs are marked failed on startup).

## SH1: Prompt rewrite switch for file starts
- Add a "Rewrite prompts with Qwen" checkbox to the Run form. The UI sends rewrite explicitly.
- When a source path is chosen, the UI learns whether the file's entries are pre-optimized (add a small read-only endpoint, e.g. GET /api/inspect?source=..., that parses with parser.load_and_normalize and returns entry count, how many have prompt_preoptimized, and counts by render_mode). Default the checkbox OFF when every entry is pre-optimized, ON otherwise. Show a text line saying which applies and why.
- Server: when /api/start omits rewrite, use the same rule as concepts/render (off when all entries are pre-optimized). An explicit rewrite value still wins, so existing API callers that pass rewrite keep their behaviour.
- Acceptance: UI start of the terrain batch sends rewrite=false by default and says prompts are pre-optimized; a plain description file defaults on; explicit toggle is respected.
- Tests: inspect endpoint counts; /api/start default with and without pre-optimized entries; explicit true/false preserved. Fake the manager so nothing runs.

## SH2: Run a chosen subset of entries from a file
- /api/start accepts optional ids (list of entry ids). After parsing, keep only those entries, in file order. Unknown ids return 400 listing them. Empty list means all.
- UI: after inspecting a file, show an entry list with checkboxes (id, name, batch_group/render_mode), Select all / none, and Start runs only the checked entries. Default all checked.
- Acceptance: selecting 3 tile ids renders only those 3 entries (x variants); unselected entries are absent from entries.json and manifest.
- Tests: subset filtering, unknown id error, order preserved, no ids = all.

## SH3: Per-entry tile and backdrop mode
- Mode comes from render_mode: opaque_full_bleed_tile and opaque_full_frame use tile/backdrop handling. transparent_cutout and entries without render_mode keep the current cutout path byte-for-byte.
- Tile/backdrop: keep the full raw frame; no background removal; no tight crop; no transparent padding. Output is fully opaque.
  - opaque_full_bleed_tile to 64x64 (or entry size): downscale the whole square with nearest-neighbour (or modal if already present), no crop.
  - opaque_full_frame to 256x144: the render is square. Center-crop the square to 16:9 (remove equal strips from top and bottom), then downscale to 256x144. Do not stretch. Record the crop in the result metadata.
- Prompt: for tile/backdrop entries do not append "transparent background" (and drop the "sprite" framing if it is part of the wrapper). Normal sprites keep the exact current wrapper.
- Carry render_mode, asset_kind, batch_group and size through entries.json into the manifest/result so post-processing can branch per entry. The FLUX path in this clone is the primary target. For SDXL, re-derive tile/backdrop outputs from the raw frames bake_art.py already saved, inside this clone; do not edit bake_art.py.
- QA: tiles/backdrops must not fail for lacking transparency. Composite them as opaque; if any deterministic check or rubric text penalizes missing transparency, skip it for these entries. Keep scoring otherwise.
- True seamless generation would need new ComfyUI nodes/models (tiling samplers or offset tricks); out of scope. Say so in the README.
- Acceptance: a fake 512x512 raw tile becomes an opaque 64x64 image equal to a full-frame downscale; a fake square backdrop becomes opaque 256x144 via center crop; object entries produce identical output to before.
- Tests: postprocess for each render_mode with synthetic images; prompt wrapper with and without suffix; manifest carries render_mode; existing tests still pass.

## SH4: 3x3 seam preview in the UI
- For tile/backdrop results, the card shows the image repeated in a 3x3 grid (CSS background-repeat or canvas, nearest-neighbour, no smoothing) with a toggle between single and 3x3.
- Normal sprite cards unchanged.
- Acceptance: tile cards offer the 3x3 view; object cards do not change.

## SH5: Optional "notify me when done"
- Checkbox on the Run form, default off; /api/start accepts notify (bool). Store it in run state.
- When the run reaches done, failed or cancelled, send one notification if notify was set. Interrupted runs marked failed on startup may notify too if they had notify set.
- Read the ntfy topic from D:\LLM\ntfy_topic.txt and webhook settings (url, secret, signature_header) from D:\LLM\monitor\webhook.json at runtime. This repository is public: never write the topic, URL or secret into code, tests, logs, README, commit messages or the repo. Tests point these paths at temp files with dummy values.
- Signing: HMAC-SHA256 over "<unix seconds>.<exact JSON body>", lowercase hex, header x-llama-core-signature (or signature_header if set) = "t=<ts>,v1=<hex>". JSON body compact.
- Notification failure must never fail the run; log only that it failed, without the URL, topic or secret.
- Acceptance: fake sender receives exactly one signed call per ending for each of done, failed, cancelled when notify is on, none when off.
- Tests: signature matches an independently computed HMAC for a fixed dummy secret and timestamp; each terminal stage; missing config files are a no-op.

Commit each milestone with a subject starting "<ID>: " (for example "SH1: ..."). Commit only files under sprite-codex/harness. Stop after committing the milestone.
