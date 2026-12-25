"""Engine-perception-first C2 & Comms Engine.

Observation comes from Arma's knowsAbout / targetKnowledge.
This module handles ONLY transmission: radio hardware, ridge LOS, faction relay delays,
observer survival, multi-faction isolation, missed check-in clocks, and tier-based noise.
"""

from __future__ import annotations

import collections
import math
import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from atlas import bearing_str
from world_model import (
    JUMPINESS_DECAY_STEPS,
    JUMPINESS_ORDER,
    TIER_CHECKIN_CALM,
    TIER_CHECKIN_JUMPY,
    GroupState,
    WorldModel,
    is_looter_faction,
    perception_seen_age,
)

if TYPE_CHECKING:
    from battlefield import Battlefield

RELAY_DELAYS = {
    "LOW": (30.0, 75.0),
    "NORM": (12.0, 30.0),
    "HIGH": (5.0, 10.0),
    "SUPER": (3.0, 6.0),
}

NOISE_RADIUS_M = {
    "LOW": (250.0, 400.0),
    "NORM": (100.0, 150.0),
    "HIGH": (30.0, 60.0),
    "SUPER": (10.0, 30.0),
}


@dataclass
class PendingRelay:
    relay_id: str
    from_gid: int
    faction: str
    tier: str
    deliver_at: float
    raw_pos: list[float]
    engine_error: float
    target_count_true: int
    kind: str  # "visual_contact" | "blast_observed" | "acoustic_fire" | "battle" | "local_move"
    origin: str = "mission"
    observed_vehs: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    cancelled: bool = False
    delivered: bool = False


@dataclass
class CommanderIntelItem:
    intel_id: str
    t: float
    kind: str  # "contact" | "missed_checkin" | "blast" | "acoustic" | "battle" | "local_move"
    source_gid: int
    source_site: str
    faction: str
    tier: str
    reported_pos: list[float] | None
    uncertainty_m: float
    distorted_text: str
    ground_truth_text: str
    origin: str = "mission"
    sender_eff: int | None = None
    sender_pos: list[int] | None = None
    sender_radio: str = ""
    sender_tactic: str = ""
    sender_role: str = ""
    sender_veh_cls: str | None = None
    sender_at: bool | None = None
    sender_veh_mob: bool | None = None
    sender_veh_gun: bool | None = None
    sender_mortar_ammo: int | None = None
    sender_mortar_types: list[str] | None = None
    battle_id: str = ""
    battle_trend: str = ""
    battle_state: str = ""
    battle_intensity: str = ""
    battle_duration_s: int = 0


