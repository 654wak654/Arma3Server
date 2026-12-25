# MCo AI Curator (`@mco_curator`)

The **sole server-only MCo mod** (`-serverMod=@mco_curator`, zero player downloads), combining two server-side capabilities in a single `.so`/`.dll` + `.pbo`:
1. **AI Curator** — Server-side, Fog-of-War operational commander and living-world steward for Arma 3 MCo ops (Shadow / Assistant / Auto modes + Dark Tactical Web Dashboard on `curator.mcore.xyz`). See [DESIGN.md](DESIGN.md) for the full architecture, state machine, C2 model, and roadmap.
2. **Remote SQF Script Fetcher (`mco_fnc_fetchScript`)** — Off-thread HTTPS/HTTP script loader from `mts2.mcore.xyz` (up to 2 MB, comment stripping, UTF-8 8 KB chunking, FIFO execution) bypassing Arma's 32 KB Debug Console limit.

## Layout
- `DESIGN.md` — Living architecture, Briarwood I/II post-op learnings, locked design decisions, and Assistant/Auto roadmap.
- `maps/altis.json.zst` — Pre-baked Schema 3 Altis Machine Atlas (`431 KB` zstd/19: 50 m heightmap + 50 m wooded forest raster, 5,138 road polylines, 35 bridges, 172 locations, 156 tactical landmarks, 16,984 rotated building footprints), paired with native `z=0..7` in-game WebP tiles on R2 (`mts2/map-tiles/altis/`).
- `data/modpack.json` — Static MCo faction tiers (`mco_factionCoefNamespace`), LR radio backpacks, vehicle categories, and per-classname `vehicle_traits` (AT/AA/TI/seats/amphib/ballistic mortar ranges).
- `ext/` — Dual-target C++17 native extension (`mco_curator_x64.so` on Linux via `dlopen(libcurl.so.4)` with persistent keep-alive handle and `1.5 s` worker heartbeat, `mco_curator_x64.dll` on Windows via WinHTTP) serving both Curator sidecar IPC and `mts2.mcore.xyz` script fetching.
- `addon/mco_curator/` — Server-only SQF addon (`-serverMod=@mco_curator`) providing both the Curator single-slot frame budgeter (`MCO_CURATOR_Meta`, monotonic `mco_curator_gid`, `2 s` Slice M fast-movers/air, `4 s` Slice A with client-synced `assignedTeam`/heading/vehicle IDs, unified `fn_serializeGroup.sqf` `15 s` Slice B with zoomed enemy units & readiness flags, `30 s` Slice C, throttled event ring-buffer with `EntityKilled` killer/weapon attribution, timed map markers, and special ordnance FX, batched `terrainIntersectASL`, 10 LLM actions + deterministic `stand_down_group`) and `mco_fnc_fetchScript`.
- `sidecar/` — Python sidecar daemon (`server.py`, `pipeline.py`, `schemas.py`, `commander_picture.py`, `atlas.py`, `world_model.py`, `c2_engine.py`, `fsm.py`, `gemini_client.py`, `recorder.py` with immediate `.jsonl.zst` R2 upload to `mts2/curator-recordings/` for `taf/debrief/`, `replay.py`, `test_curator.py`, and `static/` Two-Map Tactical Dashboard).
- `ts/` — Strict TypeScript 7 frontend sources (`tactical_gfx.ts` shared byte-identically with `taf/debrief/ts/tactical_gfx.ts`, plus `app.ts`), compiled by `npm run build` (and the Docker `node:26-slim` stage) into gitignored `sidecar/static/*.js` ES modules.
- `tools/` — `extract_atlas.py` + `capture_tiles.py` (pre-bakes new islands' machine atlas, modpack catalog, and native multi-scale in-game map tiles via `mco_dev_bridge`) and `pack_pbo.py` (pure-Python Arma 3 PBO packer).

## Quick Start (Local Windows Experimentation on `ozan-pc`)

1. **Build `@mco_curator` (Windows `.dll` + PBO):**
   ```bat
   cd Arma3Server\curator\ext
   build_windows.bat
   ```
   Stages `Arma3Server\curator\out\@mco_curator\` (`mco_curator_x64.dll` + `addons\mco_curator.pbo` + `mod.cpp`). Load as a local mod in Arma 3 Launcher (with `-noBE` during local testing).

2. **Start the Python Sidecar & Dark Tactical Dashboard:**
   ```bash
   cd Arma3Server/curator
   npm ci && npm run build   # compiles ts/*.ts -> sidecar/static/*.js (needed once locally; Docker builds automatically)
   cd sidecar
   # Python 3.14+ works directly via stdlib compression.zstd; Python < 3.14 needs .venv (backports.zstd)
   export GEMINI_API_KEY="your-key"
   ../.venv/bin/python -B server.py --mode SHADOW --host 127.0.0.1 --port 18770 --ingest-port 18771 --allow-unauthenticated
   ```
   *(Add `--dry-mock` to test the full pipeline & dashboard without spending API credits — note `--dry-mock` implies unauthenticated local ingest. Dashboard serves on `:18770`; Arma extension ingests on loopback-only `:18771`.)*
   Open `http://127.0.0.1:18770` in your browser.
   *(If running the sidecar on Linux `debian` over Tailscale while Arma runs on `ozan-pc`, start the sidecar with `--ingest-host <tailscale-ip>` + matching `MCO_CURATOR_TOKEN`, and set `MCO_CURATOR_HOST=<tailscale-ip>` / `MCO_CURATOR_TOKEN=...` or place `mco_curator.ini` (`host=...`, `token=...`) in the **Arma 3 working directory** (game root, not beside the DLL).)*

3. **Offline Replay & A/B Testing (No Arma Required):**
   ```bash
   cd Arma3Server/curator/sidecar
   # Accepts .jsonl or .jsonl.zst directly; omit --seed to reuse the recorded session seed
   ../.venv/bin/python -B replay.py ../recordings/<op>.jsonl.zst --no-llm
   # Pin --seed for identical-input model A/B (defaults to helium/high for both Hat A and Hat B)
   ../.venv/bin/python -B replay.py ../recordings/<op>.jsonl.zst --seed 42 --out ../recordings/ab_helium.jsonl
   ../.venv/bin/python -B replay.py ../recordings/<op>.jsonl.zst --model gemini-4-neon --thinking high --seed 42
   ```

4. **Adding a New Map (Machine Atlas + Native In-Game Map Tiles):**
   Load the new terrain in Arma 3 (Mission/Zeus preview or Eden Editor) with `@mco_dev_bridge` active, then run:
   ```bash
   Arma3Server/curator/.venv/bin/python -B Arma3Server/curator/tools/extract_atlas.py
   ```
   This single command:
   - Extracts the compact machine atlas (`maps/<world>.json.zst` — heightmap, roads, bridges, landmarks, rotated buildings, forest density) into `Arma3Server/curator/maps/`, syncs it to `taf/debrief/maps/`, and uploads `curator-maps/<world>.json.zst` to R2.
   - Refreshes `data/modpack.json` (in Mission preview; skipped automatically in Eden Editor or with `--skip-modpack`).
   - Captures lossless PNG blocks from fullscreen borderless `RscMapControl` and slices WebP (`Q=84`) tiles (`In-Game Topo`, auto-selecting `maxZoom` for ~0.35–0.5 m/px and skipping open deep ocean), uploads `map-tiles/<world>/` to R2 (`mts2`), and cleans up temporary staging files.
   *(Useful flags: `--skip-tiles`, `--tiles-only`, `--resume`, `--no-upload`, `--tiles-max-zoom N`, `--upload-only`.)*

## Linux Dedicated Server Build & `curator.mcore.xyz` Deployment (`Arma3Server`)
1. **Automatic on fresh server spins:** `Arma3Server/bootstrap.py` builds the multi-stage [Dockerfile](Dockerfile) (`debian:trixie-slim` builder compiling `mco_curator_x64.so` + packing `mco_curator.pbo`, `node:26-slim` frontend compiling `ts/*.ts` into `sidecar/static/*.js`, runtime on `python:3.15-slim-trixie` with `google-genai>=3.10.0`) and stages `Arma3Server/servermods/@mco_curator` **in parallel** with R2 mod downloads (0 added boot time; set `CURATOR_ENABLED=false` in `.env` to opt out).
2. **Compose stack (`Arma3Server/docker-compose.yml`):** Runs `arma3` plus (under Compose profile `curator` when enabled & staged) `curator` (Dashboard + SSE + `/api/tiles/...` proxy on `127.0.0.1:18770`, loopback-only extension ingest on `127.0.0.1:18771`, completed recordings auto-compressed with `zstd/19` & uploaded to `mts2/curator-recordings/` with `.uploaded` markers) and `cloudflared` together under `arma.service`.
3. **Cloudflare Zero Trust setup (`curator.mcore.xyz`):**
   - Keep `arma.mcore.xyz` as raw unproxied DNS for Arma 3 UDP traffic.
   - Create a Cloudflare Tunnel pointing `curator.mcore.xyz` → `http://127.0.0.1:18770`, protect `curator.mcore.xyz/*` with a **Cloudflare Access** policy (allowlisted Zeus emails), and set `CLOUDFLARE_TUNNEL_TOKEN`, `GEMINI_API_KEY`, `CURATOR_MODE=SHADOW` (or `ASSISTANT`), and a shared **`MCO_CURATOR_TOKEN`** (must match across both `arma3` and `curator` containers — a mismatch causes 401s and silent total telemetry loss) in `Arma3Server/.env`. `docker-compose.yml` sets `stop_grace_period: 90s` on `curator` so active R2 uploads finish cleanly on `docker compose stop`.
4. **Configuration Reference (Sidecar & Tools):**
   - **Bindings & auth:** `CURATOR_BIND` (`127.0.0.1`), `CURATOR_PORT` (`18770`), `CURATOR_INGEST_BIND` (`127.0.0.1`), `CURATOR_INGEST_PORT` (`18771`), `MCO_CURATOR_TOKEN` (`--token`), `--allow-unauthenticated`, `CF_ACCESS_AUD`, `CF_ACCESS_TEAM`. Keep bind addresses on loopback behind `cloudflared`.
   - **LLM:** `GEMINI_API_KEY`, `CURATOR_MODE` (`SHADOW`), `CURATOR_MODEL` (`gemini-helium`), `CURATOR_THINKING` (`high`), `CURATOR_HAT_B_MODEL` (`gemini-helium`), `CURATOR_HAT_B_THINKING` (`medium`), `CURATOR_LLM_TIMEOUT` (`60.0` s).
   - **Tiles & R2 archive:** `MCO_META_URL` (`https://mts2.mcore.xyz`), `CURATOR_TILES_PREFIX` (`map-tiles`), `S3_ENDPOINT` / `S3_BUCKET` / `S3_ACCESS_KEY` / `S3_SECRET_KEY`, `CURATOR_R2_PREFIX` (`curator-recordings`), `CURATOR_R2_MIN_BYTES` (`8192`).
   - **Map onboarding (`tools/extract_atlas.py`):** `MCO_BRIDGE_HOST`, `MCO_BRIDGE_PORT`, `MCO_BRIDGE_TOKEN`.
5. **Manual Linux build & static checks (dev host):**
   ```bash
   Arma3Server/curator/ext/build_linux.sh
   cd Arma3Server/curator && .venv/bin/ruff check && .venv/bin/ty check && npm run typecheck && npm run build
   ```
   `build_linux.sh` compiles `mco_curator_x64.so` (statically linked `libstdc++`/`libgcc`, verified Debian Trixie `GLIBC <= 2.41`) and packs `mco_curator.pbo` into `Arma3Server/curator/out/@mco_curator/`. Set up the local dev venv once with `python3 -m venv .venv && .venv/bin/pip install --group dev` (includes `backports.zstd` for Python < 3.14; Docker runs `python:3.15-slim-trixie` with stdlib `compression.zstd`).

## Remote SQF Script Fetcher (`mco_fnc_fetchScript`)

Run from Debug Console (**`SERVER EXEC`**) or ZEN Execute Code (`Target: Server`) — works identically with or without the Curator Python sidecar running:

```sqf
// Single script (default mode "call", args [])
"https://mts2.mcore.xyz/mission-scripts/altis_skybreaker.sqf" call mco_fnc_fetchScript;

// Single script with custom arguments and mode ("call" or "spawn")
["https://mts2.mcore.xyz/mission-scripts/altis_skybreaker.sqf", [10, "CUP_O_SLA", true], "call"] call mco_fnc_fetchScript;

// Ordered batch — downloads concurrently off-thread, executes strictly in FIFO order
[
    "https://mts2.mcore.xyz/mission-scripts/lib_core.sqf",
    "https://mts2.mcore.xyz/mission-scripts/lib_combat.sqf",
    "https://mts2.mcore.xyz/mission-scripts/altis_skybreaker.sqf"
] call mco_fnc_fetchScript;
```

- **Security & limits:** Host allowlisted strictly to `mts2.mcore.xyz` (HTTP/HTTPS standard ports only, per-hop redirect allowlist validation, 5 redirects max, 2 MB response cap, binary NUL rejection).
- **SQF sanitizer:** Strips UTF-8 BOM, normalizes `\r\n` → `\n`, strips `//` and `/* */` comments outside string literals while preserving line numbers (no `#define` / `#include`), and delivers UTF-8-safe 8 KB chunks via `ExtensionCallback` (`fetch_done` / `fetch_error`) with a `0.5s` watchdog fallback.
