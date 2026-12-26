# Monolith Mission Control (`llama-qwen4-monitor`)

Linux/Docker port of **LLAMA CORE // MISSION CONTROL** for the Monolith `llama-qwen4` stack.
It keeps the Alienware dashboard's look: the Neural Core card with its 1-to-1 live metric bindings,
discrete token pips and the clickable Core Key popup, the engine gauges, throughput and GPU charts,
and the CPU / system RAM offload card.

| File | Purpose |
| --- | --- |
| `monitor/server.py` | Stdlib-only Python 3 server (no pip installs). Serves `/`, `/api/telemetry` (also `/api/status`) and `/healthz` on port `8090`. |
| `monitor/index.html` | Dashboard UI, titled **LLAMA CORE // MISSION CONTROL — MONOLITH**. |
| `monitor/docker-compose.yml` | Copy of the stack compose file. The server reads the `llama-qwen4` launch flags from it for the offload card. |
| `docker-compose.yml` | Updated stack: adds `--metrics` to `llama-qwen4`, points its **WebUI** label at Mission Control (`:8090`), and adds the `llama-qwen4-monitor` sidecar. |

## Data sources (Linux)

- **GPU:** `nvidia-smi --query-gpu=name,utilization.gpu,utilization.memory,memory.used,memory.free,memory.total,temperature.gpu,power.draw,power.limit,clocks.gr,clocks.mem,fan.speed --format=csv,noheader,nounits`. If `nvidia-smi` is missing, the GPU fields show as unavailable and nothing crashes.
- **System RAM:** `/proc/meminfo` (shows the host's 64 GB DDR5 from inside the container).
- **CPU:** `/proc/stat` deltas, plus `os.cpu_count()`.
- **llama-server:** `GET /health`, `/props`, `/slots` and `/metrics` on `LLAMA_URL`. Live gen tok/s comes from deltas of `llamacpp:tokens_predicted_total` (3 s window). Context / KV fill comes from `/slots` `n_prompt_tokens` + `n_decoded`. Completed requests feed Recent Tasks and the request token tank (prompt vs generated).
- **llama-server RSS / CPU:** read from `/proc/<pid>` because the sidecar shares `llama-qwen4`'s PID namespace (`pid: "service:llama-qwen4"`). If that isn't available, the process state comes from `/health`.
- The Alienware-only Cline turn parser, ntfy alerts and watchdog webhook are not included. The token tank shows per-request prompt/generated tokens instead of Cline turns.

Environment variables: `LLAMA_URL` (default `http://127.0.0.1:8080`), `PORT` (`8090`), `HOST` (`0.0.0.0`),
`NODE_NAME` (`MONOLITH // RTX 3070`), `MODEL_LABEL` (`Qwen4-35B-A3B`), optional `LLAMA_LOG`, `LLAMA_COMPOSE`, `MODELS_DIR`.

## Deploy on Unraid

1. Copy the contents of `\\monolith\Monolith-Shared\LLM files\monitor\` (`server.py`, `index.html`, `docker-compose.yml`) into `/mnt/user/appdata/llama-cpp/monitor/`.
2. In Compose Manager, open the `llama-qwen4` stack, replace the compose file with `\\monolith\Monolith-Shared\LLM files\docker-compose.yml`, and click **Compose Up**. Then open <http://192.168.53.51:8090/> (or click **WebUI** on `llama-qwen4`).

If `llama-qwen4` is recreated on its own later, restart `llama-qwen4-monitor` too, because the sidecar is attached to the llama container's network and PID namespaces.
