# MCo AI Curator — Architecture & Design Blueprint

> [!NOTE]
> **Status:** Design Blueprint (Pre-Implementation). Captures the target architecture, state machine, sensor/C2 simulation, MCo/LAMBS/ACE guardrails, recording/replay evaluation loop, and phased rollout plan before writing any code.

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

    subgraph Sidecar["Python Sidecar Daemon (127.0.0.1:18770)"]
        WM["World Model + Phased Patch Merger"]
        FOW["Physical Sensor & Faction C2 Engine"]
        FSM["Operational Posture FSM & Slope Guard"]
        LLM["Gemini Client (gemini-4-hydrogen / neon)"]
        WEB["Dark Tactical Web Dashboard + WS"]
        LOG["Per-Op .jsonl Recorder (raw input + decisions)"]
        RPL["Offline Replay Harness (no Arma)"]
        WM --> FOW --> FSM --> LLM
        FSM --> WEB
        LLM --> WEB
        FSM --> LOG
        LLM --> LOG
        LOG -.->|"re-feed recorded op"| RPL
        RPL -.-> WM
    end

    subgraph Edge["Cloudflare Zero Trust"]
        CF["Cloudflare Access (curator.mcore.xyz)"]
        TUN["cloudflared Tunnel Container (no open HTTP/443 ports)"]
        CF <-->|"Outbound QUIC/HTTP2"| TUN
    end

    EXT <-->|"Localhost HTTP / JSON"| WM
    WEB <-->|"127.0.0.1:18770"| TUN
    LLM <-->|"HTTPS (google-genai Interactions API)"| GAPI["Google Gemini API"]
```

### Key Deployment Details
- **Lives inside `Arma3Server/curator/`:** Kept directly in the `Arma3Server` repo so fresh Hetzner server spins can build/stage `servermods/@mco_curator` automatically in parallel with [bootstrap.py](file:///home/ozan/Documents/shared/mco/Arma3Server/bootstrap.py) (zero extra boot time), while still shipping a Windows MinGW build script for local `ozan-pc` `.dll` testing.
- **Zero changes to [launch.py](file:///home/ozan/Documents/shared/mco/Arma3Server/launch.py):** Lines 132–133 already auto-load every `@*` folder inside `Arma3Server/servermods/` via `-serverMod=...` on the server process only (never passed to Headless Clients or required on player clients, and no `.bisign` needed for a server-only mod).
- **Single [docker-compose.yml](file:///home/ozan/Documents/shared/mco/Arma3Server/docker-compose.yml) stack:** The Python Curator sidecar and `cloudflare/cloudflared` tunnel container run right alongside `arma3` in the same Compose file (`network_mode: host`, managed together by `systemd` `arma.service`).
- **Dual Windows `.dll` + Linux `.so` from one C++17 codebase (also hosts `mco_fnc_fetchScript`):**
  - **Windows (`mco_curator_x64.dll`):** Static MinGW + WinHTTP for rapid local experimentation on `ozan-pc` (alongside `mco-arma-bridge`).
  - **Linux (`mco_curator_x64.so`):** `dlopen("libcurl.so.4")` targeting Debian Trixie ABI (`GLIBC <= 2.41`, statically linked `libstdc++`/`libgcc`), matching `Arma3Server/Dockerfile` with zero extra system libraries.
  - **Unified server-only mod:** `@mco_curator` is the **only** server-only MCo mod — in addition to Curator telemetry/actions (`version`, `config`, `send`, `poll`, `status`), the same native extension and PBO provide `mco_fnc_fetchScript` (`fetch`, `meta`, `chunk`, `free` against `mts2.mcore.xyz` with comment stripping, UTF-8 8 KB chunking, and 2 MB cap; `fetch_done`/`fetch_error` callbacks stay cleanly disjoint from Curator's `cmd`/`connected` callbacks).
- **DNS & Ephemeral-Safe Ingress (`curator.mcore.xyz` via Cloudflare Tunnel):**
  - `arma.mcore.xyz` remains a **raw, unproxied DNS record** strictly for Arma 3 UDP game traffic (`2302–2306`), serving nothing on HTTP/HTTPS.
  - **`curator.mcore.xyz`** routes over a `cloudflared` Tunnel (`CLOUDFLARE_TUNNEL_TOKEN` in `.env`) directly to `http://127.0.0.1:18770`, protected by **Cloudflare Access** (allowlisted Zeus emails; sidecar reads `Cf-Access-Authenticated-User-Email` for audit logs).
  - **Zero certs, zero ACME rate-limit risk, zero open HTTP/HTTPS ports:** Works identically across frequent Hetzner teardowns/rebuilds and makes direct-IP bypass of Cloudflare Access impossible.

