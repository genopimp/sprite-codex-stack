# sprite-codex-stack

Local **Qwen4-35B-A3B** serving plus the **Sprite-Codex** SDXL sprite pipeline and Qwen visual-QA harness.

| Folder | What it is |
| --- | --- |
| `monolith/` | Unraid Docker Compose for `llama-qwen4` (llama.cpp CUDA server, vision enabled) on Monolith. |
| `alienware/` | Alienware launch script for Qwen4, Mission Control monitor, and the SDXL art-batch scripts. |
| `sprite-codex/` | Archetype / tier design files and the automated intake → render → visual QA harness. |
| `assets/` | `llama-qwen4-docker.png`, the Unraid container icon. |

Model weights (`*.gguf`), virtualenvs, caches, logs, render outputs, and local webhook config are intentionally not in this repo.

## monolith/

Tuned for an RTX 3070 (8 GB) with MoE experts offloaded to system RAM: `--load-mode none`, `-c 32768`, `--moe-cache-mib 1800`, `-t 8 -tb 12`.

1. Copy the three model files into `/mnt/user/appdata/llama-cpp/models/Qwen4-35B-A3B/`:
   - `Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf`
   - `Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf`
   - `mmproj-F16.gguf`
2. In Unraid, install **Docker Compose Manager**, add a stack named `llama-qwen4`, and paste `monolith/docker-compose.yml`.
3. Copy `monolith/monitor/` (`server.py`, `index.html`, `docker-compose.yml`) into `/mnt/user/appdata/llama-cpp/monitor/`.
4. Compose Up. `llama-qwen4` listens on `http://192.168.53.51:8080` (custom network `br0.3`), and the **LLAMA CORE // MISSION CONTROL — MONOLITH** sidecar `llama-qwen4-monitor` serves <http://192.168.53.51:8090/>. The `llama-qwen4` **WebUI** link opens Mission Control. See `monolith/monitor/README.md`.

Health check:

```bash
curl -s http://192.168.53.51:8080/health
```

The compose labels point the Unraid icon at:

`https://raw.githubusercontent.com/genopimp/sprite-codex-stack/main/assets/llama-qwen4-docker.png`

If the container OOMs on load, lower `--moe-cache-mib` (for example to `1200`).

## alienware/

Expected layout on the Alienware machine:

- `D:\LLM\start-qwen4.ps1`
- `D:\LLM\monitor\server.py`, `index.html`
- `D:\LLM\art-gen\bake_art.py`, `run-art-batch.ps1`, `notify-done.ps1`

Start Qwen4 and Mission Control:

```powershell
D:\LLM\start-qwen4.ps1
```

- llama-server: `http://127.0.0.1:8080`
- Mission Control: `http://127.0.0.1:8090`

Run an SDXL art batch (optionally stopping llama-server first to free the GPU, then restarting it):

```powershell
powershell -ExecutionPolicy Bypass -File D:\LLM\art-gen\run-art-batch.ps1 -SwapLlama
```

### Notifications (no secrets committed)

- Mission Control ntfy alerts read the topic from the `NTFY_TOPIC` environment variable, or from a local `ntfy.json` next to `server.py`. The default in source is the placeholder `YOUR_NTFY_TOPIC`.
- Signed completion / watchdog webhooks read `D:\LLM\monitor\webhook.json`. Copy `alienware/monitor/webhook.example.json` to `webhook.json` and fill in your own URL and signing secret. `webhook.json` is gitignored.
- `notify-done.ps1` posts `art_batch_done` using that same local `webhook.json`, and exits quietly if the file is absent.

## sprite-codex/

- `archetypes.json` / `archetypes.md`: archetype descriptions.
- `tiers_test.json` / `tiers_test.md`: Low / Mid / High / S-Tier class and item test designs.
- `harness/`: web UI and pipeline that parses a description file, renders sprites with the SDXL baker, restarts Qwen, asks Qwen to visually score each sprite, and shows a ranked leaderboard.

Launch the harness on Alienware:

```powershell
C:\Users\edwar\development\Sprite-Codex\harness\start-harness.ps1
```

Then open `http://127.0.0.1:8095`.

Run the harness tests from `sprite-codex/harness`:

```powershell
D:\LLM\art-gen\.venv\Scripts\python.exe -m pytest tests
```

See `sprite-codex/harness/README.md` for intake formats, pipeline stages, and scoring criteria.
