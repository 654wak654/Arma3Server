"""Operational Posture FSM, Slope Limiter, Guardrail Validator, and Zeus-Action Matcher."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from c2_engine import C2Engine, CommanderIntelItem
from commander_picture import CommanderPicture
from world_model import WorldModel, is_fresh_visual, sector_leash_m


def _safe_int(val: Any, default: int = -1) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_pos2(val: Any, world_size: int) -> list[float] | None:
    if not isinstance(val, (list, tuple)) or len(val) < 2:
        return None
    try:
        x = float(val[0])
        y = float(val[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    lim = float(max(1024, world_size))
    return [max(0.0, min(lim, x)), max(0.0, min(lim, y))]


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

_ACTION_ALLOWED_FIELDS: dict[str, set[str]] = {
    "noop": {"kind", "reason"},
    "relay_radio_intel": {"kind", "reason", "from_group", "to_group", "intel_id", "pos", "intel_kind", "source_gid", "delay_s"},
    "dispatch_investigate": {"kind", "reason", "group_id", "pos", "mode"},
    "task_maneuver_group": {"kind", "reason", "group_id", "order", "pos", "radius"},
    "tactical_withdraw": {"kind", "reason", "group_id", "pos", "pop_smoke"},
    "fire_signal_flare": {"kind", "reason", "pos", "color"},
    "modulate_mortar": {"kind", "reason", "action", "pos", "rounds", "group_id"},
    "civ_react_area": {"kind", "reason", "center_pos", "radius", "mood"},
    "civ_divert_traffic": {"kind", "reason", "avoid_pos", "radius"},
    "spawn_ambient_world": {"kind", "reason", "spawn_kind", "from_pos", "to_pos"},
}


def _strip_stray_action_fields(action: dict[str, Any], kind: str) -> None:
    allowed = _ACTION_ALLOWED_FIELDS.get(kind)
    if allowed is None:
        return
    for key in [k for k in action if k not in allowed]:
        action.pop(key, None)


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
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0
    est_cost_usd: float = 0.0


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
        self._civ_react_zones: list[tuple[float, float, float, str]] = []
        self._pending_hat_b_signals: list[dict[str, Any]] = []
        self.proposals: list[ProposalRecord] = []
        self.bookmarks: list[dict[str, Any]] = []
        self.director_notes: list[dict[str, Any]] = []
        self._prop_seq: int = 0
        self._battered_sites_reported: set[str] = set()
        self._action_meta: dict[str, dict[str, Any]] = {}
        self._expired_meta: dict[str, dict[str, Any]] = {}
        self.awaiting_resync: bool = False
        self.on_local_react_rollback: Callable[[dict[str, Any]], None] | None = None

    def reset(self) -> None:
        self.state = "STAGING"
        self.state_entered_at = self.wm.mission_time
        self.last_contact_time = -999.0
        self.last_alert_time = -999.0
        self.maneuver_times.clear()
        self.last_hat_a_call = -999.0
        self.last_hat_b_call = -999.0
        self._civ_react_zones.clear()
        self._pending_hat_b_signals.clear()
        self.proposals.clear()
        self.bookmarks.clear()
        self.director_notes.clear()
        self._prop_seq = 0
        self._battered_sites_reported.clear()
        self._action_meta.clear()
        self._expired_meta.clear()
        self.awaiting_resync = False

    def record_dispatched(
        self,
        action_id: str,
        act: dict[str, Any],
        now: float,
        pic_snap: dict[str, Any] | None = None,
        used_ambient: bool = False,
        max_age: float = 65.0,
    ) -> None:
        gid = _safe_int(act.get("group_id"), -1)
        prev_order_t: float | None = None
        prev_ordered_pos: list[float] | None = None
        prev_order_kind = ""
        used_maneuver = False
        local_react: dict[str, Any] | None = None
        if act.get("kind") == "local_react":
            local_react = {
                "gid": gid,
                "reaction": str(act.get("reaction", "")),
                "battle_id": str(act.get("battle_id", "")),
                "prev_reaction": str(act.get("prev_reaction", "")),
                "level": str(act.get("level", "")),
            }
            g = self.wm.groups.get(gid)
            if g is not None and local_react["reaction"] in ("march_to_guns", "release_and_cover"):
                prev_order_t = g.last_order_time
                prev_ordered_pos = list(g.last_ordered_pos) if g.last_ordered_pos else None
                prev_order_kind = g.last_order_kind
                g.last_order_time = now
                g.last_order_kind = "local_react"
                apos = act.get("pos")
                if local_react["reaction"] == "release_and_cover" and isinstance(apos, (list, tuple)) and len(apos) >= 2:
                    g.last_ordered_pos = [float(apos[0]), float(apos[1])]
        if act.get("kind") in ("dispatch_investigate", "task_maneuver_group", "tactical_withdraw"):
            self.maneuver_times.append(now)
            used_maneuver = True
            g = self.wm.groups.get(gid)
            if g is not None:
                prev_order_t = g.last_order_time
                prev_ordered_pos = list(g.last_ordered_pos) if g.last_ordered_pos else None
                prev_order_kind = g.last_order_kind
                g.last_order_time = now
                g.last_order_kind = str(act.get("kind"))
                apos = act.get("pos")
                updates_home = (
                    act.get("kind") == "tactical_withdraw"
                    or (act.get("kind") == "task_maneuver_group" and act.get("order") in ("patrol_shift", "defend_garrison"))
                )
                if updates_home and isinstance(apos, (list, tuple)) and len(apos) >= 2:
                    g.last_ordered_pos = [float(apos[0]), float(apos[1])]
        self._action_meta[action_id] = {
            "t": now,
            "max_age": float(max_age),
            "gid": gid,
            "prev_order_t": prev_order_t,
            "prev_ordered_pos": prev_ordered_pos,
            "prev_order_kind": prev_order_kind,
            "used_maneuver": used_maneuver,
            "pic_snap": pic_snap,
            "used_ambient": used_ambient,
            "local_react": local_react,
        }
        if len(self._action_meta) > 120:
            oldest = list(self._action_meta.keys())[:-80]
            for k in oldest:
                self._action_meta.pop(k, None)

    def ack_action_ok(self, action_id: str) -> None:
        if not action_id:
            return
        if self._action_meta.pop(action_id, None) is not None:
            return
        exp = self._expired_meta.pop(action_id, None)
        if exp is not None:
            if exp.get("used_maneuver"):
                self.maneuver_times.append(float(exp["t"]))
            if exp.get("used_ambient"):
                self.wm.ambient_spawns_used += 1

    def sweep_stale_actions(self, now: float, picture: CommanderPicture | None = None) -> list[str]:
        """Roll back dispatched actions whose SQF audit never arrived past max_age + 30s."""
        expired: list[str] = []
        for aid, meta in list(self._action_meta.items()):
            ttl = float(meta.get("max_age", 65.0)) + 30.0
            if (now - float(meta.get("t", now))) > ttl:
                expired.append(aid)
        for aid in expired:
            meta = self._action_meta.get(aid)
            if meta is not None:
                self._expired_meta[aid] = dict(meta)
                if len(self._expired_meta) > 40:
                    for k in list(self._expired_meta.keys())[:-40]:
                        self._expired_meta.pop(k, None)
            self.rollback_dispatched(aid, picture=picture)
        return expired

    def rollback_dispatched(
        self,
        action_id: str,
        picture: CommanderPicture | None = None,
        unreachable: bool = False,
    ) -> None:
        if not action_id:
            return
        meta = self._action_meta.pop(action_id, None)
        if not meta:
            return
        if meta.get("used_maneuver"):
            t_val = meta["t"]
            for i, mt in enumerate(self.maneuver_times):
                if mt == t_val:
                    self.maneuver_times.pop(i)
                    break
        prev_t = meta.get("prev_order_t")
        gid = meta.get("gid", -1)
        if prev_t is not None and gid >= 0:
            g = self.wm.groups.get(gid)
            if g is not None and g.last_order_time == meta["t"]:
                g.last_order_time = prev_t
                prev_pos = meta.get("prev_ordered_pos")
                g.last_ordered_pos = list(prev_pos) if prev_pos else None
                g.last_order_kind = str(meta.get("prev_order_kind", ""))
        if meta.get("local_react") and self.on_local_react_rollback is not None:
            self.on_local_react_rollback(meta["local_react"])
        if picture is not None and meta.get("pic_snap"):
            picture.rollback_order(meta["pic_snap"])
        if unreachable and picture is not None and gid >= 0:
            picture.record_order_unreachable(gid, self.wm.mission_time)
        if meta.get("used_ambient") and self.wm.ambient_spawns_used > 0:
            self.wm.ambient_spawns_used -= 1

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

    def enter_resync(self, picture: CommanderPicture | None = None) -> str:
        """Infer operational posture directly from live world evidence after restart."""
        self.state = "RESYNC"
        loss_ratio = picture.believed_loss_ratio() if picture is not None else self.wm.enemy_loss_ratio()
        if self.wm.primary_tasks_complete():
            target = "CONCLUDED"
        elif loss_ratio >= 0.65:
            target = "ENDGAME_CONTEST"
        elif any(
            g.combat_effective > 0
            and self.c2.group_can_reach_command(g)
            and any(p["knows"] >= 2.0 and is_fresh_visual(p, self.wm.mission_time, 60.0) for p in g.perceptions)
            for g in self.wm.groups.values()
            if self.wm.is_enemy_side(g.side)
        ):
            target = "ACTIVE_CONTACT"
            self.last_contact_time = self.wm.mission_time
        elif self.wm.squad_outside_base() or loss_ratio > 0.05:
            target = "LIVING_WORLD"
        else:
            target = "STAGING"
        self.state = target
        self.state_entered_at = self.wm.mission_time
        return f"RESYNC -> {target}"

    def update(
        self,
        new_intel: list[CommanderIntelItem],
        signals: list[dict[str, Any]],
        picture: CommanderPicture | None = None,
    ) -> list[str]:
        """Advance Operational Posture FSM based solely on mission time + earned C2 intel."""
        now = self.wm.mission_time
        transitions: list[str] = []

        if self.awaiting_resync:
            if any(sig.get("type") == "scan_done" for sig in signals):
                self.awaiting_resync = False
                transitions.append(self.enter_resync(picture))
            return transitions

        for sig in signals:
            if sig.get("type") == "scan_done" and sig.get("resync"):
                if self.state == "STAGING" and self.last_hat_a_call < 0.0:
                    transitions.append(self.enter_resync(picture))
                return transitions

        def _is_active_cue(it: CommanderIntelItem) -> bool:
            return it.kind in ("missed_checkin", "blast", "acoustic") or (
                it.kind == "battle" and it.battle_trend != "quiet"
            )

        has_new_contact = any(it.kind == "contact" for it in new_intel)
        has_new_cue = any(_is_active_cue(it) for it in new_intel)
        if has_new_contact:
            self.last_contact_time = now
        if has_new_cue:
            self.last_alert_time = now

        # Check endgame / completion globally once past STAGING (strictly from CommanderPicture believed loss!)
        if self.state != "STAGING":
            if self.wm.primary_tasks_complete() and self.state != "CONCLUDED":
                tr = self._transition("CONCLUDED")
                if tr:
                    transitions.append(tr)
                return transitions
            believed_loss = picture.believed_loss_ratio() if picture is not None else 0.0
            if believed_loss >= 0.65 and self.state not in ("ENDGAME_CONTEST", "CONCLUDED"):
                tr = self._transition("ENDGAME_CONTEST")
                if tr:
                    transitions.append(tr)
                return transitions

        def _enter_active_contact() -> str | None:
            tr_ac = self._transition("ACTIVE_CONTACT")
            if tr_ac and picture is not None:
                self._battered_sites_reported.update(picture.newly_battered_sites(self._battered_sites_reported))
            return tr_ac

        if self.state == "STAGING":
            def _cue_outside_base(pos: list[Any] | None) -> bool:
                if not pos or len(pos) < 2:
                    return True
                if self.wm.base_pos[0] == 0 and self.wm.base_pos[1] == 0:
                    return True
                return math.hypot(float(pos[0]) - self.wm.base_pos[0], float(pos[1]) - self.wm.base_pos[1]) > 500.0

            has_staging_cue = any(
                _is_active_cue(it) and _cue_outside_base(it.reported_pos)
                for it in new_intel
            )
            if has_new_contact:
                tr = _enter_active_contact()
                if tr:
                    transitions.append(tr)
            elif has_staging_cue:
                tr = self._transition("ALERT_INVESTIGATING")
                if tr:
                    transitions.append(tr)
            elif (self.wm.has_mco_op and self.wm.squad_outside_base()) or self.wm.first_stealth_hostile_event:
                tr = self._transition("LIVING_WORLD")
                if tr:
                    transitions.append(tr)

        elif self.state == "LIVING_WORLD":
            if has_new_contact:
                tr = _enter_active_contact()
                if tr:
                    transitions.append(tr)
            elif has_new_cue:
                tr = self._transition("ALERT_INVESTIGATING")
                if tr:
                    transitions.append(tr)

        elif self.state == "ALERT_INVESTIGATING":
            if has_new_contact:
                tr = _enter_active_contact()
                if tr:
                    transitions.append(tr)
            elif (now - max(self.last_alert_time, self.state_entered_at)) > 480.0:
                tr = self._transition("LIVING_WORLD")
                if tr:
                    transitions.append(tr)

        elif self.state == "ACTIVE_CONTACT":
            contact_broken = (now - self.last_contact_time) > 180.0
            can_check_battered = picture is not None and (now - self.state_entered_at) >= 30.0 and not has_new_contact
            newly_battered = picture.newly_battered_sites(self._battered_sites_reported) if can_check_battered else []
            if newly_battered:
                self._battered_sites_reported.update(newly_battered)
            if newly_battered or contact_broken:
                tr = self._transition("REORGANIZE")
                if tr:
                    transitions.append(tr)

        elif self.state == "REORGANIZE":
            if has_new_contact:
                tr = _enter_active_contact()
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

    @staticmethod
    def has_waking_intel(new_intel: list[CommanderIntelItem]) -> bool:
        return any(
            it.kind != "local_move" and not (it.kind == "battle" and it.battle_trend == "quiet")
            for it in new_intel
        )

    def should_wake_hat_a(self, new_intel: list[CommanderIntelItem], has_urgent_note: bool) -> bool:
        """Idle-skip optimization: only call Gemini Hat A when earned cues or active posture warrant it."""
        if self.state in ("STAGING", "CONCLUDED"):
            return False
        if has_urgent_note:
            return True
        now = self.wm.mission_time
        if self.has_waking_intel(new_intel) and (now - self.last_hat_a_call) >= 12.0:
            return True
        return (
            self.state in ("ALERT_INVESTIGATING", "ACTIVE_CONTACT", "REORGANIZE", "ENDGAME_CONTEST")
            and (now - self.last_hat_a_call) >= 75.0
        )

    @staticmethod
    def _is_hat_b_signal(sig: dict[str, Any]) -> bool:
        st = sig.get("type")
        return st in ("civ_killed", "blast", "shot", "ord_impact") or (
            st == "ordnance" and sig.get("data", {}).get("k") in ("mortar", "rocket", "grenade", "shell", "bomb", "cannon")
        )

    def _prune_hat_b_signals(self, now: float) -> None:
        self._pending_hat_b_signals = [
            s for s in self._pending_hat_b_signals
            if 0.0 <= (now - float(s.get("t", now))) <= 60.0
        ]

    def note_hat_b_signals(self, signals: list[dict[str, Any]]) -> None:
        """Buffer transient Hat B civilian/combat cues so they are not dropped while Hat A is busy."""
        self._prune_hat_b_signals(self.wm.mission_time)
        for sig in signals:
            if self._is_hat_b_signal(sig):
                self._pending_hat_b_signals.append(sig)
        if len(self._pending_hat_b_signals) > 24:
            self._pending_hat_b_signals = self._pending_hat_b_signals[-24:]

    def should_wake_hat_b(self, signals: list[dict[str, Any]], has_urgent_note: bool) -> bool:
        """Wake Hat B only on combat near actionable civilians, civ kills, or rare isolated long hikes."""
        if self.state in ("STAGING", "CONCLUDED"):
            return False
        now = self.wm.mission_time
        self._prune_hat_b_signals(now)
        if (now - self.last_hat_b_call) < 25.0 and not has_urgent_note:
            return False
        if has_urgent_note:
            self._pending_hat_b_signals.clear()
            return True

        # Check actionable (free, conscious, unlocked) civilian proximity to active combat/shots/blasts or civilian kills
        self._civ_react_zones = [z for z in self._civ_react_zones if 0.0 <= (now - z[2]) <= 240.0]
        actionable_civs = [
            g for g in self.wm.groups.values()
            if g.side == "CIV" and g.combat_effective > 0 and not g.locked
        ]
        if actionable_civs:
            cand_signals = list(self._pending_hat_b_signals)
            seen_ids = {id(s) for s in cand_signals}
            for s in signals:
                if id(s) not in seen_ids and self._is_hat_b_signal(s):
                    cand_signals.append(s)
            for sig in cand_signals:
                st = sig.get("type")
                pos = sig.get("data", {}).get("pos")
                if not (pos and len(pos) >= 2):
                    continue
                px, py = float(pos[0]), float(pos[1])
                if not any(
                    math.hypot(g.pos[0] - px, g.pos[1] - py) <= 450.0
                    for g in actionable_civs
                ):
                    continue
                if st == "civ_killed":
                    # Always allow escalation to flee_away unless already fled in this zone within 60s
                    recently_fled = any(
                        zm == "flee_away" and (now - zt) < 60.0 and math.hypot(zx - px, zy - py) <= 500.0
                        for zx, zy, zt, zm in self._civ_react_zones
                    )
                    if not recently_fled:
                        self._pending_hat_b_signals.clear()
                        return True
                else:
                    in_cooldown = any(
                        math.hypot(zx - px, zy - py) <= 500.0
                        for zx, zy, _, _ in self._civ_react_zones
                    )
                    if not in_cooldown:
                        self._pending_hat_b_signals.clear()
                        return True

        # Rare isolated detour check (>1.2 km from all mission AI for >= 10 min)
        if self.wm.isolation_seconds >= 600.0 and (now - self.last_hat_b_call) >= 180.0:
            self._pending_hat_b_signals.clear()
            return True
        return False

    def record_civ_zone(self, pos: list[float] | None, mood: str, now: float) -> None:
        if not pos or len(pos) < 2:
            return
        self._civ_react_zones.append((float(pos[0]), float(pos[1]), now, mood))
        if len(self._civ_react_zones) > 32:
            self._civ_react_zones = self._civ_react_zones[-32:]

    def validate_action(self, hat: str, action: dict[str, Any], snapshot_id: int) -> tuple[bool, str]:
        """Enforce all §6 server invariants and return (ok, reason) — run even in Shadow Mode!"""
        if not isinstance(action, dict):
            return False, "invalid_action_not_object"
        kind = str(action.get("kind") or "noop")
        if kind == "noop":
            _strip_stray_action_fields(action, kind)
            return True, "noop"

        if hat == "A" and kind not in HAT_A_ACTIONS:
            return False, f"invalid_hat_a_action:{kind}"
        if hat == "B" and kind not in HAT_B_ACTIONS:
            return False, f"invalid_hat_b_action:{kind}"
        if kind == "civ_react_area" and not action.get("center_pos") and action.get("pos"):
            action["center_pos"] = action["pos"]
        elif kind == "civ_divert_traffic" and not action.get("avoid_pos") and action.get("pos"):
            action["avoid_pos"] = action["pos"]
        _strip_stray_action_fields(action, kind)

        if self.wm.fps < 25.0:
            return False, f"low_server_fps:{self.wm.fps:.1f}"

        now = self.wm.mission_time
        # Trim 5-minute maneuver window (guard against negative age after restart)
        self.maneuver_times = [t for t in self.maneuver_times if 0.0 <= (now - t) <= 300.0]

        if kind in ("dispatch_investigate", "task_maneuver_group", "tactical_withdraw"):
            gid = _safe_int(action.get("group_id"), -1)
            pos = _safe_pos2(action.get("pos"), self.wm.world_size)
            if gid < 0:
                return False, "missing_group_id"
            if pos is None:
                return False, "bad_pos"
            action["group_id"] = gid
            action["pos"] = pos
            g = self.wm.groups.get(gid)
            if g is None or g.combat_effective <= 0:
                return False, f"group_dead_or_missing:{gid}"
            if not self.wm.is_enemy_side(g.side):
                return False, f"invalid_target_side:{g.side}"
            if g.locked or g.role in ("LOCKED", "FIRE_SUPPORT", "SCRIPTED_QRF", "CIVILIAN", "FRIENDLY"):
                return False, f"group_protected:{g.role}"
            touched_at = self.wm.zeus_touched_gids.get(gid)
            if touched_at is not None and (now - touched_at) < 900.0:
                return False, "zeus_touched"
            # Two-Way C2: orders travel over the same live comms graph as reports
            if not self.c2.can_receive_order(g):
                return False, "order_no_comms"
            # Never interrupt a group already actively engaged in a firefight with a probe order
            if kind == "dispatch_investigate":
                mode = str(action.get("mode") or "cautious_probe").lower()
                action["mode"] = "scout_pair" if mode == "scout_pair" else "cautious_probe"
                active_lambs = g.lambs_tactic in ("Contact!", "Holding!", "Flanking", "Suppressing")
                fresh_vis = any(p["knows"] >= 1.5 and is_fresh_visual(p, now, 30.0) for p in g.perceptions)
                if g.behaviour == "COMBAT" or active_lambs or fresh_vis:
                    return False, "group_already_in_combat"
            if kind == "task_maneuver_group":
                order = str(action.get("order") or "patrol_shift")
                if order not in ("patrol_shift", "creep_flank", "hunt_area", "cqb_clear", "assault_pos", "defend_garrison"):
                    return False, f"unknown_order:{order}"
                if g.veh_cls and order in ("cqb_clear", "defend_garrison"):
                    return False, "order_invalid_for_vehicle"
                action["order"] = order
            # Sector leash: keep squads/vehicles anchored to their own objective/sector
            if kind != "tactical_withdraw" and g.veh_cls and (not g.veh_can_move) and g.count <= 3:
                return False, "vehicle_immobilized"
            is_mobile_veh = bool(g.veh_cls) and g.veh_cat not in ("STATIC_MORTAR", "STATIC_AA", "STATIC_MG")
            max_leash = sector_leash_m(g.tier, is_mobile_veh)
            dist_cur = math.hypot(pos[0] - g.pos[0], pos[1] - g.pos[1])
            dist_home = math.hypot(pos[0] - g.start_pos[0], pos[1] - g.start_pos[1])
            leash_dist = max(dist_cur, dist_home)
            if leash_dist > max_leash:
                return False, f"sector_leash_exceeded:{int(leash_dist)}m>{int(max_leash)}m"
            if g.last_order_kind != "local_react" and (now - g.last_order_time) < 180.0:
                return False, f"group_cooldown:{int(180 - (now - g.last_order_time))}s"
            if len(self.maneuver_times) >= 2:
                return False, "maneuver_budget_5m_exceeded"
            # No-Dogpile ceiling: block committing unengaged reserves onto critical casualties
            ace_band = self.wm.ace_medical_summary()["band"]
            if (
                ace_band == "CRITICAL_CASUALTIES"
                and kind in ("task_maneuver_group", "dispatch_investigate")
                and g.lambs_tactic != "Contact!"
                and (action.get("order") in ("hunt_area", "assault_pos", "cqb_clear", "creep_flank") or kind == "dispatch_investigate")
            ):
                return False, "no_dogpile_critical_casualties"

        elif kind == "relay_radio_intel":
            fg_id = _safe_int(action.get("from_group"), -1)
            tg_id = _safe_int(action.get("to_group"), -1)
            if fg_id < 0 or tg_id < 0:
                return False, "relay_missing_group_id"
            action["from_group"] = fg_id
            action["to_group"] = tg_id
            # Require a real delivered intel item and snap pos server-side (prevents hallucinated reveals)
            intel_id = str(action.get("intel_id") or "")
            intel = self.c2.get_intel_by_id(intel_id)
            if intel is None:
                return False, "relay_invalid_intel_id"
            if not intel.reported_pos or len(intel.reported_pos) < 2:
                return False, "relay_intel_no_pos"
            action["pos"] = [float(intel.reported_pos[0]), float(intel.reported_pos[1])]
            action["intel_kind"] = intel.kind
            action["source_gid"] = _safe_int(intel.source_gid, -1)
            fg = self.wm.groups.get(fg_id)
            tg = self.wm.groups.get(tg_id)
            if fg is None or tg is None or fg.combat_effective <= 0 or tg.combat_effective <= 0:
                return False, "relay_group_dead"
            if not self.wm.is_enemy_side(fg.side) or not self.wm.is_enemy_side(tg.side):
                return False, "relay_invalid_side"
            if (
                tg.role in ("CIVILIAN", "FRIENDLY")
                or tg.veh_cat in ("AIR_SENSOR", "UAV_SENSOR")
                or (tg.locked and tg.lock_class in ("explicit", "captive", "sleeper", "triggerman"))
            ):
                return False, f"relay_target_protected:{tg.lock_class or tg.role}"
            if not self.c2.can_receive_order(fg):
                return False, "relay_sender_no_c2"
            ok, reason = self.c2.can_communicate(fg, tg)
            if not ok:
                return False, f"relay_no_comms:{reason}"
            # Initial spotter->HQ delay already elapsed; clamp rebroadcast hop to 3..15s by tier
            tier_default = {"LOW": 10.0, "NORM": 6.0, "HIGH": 4.0, "SUPER": 3.0}.get(fg.tier, 6.0)
            raw_delay = action.get("delay_s")
            try:
                d_val = float(raw_delay) if (raw_delay is not None and not isinstance(raw_delay, bool)) else tier_default
            except (TypeError, ValueError):
                d_val = tier_default
            if not math.isfinite(d_val) or d_val <= 0.0:
                d_val = tier_default
            action["delay_s"] = round(max(3.0, min(15.0, d_val)), 1)

        elif kind == "fire_signal_flare":
            pos = _safe_pos2(action.get("pos"), self.wm.world_size)
            if pos is None:
                return False, "bad_pos"
            action["pos"] = pos
            col = str(action.get("color") or "red").lower()
            action["color"] = col if col in ("red", "white", "green", "yellow") else "red"
            near = any(
                self.wm.is_enemy_side(g.side)
                and g.combat_effective > 0
                and self.c2.can_receive_order(g)
                and math.hypot(g.pos[0] - pos[0], g.pos[1] - pos[1]) <= 350.0
                for g in self.wm.groups.values()
            )
            if not near:
                return False, "flare_no_nearby_enemy"

        elif kind == "modulate_mortar":
            m_act = str(action.get("action") or "pause").lower()
            if m_act not in ("illum", "smoke", "suppress", "pause"):
                return False, f"invalid_mortar_action:{m_act}"
            action["action"] = m_act
            m_pos: list[float] | None = None
            if m_act != "pause":
                m_pos = _safe_pos2(action.get("pos"), self.wm.world_size)
                if m_pos is None:
                    return False, "bad_pos"
                action["pos"] = m_pos
            mgid = _safe_int(action.get("group_id"), -1)
            picked_mortar = None
            if mgid >= 0:
                mg = self.wm.groups.get(mgid)
                if mg is None or mg.veh_cat != "STATIC_MORTAR" or mg.combat_effective <= 0:
                    return False, f"invalid_mortar_group:{mgid}"
                if not self.c2.can_receive_order(mg):
                    return False, "order_no_comms"
                action["group_id"] = mgid
                picked_mortar = mg
            else:
                live_mortars = [
                    g for g in self.wm.groups.values()
                    if g.veh_cat == "STATIC_MORTAR" and g.combat_effective > 0 and self.c2.can_receive_order(g)
                ]
                if not live_mortars:
                    return False, "no_live_mortar"
                if m_act != "pause" and m_pos is not None:
                    need_type = "he" if m_act in ("suppress", "he") else m_act
                    ready = [g for g in live_mortars if g.veh_can_fire and g.mortar_ammo != 0]
                    if not ready:
                        return False, "mortar_out_of_ammo" if any(g.veh_can_fire for g in live_mortars) else "mortar_disabled"
                    typed = [g for g in ready if (not g.mortar_types) or (need_type in g.mortar_types)]
                    if not typed:
                        return False, f"mortar_no_ammo_type:{need_type}"
                    in_rng = []
                    for g in typed:
                        mr = self.wm.catalog.vehicle_trait(g.veh_cls).get("mortar_range")
                        if not mr or len(mr) != 2 or (float(mr[0]) <= math.hypot(m_pos[0] - g.pos[0], m_pos[1] - g.pos[1]) <= float(mr[1])):
                            in_rng.append(g)
                    if not in_rng:
                        return False, "mortar_out_of_range"
                    picked_mortar = in_rng[0]
                    action["group_id"] = picked_mortar.gid
                elif len(live_mortars) == 1:
                    picked_mortar = live_mortars[0]
                    action["group_id"] = picked_mortar.gid
                else:
                    return False, "mortar_group_required"
            if m_act != "pause" and picked_mortar is not None and m_pos is not None:
                need_type = "he" if m_act in ("suppress", "he") else m_act
                if not picked_mortar.veh_can_fire:
                    return False, "mortar_disabled"
                if picked_mortar.mortar_ammo == 0:
                    return False, "mortar_out_of_ammo"
                if picked_mortar.mortar_types and need_type not in picked_mortar.mortar_types:
                    return False, f"mortar_no_ammo_type:{need_type}"
                m_rng = self.wm.catalog.vehicle_trait(picked_mortar.veh_cls).get("mortar_range")
                if m_rng and len(m_rng) == 2:
                    d_m = math.hypot(m_pos[0] - picked_mortar.pos[0], m_pos[1] - picked_mortar.pos[1])
                    if d_m < float(m_rng[0]) or d_m > float(m_rng[1]):
                        return False, f"mortar_out_of_range:{int(d_m)}m"
                if need_type == "he":
                    for g in self.wm.groups.values():
                        if not self.wm.is_enemy_side(g.side) or g.count <= g.captives:
                            continue
                        if g.units:
                            near_fr = any(
                                len(u) >= 4
                                and int(u[3]) != 2
                                and math.hypot(float(u[0]) - m_pos[0], float(u[1]) - m_pos[1]) < 80.0
                                for u in g.units
                            )
                        else:
                            near_fr = math.hypot(g.pos[0] - m_pos[0], g.pos[1] - m_pos[1]) < 80.0
                        if near_fr:
                            return False, f"mortar_danger_close:G{g.gid}"

        elif kind == "civ_react_area":
            pos = _safe_pos2(action.get("center_pos") or action.get("pos"), self.wm.world_size)
            if pos is None:
                return False, "bad_pos"
            action["center_pos"] = pos
            mood = str(action.get("mood") or "shelter_indoors").lower()
            action["mood"] = mood if mood in ("shelter_indoors", "flee_away", "resume_calm") else "shelter_indoors"

        elif kind == "civ_divert_traffic":
            pos = _safe_pos2(action.get("avoid_pos") or action.get("pos"), self.wm.world_size)
            if pos is None:
                return False, "bad_pos"
            action["avoid_pos"] = pos

        elif kind == "spawn_ambient_world":
            skind = str(action.get("spawn_kind") or "civ_vehicle").lower()
            if skind not in ("civ_vehicle", "enemy_scout_pair", "enemy_road_patrol"):
                return False, f"invalid_spawn_kind:{skind}"
            from_pos = _safe_pos2(action.get("from_pos"), self.wm.world_size)
            to_pos = _safe_pos2(action.get("to_pos"), self.wm.world_size)
            if from_pos is None or to_pos is None:
                return False, "bad_pos"
            action["spawn_kind"] = skind
            action["from_pos"] = from_pos
            action["to_pos"] = to_pos
            if self.wm.total_ai >= 260:
                return False, f"ai_cap_reached:{self.wm.total_ai}"
            if skind != "civ_vehicle":
                if self.wm.min_dist_to_enemy_ai() <= 1200.0:
                    return False, "not_isolated_gt_1200m"
                allowed_enemy_spawns = int(self.wm.isolation_seconds // 2700.0) + (1 if self.wm.isolation_seconds >= 900.0 else 0)
                if self.wm.ambient_spawns_used >= allowed_enemy_spawns:
                    return False, "ambient_enemy_rarity_budget"
            # Distance & non-homing corridor checks from all living players, FOBs, and Rally Points
            ax, ay = from_pos[0], from_pos[1]
            bx, by = to_pos[0], to_pos[1]
            dx, dy = bx - ax, by - ay
            len2 = dx * dx + dy * dy
            for p in self.wm.players.values():
                if not p.alive or p.spectator:
                    continue
                if math.hypot(p.pos[0] - ax, p.pos[1] - ay) < 650.0:
                    return False, "spawn_too_close_to_player"
                if skind != "civ_vehicle":
                    if math.hypot(p.pos[0] - bx, p.pos[1] - by) < 650.0:
                        return False, "spawn_homing_to_player"
                    if len2 > 1.0:
                        t_proj = max(0.0, min(1.0, ((p.pos[0] - ax) * dx + (p.pos[1] - ay) * dy) / len2))
                        closest_d = math.hypot(ax + t_proj * dx - p.pos[0], ay + t_proj * dy - p.pos[1])
                        if closest_d < 350.0:
                            return False, "spawn_homing_to_player"
            for f in self.wm.fobs:
                if math.hypot(f[0] - from_pos[0], f[1] - from_pos[1]) < 400.0:
                    return False, "spawn_too_close_to_fob"
            for rp in self.wm.rally_points:
                if math.hypot(rp[1] - from_pos[0], rp[2] - from_pos[1]) < 400.0:
                    return False, "spawn_too_close_to_rp"

        return True, "ok"

    def score_zeus_agreement(self) -> dict[str, Any]:
        """Simple v1 time/space matcher: same gid OR target within 250m and +-90s."""
        tactical_zeus = [
            za for za in self.wm.zeus_actions
            if (za["tactical"] if "tactical" in za else self.wm._is_tactical_zeus_edit(za))
        ]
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
            for zi, za in enumerate(tactical_zeus):
                zside = za.get("side", "")
                if zside == "WEST":
                    continue
                if pr.hat == "A" and zside == "CIV":
                    continue
                if pr.hat == "B" and self.wm.is_enemy_side(zside):
                    continue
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

        zeus_only = max(0, len(tactical_zeus) - len(matched_zeus_indices))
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