### Resilience (Failure Isolation & Resync)
- **Arma never waits on the curator:** The extension only enqueues into a bounded ring buffer and returns immediately. If the sidecar is down, slow, or Gemini errors/times out, telemetry is dropped (oldest first) and the mission plays on untouched — at worst the curator goes quiet.
- **Heartbeat:** Sidecar ↔ extension heartbeat; the dashboard shows `DISCONNECTED` / `GEMINI_ERROR` states, and AUTO mode falls back to passive telemetry while unhealthy.
- **Resync / "Op Already In Progress":** On any restart (sidecar process, Arma mission restart, curator loaded mid-op), the sidecar requests a fresh static scan + full slice sweep, rebuilds the world model from current state, and enters the FSM through `RESYNC` (§5), inferring posture from live evidence (enemy behaviour/knowledge, recent casualties, task states) instead of assuming `STAGING`. To preserve casualty-ratio thresholds (`<40%` / `>65%`) and Hat B's ambient spawn budget across sidecar restarts without coupling Arma to Python's derived site clusters, Arma keeps a raw baseline record in `missionNamespace` (`MCO_CURATOR_Meta`: stable `mco_curator_gid` → `[startCount, startPos, firstSeenTime]` including later QRF groups as they appear, ambient spawns used, and op start `CBA_missionTime`) and includes it in the resync scan; Python deterministically rebuilds sites from that raw roster. The recording marks the discontinuity explicitly.
- **Mission-Time Clocks:** All C2 relay delays, check-in intervals, cooldowns, jumpiness decay and FSM timers run on `CBA_missionTime` (shipped in every telemetry packet), never wall-clock time — so server stalls, low FPS and replay speed-ups can't make the two diverge.

---

## 3. Zero-Spike Phased Telemetry & Auto-Discovery

To avoid main-thread frame drops on a live dedicated server, SQF **never** runs heavy monolithic polls or multiple work items in the same frame. Because Gemini calls take multiple seconds anyway, SQF deliberately trades **200–500 ms of end-to-end delivery latency** for a hard **`< 0.5 ms`/frame** budget:

- **Single-Slot Frame Budgeter:** One CBA PFH scheduler dispatches **at most one small chunk per frame** (never colliding Slice A + Slice B + Slice C + Static tile + Event LOS on the same tick).
- **Enqueue-Only, Throttled Event Handlers:** EHs (`EntityKilled`, `ace_unconscious`, `Curator*`, explosions, acoustic gunfire bursts) only append tiny tuples to a plain SQF array (`~0.005 ms`), throttling acoustic bursts per group (~1/5s) and coalescing blasts within 1s / 30 m — never running LOS or JSON serialization inside an EH.
- **Native `toJSON`:** Uses Arma 3 2.22's native C++ `toJSON` on HashMaps/Arrays (benchmarked **38× faster** than `CBA_fnc_encodeJSON`: `0.026 ms` vs `0.980 ms`).