class C2Engine:
    def __init__(self, wm: WorldModel, seed: int = 4242) -> None:
        self.wm = wm
        self.rng = random.Random(seed)
        self.pending_relays: dict[str, PendingRelay] = {}
        self.commander_inbox: list[CommanderIntelItem] = []
        self.comms_links: list[dict[str, Any]] = []
        self.pending_los_commands: list[dict[str, Any]] = []
        self._seq = 0
        self._last_visual_relay_by_gid: dict[int, float] = {}
        self._last_acoustic_relay_by_gid: dict[int, float] = {}
        self._last_shot_cell: dict[tuple[int, int, str], float] = {}
        self._last_isolated_log_by_gid: dict[int, float] = {}
        self._pending_blasts: dict[str, dict[str, Any]] = {}
        self._blast_los_chunks: dict[str, int] = {}
        self._reach_cache: dict[int, bool] = {}
        self._reach_cache_key: tuple[int, float, float] = (-1, -1.0, -1.0)
        self.last_step_logs: list[dict[str, Any]] = []
        self.last_checkin_updates: list[dict[str, Any]] = []
        self.battlefield: Battlefield | None = None
        self._battle_report_state: dict[str, tuple[tuple[str, str, str], float]] = {}

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.rng = random.Random(seed)
        self.pending_relays.clear()
        self.commander_inbox.clear()
        self.comms_links.clear()
        self.pending_los_commands.clear()
        self._last_visual_relay_by_gid.clear()
        self._last_acoustic_relay_by_gid.clear()
        self._last_shot_cell.clear()
        self._last_isolated_log_by_gid.clear()
        self._pending_blasts.clear()
        self._blast_los_chunks.clear()
        self._reach_cache.clear()
        self._reach_cache_key = (-1, -1.0, -1.0)
        self.last_step_logs.clear()
        self.last_checkin_updates.clear()
        self._battle_report_state.clear()
        self._seq = 0

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}_{self._seq}"

    def _pair_key(self, a: int, b: int) -> str:
        return f"{min(a, b)}_{max(a, b)}"

    def _has_sr_los(self, ga: GroupState, gb: GroupState) -> bool:
        pk = self._pair_key(ga.gid, gb.gid)
        dyn = self.wm.relay_los.get(pk)
        if dyn is not None and 0.0 <= (self.wm.mission_time - dyn[0]) <= 300.0:
            return dyn[1]
        if pk in self.wm.static_sr_los:
            return self.wm.static_sr_los[pk]
        if self.wm.atlas is not None:
            return self.wm.atlas.terrain_los_fallback(ga.pos, gb.pos)
        return True

    def can_communicate(self, src: GroupState, dst: GroupState) -> tuple[bool, str]:
        """Check whether src can pass intel to dst respecting radio hardware, faction isolation & terrain."""
        if src.gid == dst.gid or src.combat_effective <= 0 or dst.combat_effective <= 0:
            return False, "dead"
        shout_r = self.wm.shout_range_m
        shout_tag = f"shout_{round(shout_r)}m"
        # Multi-faction isolation: Looters never share a net; distinct factions don't share radio net
        if src.faction != dst.faction:
            if src.side != dst.side:
                return False, "diff_side"
            if is_looter_faction(src.faction) or is_looter_faction(dst.faction):
                return False, "isolated_looters"
            # Allied irregulars on same side can only shout/word-of-mouth within live LAMBS shout range
            d = math.hypot(src.pos[0] - dst.pos[0], src.pos[1] - dst.pos[1])
            if shout_r > 0.0 and d <= shout_r:
                return True, shout_tag
            return False, "diff_faction"

        d = math.hypot(src.pos[0] - dst.pos[0], src.pos[1] - dst.pos[1])
        if shout_r > 0.0 and d <= shout_r:
            return True, shout_tag
        if src.radio_tier == "NONE" or dst.radio_tier == "NONE":
            return False, "no_radio"
        if src.radio_tier == "LR" and dst.radio_tier == "LR":
            return True, "LR"
        # SR range: 2.5km clear LOS, degraded to 1.2km across ridges
        if d <= 2500.0:
            clear = self._has_sr_los(src, dst)
            if clear or d <= 1200.0:
                return True, "SR_clear" if clear else "SR_ridge"
        return False, "out_of_range"

    def invalidate_reach_cache(self) -> None:
        self._reach_cache.clear()
        self._reach_cache_key = (-1, -1.0, -1.0)

    def group_can_reach_command(self, g: GroupState) -> bool:
        """BFS over comms graph: reaches LR node, or local SR cluster if faction has no LR."""
        if g.combat_effective <= 0 or is_looter_faction(g.faction):
            return False
        if g.radio_tier == "LR":
            return True

        ckey = (self.wm.snapshot_id, self.wm.mission_time, self.wm.shout_range_m)
        if ckey != self._reach_cache_key:
            self._reach_cache.clear()
            self._reach_cache_key = ckey
        elif g.gid in self._reach_cache:
            return self._reach_cache[g.gid]

        same_side = [
            o for o in self.wm.groups.values()
            if o.side == g.side and o.combat_effective > 0 and not is_looter_faction(o.faction)
        ]
        factions_with_lr = {o.faction for o in same_side if o.radio_tier == "LR"}

        visited: set[int] = {g.gid}
        q: collections.deque[GroupState] = collections.deque([g])
        reached_sr_cmd = g.radio_tier == "SR" and g.faction not in factions_with_lr
        result = False
        while q:
            cur = q.popleft()
            for o in same_side:
                if o.gid in visited:
                    continue
                ok, _ = self.can_communicate(cur, o)
                if not ok:
                    continue
                if o.radio_tier == "LR":
                    result = True
                    break
                if o.radio_tier == "SR" and o.faction not in factions_with_lr:
                    reached_sr_cmd = True
                visited.add(o.gid)
                q.append(o)
            if result:
                break
        if not result:
            result = reached_sr_cmd
        self._reach_cache[g.gid] = result
        return result

    def can_receive_order(self, g: GroupState) -> bool:
        """Two-way C2: HQ can radio-order groups that hold an SR/LR radio and are reachable on the live comms graph."""
        return g.radio_tier in ("SR", "LR") and self.group_can_reach_command(g)

    def get_intel_by_id(self, intel_id: str) -> CommanderIntelItem | None:
        if not intel_id:
            return None
        for it in reversed(self.commander_inbox):
            if it.intel_id == intel_id:
                return it
        return None

    def rebuild_comms_graph(self) -> None:
        links = []
        enemies = [g for g in self.wm.groups.values() if self.wm.is_enemy_side(g.side) and g.start_count > 0]
        for i in range(len(enemies)):
            ga = enemies[i]
            for j in range(i + 1, len(enemies)):
                gb = enemies[j]
                if ga.side != gb.side:
                    continue
                ok, mode = self.can_communicate(ga, gb)
                if ok:
                    links.append({
                        "a": ga.gid,
                        "b": gb.gid,
                        "mode": mode,
                        "alive": True,
                    })
                elif ga.faction == gb.faction and ga.start_count > 0 and gb.start_count > 0 and (ga.combat_effective == 0 or gb.combat_effective == 0):
                    d = math.hypot(ga.start_pos[0] - gb.start_pos[0], ga.start_pos[1] - gb.start_pos[1])
                    if d <= 2500.0:
                        links.append({"a": ga.gid, "b": gb.gid, "mode": "severed", "alive": False})
        self.comms_links = links

    def step(self, signals: list[dict[str, Any]]) -> list[CommanderIntelItem]:
        """Advance C2 timers on CBA_missionTime, process signals, and return newly delivered intel."""
        now = self.wm.mission_time
        delivered_now: list[CommanderIntelItem] = []
        self.last_step_logs = []
        self.last_checkin_updates = []
        self.invalidate_reach_cache()

        # 1. Inspect signals (blasts, shots, OOB sweep)
        for sig in signals:
            st = sig.get("type", "")
            if st == "oob_sweep_done":
                self._scan_engine_perceptions(now)
                self.rebuild_comms_graph()
            elif st == "relay_los_ready":
                self.invalidate_reach_cache()
            elif st == "blast":
                bd = sig.get("data", {})
                bid = str(bd.get("id", ""))
                if bid:
                    exp_lc = int(bd.get("lc", -1))
                    binfo = {**bd, "t": now, "processed": False, "lc": exp_lc}
                    self._pending_blasts[bid] = binfo
                    got_chunks = self._blast_los_chunks.get(bid, 0)
                    if exp_lc == 0 or (exp_lc > 0 and got_chunks >= exp_lc) or (exp_lc < 0 and bid in self.wm.blast_los):
                        self._process_blast(bid, binfo, now)
            elif st == "blast_los_ready":
                bid = str(sig.get("blast_id", ""))
                if bid:
                    self._blast_los_chunks[bid] = self._blast_los_chunks.get(bid, 0) + 1
                    binfo = self._pending_blasts.get(bid)
                    if binfo is not None and not binfo["processed"]:
                        exp_lc = int(binfo.get("lc", -1))
                        if exp_lc <= 0 or self._blast_los_chunks[bid] >= exp_lc:
                            self._process_blast(bid, binfo, now)
            elif st == "shot":
                self._process_shot(sig.get("data", {}), now)

        # Process any blast that waited >3s without SQF LOS response (e.g. offline fallback)
        for bid, binfo in list(self._pending_blasts.items()):
            if not binfo["processed"] and (now - binfo["t"]) >= 3.0:
                self._process_blast(bid, binfo, now)

        # 1b. Battle-level reports from radio-capable listeners (one per battle phase, never per shot)
        self._process_battle_reports(now)

        # 2. Advance pending relay timers (cancel if observer died or lost comms!)
        for _rid, rel in list(self.pending_relays.items()):
            if rel.cancelled or rel.delivered:
                continue
            grp = self.wm.groups.get(rel.from_gid)
            if grp is None or not self.group_can_reach_command(grp):
                rel.cancelled = True
                self.last_step_logs.append({
                    "t": now,
                    "cat": "RELAY",
                    "text": f"Relay cancelled: G{rel.from_gid} ({rel.faction}) lost comms/RTO before transmitting",
                    "pos": rel.raw_pos[:2],
                })
                continue
            if now >= rel.deliver_at:
                rel.delivered = True
                # LOW-tier under heavy fire has a small chance of a garbled/dropped call
                if rel.tier == "LOW" and grp.combat_effective < grp.start_count and self.rng.random() < 0.20:
                    rel.cancelled = True
                    self.last_step_logs.append({
                        "t": now,
                        "cat": "RELAY",
                        "text": f"Relay dropped: G{rel.from_gid} ({rel.faction}) call garbled under heavy fire",
                        "pos": grp.pos[:2],
                    })
                    continue
                item = self._materialize_intel(rel, grp, now)
                self.commander_inbox.append(item)
                delivered_now.append(item)
                sc_src = self.wm.sites.get(grp.site_id)
                if sc_src is not None:
                    sc_src.missed_checkin_reported = False
                if rel.kind == "visual_contact":
                    self._raise_site_jumpiness(grp.site_id, "COMBAT_ALERT")
                elif rel.kind.startswith("blast_"):
                    self._raise_nearby_jumpiness(rel.raw_pos, rel.faction, 2200.0, "JUMPY")
                elif rel.kind == "battle":
                    bid_r = str(rel.meta.get("battle_id", ""))
                    r_key = rel.meta.get("state_key")
                    if bid_r and isinstance(r_key, tuple) and len(r_key) == 3:
                        self._battle_report_state[bid_r] = (r_key, now)
                    if rel.meta.get("trend") != "quiet":
                        self._raise_nearby_jumpiness(rel.raw_pos, rel.faction, 1500.0, "JUMPY")
                elif rel.kind != "local_move":
                    self._raise_site_jumpiness(grp.site_id, "JUMPY")

        # 3. Advance randomly phased site check-in clocks (in World Model, independent of FSM!)
        for sid, sc in self.wm.sites.items():
            if sc.start_strength <= 0 or not sc.had_comms or is_looter_faction(sc.faction):
                continue
            if now >= sc.next_checkin:
                iv = TIER_CHECKIN_JUMPY.get(sc.tier, 180.0) if sc.jumpiness in ("JUMPY", "COMBAT_ALERT") else TIER_CHECKIN_CALM.get(sc.tier, 480.0)
                sc.next_checkin = now + iv * self.rng.uniform(0.85, 1.15)
                alive_with_comms = [
                    self.wm.groups[g] for g in sc.gids
                    if g in self.wm.groups and self.group_can_reach_command(self.wm.groups[g])
                ]
                if alive_with_comms:
                    sc.hq_known = True
                    sc.last_checkin_ok = now
                    sc.missed_checkin_reported = False
                    self.last_checkin_updates.append({
                        "site_id": sid,
                        "ok": True,
                        "t": now,
                        "reported_groups": [
                            {
                                "gid": g.gid,
                                "eff": g.combat_effective,
                                "pos": [round(g.pos[0]), round(g.pos[1])],
                                "radio": g.radio_tier,
                                "role": g.role,
                                "tactic": g.lambs_tactic or g.lambs_task or g.behaviour,
                                "veh_cls": g.veh_cls,
                                "at": g.has_at,
                                "vmob": g.veh_can_move,
                                "vgun": g.veh_can_fire,
                                "ma": g.mortar_ammo,
                                "mt": list(g.mortar_types),
                            }
                            for g in alive_with_comms
                        ],
                    })
                elif sc.hq_known and not sc.missed_checkin_reported:
                    sc.missed_checkin_reported = True
                    loc_txt = sc.name
                    item = CommanderIntelItem(
                        intel_id=self._next_id("chk"),
                        t=now,
                        kind="missed_checkin",
                        source_gid=sc.gids[0] if sc.gids else -1,
                        source_site=sid,
                        faction=sc.faction,
                        tier=sc.tier,
                        reported_pos=list(sc.pos),
                        uncertainty_m=200.0,
                        distorted_text=f"[{sc.tier} NET] No radio response from {loc_txt} on scheduled check-in.",
                        ground_truth_text=f"Site {sid} ({loc_txt}) lost comms (cur_str={sc.current_strength}/{sc.start_strength}); check-in expired at t={now:.0f}s.",
                    )
                    self.commander_inbox.append(item)
                    delivered_now.append(item)
                    self.last_checkin_updates.append({"site_id": sid, "ok": False, "t": now, "reported_groups": []})
                    self._raise_nearby_jumpiness(sc.pos, sc.faction, 2000.0, "JUMPY")

        if len(self.commander_inbox) > 80:
            self.commander_inbox = self.commander_inbox[-80:]
        # Prune finished/cancelled relays and old blasts to prevent unbounded growth
        if len(self.pending_relays) > 60:
            for rid, rel in list(self.pending_relays.items()):
                if (rel.delivered or rel.cancelled) and (now - rel.deliver_at) > 180.0:
                    self.pending_relays.pop(rid, None)
        if len(self._pending_blasts) > 40:
            for bid, binfo in list(self._pending_blasts.items()):
                if binfo.get("processed") and (now - float(binfo.get("t", 0.0))) > 300.0:
                    self._pending_blasts.pop(bid, None)
                    self._blast_los_chunks.pop(bid, None)
        self._decay_site_jumpiness(now)
        return delivered_now

    def _scan_engine_perceptions(self, now: float) -> None:
        """Start faction-tiered relay timers when Arma engine reports knowsAbout >= 1.5."""
        for g in self.wm.groups.values():
            if not self.wm.is_enemy_side(g.side) or g.combat_effective <= 0:
                continue
            confirmed = []
            for p in g.perceptions:
                if p.get("knows", 0.0) < 1.5:
                    continue
                age = perception_seen_age(p, now)
                pos_err = float(p.get("pos_error", 0.0))
                recent_visual = (0.0 <= age <= 60.0) and (pos_err < 25.0)
                active_combat = (
                    bool(p.get("known_by_grp"))
                    and g.behaviour == "COMBAT"
                    and p.get("knows", 0.0) >= 3.0
                    and (0.0 <= age <= 120.0)
                    and (pos_err < 25.0)
                    and ((now - g.last_combat_activity) <= 45.0)
                )
                if recent_visual or active_combat:
                    confirmed.append(p)
            if not confirmed:
                continue
            last_t = self._last_visual_relay_by_gid.get(g.gid, -999.0)
            if (now - last_t) < 45.0:
                continue
            if not self.group_can_reach_command(g):
                if (now - self._last_isolated_log_by_gid.get(g.gid, -999.0)) >= 60.0:
                    self._last_isolated_log_by_gid[g.gid] = now
                    best_iso = max(confirmed, key=lambda p: p.get("knows", 0.0))
                    place = self.wm.atlas.describe_pos(g.pos[0], g.pos[1]) if self.wm.atlas else ""
                    self.last_step_logs.append({
                        "t": now,
                        "cat": "CONTACT",
                        "text": f"G{g.gid} ({g.faction}, {g.radio_tier}) spotted {best_iso.get('target', '')} (knows={best_iso.get('knows', 0.0):.1f}) {('near ' + place + ' ') if place else ''}— no comms to call HQ",
                        "pos": [round(g.pos[0]), round(g.pos[1])],
                    })
                continue

            self._last_visual_relay_by_gid[g.gid] = now
            # Visual contact upgrades/supersedes any in-flight acoustic relay from the same group
            for rel in self.pending_relays.values():
                if not rel.delivered and not rel.cancelled and rel.from_gid == g.gid and rel.kind == "acoustic_fire":
                    rel.cancelled = True
            best = max(confirmed, key=lambda p: p.get("knows", 0.0))
            lo, hi = RELAY_DELAYS.get(g.tier, (12.0, 30.0))
            delay = self.rng.uniform(lo, hi)
            place = self.wm.atlas.describe_pos(g.pos[0], g.pos[1]) if self.wm.atlas else ""
            self.last_step_logs.append({
                "t": now,
                "cat": "RELAY",
                "text": f"G{g.gid} ({g.faction}, {g.radio_tier}/{g.tier}) spotted {best.get('target', '')} {('near ' + place + ' ') if place else ''}— calling HQ (ETA {int(delay)}s)",
                "pos": [round(g.pos[0]), round(g.pos[1])],
            })

            # Request live dynamic SR ridge LOS from moving patrols/reserves so it's recorded for replay
            if g.radio_tier == "SR":
                pairs = []
                for other in self.wm.groups.values():
                    if (
                        other.gid != g.gid
                        and other.faction == g.faction
                        and other.combat_effective > 0
                        and math.hypot(g.pos[0] - other.pos[0], g.pos[1] - other.pos[1]) <= 2600.0
                    ):
                        pairs.append([self._pair_key(g.gid, other.gid), [g.pos[0], g.pos[1], g.pos[2] + 1.8], [other.pos[0], other.pos[1], other.pos[2] + 1.8]])
                if pairs:
                    self.pending_los_commands.append({
                        "op": "los_batch",
                        "req_id": self._next_id("rel_los"),
                        "kind": "relay",
                        "pairs": pairs[:15],
                    })

            obs_vehs: list[str] = []
            for p in confirmed:
                vc = p.get("veh_cls", "")
                if not vc:
                    continue
                vcat = self.wm.catalog.vehicle_category(vc)
                vlow = vc.lower()
                if vcat in ("AIR_SENSOR", "UAV_SENSOR") or any(k in vlow for k in ("heli", "plane", "chopper", "uh60", "ah64", "ch47", "mi8", "mi24")):
                    lbl = "helicopter/aircraft"
                elif vcat == "ARMORED_LR":
                    lbl = "armored vehicle"
                elif vcat == "ARMED_TECH":
                    lbl = "armed vehicle"
                else:
                    lbl = "vehicle"
                if lbl not in obs_vehs:
                    obs_vehs.append(lbl)

            rid = self._next_id("rel")
            self.pending_relays[rid] = PendingRelay(
                relay_id=rid,
                from_gid=g.gid,
                faction=g.faction,
                tier=g.tier,
                deliver_at=now + delay,
                raw_pos=list(best.get("pos_asl", [0.0, 0.0, 0.0])),
                engine_error=float(best.get("pos_error", 0.0)),
                target_count_true=len(confirmed),
                kind="visual_contact",
                origin=g.origin,
                observed_vehs=obs_vehs,
            )

    def _process_blast(self, bid: str, binfo: dict[str, Any], now: float) -> None:
        binfo["processed"] = True
        bpos = [float(v) for v in binfo.get("pos", [0, 0, 0])]
        bcls = str(binfo.get("cls") or "")
        bcat = self.wm.catalog.vehicle_category(bcls) if bcls else ""
        cls_l = bcls.lower()
        is_air_wreck = (
            bcat in ("AIR_SENSOR", "UAV_SENSOR")
            or any(k in cls_l for k in ("heli", "plane", "uav", "jet", "chopper", "ah64", "uh60", "mi8", "mi24", "ka52", "ch47"))
        )
        los_map = self.wm.blast_los.get(bid, {})
        best_obs: GroupState | None = None
        best_reason = ""
        best_saw = False
        best_dist = 99999.0

        for g in self.wm.groups.values():
            if not self.wm.is_enemy_side(g.side) or g.combat_effective <= 0:
                continue
            if not self.group_can_reach_command(g):
                continue
            d = math.hypot(g.pos[0] - bpos[0], g.pos[1] - bpos[1])
            is_air = g.veh_cat in ("AIR_SENSOR", "UAV_SENSOR")
            heard = d <= 1600.0
            if g.gid in los_map:
                saw = los_map[g.gid] and (d <= (6000.0 if is_air else 3000.0))
            elif self.wm.atlas is not None:
                saw = (d <= (6000.0 if is_air else 3000.0)) and self.wm.atlas.terrain_los_fallback(g.pos, [bpos[0], bpos[1], bpos[2] + 2.0])
            else:
                saw = False
            if (heard or saw) and d < best_dist:
                best_dist = d
                best_obs = g
                best_saw = saw
                best_reason = "airborne visual" if (is_air and saw) else ("visual smoke/blast" if saw else "heard explosion")

        if best_obs is None:
            return
        lo, hi = RELAY_DELAYS.get(best_obs.tier, (12.0, 30.0))
        delay = self.rng.uniform(lo, hi)
        rid = self._next_id("blst")
        blast_tag = f"blast_air_crash:{best_reason}" if (is_air_wreck and best_saw) else f"blast_observed:{best_reason}"
        self.pending_relays[rid] = PendingRelay(
            relay_id=rid,
            from_gid=best_obs.gid,
            faction=best_obs.faction,
            tier=best_obs.tier,
            deliver_at=now + delay,
            raw_pos=bpos,
            engine_error=max(80.0, best_dist * 0.12),
            target_count_true=0,
            kind=blast_tag,
            origin=best_obs.origin,
        )
        evt_lbl = "aircraft crash" if (is_air_wreck and best_saw) else "blast"
        self.last_step_logs.append({
            "t": now,
            "cat": "RELAY",
            "text": f"G{best_obs.gid} ({best_obs.faction}, {best_obs.radio_tier}/{best_obs.tier}) detected {evt_lbl} ({best_reason}) — calling HQ (ETA {int(delay)}s)",
            "pos": [round(bpos[0]), round(bpos[1])],
        })

    def _process_shot(self, sdata: dict[str, Any], now: float) -> None:
        if not sdata.get("player"):
            return
        spos = [float(v) for v in sdata.get("pos", [0, 0, 0])]
        if len(spos) < 2:
            return
        if self.battlefield is not None:
            near_b = self.battlefield._nearest_battle(spos, 350.0)
            if near_b is not None and (near_b.ever_sustained or bool(near_b.blasts)):
                return
        sup = bool(sdata.get("sup", False))
        heavy = bool(sdata.get("heavy", False))
        loud = "h" if heavy else ("s" if sup else "l")
        cell_key = (math.floor(spos[0] / 300.0), math.floor(spos[1] / 300.0), loud)
        if (now - self._last_shot_cell.get(cell_key, -999.0)) < 5.0:
            return
        self._last_shot_cell[cell_key] = now
        base_hear_r = 1200.0 if heavy else (160.0 if sup else 550.0)

        candidates: list[tuple[float, GroupState]] = []
        for g in self.wm.groups.values():
            if not self.wm.is_enemy_side(g.side) or g.combat_effective <= 0:
                continue
            d = math.hypot(g.pos[0] - spos[0], g.pos[1] - spos[1])
            if d > base_hear_r:
                continue
            if not self.group_can_reach_command(g):
                continue
            last_a = self._last_acoustic_relay_by_gid.get(g.gid, -999.0)
            last_v = self._last_visual_relay_by_gid.get(g.gid, -999.0)
            if (now - last_a) < 60.0 or (now - last_v) < 30.0:
                continue
            eff_hear_r = base_hear_r
            if self.wm.atlas is not None and d > 120.0 and not self.wm.atlas.terrain_los_fallback(g.pos, spos):
                eff_hear_r = base_hear_r * 0.65
            if d <= eff_hear_r:
                candidates.append((d, g))

        if not candidates:
            return
        candidates.sort(key=lambda item: (item[0], item[1].gid))
        d, g = candidates[0]
        self._last_acoustic_relay_by_gid[g.gid] = now
        lo, hi = RELAY_DELAYS.get(g.tier, (12.0, 30.0))
        delay = self.rng.uniform(lo, hi)
        rid = self._next_id("acou")
        self.pending_relays[rid] = PendingRelay(
            relay_id=rid,
            from_gid=g.gid,
            faction=g.faction,
            tier=g.tier,
            deliver_at=now + delay,
            raw_pos=spos,
            engine_error=max(150.0, d * 0.35),
            target_count_true=0,
            kind="acoustic_fire",
            origin=g.origin,
        )
        self.last_step_logs.append({
            "t": now,
            "cat": "RELAY",
            "text": f"G{g.gid} ({g.faction}, {g.radio_tier}/{g.tier}) heard gunfire ({int(d)}m) — calling HQ (ETA {int(delay)}s)",
            "pos": [round(spos[0]), round(spos[1])],
        })

    def _process_battle_reports(self, now: float) -> None:
        """Radio-capable groups that hear/see a sustained battle report it to HQ once per coarse phase change."""
        bf = self.battlefield
        if bf is None:
            return
        intensity_rank = {"light": 0, "moderate": 1, "heavy": 2}
        for b in bf.active_battles(now, max_idle=150.0):
            if not b.ever_sustained and not b.blasts:
                continue
            state = bf.defender_state(b, now)
            trend = b.trend(now)
            if trend == "quiet" and (now - b.last_loud_t) < 120.0:
                trend = "fading"
            intensity = b.intensity(now)
            last = self._battle_report_state.get(b.battle_id)
            if last is not None:
                # Hysteresis: report only on defender-state change, intensity escalation, or the fight going quiet
                l_state, l_quiet, l_int = last[0]
                quiet_flip = (trend == "quiet") != (l_quiet == "quiet")
                changed = (
                    state != l_state
                    or quiet_flip
                    or intensity_rank.get(intensity, 0) > intensity_rank.get(l_int, 0)
                )
                min_gap = 60.0 if (quiet_flip and trend == "quiet") else 120.0
                if not changed or (now - last[1]) < min_gap:
                    continue
            elif trend == "quiet":
                continue
            key = (state, "quiet" if trend == "quiet" else "active", intensity)
            if any(
                r.kind == "battle" and not r.delivered and not r.cancelled and r.meta.get("battle_id") == b.battle_id
                for r in self.pending_relays.values()
            ):
                continue
            best: tuple[int, float, GroupState] | None = None
            for gid, aw in bf.awareness.items():
                if aw.battle_id != b.battle_id or aw.level < 1:
                    continue
                g = self.wm.groups.get(gid)
                if g is None or g.combat_effective <= 0 or not self.group_can_reach_command(g):
                    continue
                if best is None or (aw.level, -aw.dist) > (best[0], -best[1]):
                    best = (aw.level, aw.dist, g)
            if best is None:
                continue
            _, dist, g = best
            lo, hi = RELAY_DELAYS.get(g.tier, (12.0, 30.0))
            delay = self.rng.uniform(lo, hi)
            rid = self._next_id("btl")
            self.pending_relays[rid] = PendingRelay(
                relay_id=rid,
                from_gid=g.gid,
                faction=g.faction,
                tier=g.tier,
                deliver_at=now + delay,
                raw_pos=[b.pos[0], b.pos[1], b.pos[2]],
                engine_error=max(80.0, dist * 0.15),
                target_count_true=b.attacker_count(now),
                kind="battle",
                origin=g.origin,
                meta={
                    "battle_id": b.battle_id,
                    "state_key": key,
                    "trend": trend,
                    "state": state,
                    "intensity": intensity,
                    "duration_s": int(b.duration(now)),
                    "cues": b.cues(now),
                },
            )
            self.last_step_logs.append({
                "t": now,
                "cat": "RELAY",
                "text": f"G{g.gid} ({g.faction}, {g.radio_tier}/{g.tier}) reporting battle {b.battle_id} ({intensity}, {trend}, defenders {state}) — ETA {int(delay)}s",
                "pos": [round(b.pos[0]), round(b.pos[1])],
            })

    def note_local_move(self, g: GroupState, reaction: str, target: list[Any], battle_id: str) -> None:
        """A unit moving on its own initiative reports it to HQ only if it (or a shout-range peer) has a radio path."""
        if g.combat_effective <= 0 or not self.group_can_reach_command(g):
            return
        now = self.wm.mission_time
        lo, hi = RELAY_DELAYS.get(g.tier, (12.0, 30.0))
        rid = self._next_id("lmv")
        self.pending_relays[rid] = PendingRelay(
            relay_id=rid,
            from_gid=g.gid,
            faction=g.faction,
            tier=g.tier,
            deliver_at=now + self.rng.uniform(lo, hi),
            raw_pos=[float(target[0]), float(target[1]), 0.0],
            engine_error=0.0,
            target_count_true=0,
            kind="local_move",
            origin=g.origin,
            meta={"reaction": reaction, "battle_id": battle_id},
        )

    def cancel_local_move(self, gid: int) -> None:
        for rel in self.pending_relays.values():
            if rel.kind == "local_move" and rel.from_gid == gid and not rel.delivered:
                rel.cancelled = True

    def _materialize_intel(self, rel: PendingRelay, grp: GroupState, now: float) -> CommanderIntelItem:
        if rel.kind == "local_move":
            return self._materialize_local_move(rel, grp, now)
        nlo, nhi = NOISE_RADIUS_M.get(rel.tier, (100.0, 150.0))
        noise_r = self.rng.uniform(nlo, nhi) + rel.engine_error
        ang = self.rng.uniform(0.0, math.tau)
        # Sample inside the uncertainty disk (not on the exact circumference)
        offset_r = noise_r * math.sqrt(self.rng.random())
        rx = rel.raw_pos[0] + math.cos(ang) * offset_r
        ry = rel.raw_pos[1] + math.sin(ang) * offset_r
        rep_pos = [round(rx), round(ry)]

        place = self.wm.atlas.describe_pos(rx, ry) if self.wm.atlas else f"[{int(rx)},{int(ry)}]"
        brg = bearing_str(rx - grp.pos[0], ry - grp.pos[1])
        dist = int(round(math.hypot(rx - grp.pos[0], ry - grp.pos[1]) / 50.0) * 50)

        if rel.kind == "visual_contact":
            veh_tag = f" ({', '.join(rel.observed_vehs)})" if rel.observed_vehs else ""
            if rel.tier == "LOW":
                est_cnt = max(2, round(rel.target_count_true * self.rng.uniform(1.2, 2.5)))
                low_veh = f" with {', '.join(rel.observed_vehs)}" if rel.observed_vehs else ""
                distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: 'Hostiles{low_veh} spotted ~{dist}m {brg} near {place}! Looks like {est_cnt}+ fighters!'"
            elif rel.tier == "NORM":
                est_cnt = max(1, rel.target_count_true + self.rng.randint(-1, 2))
                distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: Contact ~{est_cnt} NATO{veh_tag} near {place} (±{int(noise_r)}m)."
            else:
                distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: SALUTE — {rel.target_count_true} hostile{veh_tag} at {place} ({int(rx)},{int(ry)} ±{int(noise_r)}m)."
            truth = f"True visual contact by G{grp.gid} ({rel.target_count_true} WEST{veh_tag} @ {int(rel.raw_pos[0])},{int(rel.raw_pos[1])}, engineErr={rel.engine_error:.1f}m)."
            kind = "contact"
        elif rel.kind.startswith("blast_air_crash"):
            how = rel.kind.split(":", 1)[1]
            distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: Downed aircraft/helicopter crash ({how}) ~{dist}m {brg} near {place}."
            truth = f"Downed aircraft crash at {int(rel.raw_pos[0])},{int(rel.raw_pos[1])} detected by G{grp.gid} via {how}."
            kind = "blast"
        elif rel.kind.startswith("blast_observed"):
            how = rel.kind.split(":", 1)[1]
            distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: Explosion/smoke ({how}) ~{dist}m {brg} near {place}."
            truth = f"Blast at {int(rel.raw_pos[0])},{int(rel.raw_pos[1])} detected by G{grp.gid} via {how}."
            kind = "blast"
        elif rel.kind == "battle":
            m = rel.meta
            trend_txt = {"rising": "intensifying", "steady": "ongoing", "fading": "dying down", "quiet": "gone quiet"}.get(str(m.get("trend")), "ongoing")
            state_txt = {
                "holding": "our people are holding",
                "shaken": "our people are taking losses",
                "broken": "our side is badly mauled",
                "overrun": "no friendly fire heard anymore",
                "retreating": "our people are falling back",
            }.get(str(m.get("state")), "no friendly position there")
            if rel.tier == "LOW":
                distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: 'Big shooting ~{dist}m {brg} toward {place}, {trend_txt}! {state_txt.capitalize()}!'"
            else:
                dur_min = max(1, round(int(m.get("duration_s", 0)) / 60.0))
                cues = ", ".join(m.get("cues") or []) or "gunfire"
                distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: {str(m.get('intensity', 'light')).capitalize()} firefight ~{dist}m {brg} near {place} for ~{dur_min} min ({cues}), {trend_txt}; {state_txt}."
            truth = f"Battle {m.get('battle_id')} at {int(rel.raw_pos[0])},{int(rel.raw_pos[1])} heard by G{grp.gid} ({m.get('intensity')}, {m.get('trend')}, defenders {m.get('state')})."
            kind = "battle"
        else:
            distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: Heard gunfire ~{dist}m {brg} toward {place}, no visual."
            truth = f"Player gunfire at {int(rel.raw_pos[0])},{int(rel.raw_pos[1])} heard by G{grp.gid}."
            kind = "acoustic"

        return CommanderIntelItem(
            intel_id=rel.relay_id,
            t=now,
            kind=kind,
            source_gid=grp.gid,
            source_site=grp.site_id,
            faction=rel.faction,
            tier=rel.tier,
            reported_pos=rep_pos,
            uncertainty_m=round(noise_r, 1),
            distorted_text=distorted,
            ground_truth_text=truth,
            origin=rel.origin,
            sender_eff=grp.combat_effective,
            sender_pos=[round(grp.pos[0]), round(grp.pos[1])],
            sender_radio=grp.radio_tier,
            sender_tactic=grp.lambs_tactic or grp.lambs_task or grp.behaviour,
            sender_role=grp.role,
            sender_veh_cls=grp.veh_cls,
            sender_at=grp.has_at,
            sender_veh_mob=grp.veh_can_move,
            sender_veh_gun=grp.veh_can_fire,
            sender_mortar_ammo=grp.mortar_ammo,
            sender_mortar_types=list(grp.mortar_types),
            battle_id=str(rel.meta.get("battle_id", "")) if kind == "battle" else "",
            battle_trend=str(rel.meta.get("trend", "")) if kind == "battle" else "",
            battle_state=str(rel.meta.get("state", "")) if kind == "battle" else "",
            battle_intensity=str(rel.meta.get("intensity", "")) if kind == "battle" else "",
            battle_duration_s=int(rel.meta.get("duration_s", 0)) if kind == "battle" else 0,
        )

    def _materialize_local_move(self, rel: PendingRelay, grp: GroupState, now: float) -> CommanderIntelItem:
        reaction = str(rel.meta.get("reaction", ""))
        tx, ty = rel.raw_pos[0], rel.raw_pos[1]
        place = self.wm.atlas.describe_pos(tx, ty) if self.wm.atlas else f"[{int(tx)},{int(ty)}]"
        if reaction == "release_and_cover":
            distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: Leaving our post on our own to cover {place} — heavy fighting there."
        else:
            distorted = f"[{grp.radio_tier}/{rel.tier} G{grp.gid}]: Moving toward the fighting near {place} on our own."
        return CommanderIntelItem(
            intel_id=rel.relay_id,
            t=now,
            kind="local_move",
            source_gid=grp.gid,
            source_site=grp.site_id,
            faction=rel.faction,
            tier=rel.tier,
            reported_pos=[round(tx), round(ty)],
            uncertainty_m=50.0,
            distorted_text=distorted,
            ground_truth_text=f"G{grp.gid} local initiative {reaction} toward {int(tx)},{int(ty)} (battle {rel.meta.get('battle_id', '')}).",
            origin=rel.origin,
            sender_eff=grp.combat_effective,
            sender_pos=[round(grp.pos[0]), round(grp.pos[1])],
            sender_radio=grp.radio_tier,
            sender_tactic=f"local_{reaction}",
            sender_role="MOBILE_RESERVE" if reaction == "release_and_cover" else grp.role,
            sender_veh_cls=grp.veh_cls,
            sender_at=grp.has_at,
            sender_veh_mob=grp.veh_can_move,
            sender_veh_gun=grp.veh_can_fire,
            sender_mortar_ammo=grp.mortar_ammo,
            sender_mortar_types=list(grp.mortar_types),
        )

    def _raise_site_jumpiness(self, site_id: str, level: str) -> None:
        sc = self.wm.sites.get(site_id)
        if sc is None:
            return
        if JUMPINESS_ORDER.index(level) > JUMPINESS_ORDER.index(sc.jumpiness):
            sc.jumpiness = level
            # Tighten next check-in when becoming jumpy
            if level in ("JUMPY", "COMBAT_ALERT"):
                iv = TIER_CHECKIN_JUMPY.get(sc.tier, 180.0)
                sc.next_checkin = min(sc.next_checkin, self.wm.mission_time + iv)
        sc.last_alert_time = self.wm.mission_time

    def _decay_site_jumpiness(self, now: float) -> None:
        """Gradually relax site jumpiness after prolonged quiet (scaled by site casualties)."""
        for sc in self.wm.sites.values():
            if sc.jumpiness not in JUMPINESS_DECAY_STEPS or sc.current_strength <= 0:
                continue
            next_lvl, base_wait = JUMPINESS_DECAY_STEPS[sc.jumpiness]
            # Sites that took heavy losses stay tense up to 2x longer
            loss_frac = max(0.0, (sc.start_strength - sc.current_strength) / max(1, sc.start_strength))
            wait_s = base_wait * (1.0 + loss_frac)
            if (now - sc.last_alert_time) >= wait_s:
                sc.jumpiness = next_lvl
                sc.last_alert_time = now

    def _raise_nearby_jumpiness(self, pos: list[float], faction: str, radius: float, level: str) -> None:
        for sid, sc in self.wm.sites.items():
            if sc.faction != faction:
                continue
            if math.hypot(sc.pos[0] - pos[0], sc.pos[1] - pos[1]) <= radius:
                self._raise_site_jumpiness(sid, level)
