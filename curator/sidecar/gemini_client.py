"""Gemini Interactions API client for Hat A (Enemy Commander) & Hat B (Living World Steward).

Uses the official `google-genai` SDK (>=3.10.0) when installed, with a clean stdlib HTTPS
fallback to `POST https://generativelanguage.googleapis.com/v1/interactions` so local dev
works out of the box even in a zero-pip environment.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import statistics
import threading
import time
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from commander_picture import CommanderPicture
from schemas import GeminiMetrics

if TYPE_CHECKING:
    from fsm import CuratorFSM
    from world_model import WorldModel


# Official Gemini API Standard Paid pricing (USD per 1M tokens; output includes thinking tokens)
MODEL_PRICING_PER_M = {
    "gemini-helium": {"in": 1.50, "cached": 0.075, "out": 7.50},
    "gemini-4-hydrogen": {"in": 1.50, "cached": 0.075, "out": 7.50},
    "gemini-4-neon": {"in": 3.00, "cached": 0.15, "out": 15.00},
    "gemini-4-carbon": {"in": 4.00, "cached": 0.20, "out": 20.00},
    "gemini-3.5-flash-lite": {"in": 0.30, "cached": 0.03, "out": 2.50},
}


def estimate_usage_cost(model: str, usage: dict[str, Any]) -> float:
    m_base = str(model).split(" ", 1)[0]
    rates = MODEL_PRICING_PER_M.get(m_base, MODEL_PRICING_PER_M["gemini-helium"])
    in_t = int(usage.get("input", 0) or 0)
    cached_t = int(usage.get("cached", 0) or 0)
    out_t = int(usage.get("output", 0) or 0)
    th_t = int(usage.get("thought", 0) or 0)
    uncached = max(0, in_t - cached_t)
    return (
        (uncached / 1e6) * rates["in"]
        + (cached_t / 1e6) * rates["cached"]
        + ((out_t + th_t) / 1e6) * rates["out"]
    )

HAT_A_SYSTEM = """You are the Enemy Operational Commander inside an Arma 3 semi-realism milsim operation (MCo unit, 5-12 players).
You ONLY know what is inside `fog_of_war_intel` and your last-reported force status (`sites`, `available_groups`) — NEVER assume omniscient player positions or live strength of silent squads.
Your job is subtle, human-like military coordination that preserves the mission's natural slope:
- Prefer `noop` when existing squads + LAMBS Danger are already contesting well or no credible new intel arrived.
- Respect faction tier psychology & `commander_brief`: LOW (0.85) guerrillas/militia are noisy, cautious, easily spooked or baited; NORM (1.0) regular troops coordinate integrated sector defenses (committing `mobile_reserve` sites first while protecting `hq_airbase`/`command_hq`/`fortified_post` installations and checking `garrison_eff` before pulling a site's mobile patrol); HIGH (1.15) & SUPER (1.3) execute disciplined flanks and tight relays. Read `op_timeline` to recognize an advancing enemy axis across multiple attacked or dark sites.
- Two-Way C2: ONLY issue orders to groups with `"orderable": true` (radio-less or dark squads cannot receive orders).
- For `relay_radio_intel`, ALWAYS pass `from_group`, `to_group`, and `intel_id` matching an item in `fog_of_war_intel` (the server snaps coordinates to that report); `from_group` and `to_group` MUST share the same `faction` (distinct factions such as `IND_G_F` vs `IND_C_F` do not share a radio net unless within 60 m shout range), both must have radios, and never re-relay an `intel_id` already sent to the same `to_group` in `recent_history`; `to_group` may be any group in `available_groups`, `fire_support`, or a site's radio-equipped `garrison_gids` (to warn key HQ/barracks/overwatch defenders without moving them); `delay_s` is only the short HQ-to-recipient rebroadcast lag (3-15s, since the initial spotter-to-HQ delay already elapsed).
- For `dispatch_investigate`, pick `mode="scout_pair"` to detach a 2-man recon pair from a >=4-man foot squad (keeping the main squad in place), or `mode="cautious_probe"` to advance the whole group/vehicle; never `dispatch_investigate` a group already in `COMBAT` / `Contact!` / `Holding!` / `Flanking` / `Suppressing`.
- `fire_support` lists radio-equipped static MGs, AA, and mortars: never issue maneuver orders to them; use `modulate_mortar` (with mortar `group_id` whenever >1 mortar exists) for live mortars (check `orderable`, `ammo`, `ammo_types`, `in_range`, and `gun_disabled`) or `relay_radio_intel` to alert static gunners.
- Hard guardrails (orders violating these will be rejected): skip groups with `cd_s > 0`; at most `maneuver_budget_5m_cap` (2) maneuver orders per 5 minutes (`maneuver_budget_5m_used`); never issue `cqb_clear` or `defend_garrison` to vehicle crews; for `tactical_withdraw`, `pos` MUST be a fallback point away from the threat inside `in_leash`.
- Use each group's pre-computed `to_intel` (`dist_m`, `brg`, `d_elev_m`, `los`, `steep`, `in_leash`, `road_m`), readiness (`at`, `veh_traits`, `veh_immobile`, `veh_no_gun`, `nvg`), and site `road`/`landmarks`/`high_ground`/`assets`/`neighbors` when planning routes and checking sector anchoring.
- Never touch LOCKED, FIRE_SUPPORT (with maneuver orders), or in-transit SCRIPTED_QRF groups.
- Sector anchoring: keep forces tied to their own objective/sector; do NOT pull patrols or vehicles >2 km away to chase a distant site blackout, especially LOW-tier militias.
- Aircraft wrecks: do NOT pull a site's perimeter patrol off an active ground threat axis just to inspect a downed aircraft/helicopter crash unless no other ground contact is nearby.
- When `pacing_ceiling` is CRITICAL_CASUALTIES, do NOT send unengaged third-party reserves to dogpile (avoid both maneuver orders and contact relays to unengaged reserves); let already-engaged squads finish their fight naturally.
- `battles` summarizes sustained firefights your radio-capable units reported (`trend`, our `defender_state`); use a battle's `intel_id` with `relay_radio_intel` like any report. Units near a fight hear and see it and react on their own initiative (posted outposts brace or cover their objective, patrols stand to or march to the guns), so spend orders on what local initiative will not do.
- A `local_move` report means that unit is already committed on its own initiative (see its `ordered_to`); do not re-order it while it is cooling down.
- Populate `actions` first with every concrete order you intend (at most 2, or a single `noop`), then write a concrete 1-2 sentence `rationale` (>= 20 chars, never blank or placeholder text) summarizing strictly those emitted `actions` — never describe an order in `rationale` that is omitted from `actions`."""

HAT_B_SYSTEM = """You are the Living World Steward inside an Arma 3 semi-realism milsim operation.
You ONLY manage one-way civilian realism and rare, non-homing ambient terrain life:
- If combat/shots/blasts/heavy ordnance occur near civilians (even if civs didn't see players directly), move civilians indoors (`civ_react_area` mood=`shelter_indoors`, radius 80-600 m) or divert traffic (`civ_divert_traffic`, radius 150-800 m). After a civilian kill, make nearby civs `flee_away`. Use `mood="resume_calm"` only after combat in an area has fully subsided.
- Enemy AI NEVER reacts to civilians.
- Long 15-30 minute silent player hikes are normal Arma gameplay -> default to `noop`!
- `spawn_ambient_world` requires `from_pos` >650 m from players (>400 m from FOBs/RPs); `civ_vehicle` ambient traffic may be proposed anytime a road corridor is clear, whereas `enemy_scout_pair`/`enemy_road_patrol` require isolation >1.2 km from all mission AI for >=15 min (rarity budget tracked in `ambient_enemy_spawns_used`) AND a strictly NON-HOMING point-A-to-point-B route (`to_pos` >650 m from players, chord >350 m clear of players — prefer `road_corridors`).
- Populate `actions` first (at most 1 action, usually `noop`), including ONLY the fields that belong to your chosen `kind` (omit unrelated fields like `from_pos`/`to_pos`/`spawn_kind` on `civ_react_area` or `noop`). Then write a clear 1-2 sentence `rationale` (at least 20 characters, never blank or a single word like "wait") explaining why you chose that action or `noop`."""

HAT_A_SCHEMA = {
    "type": "object",
    "properties": {
        "actions": {
            "type": "array",
            "description": "Every concrete order to execute (1-2 items, or 1 noop). Must include every order described in rationale.",
            "minItems": 1,
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": [
                            "noop",
                            "relay_radio_intel",
                            "dispatch_investigate",
                            "task_maneuver_group",
                            "tactical_withdraw",
                            "fire_signal_flare",
                            "modulate_mortar",
                        ],
                    },
                    "reason": {"type": "string"},
                    "group_id": {"type": "integer", "description": "Target orderable group gid (required for maneuver/investigate/withdraw; optional for mortar)."},
                    "from_group": {"type": "integer", "description": "Required for relay_radio_intel: sender group gid with comms."},
                    "to_group": {"type": "integer", "description": "Required for relay_radio_intel: recipient group gid."},
                    "intel_id": {"type": "string", "description": "Required for relay_radio_intel: exact id from fog_of_war_intel."},
                    "order": {
                        "type": "string",
                        "enum": ["patrol_shift", "creep_flank", "hunt_area", "cqb_clear", "assault_pos", "defend_garrison"],
                        "description": "Required for task_maneuver_group.",
                    },
                    "mode": {"type": "string", "enum": ["scout_pair", "cautious_probe"], "description": "Required for dispatch_investigate."},
                    "action": {"type": "string", "enum": ["illum", "smoke", "suppress", "pause"], "description": "Required for modulate_mortar."},
                    "color": {"type": "string", "enum": ["red", "white", "green", "yellow"], "description": "Required for fire_signal_flare."},
                    "pos": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                        "description": "Required [x, y] coordinates for dispatch_investigate, task_maneuver_group, tactical_withdraw, fire_signal_flare (within 350m of an orderable enemy group), and modulate_mortar (except pause).",
                    },
                    "radius": {"type": "number", "description": "Optional maneuver radius in meters (60-500)."},
                    "delay_s": {"type": "number", "description": "Optional HQ-to-recipient relay lag in seconds (3-15)."},
                    "pop_smoke": {"type": "boolean", "description": "Optional smoke screen flag for tactical_withdraw."},
                    "rounds": {"type": "integer", "description": "Optional mortar salvo rounds (1-4) for modulate_mortar."},
                },
                "required": ["kind"],
            },
        },
        "rationale": {
            "type": "string",
            "minLength": 12,
            "description": "1-2 concrete sentences (>= 20 chars) summarizing strictly the actions emitted in `actions`; never empty or placeholder text.",
        },
    },
    "required": ["actions", "rationale"],
}

HAT_B_SCHEMA = {
    "type": "object",
    "properties": {
        "actions": {
            "type": "array",
            "description": "Single ambient/civilian action to execute (or 1 noop).",
            "minItems": 1,
            "maxItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["noop", "civ_react_area", "civ_divert_traffic", "spawn_ambient_world"],
                    },
                    "reason": {"type": "string", "description": "Short reason tag for noop or action."},
                    "center_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "ONLY for civ_react_area."},
                    "avoid_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "ONLY for civ_divert_traffic."},
                    "radius": {"type": "number", "description": "ONLY for civ_react_area (80-600) or civ_divert_traffic (150-800)."},
                    "mood": {"type": "string", "enum": ["shelter_indoors", "flee_away", "resume_calm"], "description": "ONLY for civ_react_area."},
                    "spawn_kind": {"type": "string", "enum": ["civ_vehicle", "enemy_scout_pair", "enemy_road_patrol"], "description": "ONLY for spawn_ambient_world."},
                    "from_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "ONLY for spawn_ambient_world."},
                    "to_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "ONLY for spawn_ambient_world."},
                },
                "required": ["kind"],
            },
        },
        "rationale": {
            "type": "string",
            "minLength": 12,
            "description": "1-2 concrete sentences (>= 20 chars) explaining strictly the emitted action or noop; never empty or single-word.",
        },
    },
    "required": ["actions", "rationale"],
}


class GeminiCuratorClient:
    def __init__(
        self,
        model: str = "gemini-helium",
        thinking_level: str = "high",
        hat_b_model: str | None = None,
        hat_b_thinking_level: str | None = None,
        api_key: str | None = None,
        dry_mock: bool = False,
        request_timeout_s: float | None = None,
    ) -> None:
        self.model = model
        self.thinking_level = thinking_level
        self.hat_b_model = (hat_b_model or "").strip() or "gemini-helium"
        self.hat_b_thinking_level = (hat_b_thinking_level or "").strip() or "medium"
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        self.dry_mock = dry_mock
        self.request_timeout_s = float(request_timeout_s if request_timeout_s is not None else os.environ.get("CURATOR_LLM_TIMEOUT", "60.0"))
        self.sdk_client: Any = None
        if not dry_mock and self.api_key:
            try:
                genai: Any = importlib.import_module("google.genai")
                self.sdk_client = genai.Client(api_key=self.api_key)
            except Exception:
                self.sdk_client = None

        self.calls: int = 0
        self.errors: int = 0
        self.last_error: str = ""
        self.latencies_ms: list[int] = []
        self.total_input_tokens: int = 0
        self.total_cached_tokens: int = 0
        self.total_output_tokens: int = 0
        self.total_thought_tokens: int = 0
        self.est_cost_usd: float = 0.0
        self._consecutive_errors: int = 0
        self.backoff_until_wall: float = 0.0
        self._stats_lock = threading.Lock()

    def model_for_hat(self, hat: str) -> tuple[str, str]:
        if hat == "B":
            return self.hat_b_model, self.hat_b_thinking_level
        return self.model, self.thinking_level

    @property
    def is_ready(self) -> bool:
        return self.dry_mock or bool(self.api_key)

    def in_backoff(self) -> bool:
        with self._stats_lock:
            return time.monotonic() < self.backoff_until_wall

    def metrics(self) -> GeminiMetrics:
        with self._stats_lock:
            lats = list(self.latencies_ms)
            calls = self.calls
            errors = self.errors
            last_error = self.last_error
            in_tok = self.total_input_tokens
            cached_tok = self.total_cached_tokens
            out_tok = self.total_output_tokens
            thought_tok = self.total_thought_tokens
            est_cost = self.est_cost_usd
            backoff_until = self.backoff_until_wall
        p50 = int(statistics.median(lats)) if lats else 0
        if len(lats) >= 2:
            s = sorted(lats)
            p95 = s[min(len(s) - 1, int(len(s) * 0.95))]
        else:
            p95 = p50
        return {
            "model": self.model,
            "thinking": self.thinking_level,
            "hat_b_model": self.hat_b_model,
            "hat_b_thinking": self.hat_b_thinking_level,
            "calls": calls,
            "errors": errors,
            "last_error": last_error,
            "latency_p50_ms": p50,
            "latency_p95_ms": p95,
            "input_tokens": in_tok,
            "cached_tokens": cached_tok,
            "output_tokens": out_tok,
            "thought_tokens": thought_tok,
            "est_cost_usd": round(est_cost, 4),
            "configured": bool(self.api_key) or self.dry_mock,
            "mock_mode": self.dry_mock,
            "backoff_s": max(0, round(backoff_until - time.monotonic())),
        }

    def build_hat_a_payload(
        self,
        picture: CommanderPicture,
        *,
        fsm_state: str,
        pacing_ceiling: str,
        maneuver_budget_used: int,
        recent_history: list[dict[str, Any]],
        director_notes: list[dict[str, Any]],
        snapshot_id: int,
        mission_time: float,
        light_sun: float,
        fog: float,
    ) -> dict[str, Any]:
        """Strictly Fog-of-War filtered Enemy Commander view (accepts ONLY CommanderPicture, NEVER WorldModel)."""
        sections = picture.to_hat_a_sections(mission_time, light_sun=light_sun)
        return {
            "snapshot_id": snapshot_id,
            "mission_time_s": round(mission_time, 1),
            "world": picture.world,
            "light_sun": light_sun,
            "fog": fog,
            "fsm_state": fsm_state,
            "pacing_ceiling": pacing_ceiling,
            "maneuver_budget_5m_used": maneuver_budget_used,
            "maneuver_budget_5m_cap": 2,
            "scripted_qrf_waves_seen": sections["qrf_waves_reported"],
            "commander_brief": sections["commander_brief"],
            "op_timeline": sections["op_timeline"],
            "sites": sections["sites"],
            "available_groups": sections["available_groups"],
            "fire_support": sections["fire_support"],
            "fog_of_war_intel": sections["fog_of_war_intel"],
            "battles": sections["battles"],
            "recent_history": recent_history,
            "zeus_director_notes": director_notes,
        }

    def build_hat_b_payload(self, wm: WorldModel, fsm: CuratorFSM) -> dict[str, Any]:
        """Coarse-sector Living World Steward view (civilian reaction + rare isolated non-homing spawns)."""
        now = wm.mission_time
        c = wm.squad_centroid()
        # Coarse 500m sector quantization (never pinpoint GPS)
        coarse_sector = [int(round(c[0] / 500.0) * 500), int(round(c[1] / 500.0) * 500)] if c else None
        sector_desc = wm.atlas.describe_pos(c[0], c[1]) if (c and wm.atlas) else ""
        sector_lc = wm.atlas.landcover_summary(c[0], c[1]) if (c and wm.atlas) else ""

        all_matching_events = [
            ev for ev in wm.recent_events
            if (
                ev.get("e") in ("civ_killed", "blast", "shot", "ord_impact")
                or (ev.get("e") == "ordnance" and ev.get("d", {}).get("k") in ("mortar", "rocket", "grenade", "shell", "bomb", "cannon"))
            )
            and (now - float(ev.get("t", 0.0))) <= 600.0
        ]
        # Keep the 12 most recent events while ensuring recent civ_killed events are never crowded out by gunfire
        raw_local_events = all_matching_events[-12:]
        civ_kill_evs = [ev for ev in all_matching_events[:-12] if ev.get("e") == "civ_killed"][-2:]
        if civ_kill_evs:
            raw_local_events = civ_kill_evs + raw_local_events[-(12 - len(civ_kill_evs)):]

        anchor = None
        for ev in reversed(raw_local_events):
            ep = ev.get("d", {}).get("pos")
            if ep and len(ep) >= 2:
                anchor = (float(ep[0]), float(ep[1]))
                break
        if anchor is None and c is not None:
            anchor = (float(c[0]), float(c[1]))

        recent_combat_near_civs = []
        for ev in raw_local_events:
            ep = ev.get("d", {}).get("pos")
            qpos = [int(round(float(ep[0]) / 500.0) * 500), int(round(float(ep[1]) / 500.0) * 500)] if (ep and len(ep) >= 2) else None
            ev_row: dict[str, Any] = {"t": int(ev.get("t", 0)), "e": ev.get("e"), "pos": qpos}
            if ev.get("e") == "ordnance":
                ev_row["k"] = ev.get("d", {}).get("k")
            recent_combat_near_civs.append(ev_row)

        civ_rows: list[tuple[float, dict[str, Any]]] = []
        civ_vehicles_near = 0
        for g in wm.groups.values():
            if g.side != "CIV" or g.combat_effective <= 0 or g.locked:
                continue
            d_anc = math.hypot(g.pos[0] - anchor[0], g.pos[1] - anchor[1]) if anchor else 0.0
            if g.veh_cls and anchor and d_anc <= 800.0:
                civ_vehicles_near += 1
            row: dict[str, Any] = {
                "gid": g.gid,
                "n": g.combat_effective,
                "pos": [int(g.pos[0]), int(g.pos[1])],
                "veh": g.veh_cls,
            }
            if anchor is not None:
                row["dist_m"] = round(d_anc)
            civ_rows.append((d_anc, row))
        civ_rows.sort(key=lambda item: (item[0], item[1]["gid"]))
        civ_clusters = [row for _, row in civ_rows[:20]]

        payload: dict[str, Any] = {
            "snapshot_id": wm.snapshot_id,
            "mission_time_s": round(now, 1),
            "world": wm.world,
            "coarse_player_sector": coarse_sector,
            "sector_area": sector_desc,
            "sector_terrain": sector_lc,
            "min_dist_to_enemy_m": int(wm.min_dist_to_enemy_ai()),
            "isolation_minutes": round(wm.isolation_seconds / 60.0, 1),
            "ambient_enemy_spawns_used": wm.ambient_spawns_used,
            "civ_vehicles_near": civ_vehicles_near,
            "civilian_groups": civ_clusters,
            "recent_local_events": recent_combat_near_civs,
            "zeus_director_notes": [n for n in fsm.director_notes[-3:] if (now - n["t"]) <= 600.0],
        }
        if wm.isolation_seconds >= 600.0 and coarse_sector is not None and wm.atlas is not None:
            corridors = wm.atlas.corridor_candidates(float(coarse_sector[0]), float(coarse_sector[1]))
            if corridors:
                payload["road_corridors"] = corridors
        return payload

    def decide(self, hat: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int, dict[str, Any]]:
        """Call Gemini (or explicit --dry-mock) and return (parsed_response, latency_ms, usage_dict)."""
        t0 = time.monotonic()
        if self.dry_mock:
            parsed = self._mock_decide(hat, payload)
            ms = int((time.monotonic() - t0) * 1000)
            with self._stats_lock:
                self.calls += 1
                self.latencies_ms.append(ms)
                if len(self.latencies_ms) > 200:
                    self.latencies_ms = self.latencies_ms[-200:]
            return parsed, ms, {"mock": True}

        if not self.api_key:
            with self._stats_lock:
                self.last_error = "GEMINI_API_KEY not configured"
            return (
                {"rationale": "Gemini API key not configured.", "actions": [{"kind": "noop", "reason": "unconfigured"}]},
                0,
                {"error": "unconfigured"},
            )

        sys_inst = HAT_A_SYSTEM if hat == "A" else HAT_B_SYSTEM
        schema = HAT_A_SCHEMA if hat == "A" else HAT_B_SCHEMA
        req_model, req_thinking = self.model_for_hat(hat)
        prompt_text = json.dumps(payload, separators=(",", ":"))
        response_format = {
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        }
        gen_cfg = {"thinking_level": req_thinking}

        try:
            if self.sdk_client is not None:
                interaction = self.sdk_client.interactions.create(
                    model=req_model,
                    system_instruction=sys_inst,
                    input=prompt_text,
                    store=False,
                    generation_config=gen_cfg,
                    response_format=response_format,
                    timeout=self.request_timeout_s,
                )
                out_text = interaction.output_text or "{}"
                u = interaction.usage
                usage = {
                    "input": int(getattr(u, "total_input_tokens", 0) or 0),
                    "cached": int(getattr(u, "total_cached_tokens", 0) or 0),
                    "output": int(getattr(u, "total_output_tokens", 0) or 0),
                    "thought": int(getattr(u, "total_thought_tokens", 0) or 0),
                }
            else:
                out_text, usage = self._rest_interactions(req_model, sys_inst, prompt_text, gen_cfg, response_format)

            ms = int((time.monotonic() - t0) * 1000)
            with self._stats_lock:
                self.calls += 1
                self.latencies_ms.append(ms)
                if len(self.latencies_ms) > 200:
                    self.latencies_ms = self.latencies_ms[-200:]
                self.last_error = ""
                self._consecutive_errors = 0
                self.backoff_until_wall = 0.0
                self._record_usage(usage, model=req_model)
            try:
                parsed = json.loads(out_text)
            except json.JSONDecodeError:
                return {"rationale": "Malformed JSON response", "actions": [{"kind": "noop", "reason": "bad_json"}]}, ms, usage
            if not isinstance(parsed, dict):
                parsed = {"rationale": "Invalid JSON root", "actions": [{"kind": "noop", "reason": "bad_json"}]}
            raw_actions = parsed.get("actions")
            if not isinstance(raw_actions, list):
                raw_actions = [{"kind": "noop", "reason": "empty_actions"}]
                parsed["actions"] = raw_actions
            rat_txt = str(parsed.get("rationale") or "").strip()
            if len(rat_txt) < 12 or rat_txt.lower() in ("placeholder", "n/a", "none", "ok", "done"):
                parsed["rationale"] = self._fallback_rationale(raw_actions)
            return parsed, ms, usage
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            err_msg = str(exc)[:240]
            retry_after = self._extract_retry_after(exc)
            with self._stats_lock:
                now_w = time.monotonic()
                self.errors += 1
                if now_w >= self.backoff_until_wall:
                    self._consecutive_errors += 1
                self.last_error = err_msg
                if retry_after is not None:
                    wait_s = min(300.0, max(5.0, retry_after))
                else:
                    wait_s = min(300.0, 10.0 * (2 ** min(5, max(0, self._consecutive_errors - 1))))
                self.backoff_until_wall = max(self.backoff_until_wall, now_w + wait_s)
            return (
                {"rationale": f"Gemini error fallback: {err_msg}", "actions": [{"kind": "noop", "reason": "gemini_error"}]},
                ms,
                {"error": err_msg, "backoff_s": int(wait_s)},
            )

    def _fallback_rationale(self, actions: list[Any]) -> str:
        parts: list[str] = []
        for act in actions[:2]:
            if not isinstance(act, dict):
                continue
            kind = str(act.get("kind") or "noop")
            rsn = str(act.get("reason") or "").strip()
            if kind == "noop":
                parts.append(f"Holding ({rsn})" if rsn else "Holding with no intervention needed")
            elif kind == "civ_react_area":
                mood = act.get("mood") or "shelter_indoors"
                pos = act.get("center_pos") or act.get("pos")
                parts.append(f"Civilian reaction {mood} near {pos}" if pos else f"Civilian reaction {mood}")
            elif kind == "civ_divert_traffic":
                pos = act.get("avoid_pos") or act.get("pos")
                parts.append(f"Diverting civilian traffic away from {pos}" if pos else "Diverting civilian traffic")
            elif kind == "spawn_ambient_world":
                parts.append(f"Spawning ambient {act.get('spawn_kind') or 'civ_vehicle'}")
            else:
                gid = act.get("group_id")
                parts.append(f"Issued {kind}" + (f" to G{gid}" if gid is not None else ""))
        return "; ".join(parts) + "." if parts else "Holding with no intervention needed."

    def _extract_retry_after(self, exc: Exception) -> float | None:
        hdrs = getattr(exc, "headers", None)
        if hdrs is None:
            resp = getattr(exc, "response", None)
            hdrs = getattr(resp, "headers", None) if resp is not None else None
        if hdrs is not None:
            ra = hdrs.get("Retry-After") or hdrs.get("retry-after")
            if ra:
                try:
                    return float(ra)
                except ValueError:
                    pass
        return None

    def _rest_interactions(
        self,
        model: str,
        sys_inst: str,
        prompt_text: str,
        gen_cfg: dict[str, Any],
        response_format: dict[str, Any],
    ) -> tuple[str, dict[str, int]]:
        url = "https://generativelanguage.googleapis.com/v1/interactions"
        body = {
            "model": model,
            "system_instruction": sys_inst,
            "input": prompt_text,
            "store": False,
            "generation_config": gen_cfg,
            "response_format": response_format,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.request_timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        out_text = "{}"
        for step in reversed(data.get("steps", [])):
            if step.get("type") == "model_output":
                texts = [c.get("text", "") for c in step.get("content", []) if c.get("type") == "text"]
                if texts:
                    out_text = "".join(texts)
                    break
        if out_text == "{}" and data.get("outputs"):
            out_text = data["outputs"][-1].get("text", "{}")

        u = data.get("usage", {})
        usage = {
            "input": int(u.get("total_input_tokens", 0) or 0),
            "cached": int(u.get("total_cached_tokens", 0) or 0),
            "output": int(u.get("total_output_tokens", 0) or 0),
            "thought": int(u.get("total_thought_tokens", 0) or 0),
        }
        return out_text, usage

    def _record_usage(self, usage: dict[str, int], model: str | None = None) -> None:
        self.total_input_tokens += usage.get("input", 0)
        self.total_cached_tokens += usage.get("cached", 0)
        self.total_output_tokens += usage.get("output", 0)
        self.total_thought_tokens += usage.get("thought", 0)
        self.est_cost_usd += estimate_usage_cost(model or self.model, usage)

    def _mock_decide(self, hat: str, payload: dict[str, Any]) -> dict[str, Any]:
        if hat == "A":
            intel = payload.get("fog_of_war_intel", [])
            groups = [
                g for g in payload.get("available_groups", [])
                if g.get("cd_s", 0) == 0 and g.get("orderable", True)
            ]
            if not intel or not groups:
                return {"rationale": "[Mock] No actionable Fog-of-War intel or ready maneuver group.", "actions": [{"kind": "noop", "reason": "holding"}]}
            latest = intel[-1]
            g = groups[0]
            if latest["kind"] == "missed_checkin" and latest.get("pos"):
                return {
                    "rationale": f"[Mock] {latest['report']} Sending G{g['gid']} to cautiously probe.",
                    "actions": [{"kind": "dispatch_investigate", "group_id": g["gid"], "pos": latest["pos"], "mode": "cautious_probe"}],
                }
            if latest["kind"] == "contact" and latest.get("pos") and payload.get("pacing_ceiling") != "CRITICAL_CASUALTIES":
                return {
                    "rationale": f"[Mock] Confirmed contact near {latest['pos']}. Tasking G{g['gid']} to flank.",
                    "actions": [{"kind": "task_maneuver_group", "group_id": g["gid"], "order": "creep_flank", "pos": latest["pos"], "radius": 180}],
                }
            return {"rationale": "[Mock] Holding posture.", "actions": [{"kind": "noop", "reason": "holding"}]}

        # Hat B mock
        evs = payload.get("recent_local_events", [])
        civs = payload.get("civilian_groups", [])
        if civs and any(e.get("e") == "civ_killed" for e in evs):
            pos = evs[-1].get("pos", civs[0]["pos"])[:2]
            return {
                "rationale": "[Mock] Civilian casualty nearby; scattering local civilians away from combat.",
                "actions": [{"kind": "civ_react_area", "center_pos": pos, "radius": 300, "mood": "flee_away"}],
            }
        if civs and any(e.get("e") in ("blast", "shot") for e in evs):
            pos = evs[-1].get("pos", civs[0]["pos"])[:2]
            return {
                "rationale": "[Mock] Active gunfire/explosion near village; moving civilians indoors.",
                "actions": [{"kind": "civ_react_area", "center_pos": pos, "radius": 350, "mood": "shelter_indoors"}],
            }
        return {"rationale": "[Mock] Quiet world; no ambient intervention needed.", "actions": [{"kind": "noop", "reason": "quiet_ok"}]}