| Channel | Cadence | Server-Side Payload | Measured (`ozan-pc`) |
| :--- | :--- | :--- | :--- |
| **Static Mission Scan** *(Mission Delta Only)* | **Once** (~10s after op start / on resync, chunked 1 item/frame) | AO tasks (`MCO_OP_Tasks` / `BIS_fnc_tasksUnit`), map markers & hollow NAI ellipses, enemy groups (tagged with stable monotonic `mco_curator_gid`), mission-placed fortifications/statics/vehicles (chunked), pairwise site-to-site SR ridge LOS (`terrainIntersectASL`, `0.23 ms` / 105 pairs), and `MCO_CURATOR_Meta` raw roster baseline. Terrain heightmaps, roads, named locations, land-cover, and static faction/vehicle classes come from the **Pre-Baked Island Atlas & Modpack Catalog** (§3.1, **`0 ms` live**; falls back to tiled live AO scan only on uncached custom terrains). | `0.15–0.30 ms` / frame |
| **Event Ring-Buffer** | **Event-driven** (throttled enqueue; flushed in its own single-slot tick) | `EntityKilled`, `ace_unconscious` *(global CBA event)*, `ace_captives_setHandcuffed`, `CuratorObjectPlaced` / `CuratorObjectEdited` / `CuratorWaypointPlaced`, per-group-throttled gunfire bursts / coalesced explosions / helicopter presence, task state transitions, and MCo civilian-kill events ([fn_setAISkill.sqf](file:///home/ozan/Documents/shared/mco/taf/addons/mco_mod/functions/fn_setAISkill.sqf)). | Negligible (`~0.005 ms`/EH) |
| **Slice A — Bluefor & ACE** | Every **15–20s** | 5–12 player units: position, vehicle/mobility state, `ACE_isUnconscious`, `ace_medical_inCardiacArrest` (`300s` timer; `cardiacArrestTimeLeft` is local-only so Python tracks elapsed time via `CBA_missionTime`), `ace_medical_bloodVolume` (ACE syncs vitals every 10–19s via `lastMomentValuesSynced`), `ace_medical_woundBleeding`, `ace_medical_openWounds` *(verified `HashMap`)*, `ace_medical_fractures`, `ace_medical_isLimping`, medic flag (`ace_medical_medicClass`), `ace_spectator_fnc_players` (`240s` MCo timer in [fn_handleKilled.sqf](file:///home/ozan/Documents/shared/mco/taf/addons/mco_mod/functions/fn_handleKilled.sqf)), plus active `mco_fobs` & `mco_rallyPoints` ([fn_placeRallyPointServer.sqf](file:///home/ozan/Documents/shared/mco/taf/addons/mco_mod/functions/fn_placeRallyPointServer.sqf)). | `0.114 ms` (10p, `1.5 KB`) |
| **Slice B — Enemy & Civ OOB** | Every **30s** (chunked 4–5 groups/tick) | Per enemy group (keyed by stable `mco_curator_gid`, all server-local — MCo runs no HCs, so engine perception reads are authoritative): alive vs. unconscious count (`AIUnconsciousness = true`), leader pos, `behaviour`, **`lambs_main_currentTactic`** (group) + **`lambs_main_currentTask`** / `lambs_danger_contact` (leader), RTO/radio-holder alive check, vehicle/static operability, plus **engine perception of WEST units**: `knowsAbout`, and 8-element `targetKnowledge` (`knownByGroup`, `lastSeen` aligned to `CBA_missionTime`, `posError`, `posASL`, only above knowledge threshold). Detects newly spawned mission QRF groups automatically and appends them to `MCO_CURATOR_Meta`. | `0.131 ms` / 5-grp chunk (`1.4 KB`) |
| **Slice C — Logistics & Server** | Every **45–60s** | Coarse squad supply bands (`full`/`mid`/`low` mags, AT, medical), `diag_fps`, total AI count, `sunOrMoon` / fog / rain, updated task states. | `0.080 ms` (10p, `0.1 KB`) |

### 3.1 Pre-Baked Island Atlas & Modpack Catalog (`0 ms` Live Terrain Cost)
Because MCo plays on a fixed set of official terrains (`Altis`, `Malden`, `Tanoa`, `Stratis`, `Livonia`), immutable island geometry and static modpack config are extracted **once offline** via `curator/tools/extract_atlas.py` (using `mco-arma-bridge`) and committed as compact data files — **starting with Altis (`maps/altis.json.gz`)** and expanding as other maps enter rotation:
- **`maps/<world>.json.gz` (~400–600 KB per island):**
  - **High-res elevation grid (`50 m` on Altis, `25 m` on smaller islands):** Crisp dark topographic contours + exact coastline on `curator.mcore.xyz`, instant Python elevation/high-ground analysis, and a terrain-raymarch fallback for offline `replay.py` if an unrecorded LOS pair is tested.
  - **Full simplified road graph:** Junctions + road polylines tagged by `getRoadInfo` type (`MAIN ROAD` / `ROAD` / `TRACK` / `TRAIL` + bridges) — completely eliminates live `nearRoads` calls and enables road-network chokepoint/route reasoning in Python.
  - **Named locations & land-cover summary:** All towns, villages, hills, airfields, ports (`nearestLocations`), coarse forest/water/urban-building density cells, and key static infrastructure (bridges, towers, power plants, airfields).
- **`data/modpack.json`:** Static `mco_factionCoefNamespace` tiers and `CfgVehicles` classification lookup (`ARMORED_LR`, `COMMAND_LR`, `AIR_SENSOR`, `ARMED_TECH`, `UNARMED_CIV`, `STATIC_MORTAR`, `STATIC_AA`, `STATIC_MG`, `FORTIFICATION`, `tf_hasLRradio` packs), allowing SQF to send compact `typeOf` strings rather than repeated config queries.
- **Boundary:** Destructible or dynamic state (indoor `MCO_OP_GetIndoorPositions`, live `terrainIntersectASL` for actual relays/blasts, `MCO_OP_IsClearPos` before spawns) always runs live in SQF. If an uncached map is ever loaded, the sidecar falls back to tiled live scanning automatically.

### Automatic Mission Structure Discovery (In Python, Zero Arma CPU)
From the one-time scan, Python builds the operational graph automatically:
- **Stable Group IDs (`mco_curator_gid`):** Because Arma `groupId` strings can collide or be renamed, SQF tags each group once on first sight with a monotonic integer via `_grp setVariable ["mco_curator_gid", _n]`. Every telemetry slice, event, `MCO_CURATOR_Meta` entry, and Curator action references that stable integer ID.
- **Site Clustering:** Clusters enemy units, fortifications (`HBarrier`, trenches, bunkers, towers), statics, and target vehicles within ~150–250 m into named tactical sites tagged with nearest town/hill name and elevation.
- **Role Classification:**
  - `LOCKED`: Groups with `lambs_danger_disableGroupAI`, `disableAI "PATH"`, pinned indoor garrisons (`MCO_OP_GarrisonBuilding` / `MCO_OP_PinUnit`), sleepers (`MCO_OP_SpawnSleeper`), HVTs, captives, or `mco_curator_locked`. **Strictly read-only; never ordered.**
  - `FIRE_SUPPORT`: Static MG, AA, and mortar crews (tracked for operational capability).
  - `SCREEN_PATROL`: Unlocked patrolling groups (maneuverable).
  - `MOBILE_RESERVE`: Unlocked idle squads or crewed technicals/APCs/trucks (Commander's primary pieces).
  - `SCRIPTED_QRF`: Dynamically appearing enemy groups created by existing mission triggers (`lib_combat.sqf` / `MCO_OP_SpawnQRF` / `MCO_OP_SpawnHeliQRF`). Stay strictly hands-off **during transit/insertion** (airborne heli, mounted convoy approach) and count against the Curator's escalation budget so it never double-stacks a second QRF; once insertion/dismount finishes, surviving ground squads graduate into `MOBILE_RESERVE` so the Curator can organically coordinate and enhance them.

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
| **`LOW` (`0.85`)** | `IND_G_F`, `IND_C_F`, `IND_L_F`, `OPF_G_F`, `CUP_O_TK_MILITIA`, Taliban/Cartel | **15–20 min** *(none for looters)* | **3–5 min** *(only if jumpy)* | **45–90s** *(can drop/fail under fire)* | **Noisy / Rumor-grade:** ±250–400 m error, inflated/vague counts, occasional wrong bearing. |
| **`NORM` (`1.0`)** | `IND_F`, `CUP_O_SLA`, `CUP_O_ChDKZ`, `CUP_O_TK`, `DFM_AIO_MEC` | **6–10 min** | **2–3 min** | **25–45s** | **Solid tactical:** ±100–150 m grid, reasonable size & vehicle class. |
| **`HIGH` (`1.15`)** | `OPF_F` CSAT, `CUP_O_RU`, `CUP_I_PMC_ION`, `NRC_O_PLA`, Wagner | **3–5 min** | **1–2 min** | **15–20s** | **Accurate SALUTE:** ±30–60 m grid, accurate count, heading, and weapon class. |
| **`SUPER` (`1.3`)** | `OPF_V_F` Viper, `OPF_R_F` Spetsnaz | **2–4 min** | **1–2 min** | **10–15s** | **High-precision:** tight contact vector, weapon/optic assessment, composed under fire. |

### Physical Radio & Multi-Faction Rules
*(Milestone 0 verified that vanilla/CUP enemy infantry do not equip `tf_hasLRradio == 1` backpacks by default, inherit `"ItemRadio"`, return `false` for `TFAR_fnc_haveSWRadio`, and open armed technicals such as `I_G_Offroad_01_armed_F` report `TFAR_fnc_hasVehicleRadio == true`. Comms classification therefore checks explicit hardware first, then falls back cleanly to squad role + `mco_factionCoefNamespace` tier.)*
- **Explicit Hardware Priority:** Any unit carrying a `tf_hasLRradio == 1` backpack, `b_radiobag_01_*`, or `lambs_danger_dangerRadio` flag holds **`LR`** tied to that exact RTO unit. Crewed armored/command/air vehicles (`TFAR_fnc_hasVehicleRadio` excluding open unarmored technicals for `LOW` factions) also provide **`LR`**; armed technicals provide **`SR`** for `LOW` factions and **`LR`** for regular armies.
- **Role + Tier Fallback (when no explicit radio pack is present):**
  - **`NONE` (live LAMBS shout range only — 60 m in MCo, read from `lambs_main_combatShareRange` / `lambs_main_radioShout` in `scan_meta`):** `IND_L_F` looters, small `LOW` bandit cells without an officer/SL, or any `LOW` squad after its leader dies.
  - **`SR` (~1.5–2.5 km, ridge-degraded via SQF `terrainIntersectASL`):** `LOW` guerrilla/militia squads with a living SL/officer (tied to leader), and standard riflemen in `NORM`/`HIGH`/`SUPER` squads.
  - **`LR` (full AO reach):** Designated leader/RTO in `NORM` squads (and both leader + 2IC in `HIGH`/`SUPER` squads), or an intact HQ comms post. Dropping the RTO/leader physically degrades the squad (`LR` → `SR`, or `SR` → `NONE`).
- **Multi-Faction Isolation:** Distinct factions on the same side (e.g. `IND_L_F` Looters vs. `IND_G_F` FIA vs. `IND_C_F` Syndikat in `altis_briarwood_2.sqf`) do not share a unified radio net; Looters stay isolated, while allied irregulars only share slow, coarse word-of-mouth.

### Earned Event Wake-Ups (No Omniscience)
Every potential trigger must survive a physical **Observer → Comms** check before waking the Enemy Commander:
1. **First Visual Contact (engine `knowsAbout >= 2.0`):** Starts the faction's relay timer (`10–90s`), carrying the spotter's engine-perceived position + `errorMargin`. If the spotter dies first — or lacks a comms path — the Commander learns nothing.
2. **Suppressed / Spec-Ops Checkpoint Wipe:** Zero immediate wake-up. Check-in clocks live in the **World Model** (not the FSM) and initialize at a **random phase** within each site's faction interval from mission start regardless of FSM state — so a silent wipe surfaces as *"No response from Checkpoint X"* organically anywhere between almost immediately and one full interval later (unpredictable, and decoupled from `STAGING` transitions).
3. **Explosion / Destroyed Objective / Smoke:** Requires a **living enemy observer** within blast hearing range (~1.2–1.8 km, terrain-damped) OR clear terrain LOS within **2–3 km** (evaluated by on-demand SQF `terrainIntersectASL` from candidate observers' eye positions) — extended to **4–6 km** for live enemy **UAVs / helicopters**. That observer must still hold a valid comms link. Silent hacks or secluded blasts out of earshot/LOS produce zero wake-up.
4. **Zeus Director Note:** Wakes immediately (honoring the Zeus's timing/phrasing).

### Per-Site Human Psychology (Tracked in Python)
- **Jumpiness (`COMPLACENT` → `WARY` → `JUMPY` → `COMBAT_ALERT`):** Tightens check-in schedules (e.g. `LOW` guerrillas shifting from 15–20m to 3–5m only after a credible nearby scare) and shapes how aggressively Gemini interprets ambiguous cues.
- **Cohesion (`STEADY` → `SHAKEN` → `BROKEN`):** Driven by faction tier, casualty ratio, and squad leader survival — determining whether a battered squad holds stubbornly or pops smoke to consolidate.

---

## 5. State Machine & Dual-Hat Cognitive Loop

### Operational Posture FSM

```mermaid
stateDiagram-v2
    [*] --> STAGING
    [*] --> RESYNC: Restart mid-op
    RESYNC --> LIVING_WORLD: Inferred quiet
    RESYNC --> ACTIVE_CONTACT: Inferred contact
    RESYNC --> ENDGAME_CONTEST: Inferred endgame
    STAGING --> LIVING_WORLD: MCO_OP_Begin + leave base OR Eden/Zeus stealth casualty/blast in AO
    STAGING --> ACTIVE_CONTACT: Eden/Zeus mission, first confirmed contact

    LIVING_WORLD --> ALERT_INVESTIGATING: Earned cue (heard fire, missed check-in, distant blast/smoke)
    ALERT_INVESTIGATING --> LIVING_WORLD: Search timed out (heightened jumpiness)
    ALERT_INVESTIGATING --> ACTIVE_CONTACT: Confirmed visual + radio relay
    LIVING_WORLD --> ACTIVE_CONTACT: Direct ambush + radio relay

    ACTIVE_CONTACT --> REORGANIZE: Site <40% strength OR contact broken >3m
    REORGANIZE --> ACTIVE_CONTACT: Fresh confirmed contact
    REORGANIZE --> ALERT_INVESTIGATING: Searching for lost threat
    REORGANIZE --> ENDGAME_CONTEST: Final primary obj threatened OR >65% enemy lost
    ACTIVE_CONTACT --> ENDGAME_CONTEST: Final primary obj threatened OR >65% enemy lost

    ENDGAME_CONTEST --> CONCLUDED: Primary tasks complete
    CONCLUDED --> STAGING: MCO_OP_Cleanup / next op

    note right of LIVING_WORLD
        15-30m silent hikes are normal (noop).
        No forced-combat countdown timer.
    end note
```

*(Op start for Eden/Zeus missions without `MCO_OP_Begin`: the curator idles in `STAGING` until either the **first confirmed enemy contact with players** (`→ ACTIVE_CONTACT`) or the **first player-caused enemy casualty / blast inside the enemy AO** (`→ LIVING_WORLD`, starting check-in clocks without breaking stealth). Any restart enters through `RESYNC`, which infers the current posture from the fresh scan + `MCO_CURATOR_Meta` — see §2 Resilience.)*

*(Global interrupt from any state: **`ZEUS_YIELD`** pauses autonomous execution whenever a human Zeus edits objects/waypoints via `Curator*` EHs for a configurable grace window, or whenever paused from `curator.mcore.xyz`.)*

### Dual-Hat Separation & Request Cycle

```mermaid
sequenceDiagram
    participant Arma as Arma 3 Server (SQF + .so/.dll)
    participant Py as Python Sidecar (World Model + C2)
    participant Gem as Gemini API (hydrogen/neon high)
    participant UI as curator.mcore.xyz Dashboard

    Arma->>Py: Phased JSON slices (15s / 30s / 45s) + Event Ring-Buffer
    Py->>Py: Update World Model, Comms Graph, Physical Sensors, FSM
    Py->>UI: Stream live Ground Truth + Fog-of-War WebSocket delta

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

### Quiet "Slope Limiter" (Not a Mercy Valve)
- **Honest Firefights:** High ACE medical load (`ACE_isUnconscious`, `ace_medical_inCardiacArrest`, busy medic, 240s spectators) **never** pulls back or nerfs enemies actively winning a fight.
- **No-Dogpile Ceiling:** When ACE load hits `CRITICAL_CASUALTIES`, the Commander only receives a non-positional pacing flag that suppresses throwing *additional unengaged third-party reserves* onto a dying squad.
- **Action & Cooldown Hygiene:** Max 2 group maneuvers per 5 minutes, `>= 180s` per-group order cooldown (so LAMBS Danger's organic micro-tactics are never interrupted), and automatic counting of any mission-scripted QRF waves against the Curator's escalation cap.

### Model, Prompting & Cost Hygiene
- **Primary Model:** `gemini-4-hydrogen` with `thinking_level="high"` via `google-genai` Interactions API (single env knob to A/B test `gemini-4-neon` with `thinking_level="high"` later).
- **Stateless Rolling-Window Context:** Each call uses a cached static system prompt (doctrine, auto-discovered site graph, tool schema) + a compact ~900–1,300 token live digest (FSM state, distorted Fog-of-War intel, unlocked roster w/ cooldowns, last 6–8 actions/outcomes, active Zeus Note).
- **Idle-Skip:** Zero LLM calls burned during quiet marches with no earned enemy events. Expected spend sits well below the **\$5/op** ceiling even with `high` thinking (hard cap enforced on the API key itself), with a live token + USD counter on the dashboard.
- **Decision Latency & Staleness:** Target **≤ 20 s** snapshot → response for `hydrogen` `high`; every call's latency is recorded (p50/p95 per op on the dashboard) to judge whether `high` thinking is viable for in-combat decisions. Every prompt is built from a numbered **`snapshot_id`** (stamped with `CBA_missionTime`); every returned action carries it, and SQF re-checks its preconditions against live state before executing (rejecting with an audit reason if the snapshot is too old or the situation changed).

---

## 6. Closed Action Palette & MCo / Linux Guardrails

### Hat A — Enemy Operational Commander (7 Primitives)
1. **`noop(reason)`** — Default when existing units/LAMBS are performing well.
2. **`relay_radio_intel(from_group, to_group, reported_pos, delay_s)`** — Waits faction relay delay (cancelled if `from_group` dies or loses radio first), then invokes `_toGrp reveal [_target, _revealVal]` directly (scaled by faction tier — MCo caps LAMBS sharing to 60 m local shout with `lambs_main_maxRevealValue = 1`, so Curator handles longer-range `SR`/`LR` radio intel directly via `reveal` and also works if `lambs_main_radioDisabled = true`).
3. **`dispatch_investigate(group_id, target_pos, mode: scout_pair | cautious_probe)`** — Sends an unlocked mobile/vehicle group to inspect a missed check-in or acoustic bearing (`"AWARE"` / `"LIMITED"`).
4. **`task_maneuver_group(group_id, order: patrol_shift | creep_flank | hunt_area | cqb_clear | assault_pos | defend_garrison, pos, radius)`** — Calls `_grp = [_grp, true, true] call lambs_wp_fnc_taskReset` (`_softReset = true, _resetWaypoints = true` so the existing group handle, `mco_curator_gid`, and `MCO_OP_Groups` reference are preserved — live testing confirmed `_softReset = false` creates a new group and drops group variables!) + LAMBS WP task with `"AWARE"`/`"COMBAT"` and `MCO_OP_UnstickUnit`.
5. **`tactical_withdraw(group_id, fallback_pos, pop_smoke)`** — For `SHAKEN`/battered groups in `REORGANIZE`: deploys smoke toward the threat bearing and shifts to fallback `taskGarrison`.
6. **`fire_signal_flare(pos, color)`** — `MCO_OP_SpawnFlare`, only if an alive enemy group is within 350 m.
7. **`modulate_mortar(action: illum | smoke | suppress | pause, pos, rounds)`** — Only if a live mission mortar + spotter/LOS exists.

### Hat B — Living World Steward (3 Primitives — One-Way Civilian Immersion)
8. **`civ_react_area(center_pos, radius, mood: shelter_indoors | flee_away | resume_calm)`** — Moves nearby foot civilians to real building interiors (`MCO_OP_GetIndoorPositions`, Linux-safe `"AWARE"` + `"FULL"`, LAMBS disabled on civs) whenever combat/gunfire occurs in or near their village — even if civilians didn't directly see players — or flees WEST after a civilian kill. *(One-way: enemy AI does not react to civilian movement.)*
9. **`civ_divert_traffic(avoid_pos, radius)`** — Steers ambient `MCO_OP_SpawnCivTraffic` cars around active combat or has drivers stop, dismount, and take indoor cover.
10. **`spawn_ambient_world(kind: civ_vehicle | enemy_scout_pair | enemy_road_patrol, from_pos, to_pos)`** — Only while players are **isolated** (on a long, unpopulated detour `>1.2 km` from any mission AI) and **very rarely** (hard rarity budget, tunable; default ≤ 1 enemy spawn per ~45 min of isolation). A→B road/corridor presence spawned out of LOS (`>650 m` from players, `>400 m` from `mco_fobs`/`mco_rallyPoints`). Auto-despawns out of LOS if left `>2.5 km` behind untouched.
    - **Accepted, intentional Hat B → Hat A path:** Spawned enemies are normal units. If they spot players, that contact flows through the regular sensor/C2 chain (relay delays, radio hardware, observer survival) and can reveal player positions to the Enemy Commander. This is the **only** route by which Hat B's ground-truth view can influence Hat A, and it is kept acceptable purely by the isolation condition + rarity budget. Every such contact is tagged `origin: ambient_spawn` in the recording for review.

### Hard Server-Side Invariants (Enforced in SQF, Never Trusted to the LLM)
> [!IMPORTANT]
> Every incoming Curator action is validated by SQF before execution and silently rejected (with an audit reason sent to the dashboard) if any invariant fails.

- **Protected Groups:** Never commands `LOCKED` groups (pinned building guards, HVTs, sleepers, captives, static crews) or `SCRIPTED_QRF` groups while still in transit/insertion (only adopts them after dismount/arrival).
- **Server-Local Execution:** MCo runs no headless clients, so all AI is local to the server and every LAMBS WP / movement / unstick command and perception read executes directly there. *(If HCs are ever introduced, perception collection and orders must move to `groupOwner _grp`.)*
- **Snapshot Staleness:** Actions whose `snapshot_id` is older than a configurable age, or whose preconditions no longer hold (group dead/locked/already in contact, target area changed), are rejected with an audit reason.
- **Linux Dedicated Anti-Freeze (BI #T156969):** Never uses `"SAFE"` on foot patrols or civilians; strictly `"AWARE"` + `"LIMITED"`/`"FULL"` + `MCO_OP_UnstickUnit`.
- **MCo Doctrine Fidelity:** Never alters `mco_fnc_setAISkill`, never spawns `MCo_SupplyCrate_F`, never sends S2 UI blurbs, never auto-respawns spectators, and registers every spawned object/group in `MCO_OP_Objects` / `MCO_OP_Groups` + `MCO_OP_RegZeus` so human Zeus sees them and `call MCO_OP_Cleanup` cleans up cleanly.
- **Chunked & Throttled Execution:** All telemetry sweeps run through a single-slot frame budgeter (`< 0.5 ms`/frame ceiling). Heavy multi-entity actions (`civ_react_area` indoor queries, `spawn_ambient_world` `createUnit`/`createVehicle` calls) stagger **1–2 entities per frame** (`sleep 0.1` in scheduled `spawn`) so Arma never takes a sudden multi-unit spawn spike in one frame.
- **Health & Spawn Safety:** Requires `diag_fps >= 25`, total AI under cap, `MCO_OP_IsClearPos` / `MCO_OP_FindSafePos`, zero player `checkVisibility` (capped `<= 10` rays/frame), `>= 650 m` from every player, and `>= 400 m` from every `mco_fobs` / `mco_rallyPoints` dish.

---

## 7. Recording, Offline Replay & Evaluation

The `.jsonl` recording is a **re-playable input stream**, not just an after-action log. This is the core tuning loop: iterate on prompts, C2 timers, FSM thresholds and models without needing another ops night.

### Per-Op Recording (Everything, Mission-Time Stamped)
- **Raw inputs:** Static scan (incl. pairwise site SR ridge LOS and `MCO_CURATOR_Meta`), every telemetry slice, every ring-buffer event, and every on-demand `terrainIntersectASL` result (both dynamic moving-unit radio relays and batched explosion observer sweeps) exactly as received from the extension, each stamped with `CBA_missionTime`.
- **Derived state:** World model diffs, comms graph changes, relay timers started/cancelled, FSM transitions, jumpiness/cohesion changes.
- **Decisions:** Every Gemini prompt and response verbatim (model, thinking level, tokens, latency, `snapshot_id`), guardrail verdicts **including would-be rejections in Shadow mode**, and SQF execution/rejection audits.
- **Human signal:** Human Zeus actions (`CuratorObjectPlaced` / `CuratorObjectEdited` / `CuratorWaypointPlaced`), Director Notes, dashboard bookmarks and proposal ratings.
- **Discontinuities:** Restarts/resyncs and dropped-telemetry windows are marked explicitly.

### Offline Replay Harness (No Arma Required)
- A `replay.py` entry point feeds a recorded op's raw input stream through the **same** sidecar pipeline (world model → sensor/C2 → FSM → Gemini) in accelerated mission time, with deterministic seeds for all C2 randomness.
- **Identical-input A/B testing:** Compare `hydrogen` vs `neon`, prompt revisions, or C2/acoustic threshold changes on the **exact same op**, instead of on different nights with different players.
- **Regression set:** Keep a small library of recorded ops (e.g. `altis_briarwood_2`, `altis_skybreaker`) and diff decision streams whenever doctrine/prompt/threshold changes land.
- **Counterfactual history hygiene & per-decision scoring:** Because re-simulated Shadow proposals do not alter the recorded future slices, `replay.py` (and live Shadow mode) must never feed unexecuted Curator proposals back to Gemini as executed world facts — tag past proposals explicitly as `PROPOSED (not executed)` or include only *actually executed* actions (human Zeus moves / live op actions) in the rolling history so the model isn't confused by units that didn't move. In Assistant/Auto recordings, the originally executed Curator actions are part of the recorded world, so once a replayed model diverges, everything downstream is counterfactual — A/B comparisons therefore judge **each decision independently** (*"given this snapshot, which call was better?"*), not by how the op played out afterward.
- Replay output goes into the same dashboard (replay mode), so Ground Truth vs Fog-of-War views and proposal cards can be scrubbed along a timeline.

### Human Zeus as the Label Source
- In Shadow mode the human Zeus is running the op anyway, so their actions become the evaluation baseline. Each curator proposal is auto-matched against Zeus actions using a deliberately simple v1 time/space heuristic (same group OR target within ~250 m and ±90s) and tagged **`AGREED`** (Zeus did something similar), **`DIVERGED`** (Zeus did something different), or **`CURATOR_ONLY`** (Zeus did nothing); Zeus actions with no matching proposal are tagged **`ZEUS_ONLY`** (things the curator missed). Rely primarily on Bookmarks + 👍 / 👎 ratings rather than over-engineering fuzzy matching.
- **Bookmark button** on the dashboard ("something interesting happened here") plus a **👍 / 👎 per proposal**, live or post-op, to build a labelled dataset.
- **Per-op metrics:** agreement rate, `ZEUS_ONLY` misses, guardrail rejection counts by reason, decision latency p50/p95, calls and spend, and `noop` ratio.

## 8. Zeus Web Dashboard (`curator.mcore.xyz`)

A single lightweight Python-served web app (WebSocket push, works identically on `http://localhost:18770` during Windows `.dll` dev and `https://curator.mcore.xyz` on Linux ops day):

1. **Dark Topographic Vector Map (HTML Canvas — Works on Any Terrain):**
   - Rendered instantaneously from the pre-baked Island Atlas (`maps/<world>.json.gz`: 50 m elevation contours + exact coastline, tiered highway/paved/dirt road graph, town/village/hill labels, land-cover/landmark context; automatic tiled-scan fallback for uncached maps).
   - **Ground Truth Layer:** Players with ACE medical rings, `mco_fobs`/`mco_rallyPoints`, objectives/NAIs, civilians, and enemy groups colored by role.
   - **Fog-of-War Toggle:** Shows only what the Enemy Commander believes — distorted intel circles, acoustic hearing wedges, dashed radio links (`LR`/`SR`/shout, turning red when severed), missed check-in badges, and proposed/active maneuver arrows.
2. **Commander Feed & Zeus Controls:**
   - Mode toggle (`SHADOW` / `ASSISTANT` / `AUTO` / `PAUSED`) + live `ZEUS_YIELD` indicator.
   - Action cards displaying Gemini's rationale, the **exact distorted intel string** it saw vs. ground truth, guardrail verdict, `AGREED`/`DIVERGED` badge vs. human Zeus actions, **👍 / 👎 rating**, and **1-click Approve / Reject** in Assistant Mode.
   - **Bookmark button** to flag interesting moments for after-action review.
   - **Zeus Director Note Box:** Free-text operational steer for veteran or rookie Zeuses (*"Leave Alpha alone on the west ridge for 10m"* or *"Have Kore civilians duck inside"*).
3. **Squad ACE Strip & Ops Telemetry Footer:**
   - Per-player ACE health/bleed/cardiac-arrest/spectator status + medic availability.
   - Live `diag_fps`, AI count, sidecar/Gemini health, decision latency (p50/p95), model selector (`hydrogen` / `neon`), token + estimated USD spend, and **Replay mode** (timeline scrubbing over a recorded or re-simulated op).

---

## 9. Phased Implementation Roadmap

1. **Milestone 0 — Live Verification (`DONE` on `ozan-pc`, Altis, Arma 3 v2.22):**
   - Verified ACE3 public sync (`ACE_isUnconscious`, `ace_medical_inCardiacArrest`, `ace_medical_woundBleeding`, `ace_medical_isLimping` immediate; `ace_medical_openWounds` is a `HashMap`; vitals sync every 10–19s; `cardiacArrestTimeLeft` is local-only).
   - Verified LAMBS live API (`lambs_main_currentTactic` / `lambs_main_currentTask`; `lambs_main_fnc_doShareInformation` was blocked when `lambs_main_radioDisabled = true` → use direct `reveal`, still used for `SR`/`LR` relays after MCo later enabled 60 m LAMBS local shout; `taskReset` requires `_resetWaypoints = true`).
   - Verified AI TFAR reality (0 standard infantry equip `tf_hasLRradio` packs; technicals report `TFAR_fnc_hasVehicleRadio = true` → hardware-first + role/tier fallback).
   - Verified 8-element `targetKnowledge` (`lastSeen` matches `CBA_missionTime`), native `toJSON` (`0.026 ms` vs `0.980 ms` CBA), and `diag_codePerformance` at 10p / 20-group / 80-AI scale (`Slice A 0.114 ms`, `Slice B 5-grp 0.131 ms`, `Slice C 0.080 ms`, `terrainIntersectASL 30obs 0.051 ms`, `nearRoads 500 0.168 ms` vs `nearRoads 2500 233 ms`). *(Optional remaining micro-check: confirm `CBA_missionTime` resets to `0` across an MP restart.)*
2. **Milestone 1 — Altis Atlas + Windows `.dll` + Shadow Mode Glass-Box (`DONE` — `Arma3Server/curator/`):**
   - Built `tools/extract_atlas.py` and pre-baked `maps/altis.json.gz` (320 KB) + `data/modpack.json` (116 KB).
   - Built dual-target C++17 extension (`mco_curator_x64.so` verified Debian Bookworm `GLIBC_2.34`/`GLIBCXX_3.4.29` + `build_windows.bat` for `.dll`) + `@mco_curator` PBO via `tools/pack_pbo.py`.
   - Built Python sidecar (`atlas.py`, `world_model.py`, `c2_engine.py`, `fsm.py`, `gemini_client.py`, `recorder.py`, `replay.py`, `server.py`) + Dark Tactical Web Dashboard on `localhost:18770`.
3. **Milestone 2 — Action Executor + Linux Auto-Build + `curator.mcore.xyz` (`DONE` — ready for Windows & Linux live testing):**
   - Implemented all 10 closed SQF actions (`fn_executeAction.sqf`) + `snapshot_id` staleness gate + `LOCKED`/in-transit `SCRIPTED_QRF` protection + `mco_curator_origin` tagging + live-verified all 15 action & guardrail cases on Altis (`0` `.rpt` errors).
   - Wired SQF `action_audit` feedback badges in sidecar + dashboard and verified full Assistant Mode approval → C++ `poll` → SQF audit round-trip.
   - Added multi-stage [curator/Dockerfile](file:///home/ozan/Documents/shared/mco/Arma3Server/curator/Dockerfile), parallel `@mco_curator` build/staging in [bootstrap.py](file:///home/ozan/Documents/shared/mco/Arma3Server/bootstrap.py), and `curator` + `cloudflared` tunnel services in [docker-compose.yml](file:///home/ozan/Documents/shared/mco/Arma3Server/docker-compose.yml) for `curator.mcore.xyz`.
4. **Milestone 3 — Tuning & Autonomous Curator (Stage 3):**
   - Re-simulate recorded ops through `replay.py` to calibrate C2/acoustic/ambient thresholds and the Hat B rarity budget (and A/B `gemini-4-neon` `high` on identical inputs if desired), then graduate to hands-free autonomous ops night runs once agreement/rating metrics look right.

---

## 10. Future Ideas & Backlog

Tracked ideas for later iterations (explicitly deferred until core live tests and tuning stabilize):
- **Automatic Close-Range Face-to-Face Shout Handoff (resolved at `<= 60 m` by MCo `cba_settings.sqf`):** MCo subsequently enabled LAMBS face-to-face sharing (`lambs_main_radioDisabled = false`, all share/radio ranges `= 60`), which wakes adjacent infantry and buttoned-up vehicles within 60 m directly in-engine. Revisit a Curator-side deterministic handoff only if we ever want close-range handoffs beyond 60 m or above `lambs_main_maxRevealValue = 1`.
- **Additional Island Atlases:** Run `tools/extract_atlas.py` to pre-bake `maps/malden.json.gz`, `maps/tanoa.json.gz`, and other rotation terrains as ops expand beyond Altis.
- **Historical Charts & Multi-Op Telemetry:** Add lightweight timeline sparklines/charts (pacing, FPS, token cost, casualty curve) to `curator.mcore.xyz` once the core map & proposal workflow is battle-tested.
