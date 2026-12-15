"""Gemini Interactions API client for Hat A (Enemy Commander) & Hat B (Living World Steward).

Uses the official `google-genai` SDK (>=3.8.0) when installed, with a clean stdlib HTTPS
fallback to `POST https://generativelanguage.googleapis.com/v1/interactions` so local dev
works out of the box even in a zero-pip environment.
"""

from __future__ import annotations

import json
import os
import statistics
import time
import urllib.error
import urllib.request
from typing import Any

from c2_engine import C2Engine
from fsm import CuratorFSM
from world_model import WorldModel


# Approximate indicative pricing USD per 1M tokens (updated easily via env/config)
MODEL_PRICING_PER_M = {
    "gemini-4-hydrogen": {"in": 0.50, "cached": 0.125, "out": 3.00},
    "gemini-4-neon": {"in": 2.00, "cached": 0.50, "out": 12.00},
    "gemini-3.5-flash-lite": {"in": 0.15, "cached": 0.0375, "out": 0.60},
}

HAT_A_SYSTEM = """You are the Enemy Operational Commander inside an Arma 3 semi-realism milsim operation (MCo unit, 5-12 players).
You ONLY know what is inside `fog_of_war_intel` — NEVER assume omniscient player positions.
Your job is subtle, human-like military coordination that preserves the mission's natural slope:
- Prefer `noop` when existing squads + LAMBS Danger are already contesting well or no credible new intel arrived.
- Respect faction tier psychology: LOW (0.85) guerrillas/militia are noisy, cautious, easily spooked or baited; NORM (1.0) regular troops follow road/compound doctrine; HIGH (1.15) & SUPER (1.3) execute disciplined flanks and tight relays.
- Never touch LOCKED, FIRE_SUPPORT, or in-transit SCRIPTED_QRF groups.
- When `pacing_ceiling` is CRITICAL_CASUALTIES, do NOT send unengaged third-party reserves to dogpile; let already-engaged squads finish their fight naturally.
- Return at most 2 actions (usually 0 or 1, or a single `noop`) matching the strict JSON schema."""

HAT_B_SYSTEM = """You are the Living World Steward inside an Arma 3 semi-realism milsim operation.
You ONLY manage one-way civilian realism and rare, non-homing ambient terrain life:
- If combat/shots/blasts occur near civilians (even if civs didn't see players directly), move civilians indoors (`civ_react_area` mood=`shelter_indoors`) or divert traffic (`civ_divert_traffic`). After a civilian kill, make nearby civs `flee_away`.
- Enemy AI NEVER reacts to civilians.
- Long 15-30 minute silent player hikes are normal Arma gameplay -> default to `noop`!
- ONLY if players are isolated >1.2 km from all mission AI on a long detour, you may RARELY propose `spawn_ambient_world` on a strictly NON-HOMING point-A-to-point-B road/valley route (>650 m from players, >400 m from FOBs/RPs).
- Return at most 1 action (usually `noop`) matching the strict JSON schema."""

HAT_A_SCHEMA = {
    "type": "object",
    "properties": {
        "rationale": {"type": "string"},
        "actions": {
            "type": "array",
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
                    "group_id": {"type": "integer"},
                    "from_group": {"type": "integer"},
                    "to_group": {"type": "integer"},
                    "order": {
                        "type": "string",
                        "enum": ["patrol_shift", "creep_flank", "hunt_area", "cqb_clear", "assault_pos", "defend_garrison"],
                    },
                    "mode": {"type": "string", "enum": ["scout_pair", "cautious_probe"]},
                    "action": {"type": "string", "enum": ["illum", "smoke", "suppress", "pause"]},
                    "color": {"type": "string", "enum": ["red", "white", "green", "yellow"]},
                    "pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "radius": {"type": "number"},
                    "delay_s": {"type": "number"},
                    "pop_smoke": {"type": "boolean"},
                    "rounds": {"type": "integer"},
                },
                "required": ["kind"],
            },
        },
    },
    "required": ["rationale", "actions"],
}

HAT_B_SCHEMA = {
    "type": "object",
    "properties": {
        "rationale": {"type": "string"},
        "actions": {
            "type": "array",
            "maxItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["noop", "civ_react_area", "civ_divert_traffic", "spawn_ambient_world"],
                    },
                    "reason": {"type": "string"},
                    "center_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "avoid_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "radius": {"type": "number"},
                    "mood": {"type": "string", "enum": ["shelter_indoors", "flee_away", "resume_calm"]},
                    "spawn_kind": {"type": "string", "enum": ["civ_vehicle", "enemy_scout_pair", "enemy_road_patrol"]},
                    "from_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "to_pos": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                },
                "required": ["kind"],
            },
        },
    },
    "required": ["rationale", "actions"],
}


