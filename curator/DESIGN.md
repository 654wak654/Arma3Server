# MCo AI Curator — Architecture & Design Blueprint

> [!NOTE]
> **Status:** Living Architecture & Operational Record (Milestones 0–2.6 Complete). Reflects the shipped `@mco_curator` addon/extension/sidecar, **Operation BRIARWOOD I & II** live Shadow op learnings and post-op tuning, full-stack compaction, static typing (Ruff/`ty`/TypeScript 7) & `zstd/19` migration, the **Two-Map** architecture (Schema 3 machine atlas + native Arma 3 `RscMapControl` WebP tiles), the **MCo Debrief** companion app (`taf/debrief/` → `debrief.mcore.xyz`), locked user design decisions, and the Assistant/Autonomous roadmap.

---

## 1. Vision & Core Principles

The **MCo AI Curator** is a lightweight, server-side tactical AI co-pilot and eventual Zeus replacement designed for **already-built MCo operations** (co-authored scripted ops in `taf/mission-scripts/` or Eden/Zeus missions). Rather than acting as an arcade wave spawner, it injects **human-like operational judgment and living-world atmosphere** so even the mission author can be surprised during ops night.

### Non-Negotiable Design Rules
1. **Preserve the Mission's Natural Slope:** Never rubber-band combat, never rescue a squad losing a firefight through bad tactics, and never punish clean stealth with magical revenge spawns.
2. **Respect Arma Pacing:** A 15–30 minute silent hike, ridge recon, or 2 km flanking detour is normal, desirable Arma gameplay — **never** run an arcade "boredom timer" that forces firefights.
3. **Earned Enemy Knowledge (Strict Fog of War):** The Enemy Commander only acts on cues observed by **living enemy units** that survive long enough to transmit over their **actual comms hardware** (or via missed faction check-ins).
4. **Stateless Per-Op (v1):** Starts fresh on every operation and auto-discovers the battlefield structure with zero required mission annotations. Op start = `MCO_OP_Begin` for scripted ops, or — for Eden/Zeus missions without it — the **first confirmed enemy contact with players** (`→ ACTIVE_CONTACT`) or **first player-caused enemy casualty / blast inside the enemy AO** (`→ LIVING_WORLD`, starting check-in clocks without leaking stealth). Any mid-mission restart (Arma mission restart, sidecar restart, curator loaded late) re-scans and bootstraps as **"op already in progress"** (see §2 Resilience).
5. **Closed, Safe Action Palette:** Gemini never generates raw SQF in live ops. Every action is a typed, validated primitive backed by MCo's battle-tested libraries and LAMBS WP, executed directly on the server (MCo runs no headless clients — all AI is server-local).
6. **Graduated Trust:** Built from day one around three operating modes: **Shadow (Debug)** → **Zeus Assistant (Co-Pilot)** → **Autonomous Curator**.

---

## 2. System Architecture & Infrastructure

