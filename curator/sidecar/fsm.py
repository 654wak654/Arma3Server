"""Operational Posture FSM, Slope Limiter, Guardrail Validator, and Zeus-Action Matcher."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from c2_engine import C2Engine, CommanderIntelItem
from world_model import WorldModel


HAT_A_ACTIONS = {
    "noop",
    "relay_radio_intel",
    "dispatch_investigate",
    "task_maneuver_group",
    "tactical_withdraw",
    "fire_signal_flare",
    "modulate_mortar",
}
HAT_B_ACTIONS = {
    "noop",
    "civ_react_area",
    "civ_divert_traffic",
    "spawn_ambient_world",
}


@dataclass
class ProposalRecord:
    proposal_id: str
    hat: str  # "A" | "B"
    t: float
    snapshot_id: int
    fsm_state: str
    mode: str
    model: str
    thinking: str
    latency_ms: int
    rationale: str
    distorted_intel: list[str]
    ground_truth_summary: str
    action: dict[str, Any]
    guardrail_ok: bool
    guardrail_reason: str
    status: str  # "shadow" | "pending" | "approved" | "rejected" | "executed" | "noop"
    zeus_match: str = "CURATOR_ONLY"  # AGREED | DIVERGED | CURATOR_ONLY
    rating: int = 0  # -1 | 0 | 1
    origin_tag: str = ""
    decided_by: str = ""
    action_id: str = ""
    sqf_audit: str = ""  # "" | "ok:..." | "err:..."


class CuratorFSM:
    def __init__(self, wm: WorldModel, c2: C2Engine) -> None:
        self.wm = wm
        self.c2 = c2
        self.state: str = "STAGING"
        self.mode: str = "SHADOW"  # SHADOW | ASSISTANT | AUTO | PAUSED
        self.zeus_yield_seconds: float = 120.0
        self.state_entered_at: float = 0.0
        self.last_contact_time: float = -999.0
        self.last_alert_time: float = -999.0

        # Action budget & cooldown tracking
        self.maneuver_times: list[float] = []
        self.last_hat_a_call: float = -999.0
        self.last_hat_b_call: float = -999.0
        self.proposals: list[ProposalRecord] = []
        self.executed_history: list[dict[str, Any]] = []
        self.bookmarks: list[dict[str, Any]] = []
        self.director_notes: list[dict[str, Any]] = []
        self._prop_seq: int = 0

    def reset(self) -> None:
        self.state = "STAGING"
        self.state_entered_at = self.wm.mission_time
        self.last_contact_time = -999.0
        self.last_alert_time = -999.0
        self.maneuver_times.clear()
        self.last_hat_a_call = -999.0
        self.last_hat_b_call = -999.0
        self.proposals.clear()
        self.executed_history.clear()
        self.bookmarks.clear()
        self.director_notes.clear()
        self._prop_seq = 0

    def next_proposal_id(self) -> str:
        self._prop_seq += 1
        return f"prop_{self._prop_seq}"

    def is_zeus_yielding(self) -> bool:
        if self.mode == "PAUSED":
            return True
        return (self.wm.mission_time - self.wm.last_zeus_edit_time) < self.zeus_yield_seconds

    def _transition(self, new_state: str) -> str | None:
        if new_state == self.state:
            return None
        old = self.state
        self.state = new_state
        self.state_entered_at = self.wm.mission_time
        return f"{old} -> {new_state}"

    def enter_resync(self) -> str:
        """Infer operational posture directly from live world evidence after restart."""
        self.state = "RESYNC"
        if self.wm.primary_tasks_complete():
            target = "CONCLUDED"
        elif self.wm.enemy_loss_ratio() >= 0.65:
            target = "ENDGAME_CONTEST"
        elif any(
            g.combat_effective > 0 and any(p["knows"] >= 2.0 for p in g.perceptions)
            for g in self.wm.groups.values()
            if g.side in ("EAST", "GUER", "INDEP")
        ):
            target = "ACTIVE_CONTACT"
            self.last_contact_time = self.wm.mission_time
        elif self.wm.squad_outside_base() or self.wm.enemy_loss_ratio() > 0.05:
            target = "LIVING_WORLD"
        else:
            target = "STAGING"
        self.state = target
        self.state_entered_at = self.wm.mission_time
        return f"RESYNC -> {target}"

    def update(self, new_intel: list[CommanderIntelItem], signals: list[dict[str, Any]]) -> list[str]:
        """Advance Operational Posture FSM based solely on mission time + earned C2 intel."""
        now = self.wm.mission_time
        transitions: list[str] = []

        for sig in signals:
            if sig.get("type") == "scan_done" and sig.get("resync"):
                transitions.append(self.enter_resync())
                return transitions

        has_new_contact = any(it.kind == "contact" for it in new_intel)
        has_new_cue = any(it.kind in ("missed_checkin", "blast", "acoustic") for it in new_intel)
        if has_new_contact:
            self.last_contact_time = now
        if has_new_cue:
            self.last_alert_time = now

        # Check endgame / completion globally once past STAGING
        if self.state != "STAGING":
            if self.wm.primary_tasks_complete() and self.state != "CONCLUDED":
                tr = self._transition("CONCLUDED")
                if tr:
                    transitions.append(tr)
                return transitions
            if self.wm.enemy_loss_ratio() >= 0.65 and self.state not in ("ENDGAME_CONTEST", "CONCLUDED"):
                tr = self._transition("ENDGAME_CONTEST")
                if tr:
                    transitions.append(tr)
                return transitions

        if self.state == "STAGING":
            if has_new_contact:
                tr = self._transition("ACTIVE_CONTACT")
                if tr:
                    transitions.append(tr)
            elif (self.wm.has_mco_op and self.wm.squad_outside_base()) or self.wm.first_stealth_hostile_event:
                tr = self._transition("LIVING_WORLD")
                if tr:
                    transitions.append(tr)

        elif self.state == "LIVING_WORLD":
            if has_new_contact:
                tr = self._transition("ACTIVE_CONTACT")
                if tr:
                    transitions.append(tr)
            elif has_new_cue:
                tr = self._transition("ALERT_INVESTIGATING")
                if tr:
                    transitions.append(tr)

        elif self.state == "ALERT_INVESTIGATING":
            if has_new_contact:
                tr = self._transition("ACTIVE_CONTACT")
                if tr:
                    transitions.append(tr)
            elif (now - max(self.last_alert_time, self.state_entered_at)) > 480.0:
                tr = self._transition("LIVING_WORLD")
                if tr:
                    transitions.append(tr)

        elif self.state == "ACTIVE_CONTACT":
            any_site_battered = any(
                sc.start_strength >= 3 and (sc.current_strength / sc.start_strength) < 0.40 and sc.current_strength > 0
                for sc in self.wm.sites.values()
            )
            contact_broken = (now - self.last_contact_time) > 180.0
            if any_site_battered or contact_broken:
                tr = self._transition("REORGANIZE")
                if tr:
                    transitions.append(tr)

        elif self.state == "REORGANIZE":
            if has_new_contact:
                tr = self._transition("ACTIVE_CONTACT")
                if tr:
                    transitions.append(tr)
            elif has_new_cue and (now - self.state_entered_at) > 90.0:
                tr = self._transition("ALERT_INVESTIGATING")
                if tr:
                    transitions.append(tr)
            elif (now - self.state_entered_at) > 360.0:
                tr = self._transition("LIVING_WORLD")
                if tr:
                    transitions.append(tr)

        return transitions

    def should_wake_hat_a(self, new_intel: list[CommanderIntelItem], has_urgent_note: bool) -> bool:
        """Idle-skip optimization: only call Gemini Hat A when earned cues or active posture warrant it."""
        if self.state in ("STAGING", "CONCLUDED"):
            return False
        if has_urgent_note:
            return True
        now = self.wm.mission_time
        if new_intel and (now - self.last_hat_a_call) >= 12.0:
            return True
        if self.state in ("ALERT_INVESTIGATING", "ACTIVE_CONTACT", "REORGANIZE", "ENDGAME_CONTEST"):
            if (now - self.last_hat_a_call) >= 75.0:
                return True
        return False

    def should_wake_hat_b(self, signals: list[dict[str, Any]], has_urgent_note: bool) -> bool:
        """Wake Hat B only on combat near civilians, civ kills, or rare isolated long hikes."""
        if self.state in ("STAGING", "CONCLUDED"):
            return False
        now = self.wm.mission_time
        if (now - self.last_hat_b_call) < 25.0 and not has_urgent_note:
            return False
        if has_urgent_note:
            return True

        # Check civilian proximity to active combat/shots/blasts or civilian kills
        has_civs = any(g.side == "CIV" and g.count > 0 for g in self.wm.groups.values())
        if has_civs:
            for sig in signals:
                if sig.get("type") in ("civ_killed", "blast", "shot"):
                    pos = sig.get("data", {}).get("pos")
                    if pos and any(
                        g.side == "CIV" and g.count > 0 and math.hypot(g.pos[0] - pos[0], g.pos[1] - pos[1]) <= 450.0
                        for g in self.wm.groups.values()
                    ):
                        return True

        # Rare isolated detour check (>1.2 km from all mission AI for >= 10 min)
        if self.wm.isolation_seconds >= 600.0 and (now - self.last_hat_b_call) >= 180.0:
            return True
        return False

    def validate_action(self, hat: str, action: dict[str, Any], snapshot_id: int) -> tuple[bool, str]:
        """Enforce all §6 server invariants and return (ok, reason) — run even in Shadow Mode!"""
        kind = str(action.get("kind", "noop"))
        if kind == "noop":
            return True, "noop"

        if hat == "A" and kind not in HAT_A_ACTIONS:
            return False, f"invalid_hat_a_action:{kind}"
        if hat == "B" and kind not in HAT_B_ACTIONS:
            return False, f"invalid_hat_b_action:{kind}"

        if self.wm.fps < 25.0:
            return False, f"low_server_fps:{self.wm.fps:.1f}"

        now = self.wm.mission_time
        # Trim 5-minute maneuver window
        self.maneuver_times = [t for t in self.maneuver_times if (now - t) <= 300.0]

        if kind in ("dispatch_investigate", "task_maneuver_group", "tactical_withdraw"):
            gid = int(action.get("group_id", -1))
            g = self.wm.groups.get(gid)
            if g is None or g.combat_effective <= 0:
                return False, f"group_dead_or_missing:{gid}"
            if g.locked or g.role in ("LOCKED", "FIRE_SUPPORT", "SCRIPTED_QRF", "CIVILIAN"):
                return False, f"group_protected:{g.role}"
            if (now - g.last_order_time) < 180.0:
                return False, f"group_cooldown:{int(180 - (now - g.last_order_time))}s"
            if len(self.maneuver_times) >= 2:
                return False, "maneuver_budget_5m_exceeded"
            # No-Dogpile ceiling: block committing unengaged reserves onto critical casualties
            ace_band = self.wm.ace_medical_summary()["band"]
            if ace_band == "CRITICAL_CASUALTIES" and kind in ("task_maneuver_group", "dispatch_investigate") and g.lambs_tactic != "Contact!":
                if action.get("order") in ("hunt_area", "assault_pos", "cqb_clear", "creep_flank") or kind == "dispatch_investigate":
                    return False, "no_dogpile_critical_casualties"

        elif kind == "relay_radio_intel":
            fg = self.wm.groups.get(int(action.get("from_group", -1)))
            tg = self.wm.groups.get(int(action.get("to_group", -1)))
            if fg is None or tg is None or fg.combat_effective <= 0 or tg.combat_effective <= 0:
                return False, "relay_group_dead"
            ok, reason = self.c2.can_communicate(fg, tg)
            if not ok:
                return False, f"relay_no_comms:{reason}"

        elif kind == "fire_signal_flare":
            pos = action.get("pos", [0, 0])
            near = any(
                g.side in ("EAST", "GUER", "INDEP") and g.combat_effective > 0 and math.hypot(g.pos[0] - pos[0], g.pos[1] - pos[1]) <= 350.0
                for g in self.wm.groups.values()
            )
            if not near:
                return False, "flare_no_nearby_enemy"

        elif kind == "modulate_mortar":
            has_mortar = any(
                g.veh_cat == "STATIC_MORTAR" and g.combat_effective > 0
                for g in self.wm.groups.values()
            )
            if not has_mortar:
                return False, "no_live_mortar"

        elif kind == "spawn_ambient_world":
            skind = str(action.get("spawn_kind", "civ_vehicle"))
            from_pos = action.get("from_pos", [0, 0])
            if self.wm.total_ai >= 140:
                return False, f"ai_cap_reached:{self.wm.total_ai}"
            if skind != "civ_vehicle":
                if self.wm.min_dist_to_enemy_ai() <= 1200.0:
                    return False, "not_isolated_gt_1200m"
                allowed_enemy_spawns = int(self.wm.isolation_seconds // 2700.0) + (1 if self.wm.isolation_seconds >= 900.0 else 0)
                if self.wm.ambient_spawns_used >= allowed_enemy_spawns:
                    return False, "ambient_enemy_rarity_budget"
            # Distance checks from all players, FOBs, and Rally Points
            for p in self.wm.players.values():
                if p.alive and math.hypot(p.pos[0] - from_pos[0], p.pos[1] - from_pos[1]) < 650.0:
                    return False, "spawn_too_close_to_player"
            for f in self.wm.fobs:
                if math.hypot(f[0] - from_pos[0], f[1] - from_pos[1]) < 400.0:
                    return False, "spawn_too_close_to_fob"
            for rp in self.wm.rally_points:
                if math.hypot(rp[1] - from_pos[0], rp[2] - from_pos[1]) < 400.0:
                    return False, "spawn_too_close_to_rp"

        return True, "ok"

    def score_zeus_agreement(self) -> dict[str, Any]:
        """Simple v1 time/space matcher: same gid OR target within 250m and +-90s."""
        matched_zeus_indices: set[int] = set()
        agreed = 0
        diverged = 0
        curator_only = 0
        noops = 0
        rejections: dict[str, int] = {}

        for pr in self.proposals:
            if pr.action.get("kind") == "noop":
                noops += 1
                continue
            if not pr.guardrail_ok:
                rejections[pr.guardrail_reason] = rejections.get(pr.guardrail_reason, 0) + 1
            pgid = pr.action.get("group_id") or pr.action.get("to_group")
            ppos = pr.action.get("pos") or pr.action.get("target_pos") or pr.action.get("center_pos") or pr.action.get("from_pos")
            near_zeus = []
            for zi, za in enumerate(self.wm.zeus_actions):
                if abs(za["t"] - pr.t) <= 90.0:
                    same_gid = pgid is not None and za.get("gid") == pgid
                    near_pos = False
                    if ppos and za.get("pos"):
                        near_pos = math.hypot(ppos[0] - za["pos"][0], ppos[1] - za["pos"][1]) <= 250.0
                    if same_gid or near_pos:
                        near_zeus.append((zi, za))
            if near_zeus:
                for zi, _ in near_zeus:
                    matched_zeus_indices.add(zi)
                # Same kind of edit (waypoint on same group/area) => AGREED, else DIVERGED
                if any(za.get("act") == "waypoint_placed" and pr.action.get("kind") in ("task_maneuver_group", "dispatch_investigate", "tactical_withdraw") for _, za in near_zeus):
                    pr.zeus_match = "AGREED"
                    agreed += 1
                else:
                    pr.zeus_match = "DIVERGED"
                    diverged += 1
            else:
                pr.zeus_match = "CURATOR_ONLY"
                curator_only += 1

        zeus_only = max(0, len(self.wm.zeus_actions) - len(matched_zeus_indices))
        active_props = agreed + diverged + curator_only
        return {
            "total_proposals": len(self.proposals),
            "noops": noops,
            "noop_ratio": round(noops / max(1, len(self.proposals)), 2),
            "agreed": agreed,
            "diverged": diverged,
            "curator_only": curator_only,
            "zeus_only_misses": zeus_only,
            "agreement_rate": round(agreed / max(1, agreed + diverged), 2) if (agreed + diverged) else 0.0,
            "rejections": rejections,
            "active_proposals": active_props,
        }