class GeminiCuratorClient:
    def __init__(
        self,
        model: str = "gemini-4-hydrogen",
        thinking_level: str = "high",
        api_key: str | None = None,
        dry_mock: bool = False,
        request_timeout_s: float | None = None,
    ) -> None:
        self.model = model
        self.thinking_level = thinking_level
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        self.dry_mock = dry_mock
        self.request_timeout_s = float(request_timeout_s if request_timeout_s is not None else os.environ.get("CURATOR_LLM_TIMEOUT", "60.0"))
        self.sdk_client: Any = None
        if not dry_mock and self.api_key:
            try:
                from google import genai  # type: ignore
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

    def reset_metrics(self) -> None:
        self.calls = 0
        self.errors = 0
        self.last_error = ""
        self.latencies_ms.clear()
        self.total_input_tokens = 0
        self.total_cached_tokens = 0
        self.total_output_tokens = 0
        self.total_thought_tokens = 0
        self.est_cost_usd = 0.0

    def metrics(self) -> dict[str, Any]:
        p50 = int(statistics.median(self.latencies_ms)) if self.latencies_ms else 0
        if len(self.latencies_ms) >= 2:
            s = sorted(self.latencies_ms)
            p95 = s[min(len(s) - 1, int(len(s) * 0.95))]
        else:
            p95 = p50
        return {
            "model": self.model,
            "thinking": self.thinking_level,
            "calls": self.calls,
            "errors": self.errors,
            "last_error": self.last_error,
            "latency_p50_ms": p50,
            "latency_p95_ms": p95,
            "input_tokens": self.total_input_tokens,
            "cached_tokens": self.total_cached_tokens,
            "output_tokens": self.total_output_tokens,
            "thought_tokens": self.total_thought_tokens,
            "est_cost_usd": round(self.est_cost_usd, 4),
            "configured": bool(self.api_key) and not self.dry_mock,
        }

    def build_hat_a_payload(self, wm: WorldModel, c2: C2Engine, fsm: CuratorFSM) -> dict[str, Any]:
        """Strictly Fog-of-War filtered Enemy Commander view (ZERO raw player GPS)."""
        now = wm.mission_time
        sites_view = []
        for sid, sc in wm.sites.items():
            lc = wm.atlas.landcover_summary(sc.pos[0], sc.pos[1]) if wm.atlas else ""
            sites_view.append({
                "site_id": sid,
                "name": sc.name,
                "pos": [int(sc.pos[0]), int(sc.pos[1])],
                "terrain": lc,
                "faction": sc.faction,
                "tier": sc.tier,
                "strength": f"{sc.current_strength}/{sc.start_strength}",
                "jumpiness": sc.jumpiness,
                "cohesion": sc.cohesion,
            })

        maneuverable = []
        for g in wm.groups.values():
            if g.side not in ("EAST", "GUER", "INDEP") or g.combat_effective <= 0:
                continue
            if g.role in ("LOCKED", "SCRIPTED_QRF"):
                continue
            cd_left = max(0, int(180.0 - (now - g.last_order_time)))
            maneuverable.append({
                "gid": g.gid,
                "site": g.site_id,
                "role": g.role,
                "faction": g.faction,
                "tier": g.tier,
                "radio": g.radio_tier,
                "eff": g.combat_effective,
                "pos": [int(g.pos[0]), int(g.pos[1])],
                "veh": g.veh_cat or g.veh_cls,
                "tactic": g.lambs_tactic or g.lambs_task or g.behaviour,
                "cd_s": cd_left,
            })

        recent_intel = [
            {
                "id": it.intel_id,
                "age_s": int(max(0.0, now - it.t)),
                "kind": it.kind,
                "src_gid": it.source_gid,
                "pos": it.reported_pos,
                "err_m": it.uncertainty_m,
                "report": it.distorted_text,
            }
            for it in c2.commander_inbox[-10:]
        ]

        # Counterfactual history hygiene: never feed unexecuted shadow proposals as executed facts!
        if fsm.mode == "SHADOW":
            history = [
                {"t": int(pr.t), "status": "PROPOSED_NOT_EXECUTED", "kind": pr.action.get("kind"), "gid": pr.action.get("group_id")}
                for pr in fsm.proposals[-6:]
                if pr.hat == "A"
            ]
        else:
            history = fsm.executed_history[-8:]

        active_notes = [n for n in fsm.director_notes[-3:] if (now - n["t"]) <= 600.0]

        return {
            "snapshot_id": wm.snapshot_id,
            "mission_time_s": round(now, 1),
            "world": wm.world,
            "light_sun": wm.sun,
            "fog": wm.fog,
            "fsm_state": fsm.state,
            "pacing_ceiling": wm.ace_medical_summary()["band"],
            "maneuver_budget_5m_used": len(fsm.maneuver_times),
            "scripted_qrf_waves_seen": wm.scripted_qrf_waves_seen,
            "sites": sites_view,
            "available_groups": maneuverable[:25],
            "fog_of_war_intel": recent_intel,
            "recent_history": history,
            "zeus_director_notes": active_notes,
        }

    def build_hat_b_payload(self, wm: WorldModel, fsm: CuratorFSM) -> dict[str, Any]:
        """Coarse-sector Living World Steward view (civilian reaction + rare isolated non-homing spawns)."""
        now = wm.mission_time
        c = wm.squad_centroid()
        # Coarse 500m sector quantization (never pinpoint GPS)
        coarse_sector = [int(round(c[0] / 500.0) * 500), int(round(c[1] / 500.0) * 500)] if c else None
        sector_desc = wm.atlas.describe_pos(c[0], c[1]) if (c and wm.atlas) else ""
        sector_lc = wm.atlas.landcover_summary(c[0], c[1]) if (c and wm.atlas) else ""

        civ_clusters = [
            {"gid": g.gid, "n": g.count, "pos": [int(g.pos[0]), int(g.pos[1])], "veh": g.veh_cls}
            for g in wm.groups.values()
            if g.side == "CIV" and g.count > 0
        ][:20]

        recent_combat_near_civs = [
            {"t": int(ev.get("t", 0)), "e": ev.get("e"), "pos": ev.get("d", {}).get("pos")}
            for ev in wm.recent_events[-12:]
            if ev.get("e") in ("civ_killed", "blast", "shot")
        ]

        return {
            "snapshot_id": wm.snapshot_id,
            "mission_time_s": round(now, 1),
            "world": wm.world,
            "coarse_player_sector": coarse_sector,
            "sector_area": sector_desc,
            "sector_terrain": sector_lc,
            "min_dist_to_enemy_m": int(wm.min_dist_to_enemy_ai()),
            "isolation_minutes": round(wm.isolation_seconds / 60.0, 1),
            "ambient_enemy_spawns_used": wm.ambient_spawns_used,
            "civilian_groups": civ_clusters,
            "recent_local_events": recent_combat_near_civs,
            "zeus_director_notes": [n for n in fsm.director_notes[-3:] if (now - n["t"]) <= 600.0],
        }

    def decide(self, hat: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int, dict[str, Any]]:
        """Call Gemini (or offline mock) and return (parsed_response, latency_ms, usage_dict)."""
        t0 = time.monotonic()
        if self.dry_mock or not self.api_key:
            # Deterministic lightweight rule fallback when running offline/no-key smoke tests
            parsed = self._mock_decide(hat, payload)
            ms = int((time.monotonic() - t0) * 1000)
            self.calls += 1
            self.latencies_ms.append(ms)
            return parsed, ms, {"mock": True}

        sys_inst = HAT_A_SYSTEM if hat == "A" else HAT_B_SYSTEM
        schema = HAT_A_SCHEMA if hat == "A" else HAT_B_SCHEMA
        prompt_text = json.dumps(payload, separators=(",", ":"))
        response_format = {
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        }
        gen_cfg = {"thinking_level": self.thinking_level}

        try:
            if self.sdk_client is not None:
                interaction = self.sdk_client.interactions.create(
                    model=self.model,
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
                out_text, usage = self._rest_interactions(sys_inst, prompt_text, gen_cfg, response_format)

            ms = int((time.monotonic() - t0) * 1000)
            self.calls += 1
            self.latencies_ms.append(ms)
            self.last_error = ""
            self._record_usage(usage)
            parsed = json.loads(out_text)
            if "actions" not in parsed or not isinstance(parsed["actions"], list):
                parsed["actions"] = [{"kind": "noop", "reason": "empty_actions"}]
            return parsed, ms, usage
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            self.errors += 1
            self.last_error = str(exc)[:240]
            return (
                {"rationale": f"Gemini error fallback: {self.last_error}", "actions": [{"kind": "noop", "reason": "gemini_error"}]},
                ms,
                {"error": self.last_error},
            )

    def _rest_interactions(
        self,
        sys_inst: str,
        prompt_text: str,
        gen_cfg: dict[str, Any],
        response_format: dict[str, Any],
    ) -> tuple[str, dict[str, int]]:
        url = f"https://generativelanguage.googleapis.com/v1/interactions?key={self.api_key}"
        body = {
            "model": self.model,
            "system_instruction": sys_inst,
            "input": prompt_text,
            "store": False,
            "generation_config": gen_cfg,
            "response_format": response_format,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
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

    def _record_usage(self, usage: dict[str, int]) -> None:
        in_t = usage.get("input", 0)
        cached_t = usage.get("cached", 0)
        out_t = usage.get("output", 0)
        th_t = usage.get("thought", 0)
        self.total_input_tokens += in_t
        self.total_cached_tokens += cached_t
        self.total_output_tokens += out_t
        self.total_thought_tokens += th_t
        rates = MODEL_PRICING_PER_M.get(self.model, MODEL_PRICING_PER_M["gemini-4-hydrogen"])
        uncached = max(0, in_t - cached_t)
        self.est_cost_usd += (
            (uncached / 1e6) * rates["in"]
            + (cached_t / 1e6) * rates["cached"]
            + ((out_t + th_t) / 1e6) * rates["out"]
        )

    def _mock_decide(self, hat: str, payload: dict[str, Any]) -> dict[str, Any]:
        if hat == "A":
            intel = payload.get("fog_of_war_intel", [])
            groups = [g for g in payload.get("available_groups", []) if g.get("cd_s", 0) == 0]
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