The system splits cleanly into a **single server-only Arma mod** (`-serverMod=@mco_curator`, zero player downloads — combining both the AI Curator and MCo's `mco_fnc_fetchScript` remote SQF fetcher in one `.so`/`.dll` + `.pbo`) and a **Python sidecar daemon** that handles all state tracking, Fog-of-War physics, Gemini calls, and the Zeus web dashboard.

```mermaid
flowchart LR
    subgraph Arma["Arma 3 Host (Linux Dedicated or Windows Local)"]
        SQF["SQF Telemetry & Action Executor"]
        EXT["Native C++17 Extension (mco_curator_x64.so / .dll)"]
        AI["Server-Local AI Groups (no Headless Clients)"]
        SQF <-->|"async callExtension + ExtensionCallback"| EXT
        SQF -->|"LAMBS / AI orders + engine perception reads"| AI
    end

    subgraph Sidecar["Python Sidecar Daemon (127.0.0.1:18770 UI + :18771 Ingest)"]
        WM["World Model + Phased Patch Merger"]
        FOW["Physical Sensor & Two-Way C2 Engine"]
        CP["CommanderPicture (Strict FOW Type Boundary)"]
        FSM["Operational Posture FSM & Slope Guard"]
        LLM["Gemini Client (gemini-helium high)"]
        WEB["Tactical Web Dashboard + SSE + Tile Proxy"]
        LOG["Per-Op .jsonl Recorder -> Immediate R2 .jsonl.zst"]
        RPL["Offline Replay Harness (shared CuratorPipeline)"]
        WM --> FOW --> CP --> FSM --> LLM
        WM --> WEB
        CP --> WEB
        FSM --> WEB
        LLM --> WEB
        FSM --> LOG
        LLM --> LOG
        LOG -.->|"mts2/curator-recordings/"| DEB["MCo Debrief (taf/debrief/ -> debrief.mcore.xyz)"]
        LOG -.->|"re-feed recorded op"| RPL
        RPL -.-> WM
    end

    subgraph Edge["Cloudflare Zero Trust"]
        CF["Cloudflare Access (curator.mcore.xyz)"]
        TUN["cloudflared Tunnel Container (no open HTTP/443 ports)"]
        CF <-->|"Outbound QUIC/HTTP2"| TUN
    end

    EXT <-->|"Loopback HTTP/1.1 Keep-Alive (:18771)"| WM
    WEB <-->|"127.0.0.1:18770"| TUN
    LLM <-->|"HTTPS (google-genai >= 3.10 Interactions API)"| GAPI["Google Gemini API"]
```

### Key Deployment Details
- **Lives inside `Arma3Server/curator/`:** Kept directly in the `Arma3Server` repo so fresh server spins build/stage `servermods/@mco_curator` automatically in parallel with [bootstrap.py](file:///home/ozan/Documents/shared/mco/Arma3Server/bootstrap.py) (zero extra boot time), while still shipping a Windows MinGW build script for local `ozan-pc` `.dll` testing. Its companion AAR/screenshare replay app lives separately in the private `taf` repo (`taf/debrief/` → `debrief.mcore.xyz`).
- **Zero changes to [launch.py](file:///home/ozan/Documents/shared/mco/Arma3Server/launch.py):** Auto-loads every `@*` folder inside `Arma3Server/servermods/` via `-serverMod=...` on the server process only (never passed to Headless Clients or required on player clients, and no `.bisign` needed for a server-only mod).
- **Single [docker-compose.yml](file:///home/ozan/Documents/shared/mco/Arma3Server/docker-compose.yml) stack (`debian:trixie-slim` + `python:3.15-slim-trixie`):** The Python Curator sidecar and `cloudflare/cloudflared` tunnel container run alongside `arma3` in the same Compose file (`network_mode: host`, managed together by `systemd` `arma.service`). `taf/cloudinit.yaml` (`/root/split_env.py`) passes `S3_*` credentials into `.env.curator` for immediate recording uploads while keeping `cloudflared` isolated to `TUNNEL_TOKEN`.
- **Port & Auth Split:** The dashboard & SSE API serve on `127.0.0.1:18770` (enforcing Cloudflare Access JWT `CF_ACCESS_AUD`/`CF_ACCESS_TEAM` + `Sec-Fetch-Site` when configured; loopback + `cloudflared` tunnel is the trust boundary), while Arma extension ingest/heartbeat binds strictly to loopback-only `127.0.0.1:18771` (`CURATOR_INGEST_PORT`) and requires a matching `MCO_CURATOR_TOKEN` on both extension and sidecar so ingest is never reachable through the Cloudflare Tunnel or unauthenticated.
- **Dual Windows `.dll` + Linux `.so` from one C++17 codebase (also hosts `mco_fnc_fetchScript`):**
  - **Windows (`mco_curator_x64.dll`):** Static MinGW + WinHTTP (`readWinHttpBody`) for rapid local experimentation on `ozan-pc` (alongside `mco-arma-bridge`).
  - **Linux (`mco_curator_x64.so`):** `dlopen("libcurl.so.4")` with a persistent HTTP/1.1 keep-alive `CURL*` handle (`g_sidecarCurl` + `curl_easy_reset`), targeting Debian Trixie ABI (`GLIBC <= 2.41`, statically linked `libstdc++`/`libgcc`, no Bookworm glibc shim), matching `Arma3Server/Dockerfile` (`libcurl4t64`, `libssl3t64`) with zero extra system libraries. Idle worker heartbeat runs every **`1.5 s`** so dashboard approvals/resyncs/Zeus notices reach Arma promptly.
  - **Unified server-only mod:** `@mco_curator` is the **only** server-only MCo mod — in addition to Curator telemetry/actions (`version`, `config`, `send`, `poll`, `status`), the same native extension and PBO provide `mco_fnc_fetchScript` (`fetch`, `meta`, `chunk`, `free` against `mts2.mcore.xyz` with comment stripping, UTF-8 8 KB chunking, and 2 MB cap; `fetch_done`/`fetch_error` callbacks stay cleanly disjoint from Curator's `cmd`/`connected` callbacks).
- **DNS & Ephemeral-Safe Ingress (`curator.mcore.xyz` via Cloudflare Tunnel):**
  - `arma.mcore.xyz` remains a **raw, unproxied DNS record** strictly for Arma 3 UDP game traffic (`2302–2306`), serving nothing on HTTP/HTTPS.
  - **`curator.mcore.xyz`** routes over a `cloudflared` Tunnel (`CLOUDFLARE_TUNNEL_TOKEN` in `.env`) directly to `http://127.0.0.1:18770`, protected by **Cloudflare Access** (allowlisted Zeus emails; sidecar reads `Cf-Access-Authenticated-User-Email` for audit logs).
  - **Zero certs, zero ACME rate-limit risk, zero open HTTP/HTTPS ports:** Works identically across frequent ephemeral server teardowns/rebuilds and makes direct-IP bypass of Cloudflare Access impossible.

### Resilience, Pipeline Unification & Op-Epoch Stamping
- **Arma never waits on the curator:** The extension only enqueues into a bounded ring buffer and returns immediately. If the sidecar is down, slow, or Gemini errors/times out, telemetry is dropped (oldest first) and the mission plays on untouched — at worst the curator goes quiet.
- **Unified `CuratorPipeline` & Op-Epoch Stamping:** Live `server.py`, offline `replay.py`, and dashboard keyframe reconstruction (`build_replay_frames()`) all run through the exact same `CuratorPipeline` (`pipeline.py`). Every packet, command, and recording line carries the current op epoch (`ep` = `missionName:SessionSalt:MCO_OP_RunId`, synchronized via `sync_epoch_for_packet()` with C2 RNG seed `derive_epoch_seed(ep)`), automatically resetting WorldModel, C2Engine, `CommanderPicture`, FSM, and `MCO_CURATOR_MortarPauseUntil = -1` on op restarts so stale commands and old relays can never leak across ops.
- **Strict `CommanderPicture` FOW Type Boundary:** Hat A's prompt builder (`gemini_client.py`) accepts **only** `CommanderPicture` (never `WorldModel`), verified by an automated byte-identical metamorphic Fog-of-War test (`test_01_metamorphic_fow_leak` in `test_curator.py`) that mutates unobserved player/enemy state and asserts the Hat A prompt bytes do not change.
- **Heartbeat & Graceful Shutdown:** Sidecar ↔ extension heartbeat; the dashboard shows exception-only `DISCONNECTED` / `GEMINI_ERROR` badges (Gemini errors trigger exponential backoff). `server.py` traps `SIGTERM` and `docker-compose.yml` configures `stop_grace_period: 90s` so `docker compose stop` flushes and finishes uploading the active `.jsonl.zst` recording before exit (with `upload_profile.sh` as the teardown guarantee).
- **Resync / "Op Already In Progress":** On a cold sidecar restart mid-op, the sidecar fast-forwards `_cmd_seq` above the extension's `X-Curator-Ack` high-water mark, adopts the live `ep` on the first packet, requests a fresh `resync` scan (including live group perceptions), rebuilds the world model from current state, and enters the FSM through `RESYNC` (§5), inferring posture from live evidence (enemy behaviour/knowledge, recent casualties, task states) instead of assuming `STAGING`. Transient HTTP blips no longer force a full rescan or posture reset. To preserve casualty-ratio thresholds (`<40%` / `>65%`) and Hat B's ambient spawn budget across sidecar restarts without coupling Arma to Python's derived site clusters, Arma keeps a raw baseline record in `missionNamespace` (`MCO_CURATOR_Meta`: stable `mco_curator_gid` → 6-tuple `[startCount, startPos, firstSeenTime, faction, side, isDynamic]` including later QRF groups after the 90 s op-start settle window, `basePos`, ambient spawns used, and `opStartTime`) and includes it in the resync scan; Python deterministically rebuilds sites from that raw roster. The recording marks the discontinuity explicitly.
- **Mission-Time Clocks:** All C2 relay delays, check-in intervals, cooldowns, jumpiness decay and FSM timers run on `CBA_missionTime` (shipped in every telemetry packet), never wall-clock time — so server stalls, low FPS and replay speed-ups can't make the two diverge.

---

## 3. Zero-Spike Phased Telemetry & Auto-Discovery

To avoid main-thread frame drops on a live dedicated server, SQF **never** runs heavy monolithic polls or multiple work items in the same frame. Because Gemini calls take multiple seconds anyway, SQF deliberately trades **200–500 ms of end-to-end delivery latency** for a hard **`< 0.5 ms`/frame** budget:

- **Single-Slot Frame Budgeter:** One `0.25 s` CBA PFH scheduler dispatches **at most one small job per tick** (never colliding Poll + Scan/LOS chunk + Event flush + Slice A/B/C on the same tick).
- **Enqueue-Only, Throttled Event Handlers:** EHs (`EntityKilled` excluding `Animal`, `ace_unconscious`, `Curator*`, explosions, acoustic gunfire bursts) only append tiny tuples to a plain SQF array (`~0.005 ms`), throttling player gunfire per 300 m cell + loudness class (~1/5 s), throttling AI ordnance per group (~1/2 s), coalescing blasts within `1.5 s` / `30 m` with unique monotonic IDs, and coalescing map marker updates via a dirty set — never running LOS or JSON serialization inside an EH.
- **Native `toJSON`:** Uses Arma 3 2.22's native C++ `toJSON` on HashMaps/Arrays (benchmarked **38× faster** than `CBA_fnc_encodeJSON`: `0.026 ms` vs `0.980 ms`).

| Channel | Cadence | Server-Side Payload | Measured (`ozan-pc`) |
| :--- | :--- | :--- | :--- |
| **Static Mission Scan** *(Mission Delta Only)* | **Once** (`8 s` at mission start, `6 s` after RunId change, or on explicit `resync`) | `scan_meta` (incl. live `enemy_sides` from `getFriend west < 0.6`, live LAMBS `lambs_radio_disabled` / `lambs_share_range` / `lambs_radio_shout`, persisted `base_pos`), AO tasks (`MCO_OP_Tasks` / `BIS_fnc_tasksUnit`), initial full-fidelity map markers (`MCO_CURATOR_SerializeMarker` — resolved `CfgMarkerColors` RGBA, shape, brush, dir, alpha, text, channel, author), enemy groups (serialized via shared `fn_serializeGroup.sqf` with monotonic `mco_curator_gid` and live perceptions), mission-placed fortifications/statics/vehicles (`scan_assets`, summarized per site in `CommanderPicture`), pairwise site-to-site SR ridge LOS (`terrainIntersectASL`, `0.23 ms` / 105 pairs), and `MCO_CURATOR_Meta` raw roster baseline. Terrain geometry and static classes come from the **Pre-Baked Machine Atlas & Modpack Catalog** (§3.1, **`0 ms` live**). | `0.15–0.30 ms` / frame |
| **Event Ring-Buffer** | **Event-driven** (flushed every **1 s** in its own single-slot tick) | `EntityKilled` (excluding `Animal`; incl. `u_id`, `k_gid`, `k_name`, `k_uid`, `k_pos`, `wep`, preferring `ace_medical_lastInstigator`), `ace_unconscious` *(global CBA event)*, `ace_captives_setHandcuffed` (`ace_captive` incl. `u_id`), client-`remoteExec`'d `CuratorObjectPlaced` / `CuratorObjectEdited` / `CuratorObjectDeleted` (incl. `gid`, `side`) / `CuratorWaypointPlaced` / `CuratorWaypointEdited`, `MarkerCreated` / coalesced `MarkerUpdated` (emits `marker_del` on alpha 0) / `MarkerDeleted` (no polylines), cell+loudness-throttled gunfire bursts (`MCO_CURATOR_EmitShot` incl. `dir` & player `uid`/`name`), coalesced explosions (`1.5 s` / `30 m`, carrying expected LOS chunk count `lc`), low-volume special `ordnance` FX (`MCO_CURATOR_EmitOrdnance`: `smoke`/`flare`/`grenade`/`mortar` gated on `artilleryLock`/`StaticMortar`/`bomb`/`rocket`/`shell`/`cannon` + engine `Explode`/`Deleted`/`SubmunitionCreated` `ord_impact` `{oid, pos}` linking), task state transitions, and MCo civilian-kill events ([fn_setAISkill.sqf](file:///home/ozan/Documents/shared/mco/taf/addons/mco_mod/functions/fn_setAISkill.sqf)). | Negligible (`~0.005 ms`/EH) |
| **Slice M — Fast-Movers & Air** | Every **2 s** *(UI/Debrief kinematics only — zero C2/FOW side effects)* | Lightweight kinematic pulse (`p`, `dir`, `tdir`, `v`, `vc`, `vid`, `n`) for aircraft (`Air`), moving vehicles (`abs speed > 3 km/h`), and moving-vehicle / airborne players, plus immediate spawn tagging and `v:[0,0]` settle / `n:0` despawn tombstones so short-lived CAS jets and fast convoys track smoothly without waiting for Slice B. | `< 0.05 ms` |
| **Slice A — Bluefor & ACE** | Every **4 s** *(tightened from 8 s for smooth AAR tracks)* | 5–12 player units: position, heading `dir` (`eyeDirection` on foot, vehicle nose when mounted), turret aim `tdir`, optional horizontal velocity `v: [vx, vy]`, fireteam `tm` (`assignedTeam`: `MAIN`/`RED`/`GREEN`/`BLUE`/`YELLOW`), squad `grp` (`groupId`), vehicle class `vh` + instance `vid` (`netId`) + damage/fuel, `ACE_isUnconscious`, `ace_medical_inCardiacArrest` (`300s` timer), `ace_medical_bloodVolume`, `ace_medical_woundBleeding`, `ace_medical_openWounds`, `ace_medical_fractures`, `ace_medical_isLimping`, `pain`, suppression `sp`, medic flag (`ace_medical_medicClass`), spectator flag `spc` (`ace_spectator_fnc_players`, excluded from centroid and double-counting), plus active `mco_fobs` & `mco_rallyPoints`. | `0.114 ms` (10p, `~1.8 KB`) |
| **Slice B — Enemy, Friendly AI & Civ OOB** | Every **15 s** *(tightened from 30 s; chunked 5 groups/tick; skips `mco_curator_deadSent`, Python reaps groups absent for 2 sweeps)* | Canonical `fn_serializeGroup.sqf` payload per non-player group across `WEST`/`EAST`/`GUER`/`CIV` (keyed by `mco_curator_gid`, server-local): alive, explicit `eff`, unconscious/captive counts, leader pos + group `dir` (`eyeDirection` on foot, hull when mounted), turret aim `tdir`, optional velocity `v`, compact zoomed `u` array (up to 24 alive units `[x, y, dir, status, role, uid]` — UI/Debrief only, **never** passed to Hat A), `behaviour`, `lambs_main_currentTactic` / `lambs_main_currentTask`, RTO/radio-holder check (`MCO_CURATOR_HasLrPack`/`HasSrRadio`), static-weapon-aware vehicle class `vc` + `isKindOf` fallback `vk`, combat-readiness flags (`at` launcher, `vmob` `canMove`, `vgun` `canFire`, `ma` mortar shells, `nvg`), plus **engine perception of WEST units** (for enemy groups only). Non-player `WEST` AI groups are tagged `role = "FRIENDLY"` / `radio_tier = "NONE"` in Python and isolated from sites, C2, Hat A, Hat B, and `ZEUS_YIELD`. Auto-detects mission QRF groups (>90 s post-op-start) and appends them to `MCO_CURATOR_Meta`. | `0.131 ms` / 5-grp chunk (`~1.7 KB`) |
| **Slice C — Logistics & Server** | Every **30 s** | Coarse squad supply bands (`full`/`mid`/`low` mags, AT, medical), `diag_fps`, total AI count, `sunOrMoon` / fog / rain, updated task states (preserving initial task descriptions). | `0.080 ms` (10p, `0.1 KB`) |

### 3.1 Two-Map Architecture (Machine Atlas vs. Human In-Game Map) & Modpack Catalog
Because human tactical map readability and AI machine geometry have opposite size/detail needs, both **Curator** and **MCo Debrief** split terrain data cleanly into **two maps**, onboarded together for any future island via a single command (`Arma3Server/curator/.venv/bin/python -B Arma3Server/curator/tools/extract_atlas.py` — or bare `python3` on Python 3.14+ — while the terrain is open in Arma 3 with `@mco_dev_bridge`):

1. **Machine Atlas (`maps/<world>.json.zst`, Schema 3 — Altis `431 KB` zstd/19, `0 ms` live Arma cost):**
   - **50 m elevation grid + 50 m forest density raster (`49,783` wooded cells on Altis):** Powers instant Python elevation/slope/high-ground analysis (`slope_deg_at`, `max_slope_along`, `nearest_high_ground`), terrain-raymarch LOS fallback in `replay.py`, browser `R` Tactical Ruler 2D elevation/LOS profiles, and Vector fallback rendering.
   - **Full road & bridge graph (`5,138` polylines, `35` bridges on Altis):** Indexed lazily in `atlas.py` (~14 ms, cached across loads via `IslandAtlas._cache`) for `nearest_road()`, `road_summary()`, cached bounded-Dijkstra `road_route()` (road distance, worst tier, bridge flag), and non-homing `corridor_candidates()` for Hat B.
   - **Named locations (`172`), clustered tactical landmarks (`156`: bunkers, towers, radars, helipads, ports, fuel/hospitals), and `16,984` rotated building footprints (`buildings.data_b64`, 8 bytes/building):** Synced automatically to `Arma3Server/curator/maps/`, `taf/debrief/maps/`, and R2 `mts2/curator-maps/<world>.json.zst` (so live `debrief.mcore.xyz` gets new terrains immediately without redeploy).
2. **Human In-Game Map (`mts2/map-tiles/<world>/` — Native Multi-Scale WebP Tile Pyramid):**
   - Captured directly from Arma 3's fullscreen borderless `RscDisplayEmpty` + `RscMapControl` via `tools/capture_tiles.py` (Python stdlib on 3.14+ / `backports.zstd` on <3.14 + `ffmpeg`, works in Mission `findDisplay 46` and Eden `findDisplay 313`, adapts to 720p–4K, hides/restores `allMapMarkers`, crops per-block lossless PNG captures via `ctrlMapWorldToScreen` to eliminate `RscMapControl`'s ~23 px vertical center offset for 0 px seams, slices WebP `Q=84` tiles, auto-selects `maxZoom` for ~0.35–0.5 m/px, skips open deep ocean via the elevation grid, samples native `oceanColor`, and uploads to R2).
   - **Altis `z=0..7` (`32,768 × 32,768 px`, `0.9375 m/px`, `8,791` WebP tiles / `103.9 MB`)** is live on `https://mts2.mcore.xyz/map-tiles/altis/`, giving exact in-game blended satmap + 5 m/25 m contours + 10 km/1 km/100 m grids + walls/fences/buildings/icons/rocks/hill numbers/roads/forests.
   - Served same-origin via `/api/tiles/meta` and `/api/tiles/<world>/<layer>/<z>/<x>/<y>.<ext>` (isolated lock + LRU cache: `512` tiles in Curator, `1,024` in Debrief; zero impact on Curator's AI loop; `404` on `/api/atlas?world=...` for uncached worlds instead of falsely drawing Altis).
3. **Modpack Catalog (`data/modpack.json` — `125` factions, `2,737` vehicles, `2,133` `vehicle_traits`):**
   - Stores static `mco_factionCoefNamespace` tiers, `tf_hasLRradio` backpacks, vehicle categories, and per-classname combat/mobility `vehicle_traits` (`at`, `aa`, `ti`, `seats`, `amphib`, ballistic `mortar_range: [min_m, max_m]`). Auto-skipped in Eden Editor when `modpack.json` already exists so `mco_factionCoefNamespace` tiers aren't overwritten.
- **Boundary:** Destructible or dynamic state (indoor `MCO_OP_GetIndoorPositions`, live `terrainIntersectASL` for actual relays/blasts, `MCO_OP_IsClearPos` before spawns) always runs live in SQF.

### Automatic Mission Structure Discovery & `CommanderPicture` Context (In Python, Zero Arma CPU)
From the one-time scan + pre-baked Atlas, Python builds the operational graph automatically (caching `elevation_at`/`describe_pos`/dominant faction on new `SiteCluster` creation rather than every 30 s sweep):
- **Stable Group IDs (`mco_curator_gid`):** Because Arma `groupId` strings can collide or be renamed, SQF tags each group once on first sight with a monotonic integer via `_grp setVariable ["mco_curator_gid", _n]`. Player groups are never tagged. Every slice, event, `MCO_CURATOR_Meta` entry, and action references that stable integer ID.
- **Site Clustering:** Clusters enemy units, fortifications (`HBarrier`, trenches, bunkers, towers), statics, and target vehicles within ~150–250 m into named tactical sites tagged with nearest town/hill name, elevation, road summary, top-3 neighboring sites (`dist_m`, `brg`, `los`, `road_m`, `via`, `bridge`), nearby `landmarks`, `high_ground`, and summarized `assets` from `scan_assets`.
- **Role Classification & Orderability:**
  - `LOCKED`: Groups with `lambs_danger_disableGroupAI`, `disableAI "PATH"`, pinned indoor garrisons (`MCO_OP_GarrisonBuilding` / `MCO_OP_PinUnit`), sleepers (`MCO_OP_SpawnSleeper`), HVTs, captives, or `mco_curator_locked`. **Strictly read-only; never ordered.**
  - `FIRE_SUPPORT`: Static MG, AA, and mortar crews. Exposed in a dedicated **`fire_support`** Hat A payload section (separate from `available_groups`) with mortar `ammo`, `mortar_range`, `in_range`, and `gun_disabled` so Hat A never issues maneuver orders to static crews and knows when `modulate_mortar` is viable.
  - `SCREEN_PATROL` & `MOBILE_RESERVE`: Unlocked patrols, idle squads, and crewed vehicles. Marked `believed_orderable = True` **strictly when carrying `SR` or `LR` comms** (aligned with Two-Way C2 `can_receive_order()`; transient `NONE`-radio units passing through a 60 m shout bubble cannot receive direct HQ radio orders). Each orderable group includes pre-computed `to_intel` (`dist_m`, `brg`, `d_elev_m`, `los`, `in_leash`, `road_m`, `via`, `steep`), night `nvg`, `at`, `veh_immobile`, `veh_no_gun`, `veh_traits`, and `ordered_to` — all computed strictly from `CommanderPicture` + static Atlas.
  - `SCRIPTED_QRF`: Dynamically appearing mission groups (`origin == "mission"`, spawned `> 90 s` after `opStartTime`; excludes Curator's own `scout_split`/`ambient_spawn` and Zeus-placed groups from the QRF group counter `scripted_qrf_waves_seen`). Stay strictly hands-off **during transit/insertion**; once insertion/dismount finishes, surviving ground squads graduate into `MOBILE_RESERVE`.
  - `AIR_SENSOR` / `UAV_SENSOR`: Classified as `LOCKED` (non-maneuverable) so Hat A never wastes orders rejected as `in_transit_air`.

---

## 4. Faction C2 Realism & Physical Sensor Chain

### Sensor Model: Engine Perception First, C2 Layer On Top
The curator does **not** run its own parallel fog-of-war simulation of what enemy units see or hear. Arma's engine (with LAMBS acting on it) already maintains per-group perception, and a second Python model would drift from it — producing a Commander who "doesn't know" about a squad that LAMBS units are visibly hunting, or vice versa.
- **Observation = engine:** Who has spotted whom, perceived position, and error margin come straight from `knowsAbout` / `targetKnowledge` (Slice B). That is the ground truth of *what the units on the ground believe*.
- **Python = transmission only:** Python decides **whether, when, and how distorted** that unit-level knowledge reaches the Enemy Commander — radio hardware, faction relay delays, observer survival, multi-faction isolation, and tier-based report noise layered *on top of* the engine's own `errorMargin`.
- **Non-target cues** (a destroyed objective, a distant explosion, a smoke column) have no engine "target" to know about, so these still use the explicit hearing-range + line-of-sight rules below.
- **Line of Sight via on-demand SQF (recorded for offline replay):** Any LOS or ridge-masking question (explosion observers, SR radio ridge damping) is answered by a targeted `terrainIntersectASL` call in SQF (benchmarked `0.051 ms` for 30 long-range observers), reserving heavier `lineIntersectsSurfaces` (`0.834 ms` / 30 rays, capped `<= 10` rays/frame) strictly for close-range/spawn visibility checks. To keep offline `replay.py` threshold sweeps accurate without Arma running:
  - Pairwise site-to-site SR ridge LOS is pre-queried once during the static scan (chunked across frames).
  - Because patrols and mobile reserves transmit from wherever they happen to be, **every actual radio relay** also queries and records `terrainIntersectASL` from the sender's real position at that moment.
  - Explosion/objective events batch-query and record `terrainIntersectASL` for all alive candidate observers within a generous envelope (~3.5 km ground, ~6 km UAV/heli) regardless of the currently active threshold.

### Faction C2 Tiers
Enemy C2 competence is anchored directly to MCo's four skill tiers in [XEH_preInit.sqf](file:///home/ozan/Documents/shared/mco/taf/addons/mco_mod/XEH_preInit.sqf) (`mco_factionCoefNamespace`), combined with **actual equipped radios** (TFAR settings in [cba_settings.sqf](file:///home/ozan/Documents/shared/mco/taf/addons/cba_settings_userconfig/cba_settings.sqf)).

### Faction C2 Matrix

| MCo Tier (`mco_factionCoefNamespace`) | Example Factions | Calm Check-In | Jumpy Check-In | Contact Relay Delay | Report Noise Added on Top of Engine Perception |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`LOW` (`0.85`)** | `IND_G_F`, `IND_C_F`, `IND_L_F`, `OPF_G_F`, `CUP_O_TK_MILITIA`, Taliban/Cartel | **15–20 min** *(none for looters)* | **3–5 min** *(only if jumpy)* | **30–75s** *(can drop/fail under fire)* | **Noisy / Rumor-grade:** ±250–400 m error, inflated/vague counts, occasional wrong bearing. |
| **`NORM` (`1.0`)** | `IND_F`, `CUP_O_SLA`, `CUP_O_ChDKZ`, `CUP_O_TK`, `DFM_AIO_MEC` | **6–10 min** | **2–3 min** | **12–30s** | **Solid tactical:** ±100–150 m grid, reasonable size & vehicle class. |
| **`HIGH` (`1.15`)** | `OPF_F` CSAT, `CUP_O_RU`, `CUP_I_PMC_ION`, `NRC_O_PLA`, Wagner | **3–5 min** | **1–2 min** | **5–10s** | **Accurate SALUTE:** ±30–60 m grid, accurate count, heading, and weapon class. |
| **`SUPER` (`1.3`)** | `OPF_V_F` Viper, `OPF_R_F` Spetsnaz | **2–4 min** | **1–2 min** | **3–6s** | **High-precision:** tight contact vector, weapon/optic assessment, composed under fire. |

### Physical Radio & Multi-Faction Rules
*(Milestone 0 verified that vanilla/CUP enemy infantry do not equip `tf_hasLRradio == 1` backpacks by default, inherit `"ItemRadio"`, return `false` for `TFAR_fnc_haveSWRadio`, and open armed technicals such as `I_G_Offroad_01_armed_F` report `TFAR_fnc_hasVehicleRadio == true`. Comms classification therefore checks explicit hardware first, then falls back cleanly to squad role + `mco_factionCoefNamespace` tier.)*
- **Explicit Hardware Priority & Guerrilla Radio Scarcity:** Any unit carrying a `tf_hasLRradio == 1` backpack, `b_radiobag_01_*`, or `lambs_danger_dangerRadio` flag holds **`LR`** tied to that exact RTO unit. Crewed armored/command/air vehicles (`TFAR_fnc_hasVehicleRadio` excluding open unarmored technicals for `LOW` factions) also provide **`LR`**; armed technicals provide **`SR`** for `LOW` factions and **`LR`** for regular armies. For `LOW`-tier guerrillas (`fcoef < 0.95`), `fn_assignGid.sqf` deliberately strips default `ItemRadio` items and only scarcely grants an `ItemRadio` to the squad leader (higher probability when isolated) — creating a real gameplay mechanic where players can loot/inspect a downed patrol SL to see whether they could have called home.
- **Two-Way C2 & Role/Tier Fallback:**
  - **`NONE` (live LAMBS shout range only — 60 m in MCo, read from `lambs_main_combatShareRange` / `lambs_main_radioShout` in `scan_meta`):** `IND_L_F` looters, `LOW` cells without a radio holder, or any `LOW` squad after its SL/radio holder dies. Shout-range peers can pass outbound intel to an adjacent radio hub, but `NONE`-radio groups are **never** directly orderable by HQ (`can_receive_order()` and `believed_orderable` both require `SR`/`LR`).
  - **`SR` (~1.5–2.5 km, ridge-degraded via SQF `terrainIntersectASL`):** `LOW` guerrilla/militia SLs who rolled an `ItemRadio` (or armed technicals), and standard riflemen in `NORM`/`HIGH`/`SUPER` squads.
  - **`LR` (full AO reach):** Designated leader/RTO in `NORM` squads (and both leader + 2IC in `HIGH`/`SUPER` squads), or an intact HQ comms post. Dropping the RTO/leader physically degrades the squad (`LR` → `SR`, or `SR` → `NONE`) in **both** directions (reports and orders).
- **Multi-Faction Isolation:** Distinct factions on the same side (e.g. `IND_L_F` Looters vs. `IND_G_F` FIA vs. `IND_C_F` Syndikat in `altis_briarwood_2.sqf`) do not share a unified radio net; Looters stay isolated, while allied irregulars only share slow, coarse word-of-mouth.

### Earned Event Wake-Ups (No Omniscience)
Every potential trigger must survive a physical **Observer → Comms** check before waking the Enemy Commander:
1. **First Visual Contact (engine `knowsAbout >= 1.5`, `pos_error < 25 m`):** Lowered from `2.0` after Briarwood I showed patrolling technicals engaging in `COMBAT` at `1.86–1.92`. Starts the faction's relay timer (`3–75 s`, tuned down by 10–15 s to offset Hat A thinking time), carrying the spotter's engine-perceived position + `errorMargin` (plus observed vehicle threat class — helicopter, armored vehicle, armed vehicle — when `knowsAbout >= 2.2` and `posError < 20 m`). If the spotter dies first — or lacks a comms path — the Commander learns nothing.
2. **Acoustic Gunfire (`_process_shot`):** Picks the **closest** alive enemy listener (`1200 m` heavy, `550 m` loud, `160 m` suppressed) with terrain ridge damping (`0.65×` effective hearing range across a ridge); suppressed foot shots are properly distinguished from unsuppressed/vehicle fire (`FiredMan` `objNull` check fixed) and throttled per 300 m cell + loudness class.
3. **Suppressed / Spec-Ops Checkpoint Wipe:** Zero immediate wake-up. Check-in clocks live in the **World Model** (not the FSM) and initialize at a **random phase** within each site's faction interval from mission start regardless of FSM state — so a silent wipe (detected immediately via `unit_killed` decrement and 2-missed-sweep ghost reaping for auto-deleted groups) surfaces as *"No response from Checkpoint X"* organically anywhere between almost immediately and one full interval later (unpredictable, decoupled from `STAGING`, and gated on `hq_known` so post-scan sites HQ never heard from cannot leak).
4. **Explosion / Destroyed Objective / Downed Aircraft (`blast_observed` / `blast_air_crash`):** Requires a **living enemy observer** within blast hearing range (`1600 m` flat) OR clear terrain LOS within **3 km** (evaluated by on-demand SQF `terrainIntersectASL` from candidate observers' eye positions) — extended to **6 km** for live enemy **UAVs / helicopters**. That observer must still hold a valid comms link. Visually observed air-asset wrecks emit `"Downed aircraft/helicopter crash (...)"` (`blast_air_crash`, raising jumpiness via `blast_*`) so Hat A knows not to pull a perimeter patrol off an active ground threat axis solely to inspect an empty crash site. Silent hacks or secluded blasts out of earshot/LOS produce zero wake-up.
5. **Zeus Director Note:** Wakes immediately (honoring the Zeus's timing/phrasing).

### Per-Site Human Psychology & Automatic Combat Stand-Down (Tracked in Python)
- **Jumpiness (`COMPLACENT` → `WARY` → `JUMPY` → `COMBAT_ALERT`):** Tightens check-in schedules (e.g. `LOW` guerrillas shifting from 15–20 m to 3–5 m only after a credible nearby scare) and shapes how aggressively Gemini interprets ambiguous cues.
- **Cohesion (`STEADY` → `SHAKEN` → `BROKEN`):** Driven by faction tier, casualty ratio, and squad leader survival — determining whether a battered squad holds stubbornly or pops smoke to consolidate.
- **Automatic Combat Stand-Down (`stand_down_group`, Deterministic Action #11):** Once an engaged group loses contact, Python computes an intensity-scaled cool-down (`compute_stand_down_delay`: 3.5–30 min, from light potshots/distant helo fire up to heavy-casualty firefights) and deterministically stands the group back down to `"AWARE"` + resumed patrol/garrison (`collect_due_stand_downs`). Groups touched by a human Zeus are exempt for 15 min (`zeus_touched_gids` expires after `900 s`).

### Battlefield Sensing vs. Reporting & Local Initiative (`battlefield.py`, Ground Truth Only)
- **Sensing is decoupled from radios:** `Battlefield` clusters *battles* (~300 m) from the **raw** event stream (player + AI shots incl. `WEST` AI as attackers, blasts, rocket/mortar launches & impacts, smoke, flares; `CIV` ignored) **before** C2's 5 s / 300 m acoustic cell throttle. Every enemy group (radio or not; never `WEST` friendly AI or `CIV`) evaluates each battle every 5 s: hearing `175 m` suppressed / `1200 m` small arms / `1800 m` heavy / `3000 m` explosions, `0.65×` across ridges and `0.8×` through forest (`atlas.forest_fraction_along`), a `1.25×` bonus only after **28 s** of sustained loud fire (quick suppressed wipes stay silent), plus LOS sight of the battle (`1200 m`), smoke plumes (`+18 m`, `2500 m`, day) and flares (`4000 m`, night) from eye height (`+1.6 m`). Levels: `HEARD` → `CONCERNED` → `ALERTED`.
- **Objective hierarchy & lock purpose (`world_model.rebuild_objectives`):** Main objectives anchor to the defended compound `SiteCluster` (NAI-offset tasks searched within the `mco_nai_<task>` radius, exact task markers within 300 m; distance-weighted fortification score) plus unrevealed mortar/armor/multi-pin compounds (`hidden_<site>`), rebuilt on sweeps and task/NAI updates (preserving completed-objective `done_core` guards against re-parenting). SQF `lkr` (`explicit`/`captive`/`sleeper`/`hvt`/`triggerman`/`garrison`/`overwatch`/`spotter`/`pinned`; elevated `>= 3.5 m` towers/rooftops auto-classify as `overwatch`) + site-coherent objective orbit (`<= 800 m`) yield `lock_class`; only ground-level `satellite` pins (outposts orbiting an active objective, legacy: posted at a static emplacement) are releasable.
- **Local cells & deterministic reactions (`LocalReactionScheduler`):** Same-side groups within live LAMBS shout range or ~200 m mutual LOS (looters isolated) pool their best observer's picture. Reactions (one per group per battle, upgrades only): `brace` (locked/statics; parapet/roof/indoor units stay `"UP"` and skip wall-blocked `doWatch`), `stand_to` (patrols; stays `"AWARE"` at distant `CONCERNED`, upgrades to `"COMBAT"` at `ALERTED`), `march_to_guns` (free groups within local `800 m` foot / `1200 m` vehicle radius, own-objective or unanchored fights, sector leash), `release_and_cover` (ground satellites unpin and cover the objective perimeter on the battle side; non-AA satellite static MGs dismount only alongside releasing foot satellites), and post-battle `relax`. Movement only while the objective is `STEADY`/`SHAKEN` (`compute_cohesion`) and not retreating (withdraw order or defenders receding), the cell feels strong enough, and ACE is not `CRITICAL_CASUALTIES`. Sleepers, triggermen, captives and explicit locks are never touched.
- **Reporting & Regional Commander Picture:** Radio-capable listeners send one battle-level report per coarse phase change (defender state, intensity escalation, going quiet; `btl_*` intel ids valid for `relay_radio_intel`); executed local moves report as `local_move` only over a real radio/shout path (capped at 2 slots in `fog_of_war_intel` so real contacts/battles are never crowded out). Hat A receives `commander_brief` (faction/tier doctrine, believed force strength, key strategic sites), earned rolling `op_timeline`, `battles`, and two-tier `sites` (disambiguated names, baseline `site_role`, `garrison_eff`/`mobile_eff`, and radio-reachable `garrison_gids` eligible for `relay_radio_intel` alerts).

---

## 5. State Machine & Dual-Hat Cognitive Loop

### Operational Posture FSM

```mermaid
stateDiagram-v2
    [*] --> STAGING
    [*] --> RESYNC: Cold sidecar restart mid-op
    RESYNC --> STAGING: Inferred at base
    RESYNC --> LIVING_WORLD: Inferred quiet
    RESYNC --> ACTIVE_CONTACT: Inferred contact
    RESYNC --> ENDGAME_CONTEST: Inferred endgame
    RESYNC --> CONCLUDED: Tasks complete
    STAGING --> LIVING_WORLD: MCO_OP_Begin + leave base OR Eden/Zeus stealth casualty/blast in AO
    STAGING --> ALERT_INVESTIGATING: Earned cue (heard fire, blast, missed check-in)
    STAGING --> ACTIVE_CONTACT: First confirmed contact

    LIVING_WORLD --> ALERT_INVESTIGATING: Earned cue (heard fire, missed check-in, distant blast/smoke)
    ALERT_INVESTIGATING --> LIVING_WORLD: Quiet > 480s
    ALERT_INVESTIGATING --> ACTIVE_CONTACT: Confirmed visual + radio relay
    LIVING_WORLD --> ACTIVE_CONTACT: Direct ambush + radio relay

    ACTIVE_CONTACT --> REORGANIZE: Site <40% strength OR contact broken >3m
    REORGANIZE --> LIVING_WORLD: Quiet > 360s
    REORGANIZE --> ACTIVE_CONTACT: Fresh confirmed contact
    REORGANIZE --> ALERT_INVESTIGATING: New cue after >90s
    REORGANIZE --> ENDGAME_CONTEST: Believed enemy loss >= 65%
    ACTIVE_CONTACT --> ENDGAME_CONTEST: Believed enemy loss >= 65%

    ENDGAME_CONTEST --> CONCLUDED: Primary tasks complete
    CONCLUDED --> STAGING: MCO_OP_Cleanup / next op

    note right of LIVING_WORLD
        15-30m silent hikes are normal (noop).
        No forced-combat countdown timer.
    end note
```

*(Op start for Eden/Zeus missions without `MCO_OP_Begin`: the curator idles in `STAGING` until either the **first confirmed enemy contact with players** (`→ ACTIVE_CONTACT`) or the **first player-caused enemy casualty / blast inside the enemy AO** (`→ LIVING_WORLD`, starting check-in clocks without breaking stealth). Any restart enters through `RESYNC`, which infers the current posture from the fresh scan + `MCO_CURATOR_Meta` — see §2 Resilience.)*

*(Global interrupt from any state: **`ZEUS_YIELD`** pauses autonomous execution for a configurable grace window (`120 s` default) whenever a human Zeus makes a **tactical** AO edit via client-`remoteExec`'d `Curator*` EHs — `_is_tactical_zeus_edit()` still logs everything, but filters out base-area admin/teleport/heal/arsenal/supply clicks within 500 m of base so logistics clicks never silence the curator or pollute `zeus_only_misses`.)*

### Dual-Hat Separation & Request Cycle

```mermaid
sequenceDiagram
    participant Arma as Arma 3 Server (SQF + .so/.dll)
    participant Py as Python Sidecar (World Model + C2)
    participant Gem as Gemini API (gemini-helium high)
    participant UI as curator.mcore.xyz Dashboard

    Arma->>Py: Phased JSON slices (2s / 4s / 15s / 30s) + 1s Event Ring-Buffer
    Py->>Py: Update World Model, Comms Graph, Physical Sensors, FSM
    Py->>UI: Stream live Ground Truth + Fog-of-War SSE snapshots

    alt Earned C2 cue OR 60-90s active cadence (idle-skipped if quiet & unchanged)
        Py->>Gem: Hat A: Enemy Commander Prompt (Fog-of-War ONLY, no player GPS)
        Gem-->>Py: Structured JSON (2-line rationale + 0..2 typed actions or noop)
    end

    alt Active combat near civs OR (very rarely) players isolated on a long empty detour (>1.2 km from any mission AI)
        Py->>Gem: Hat B: Living World Steward Prompt (coarse sector + civs only)
        Gem-->>Py: Structured JSON (civ shelter/divert OR rare non-homing ambient spawn)
    end

    Py->>Py: Validate Guardrails (locked groups, LOS, FOB/RP buffer, FPS, budget)
    alt Mode = SHADOW
        Py->>UI: Log proposed actions + rationale + guardrail verdicts incl. would-be rejections (execute nothing)
    else Mode = ASSISTANT
        Py->>UI: Queue card for Zeus 1-click Approve / Reject
        UI-->>Py: Approved action
        Py->>Arma: Dispatch typed action command
    else Mode = AUTO (and not ZEUS_YIELD)
        Py->>UI: Broadcast executed action + rationale
        Py->>Arma: Dispatch typed action command
    end
    Arma->>Arma: Re-validate vs live state (snapshot_id age, group alive, not already engaged)
    Arma->>Arma: Execute via MCo libs / LAMBS WP (server-local AI)
```

### Quiet "Slope Limiter", Sector Leash & Readiness Guardrails (Not a Mercy Valve)
- **Honest Firefights:** High ACE medical load (`ACE_isUnconscious`, `ace_medical_inCardiacArrest`, busy medic, 240s spectators) **never** pulls back or nerfs enemies actively winning a fight.
- **No-Dogpile Ceiling:** When ACE load hits `CRITICAL_CASUALTIES`, the Commander only receives a non-positional pacing flag that suppresses throwing *additional unengaged third-party reserves* onto a dying squad.
- **Action, Cooldown & Sector Leash Hygiene:** Max 2 group maneuvers per 5 minutes, `>= 180 s` per-group order cooldown, **sector leash** (`sector_leash_m`: `2.0 km` foot, `2.5 km` `LOW` mobile vehicle, `3.5 km` `NORM`/`HIGH`/`SUPER` mobile vehicle — preventing distant site defenders from abandoning their own objective), **combat probe guard** (`group_already_in_combat` blocks `dispatch_investigate` on groups already in `COMBAT`/contact), **readiness guards** (`vehicle_immobilized`, `mortar_out_of_ammo`, `mortar_disabled`, `mortar_out_of_range`), **Hat B per-area cooldown** (`500 m`, `240 s`, bypassed immediately by `civ_killed` → `flee_away` with `60 s` dedup), and **SQF rejection rollback** (reverts `CommanderPicture` order markers and `ambient_spawns_used` if SQF rejects an action). Assistant approvals re-run full guardrails and pass the original `snapshot_id`/timestamp.

### Model, Prompting & Cost Hygiene
- **Split-Hat Capable Models:** Defaults to **`gemini-helium` (`high`) for Hat A** (`CURATOR_MODEL` / `CURATOR_THINKING`) **and `gemini-helium` (`medium`) for Hat B** (`CURATOR_HAT_B_MODEL` / `CURATOR_HAT_B_THINKING`, automatically defaulting to `gemini-helium` / `medium` when omitted) via `google-genai >= 3.10.0` Interactions API (stdlib REST fallback when SDK absent; per-hat cost tracking at official Standard Paid rates). `HAT_A_SCHEMA` and `HAT_B_SCHEMA` both emit `actions` before `rationale` (`minLength: 12`, with placeholder fallback guard) so narrated plans always match emitted orders. Missing API key **never** runs a mock brain silently — `--dry-mock` is strictly explicit opt-in.
- **Stateless Rolling-Window Context:** Each call pairs a compact system doctrine with a structured live digest (FSM state, distorted Fog-of-War intel, `CommanderPicture` sites/roads/landmarks/high-ground/assets, `fire_support`, orderable roster with pre-computed `to_intel` vectors, last actions/outcomes, active Zeus Note). Hat B receives proximity-sorted `civilian_groups`, `civ_vehicles_near`, 10-min `recent_local_events`, and road-snapped `road_corridors` when players are isolated ≥ 10 min.
- **Idle-Skip & Real Production Cost:** Zero LLM calls burned during quiet marches with no earned enemy events. Dec 18 Hat A 3-way A/B (55 canonical Briarwood I snapshots + 18-scenario tactical suite across mortars, MTLBs, C2 isolation, guardrails, and withdrawals): **`gemini-helium` (`high`)** matched **`gemini-4-neon` (`high`)** at `17/18` guardrails and tactical quality while cutting latency **2×–3.9×** (`p50 3.6 s / p95 11.5 s / max 14.1 s` on Briarwood I, `0` calls > 20 s vs. `neon/high` `p50 8.2 s / p95 26.4 s / max 45.9 s`) and cutting cost in half (**\$1.30/op** vs. **\$2.59/op** on Briarwood I Hat A); **`helium/xhigh`** was ruled out due to 4 calls > 60 s (`max 109.6 s`), higher cost than `neon/high`, and blank-rationale regressions.
- **Decision Latency & Staleness:** Every prompt is built from a numbered **`snapshot_id`** (stamped with `CBA_missionTime` + `op_epoch`); every returned action carries it, and SQF re-checks preconditions against live state before executing (`MCO_CURATOR_MaxActionAge` default **`65 s`** in AUTO mode, Assistant card expiry **`120 s`** / `max_age=125 s`, hard cap `150 s`).

---

## 6. Closed Action Palette & MCo / Linux Guardrails

### Hat A — Enemy Operational Commander (7 Primitives)
1. **`noop(reason)`** — Default when existing units/LAMBS are performing well.
2. **`relay_radio_intel(from_group, to_group, intel_id, delay_s)`** — Requires an exact delivered `intel_id` from `fog_of_war_intel` (server snaps `pos` and `intel_kind`, and forwards `source_gid` to SQF so earned `reveal` checks the original spotter or rebroadcaster). Targets may be `available_groups`, `fire_support`, or radio-equipped site `garrison_gids` (excluding sleepers, triggermen, captives, explicit locks, and aircraft). Second-hop HQ→recipient rebroadcast `delay_s` is clamped to **`3–15 s`** (cancelled if `from_group` dies or loses radio first), relaxes expiry `knowsAbout` floor to `1.0`, invokes `_toGrp reveal [_target, _revealVal]` (scaled by faction tier), and forces `"COMBAT"` only on `"contact"` relays (`"AWARE"` + wall-safe `doWatch` for acoustic/blast/missed-check-in cues).
3. **`dispatch_investigate(group_id, pos, mode: scout_pair | cautious_probe)`** — Respects `mode`: `scout_pair` detaches 2 non-leader/non-LR-RTO scouts into a `scout_split` sub-group when on foot with ≥ 4 conscious men (keeping parent squad & comms in place, excluded from QRF wave count), or advances in tight `DIAMOND`/`STEALTH` recon posture otherwise; `cautious_probe` advances in `WEDGE`/`AWARE` (`"LIMITED"`).
4. **`task_maneuver_group(group_id, order: patrol_shift | creep_flank | hunt_area | cqb_clear | assault_pos | defend_garrison, pos, radius)`** — Calls `_grp = [_grp, true, true] call lambs_wp_fnc_taskReset` (`_softReset = true, _resetWaypoints = true` so the existing group handle, `mco_curator_gid`, and `MCO_OP_Groups` reference are preserved) + LAMBS WP task with `"AWARE"`/`"COMBAT"` and `MCO_OP_UnstickUnit`. `hunt_area`/`creep_flank` move to the reported noisy position first instead of homing on real players; `cqb_clear` and `defend_garrison` reject mounted vehicle crews (`order_invalid_for_vehicle`).
5. **`tactical_withdraw(group_id, pos, pop_smoke)`** — For `SHAKEN`/battered groups in `REORGANIZE` (enforces sector leash; `pos` is fallback point away from threat): deploys smoke toward the threat bearing, bumps `mco_curator_orderSeq`, withdraws via `taskAssault` (`_retreat = true`, road-snapped for land vehicles), and chains an arrival/timeout callback (`240 s` timeout executing the same consolidation handler) that runs `taskGarrison` if an intact building (≥ 2 spots) exists within 90 m on foot, road-snapped `HOLD` for land vehicles, or digs in with a `GUARD` waypoint on bare plains/mountains on foot.
6. **`fire_signal_flare(pos, color)`** — `MCO_OP_SpawnFlare`, only if a conscious, uncuffed enemy unit is within 350 m.
7. **`modulate_mortar(action: illum | smoke | suppress | pause, pos, rounds, [group_id])`** — Requires `group_id` for `pause` when >1 live mortar exists, validates ammo/operability/ballistic range (`modpack.json` `vehicle_traits`), skips unconscious/handcuffed/remote-controlled gunners, pauses both scripted `lib_combat.sqf` fire loops (`MCO_CURATOR_MortarPauseUntil`, reset on epoch change) and autonomous gunners (`disableAI "AUTOTARGET"/"TARGET"` for 120 s).

### Hat B — Living World Steward (3 Primitives — One-Way Civilian Immersion)
8. **`civ_react_area(center_pos, radius, mood: shelter_indoors | flee_away | resume_calm)`** — Moves nearby foot civilians (`radius` clamped `80–600 m`) to real building interiors (`MCO_OP_GetIndoorPositions`, Linux-safe `"AWARE"` + `"FULL"`, LAMBS disabled on civs, skipping ACE-handcuffed hostages/unconscious units) whenever combat/gunfire/heavy ordnance occurs in or near their village — or flees away from `center_pos` after a civilian kill. *(One-way: enemy AI does not react to civilian movement.)*
9. **`civ_divert_traffic(avoid_pos, radius)`** — Wakes DynSim and steers ambient `MCO_OP_SpawnCivTraffic` cars (`radius` clamped `150–800 m`) around active combat or has drivers stop, dismount (disabling LAMBS on dismounted drivers), and take indoor cover (`["House", "Building"]`).
10. **`spawn_ambient_world(spawn_kind: civ_vehicle | enemy_scout_pair | enemy_road_patrol, from_pos, to_pos)`** — Requires `allUnits < 260`. `civ_vehicle` is allowed whenever a clear corridor exists; enemy spawns require isolation `>1.2 km` from all mission AI with rarity budget `floor(iso_s / 2700) + (1 if iso_s >= 900 else 0)` (first after 15 min, second at 45 min, third at 90 min). Both Python and SQF enforce strictly non-homing A→B corridors (`from_pos` and enemy `to_pos` `>= 650 m` from players, enemy path chord `>= 350 m` clear of players, `>= 400 m` from `mco_fobs`/`mco_rallyPoints`, out of player LOS). Auto-despawns when `>2.5 km` from all players while not in `COMBAT`.
    - **Accepted, intentional Hat B → Hat A path:** Spawned enemies are normal units (`mco_curator_origin = "ambient_spawn"`, excluded from `SCRIPTED_QRF` wave count). If they spot players, that contact flows through the regular sensor/C2 chain and is tagged `origin: ambient_spawn` in the recording for review.

### Deterministic System Action (Zero LLM Cost)
11. **`stand_down_group(group_id)`** — Triggered deterministically in Python (`collect_due_stand_downs`) after an intensity-scaled disengaged cool-down (`3.5–30 min`, skipping `LOCKED`, recently ordered, and recently Zeus-touched groups for 15 min), returning combat-alert units to `"AWARE"` and resuming patrol/garrison around `last_ordered_pos` (or `start_pos`). Executes automatically in `ASSISTANT` and `AUTO` (never `SHADOW`/`PAUSED`; paused during `ZEUS_YIELD`; bypasses `validate_action`).
12. **`local_react(group_id, reaction: brace | relax | stand_to | march_to_guns | release_and_cover, pos, dismount)`** — Emitted by `LocalReactionScheduler` (§4) with `stand_down_group` mode semantics (log-only in `SHADOW`/`REPLAY`, auto-executed in `ASSISTANT`/`AUTO` outside `ZEUS_YIELD`, Zeus-touched groups skipped, `CRITICAL_CASUALTIES` blocks movement) and SQF-reject / audit-timeout rollback. SQF refuses explicit locks, captives, Zeus remote control and hold-fire sleepers; `release_and_cover` / `march_to_guns` run the full unpin sequence (`_wakeGrp`, LAMBS `disableGroupAI`/`disableAI` off, `enableAI "PATH"`, `enableAttack`, `setUnitPos "AUTO"`, `doFollow`, `taskReset [grp, true, true]`, `_unstickGrp`, never `"SAFE"`) before road-snapped `MOVE`→`SAD` or perimeter garrison / `HOLD`.

### Hard Server-Side Invariants (Enforced in SQF, Never Trusted to the LLM)
> [!IMPORTANT]
> Every incoming Curator action is validated by SQF before execution and silently rejected (with an audit reason sent to the dashboard) if any invariant fails.

- **Protected Groups:** Never commands `LOCKED` groups (pinned building guards, HVTs, sleepers, captives, static crews) or `SCRIPTED_QRF` groups while still in transit/insertion (only adopts them after dismount/arrival).
- **Server-Local Execution:** MCo runs no headless clients, so all AI is local to the server and every LAMBS WP / movement / unstick command and perception read executes directly there. *(If HCs are ever introduced, perception collection and orders must move to `groupOwner _grp`.)*
- **Snapshot Staleness:** Actions whose `snapshot_id` is older than a configurable age, or whose preconditions no longer hold (group dead/locked/already in contact, target area changed), are rejected with an audit reason.
- **Linux Dedicated Anti-Freeze (BI #T156969):** Never uses `"SAFE"` on foot patrols or civilians; strictly `"AWARE"` + `"LIMITED"`/`"FULL"` + `MCO_OP_UnstickUnit`.
- **Dynamic Simulation Wake-Up:** Before commanding, relaying intel to, detaching scouts from, or moving any group (incl. `civ_react_area` and `stand_down_group`), `fn_executeAction.sqf` runs `_wakeGrp` (`enableDynamicSimulation false` + synchronous `enableSimulationGlobal true` for any sleeping units) so `MCO_OP_EnableDynSim` (`3000 m` / `1.5×`) never stalls a Curator action.
- **MCo Doctrine Fidelity:** Never alters `mco_fnc_setAISkill`, never spawns `MCo_SupplyCrate_F`, never sends S2 UI blurbs, never auto-respawns spectators, and registers every spawned object/group in `MCO_OP_Objects` / `MCO_OP_Groups` + `allCurators` (`addCuratorEditableObjects`) so human Zeus sees them and `call MCO_OP_Cleanup` cleans up cleanly.
- **Chunked & Throttled Execution:** All telemetry sweeps run through a single-slot `0.25 s` PFH budgeter (`< 0.5 ms`/frame ceiling). Heavy multi-entity actions (`civ_react_area` indoor queries, `spawn_ambient_world` `createUnit`/`createVehicle` calls) stagger **1–2 entities per frame** (`sleep 0.1` in scheduled `spawn`) so Arma never takes a sudden multi-unit spawn spike in one frame.
- **Health & Spawn Safety:** Requires `diag_fps >= 25`, total `allUnits < 260`, `MCO_OP_FindSafePos` / `BIS_fnc_findSafePos`, zero player `lineIntersectsSurfaces` (sleeping every 5 players), `>= 650 m` from every player (and non-homing `to_pos` / `>= 350 m` chord clearance for enemy spawns), and `>= 400 m` from every `mco_fobs` / `mco_rallyPoints` dish.

---

## 7. Recording, R2 Archive, Offline Replay & MCo Debrief (`debrief.mcore.xyz`)

The `.jsonl` recording is both a **re-playable input stream** for Curator tuning (`replay.py`) and the source dataset for **MCo Debrief** (`taf/debrief/` → `debrief.mcore.xyz`), our standalone always-on AAR & live Discord screenshare replay studio.

### Per-Op Recording & Immediate R2 Archival
- **Raw inputs:** Static scan (incl. `scan_meta`, `scan_assets`, initial full-fidelity markers, pairwise site SR ridge LOS, and `MCO_CURATOR_Meta`), every telemetry slice (`2 s` `slice_m` fast-movers/air, `4 s` `slice_a` with client-synced `mco_curator_tm` fireteams/headings/vehicle IDs, `15 s` `slice_b` with zoomed enemy unit arrays & readiness, `30 s` `slice_c`), every ring-buffer event (`EntityKilled` killer/weapon/pos, `Marker*`, special `ordnance` FX & `ord_impact`, `ace_uncon`, `ace_captive`, `shot`, `blast`, `zeus_edit`), and every on-demand `terrainIntersectASL` result, each stamped with `CBA_missionTime` and `op_epoch`.
- **Derived state & decisions:** `session_header`, `discontinuity`, `fsm_transition`, `c2_intel`, `stand_down`, `proposal` (verbatim prompt/response, model, thinking level, tokens, latency, `snapshot_id`, guardrail verdicts **including would-be rejections in Shadow mode**), `proposal_decision` (incl. `action_id` and status), `proposal_rating`, `action_audit`, `llm_error`, `mode_change`, `director_note`, and `bookmark`.
- **Immediate per-recording `.jsonl.zst` R2 upload (`recorder.py`):** As soon as a recording closes (op rotation via `start_new` or graceful `SIGTERM` shutdown), files `>= 8 KB` are compressed with `zstd/19` and uploaded in the background via stdlib SigV4 to `mts2/curator-recordings/<name>.jsonl.zst`, writing a `.uploaded` sidecar marker. `/root/upload_profile.sh` in `taf/cloudinit.yaml` runs a per-file `.jsonl.zst` (`zstd -19`) safety-net loop on server teardown for anything without `.uploaded`.

### Offline Replay Harness (`replay.py`) & MCo Debrief (`taf/debrief/`)
- **Offline `replay.py` (No Arma Required):** Feeds any recorded op's raw input stream through the exact same `CuratorPipeline` in accelerated mission time with deterministic C2 seeds for identical-input A/B testing (`helium` vs. `neon`, `thinking=medium` vs. `high`, doctrine/threshold sweeps). Opt-in `--upsample-legacy-shots` simulates the post-`f9bd26a` 2.5 s per-player / per-unit shot density (~5×) on older recordings with a replay-seeded RNG (never expanding lone suppressed shots; auto-skipped when a recording already carries per-unit `u_id` shots).
- **Counterfactual history hygiene & per-decision scoring:** `replay.py` (and live Shadow mode) never feeds unexecuted Curator proposals back as executed world facts (`PROPOSED (not executed)`). In Assistant/Auto recordings, once a replayed model diverges, downstream packets are counterfactual — A/B comparisons therefore judge **each decision independently** (*"given this snapshot, which call was better?"*).
- **MCo Debrief (`taf/debrief/` → `debrief.mcore.xyz`):** Always-on zero-dependency Python 3 (`python:3.15-slim-trixie`) + `cloudflared` + optional CF Access JWT server (in private `taf` repo) that lists completed `.jsonl` / `.jsonl.zst` recordings `>= 75 KB` directly from R2 `mts2/curator-recordings/` (opt-in `--recordings-dir` only, no automatic local fallback; serves zero-copy `Content-Encoding: zstd` with `gzip` fallback), parses 10+ MB ops client-side in ~120 ms, renders smooth 60 fps interpolated playback on the shared Two-Map + `ts/tactical_gfx.ts` engine (with Android/iPad tablet pinch-zoom & responsive layouts), and adds **OPFOR Eyes (`E`)**, world-space **Telestrator (`D`)**, **Presenter Mode (`F`)**, interactive Force Attrition & Squad Logistics charts, filterable event log, roster breakdown, and OPFOR C2 timeline. See `taf/debrief/README.md`.

### Human Zeus as the Label Source
- Tactical Zeus edits (filtered via `_is_tactical_zeus_edit()` so base logistics/teleports never inflate `zeus_only_misses`) are matched against Curator proposals (`AGREED`, `DIVERGED`, `CURATOR_ONLY`, `ZEUS_ONLY`), alongside dashboard Bookmarks and monochrome upvote/downvote ratings.

## 8. Tactical Web Dashboard (`curator.mcore.xyz`)

A lightweight Python-served web app using **SSE (`event: ping` keepalives)** — never re-broadcasting full snapshots on intermediate scan/slice chunks and isolating heartbeats to a lightweight `renderHealth()` path — unified with `debrief.mcore.xyz` on a grounded dark charcoal instrument palette (`#111315`/`#171a1e`/`#1e2228`/`#2b313a`, `#4ea1d3` accent, flat hairlines, underline tabs, exception-only status badges, monochrome inline SVGs, zero backend/env leakage):

1. **Two-Map Canvas & Shared `ts/tactical_gfx.ts` (Byte-Identical with `taf/debrief/ts/tactical_gfx.ts`, compiled to gitignored `static/*.js` via TypeScript 7):**
   - **Map styles (`M`):** Native **In-Game Topo** (`RscMapControl` WebP tiles via `/api/tiles/...`, 512-tile LRU, plus R2 `/api/atlas` fallback), **Dark Topo**, and **Satellite** (with automatic Vector fallback — hillshaded 50 m contours, 50 m green forest raster, rotated building footprints, roads — when tiles are unavailable), plus dynamic viewport-edge **MGRS grid coordinates** (`10 km` / `1 km` / `100 m`), movement trails (`T` + `/api/trails`), click-to-follow camera pill, and Android/iPad Pointer Events 2-finger pinch-zoom + responsive tablet layouts.
   - **Tactical graphics:** Vehicle silhouettes (helicopters with 4-blade rotor, armor, armed technicals, trucks, mortars, statics, boats via `/api/modpack`) + **mounted crew collapse** (`UH-60 [8]`), `assignedTeam` (`RED`/`BLUE`/`GREEN`/`YELLOW`) fireteam colors, smart LOD zoomed individual enemy soldiers with squad tethers & role pips (`L`/`LV`/`A`/`G`/`M`/`V`), timed full-fidelity Arma map markers, directional facing wedges, suppression halos, weapon/range kill-lines, live shot/blast/unconscious FX (`recent_shots`/`recent_blasts`/`recent_uncon`), perception `k_pos` lines, special ordnance FX (smokes, flares, grenades, rockets, mortars), dynamic metric scale bar, and **`R` Tactical Ruler** with instant 2D terrain elevation & LOS profile.
   - **Ground Truth vs. Fog-of-War (`Both` / `Truth` / `FOW`):** Toggle between full battlefield ground truth and HQ's earned `CommanderPicture` (distorted intel circles, acoustic cues, dashed radio links, missed check-in badges, proposal arrows).
2. **Commander Feed, Assistant UX & Replay Playback:**
   - Mode toggle (`Shadow` / `Assistant` / `Auto` / `Pause`), exception-only `#healthPill`, live `#yieldPill`, and Zeus Director Note input.
   - Flat hairline proposal rows showing rationale, collapsible `Enemy Intel vs. Ground Truth`, guardrail/SQF audit verdict, hover/focus map preview, click-to-pan, monochrome rating buttons, and **1-click Approve / Reject** in Assistant Mode.
   - **Assistant Mode ergonomics:** Opt-in Alerts toggle (Web Audio chime + background browser Notification + `(N)` tab title badge) and optional Zeus-only in-game `systemChat` ping (`zeus_notice`, controlled by `MCO_CURATOR_ZeusChat`, default `true`).
   - **Animated Replay Mode:** `build_replay_frames()` reconstructs full battlefield keyframes for `/api/recordings/<name>` with Play/Pause (`1x`/`5x`/`20x`) scrubbing right inside `curator.mcore.xyz`.
3. **Squad ACE Strip & Ops Telemetry Footer:**
   - Exception-focused ACE strip (highlights strained/critical/injured/unconscious/spectator players cleanly without perpetual `HEALTHY` noise), live `diag_fps`, AI count, latency p50/p95, token + estimated USD spend (`estimate_usage_cost`), and live Events tab.

---

## 9. Phased Implementation Roadmap & Live Op Log

1. **Milestone 0 — Live Verification (`DONE` on `ozan-pc`, Altis, Arma 3 v2.22):**
   - Verified ACE3 public sync, LAMBS live API, AI TFAR reality, 8-element `targetKnowledge`, native `toJSON` (`0.026 ms`), and `diag_codePerformance` at 10p / 20-group / 80-AI scale (`Slice A 0.114 ms`, `Slice B 5-grp 0.131 ms`, `Slice C 0.080 ms`, `terrainIntersectASL 30obs 0.051 ms`).
2. **Milestone 1 — Altis Atlas + Extension + Shadow Mode Glass-Box (`DONE`):**
   - Built `tools/extract_atlas.py`, dual-target C++17 extension (`mco_curator_x64.so` / `.dll` + unified `mco_fnc_fetchScript`), pure-Python `tools/pack_pbo.py`, full sidecar pipeline, and dashboard.
3. **Milestone 2 — Action Executor + Linux Auto-Build + `curator.mcore.xyz` (`DONE`):**
   - Implemented all 10 LLM actions + deterministic `stand_down_group` (`fn_executeAction.sqf`), `snapshot_id`/epoch gates, `CommanderPicture` strict FOW boundary, multi-stage `Dockerfile`, parallel `bootstrap.py` staging, and Cloudflare Tunnel ingress.
4. **Milestone 2.5 — Briarwood I Live Shadow Op, Post-Op Tuning, Compaction, Debrief & Two-Map Upgrade (`DONE` — Dec 15–16, 2026):**
   - **First Real Ops-Night Run (`20261215_183639_altis_Operation_BRIARWOOD.jsonl`):** 184.9 min, 12–13 players, peak 223 AI, 6,452 packets, 0 discontinuities, server FPS `min 133.3 / med 301.9 / max 571.4`. `gemini-4-hydrogen` (`high`): 127 calls (67 Hat A, 60 Hat B), 0 errors, overall latency p50 `5.4 s` / p95 `10.4 s`, total cost **~\$0.65**. Zero Hat A calls during the 32-minute silent hike (`84.6m → 116.7m`).
   - **Briarwood I Hat A Decision Audit (Ozan's Review of all 8 proposals):**
     - **Approved (`#1, #2, #3, #5, #8`):** Organic Syrta technical flanking (`G33`), local contact reactions, and late Thronos Castle push defense.
     - **Rejected `#4`:** Krya Nera technical (`G34`, `3.94 km` away) tried to leave `obj_krya` → fixed via **sector leash** (`2.0 km` foot / `2.5 km` `LOW` veh / `3.5 km` `NORM+` veh) + doctrine rule.
     - **Flagged `#6`:** Patrol `G21` actually caught BLUFOR organically (`COMBAT`/`Holding!`, stuck at `knowsAbout 1.86–1.92`) 47 s before Gemini's probe order → fixed by lowering C2 visual relay floor **`2.0 → 1.5`** and adding **`group_already_in_combat`** probe guardrail.
     - **Flagged `#7`:** Downed BLUFOR helo (`MCo_Heli_Transport_01_DAP_F`) lured Thronos perimeter patrol off the active eastern ground threat axis → fixed by **`blast_air_crash`** context + `HAT_A_SYSTEM` wreck-anchoring guidance.
   - **Post-Op Fixes, Enrichment & Compaction:** Synced live LAMBS `60 m` shout range (`scan_meta`); added Hat B 240 s area cooldown, strict `SR`/`LR` `believed_orderable` + Two-Way C2 parity, `FIRE_SUPPORT` payload wiring, tactical `ZEUS_YIELD` + agreement filtering (`zeus_only_misses` `49 → 12`), 15-min `zeus_touched_gids` expiry, Atlas road-graph/slope/high-ground/landmark/asset/`vehicle_traits` intelligence, live `targetKnowledge[8]` threat class & enemy readiness (`at`/`vmob`/`vgun`/`ma`), SQF action depth (`scout_pair` split, `3–15 s` relay hop, `tactical_withdraw` garrison/guard arrival, `modulate_mortar` `group_id`), SQF rejection & audit-TTL rollback, full-stack compaction (`fn_serializeGroup.sqf`, `mco_curator_deadSent`, persistent `libcurl`, `1.5 s` worker heartbeat, SSE drop-oldest dedup), immediate `.jsonl.gz` R2 uploads, standalone **MCo Debrief** (`taf/debrief/` → `debrief.mcore.xyz`), shared `tactical_gfx.js` + v2 telemetry, UI de-slop, Two-Map native Arma 3 `RscMapControl` Altis `z=0..7` tiles (`capture_tiles.py` unified into `extract_atlas.py`), Debian Trixie + `python:3.15-slim-trixie` + `google-genai>=3.10.0` + `super-linter@v9` migration, and Dec 17 full-pipeline Opus 5.5 audit remediation (sidecar restart `_cseq` fast-forward, `scout_pair` `exitWith` fix, `Animal` blast filter, `relay_radio_intel` `source_gid`, AUTO single-response budget cap, ghost reaping, post-scan site & FOW guards, non-homing `to_pos`/chord validation, dismounted mortar leader classification, 90 s op-start QRF settle window, cell+loudness gunfire throttle, dynamic `enemy_sides`, and `.jsonl.gz` replay).
5. **Milestone 2.6 — Static Typing, `zstd/19`, Briarwood II Post-Op Fixes & Dashboard Map Parity (`DONE` — Dec 22–23, 2026):**
   - **Tooling & Data Pipeline Upgrades:** Full Python static typing (`ruff` + `ty`) and strict TypeScript 7 (`ts/*.ts` -> gitignored `static/*.js` built in Docker `node:26-slim`); switched atlases and R2 recordings from `gzip` to `zstd/19` (stdlib `compression.zstd` on Python 3.15, `backports.zstd` in local `.venv`); tightened telemetry to `2 s` Slice M / `4 s` Slice A / `15 s` Slice B / `30 s` Slice C with client-synced `mco_curator_tm` fireteams; upgraded `capture_tiles.py` to lossless PNG blocks -> WebP `Q=84` (`~0.35–0.5 m/px`) and removed the obsolete `Vector` dropdown option; simplified `taf/debrief/` UI (removed Export modal / AI drafting).
   - **Briarwood II Post-Op Fixes (`b44f839` / `198a45e`):** Fixed cross-faction SR leak in `C2Engine` (an SR peer of a faction with LR cannot act as an SR command hub for another faction); added 30 s `ACTIVE_CONTACT` dwell and pre-battered site guard in `fsm.py`; filtered `FIRE_SUPPORT` to `believed_orderable` assets and added Hat A zero-orderable wake gate (`has_orderable_assets()`); road-snapped all land-vehicle waypoints (`_snapRoad` / `_addRoadPatrol`) and switched land-vehicle consolidation & stand-down from `"GUARD"` to `"HOLD"` in `fn_executeAction.sqf`; added per-proposal token/cost stamping & replay turn dedup; ported full Debrief map parity & tablet pinch-zoom to `curator.mcore.xyz` (movement trails `T` + `/api/trails`, `/api/modpack`, follow pill, live `recent_shots`/`recent_blasts`/`recent_uncon` FX, `k_pos` perception lines, and R2 `/api/atlas` fallback); rebuilt `out/@mco_curator/mco_curator_x64.dll` on Windows.
   - **Verified green:** `29/29` Curator tests (`Arma3Server/curator/sidecar/test_curator.py`) and `8/8` Debrief tests (`taf/debrief/test_debrief.py`).
6. **Milestone 3 — Assistant Mode Trial & Autonomous Curator (`NEXT`):**
   - Verify Briarwood II post-op fixes live on the next operation (cross-faction C2 isolation, road-snapped vehicle orders, client-synced fireteam colors, and live Curator map parity/trails).
   - Trial **`ASSISTANT` mode** live (using the chime/Notification/in-game `zeus_notice` UX and 1-click Approve/Reject feed) and run `replay.py` A/B sweeps as needed before graduating to **`AUTO`**.

---

## 10. Locked Design Decisions & Future Backlog

### Explicit User Decisions (Do Not Re-Propose Without Being Asked)
These were explicitly settled during design and Briarwood I review so future sessions don't revisit closed questions:
- **Keep `LOW`-tier guerrilla radio scarcity (`fn_assignGid.sqf`):** Curator enhances already-built missions rather than re-engineering their force structure; checking a downed guerrilla SL's inventory for an `ItemRadio` is an intentional gameplay mechanic.
- **Keep Hat B AI-driven:** Do not replace Hat B civilian reactions with deterministic Python rules unless 100% certain it matches quality without AI.
- **Do not optimize prompt caching right now:** Spend (~\$0.65/op vs. \$5/op ceiling) is not an issue.
- **Map telemetry scope:** Record timed map markers (`MarkerCreated`/`Updated`/`Deleted`), **not** `markerPolyline` freehand drawings; skip Time-of-Day/Weather HUD badges and night map dimming.
- **Fireteam coloring:** Color BLUFOR tracks/badges by `assignedTeam` (`RED`/`BLUE`/`GREEN`/`YELLOW`), **not** Arma `groupId` (MCo frequently runs 10 players in one Arma group split into Red/Blue fireteams).
- **Repo & deployment split:** `Arma3Server/curator/` stays in `Arma3Server` (public fork) for zero-friction server auto-build; `taf/debrief/` stays in private `taf` (R2-only in prod, opt-in `--recordings-dir`, `75 KB` zstd/19 listing cutoff).
- **UI craft:** Keep both `curator.mcore.xyz` and `debrief.mcore.xyz` on the grounded dark charcoal palette (`#111315`/`#171a1e`/`#4ea1d3`), flat hairlines, exception-only status badges, monochrome SVGs, and zero backend/env string leakage. Keep `Arma3Server/curator/ts/tactical_gfx.ts` and `taf/debrief/ts/tactical_gfx.ts` (and their compiled gitignored `static/tactical_gfx.js` outputs) **byte-identical**.
- **Server infra preferences:** No Hetzner host firewall; allow both HTTP and HTTPS on `mts2.mcore.xyz` in `mco_fnc_fetchScript`; keep `mco_dev_bridge` on the standard signing key.

### Deferred Ideas & Future Backlog
- **Live visual polish on Two-Map tiles:** Fine-tune MGRS viewport-edge label styling, `Dark Topo` contrast, or tactical overlay contrast on `In-Game Topo` after live op-night use.
- **Additional Terrains:** Onboard `Malden`, `Tanoa`, `Livonia`, `Stratis`, `Chernarus`, or CUP terrains via one-command `Arma3Server/curator/.venv/bin/python -B Arma3Server/curator/tools/extract_atlas.py` (writes schema 3 atlas + uploads native tiles to `mts2/map-tiles/<world>/` and atlas to `mts2/curator-maps/`).
- **Close-Range Shout Handoff Beyond 60 m:** MCo's `cba_settings.sqf` currently handles `<= 60 m` local shout sharing in-engine (`lambs_main_radioDisabled = false`, ranges `= 60`); revisit a Curator-side deterministic handoff only if close-range vehicle/infantry handoffs beyond 60 m or above `lambs_main_maxRevealValue = 1` are ever needed.
- **Live Historical Sparklines on `curator.mcore.xyz`:** Add lightweight live charts (pacing, FPS, token cost, casualty curve) to Curator if desired (Debrief already ships post-op Force Attrition & Squad Logistics charts).
