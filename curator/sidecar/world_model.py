"""Authoritative World Model: merges phased SQF slices, events, stable GIDs, sites, and ACE medical."""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from typing import Any

from atlas import IslandAtlas, ModpackCatalog


TIER_CHECKIN_CALM = {"LOW": 1050.0, "NORM": 480.0, "HIGH": 240.0, "SUPER": 180.0}
TIER_CHECKIN_JUMPY = {"LOW": 240.0, "NORM": 150.0, "HIGH": 90.0, "SUPER": 90.0}


def derive_epoch_seed(epoch: str, default: int = 1337) -> int:
    if not epoch:
        return default
    return int(hashlib.sha256(epoch.encode("utf-8")).hexdigest()[:8], 16)


def perception_seen_age(p: dict[str, Any], now: float) -> float:
    age = p.get("seen_age")
    if age is not None:
        return float(age)
    last_seen = float(p.get("last_seen", -1.0))
    if last_seen < 0.0:
        return -1.0
    return now - last_seen


def is_fresh_visual(p: dict[str, Any], now: float, max_age: float, max_err: float = 25.0) -> bool:
    age = perception_seen_age(p, now)
    err = float(p.get("pos_error", 0.0))
    return (0.0 <= age <= max_age) and (err < max_err)


@dataclass
class PlayerState:
    uid: str
    name: str
    pos: list[float]
    alive: bool = True
    unconscious: bool = False
    cardiac_arrest: bool = False
    cardiac_since: float | None = None
    blood_volume: float = 6.0
    bleeding: float = 0.0
    open_wounds: int = 0
    fracture: bool = False
    limping: bool = False
    pain: float = 0.0
    medic_class: int = 0
    suppression: float = 0.0
    vehicle: str = ""
    veh_dmg: float = 0.0
    veh_fuel: float = 1.0


@dataclass
class GroupState:
    gid: int
    side: str
    faction: str
    tier: str
    fcoef: float
    start_count: int
    start_pos: list[float]
    first_seen: float
    count: int
    unconscious: int = 0
    captives: int = 0
    pos: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    behaviour: str = "AWARE"
    combat_mode: str = "YELLOW"
    locked: bool = False
    lambs_tactic: str = ""
    lambs_task: str = ""
    lambs_contact_until: float = 0.0
    veh_cls: str = ""
    veh_cat: str = ""
    veh_alt: float = 0.0
    veh_spd: float = 0.0
    has_lr_pack: bool = False
    has_sr_radio: bool | None = None
    has_veh_radio: bool = False
    leader_cls: str = ""
    leader_rank: str = "PRIVATE"
    waypoints: int = 0
    is_dynamic_spawn: bool = False
    scripted_qrf_active: bool = False
    role: str = "MOBILE_RESERVE"
    radio_tier: str = "NONE"
    site_id: str = ""
    perceptions: list[dict[str, Any]] = field(default_factory=list)
    last_order_time: float = -999.0
    origin: str = "mission"
    initial_duty: str = ""  # "PATROL" | "GARRISON" | "GUARD"
    in_combat_episode: bool = False
    combat_started_at: float = -1.0
    last_combat_activity: float = -1.0
    combat_duration_s: float = 0.0
    closest_contact_m: float = 9999.0
    episode_start_count: int = 0
    episode_casualties: int = 0
    last_stand_down: float = -999.0
    confirmed: bool = True

    @property
    def combat_effective(self) -> int:
        return max(0, self.count - self.unconscious - self.captives)


@dataclass
class SiteCluster:
    site_id: str
    name: str
    pos: list[float]
    faction: str
    tier: str
    gids: list[int] = field(default_factory=list)
    start_strength: int = 0
    current_strength: int = 0
    jumpiness: str = "COMPLACENT"  # COMPLACENT | WARY | JUMPY | COMBAT_ALERT
    cohesion: str = "STEADY"       # STEADY | SHAKEN | BROKEN
    next_checkin: float = 0.0
    missed_checkin_reported: bool = False
    last_checkin_ok: float = 0.0
    last_alert_time: float = -999.0
    had_comms: bool = False


class WorldModel:
    def __init__(self, catalog: ModpackCatalog, seed: int = 1337) -> None:
        self.catalog = catalog
        self.rng = random.Random(seed)
        self.atlas: IslandAtlas | None = None

        self.world: str = "Altis"
        self.world_size: int = 30720
        self.mission: str = ""
        self.op_name: str = ""
        self.epoch: str = ""
        self.run_id: int = -1
        self.has_mco_op: bool = False
        self.base_pos: list[float] = [0.0, 0.0]
        self.op_start_time: float = 0.0
        self.mission_time: float = 0.0
        self.snapshot_id: int = 0

        self.players: dict[str, PlayerState] = {}
        self.spectators: list[str] = []
        self.spectator_time: int = 240
        self.fobs: list[list[Any]] = []
        self.rally_points: list[list[Any]] = []

        self.groups: dict[int, GroupState] = {}
        self.sites: dict[str, SiteCluster] = {}
        self.tasks: list[dict[str, Any]] = []
        self.markers: list[list[Any]] = []
        self.assets: list[list[Any]] = []

        self.fps: float = 50.0
        self.total_ai: int = 0
        self.sun: float = 1.0
        self.fog: float = 0.0
        self.rain: float = 0.0
        self.date: list[int] = [2035, 7, 1, 12, 0]
        self.shout_range_m: float = 60.0
        self.supplies: dict[str, Any] = {"mags": "full", "at": "full", "med": "full"}

        self.ambient_spawns_used: int = 0
        self.isolation_seconds: float = 0.0
        self._last_iso_check: float = 0.0
        self.scripted_qrf_waves_seen: int = 0

        # Recorded LOS cache: key -> bool / (t, bool)
        self.static_sr_los: dict[str, bool] = {}
        self.blast_los: dict[str, dict[int, bool]] = {}
        self._blast_los_time: dict[str, float] = {}
        self.relay_los: dict[str, tuple[float, bool]] = {}

        # Rolling event & Zeus history
        self.recent_events: list[dict[str, Any]] = []
        self.zeus_actions: list[dict[str, Any]] = []
        self.zeus_touched_gids: dict[int, float] = {}
        self.last_zeus_edit_time: float = -999.0
        self.first_stealth_hostile_event: bool = False

        self._scan_in_progress: bool = False
        self.scan_completed: bool = False

    def reset_for_op(self, seed: int | None = None, epoch: str = "") -> None:
        if seed is not None:
            self.rng = random.Random(seed)
        if epoch:
            self.epoch = epoch
        self.mission_time = 0.0
        self.snapshot_id = 0
        self.players.clear()
        self.spectators.clear()
        self.fobs.clear()
        self.rally_points.clear()
        self.groups.clear()
        self.sites.clear()
        self.tasks.clear()
        self.markers.clear()
        self.assets.clear()
        self.static_sr_los.clear()
        self.blast_los.clear()
        self._blast_los_time.clear()
        self.relay_los.clear()
        self.recent_events.clear()
        self.zeus_actions.clear()
        self.zeus_touched_gids.clear()
        self.last_zeus_edit_time = -999.0
        self.first_stealth_hostile_event = False
        self.ambient_spawns_used = 0
        self.isolation_seconds = 0.0
        self._last_iso_check = 0.0
        self.scripted_qrf_waves_seen = 0
        self.shout_range_m = 60.0
        self.scan_completed = False

    def _classify_radio(self, g: GroupState) -> str:
        """Hardware-first + role/faction-tier radio classification (per Milestone 0)."""
        if g.side == "CIV":
            return "NONE"
        if g.has_lr_pack:
            return "LR"
        if g.veh_cat in ("ARMORED_LR", "COMMAND_LR", "AIR_SENSOR", "UAV_SENSOR"):
            return "LR"
        if g.veh_cat == "ARMED_TECH" or g.has_veh_radio:
            return "SR" if g.tier == "LOW" else "LR"

        # Physical inventory radio check (live srr from SQF) with fallback for legacy recordings
        fac_u = g.faction.upper()
        if "IND_L_F" in fac_u or "LOOTER" in fac_u:
            return "NONE"
        ldr_l = g.leader_cls.lower()
        is_leader_role = any(k in ldr_l for k in ("_sl", "_tl", "officer", "commander", "leader", "warlord")) or g.leader_rank in ("SERGEANT", "LIEUTENANT", "CAPTAIN", "MAJOR", "COLONEL")
        if g.has_sr_radio is not None:
            if not g.has_sr_radio:
                return "NONE"
            if g.tier == "LOW":
                return "SR"
            if g.tier == "NORM":
                return "LR" if (is_leader_role and g.combat_effective >= 2) else "SR"
            return "LR" if g.combat_effective >= 2 else "SR"

        # Fallback only when replaying legacy recordings without `srr`
        if g.tier == "LOW":
            if g.combat_effective >= 3 and is_leader_role:
                return "SR"
            return "NONE"
        if g.tier == "NORM":
            if is_leader_role and g.combat_effective >= 2:
                return "LR"
            return "SR" if g.combat_effective >= 1 else "NONE"
        # HIGH / SUPER
        if g.combat_effective >= 2:
            return "LR"
        return "SR" if g.combat_effective >= 1 else "NONE"

    def _classify_role(self, g: GroupState) -> str:
        if g.side == "CIV":
            return "CIVILIAN"
        if g.locked:
            return "LOCKED"
        if g.veh_cat in ("STATIC_MORTAR", "STATIC_AA", "STATIC_MG"):
            return "FIRE_SUPPORT"
        if g.scripted_qrf_active:
            # Respect SQF's authoritative QRF transit state (graduates only on dismount or arrival/combat)
            if g.veh_cat in ("AIR_SENSOR", "UAV_SENSOR"):
                return "SCRIPTED_QRF"
            if g.veh_cls == "":
                g.scripted_qrf_active = False
            else:
                return "SCRIPTED_QRF"
        if g.lambs_tactic == "taskPatrol" or g.waypoints >= 3:
            return "SCREEN_PATROL"
        return "MOBILE_RESERVE"

    def rebuild_sites(self) -> None:
        """Deterministically cluster enemy groups into tactical sites from raw roster."""
        prev_sites = dict(self.sites)
        enemy_grps = sorted(
            [g for g in self.groups.values() if g.side in ("EAST", "GUER", "INDEP") and g.start_count > 0],
            key=lambda x: x.gid,
        )
        clusters: list[list[GroupState]] = []
        for g in enemy_grps:
            placed = False
            g_looter = ("IND_L_F" in g.faction.upper()) or ("LOOTER" in g.faction.upper())
            for cl in clusters:
                cx = sum(m.start_pos[0] for m in cl) / len(cl)
                cy = sum(m.start_pos[1] for m in cl) / len(cl)
                cl_looter = ("IND_L_F" in cl[0].faction.upper()) or ("LOOTER" in cl[0].faction.upper())
                if (
                    math.hypot(g.start_pos[0] - cx, g.start_pos[1] - cy) <= 220.0
                    and cl[0].side == g.side
                    and g_looter == cl_looter
                ):
                    cl.append(g)
                    placed = True
                    break
            if not placed:
                clusters.append([g])

        tier_rank = {"LOW": 0, "NORM": 1, "HIGH": 2, "SUPER": 3}
        new_sites: dict[str, SiteCluster] = {}
        for idx, cl in enumerate(clusters, start=1):
            cx = sum(m.start_pos[0] for m in cl) / len(cl)
            cy = sum(m.start_pos[1] for m in cl) / len(cl)
            cz = self.atlas.elevation_at(cx, cy) if self.atlas else cl[0].start_pos[2]
            sid = f"site_{cl[0].gid}"
            label = self.atlas.describe_pos(cx, cy) if self.atlas else f"Site {idx}"
            start_str = sum(m.start_count for m in cl)
            cur_str = sum(m.combat_effective for m in cl)
            tier = max((m.tier for m in cl), key=lambda t: tier_rank.get(t, 1))
            fac_counts: dict[str, int] = {}
            for m in cl:
                fac_counts[m.faction] = fac_counts.get(m.faction, 0) + m.start_count
            dom_fac = max(fac_counts, key=lambda f: fac_counts[f])

            prev = prev_sites.get(sid)
            if prev is not None:
                sc = prev
                sc.gids = [m.gid for m in cl]
                sc.start_strength = max(sc.start_strength, start_str)
                sc.current_strength = cur_str
                if any(m.radio_tier in ("SR", "LR") for m in cl):
                    sc.had_comms = True
            else:
                calm_iv = TIER_CHECKIN_CALM.get(tier, 480.0)
                if "IND_L_F" in cl[0].faction.upper():
                    calm_iv = 999999.0  # Looters don't do scheduled radio check-ins
                # Randomly phased check-in clock in the World Model (independent of FSM state)
                phase = self.rng.uniform(0.1, 1.0) * calm_iv
                sc = SiteCluster(
                    site_id=sid,
                    name=label,
                    pos=[round(cx, 1), round(cy, 1), round(cz, 1)],
                    faction=dom_fac,
                    tier=tier,
                    gids=[m.gid for m in cl],
                    start_strength=start_str,
                    current_strength=cur_str,
                    next_checkin=self.mission_time + phase,
                    last_checkin_ok=self.mission_time,
                    had_comms=any(m.radio_tier in ("SR", "LR") for m in cl),
                )

            # Update cohesion from casualty ratio
            ratio = sc.current_strength / max(1, sc.start_strength)
            if ratio <= 0.25:
                sc.cohesion = "BROKEN"
            elif ratio <= (0.60 if tier == "LOW" else 0.45):
                sc.cohesion = "SHAKEN"
            else:
                sc.cohesion = "STEADY"

            for m in cl:
                m.site_id = sid
            new_sites[sid] = sc

        self.sites = new_sites

    def _is_tactical_zeus_edit(self, ed: dict[str, Any]) -> bool:
        """True if a Zeus edit touches combat/civ groups or AO units (not base/admin logistics)."""
        zgid = int(ed.get("gid", -1))
        if zgid >= 0:
            return True
        if str(ed.get("act", "")) == "waypoint_placed":
            return True
        cls_l = str(ed.get("cls") or "").lower()
        if not cls_l:
            return False
        # Ignore utility ZEN/ACE admin modules (teleport, heal, arsenal, respawn, custom helpers)
        if any(k in cls_l for k in ("teleport", "moduleheal", "modulearsenal", "modulerespawn", "zen_custom_modules_", "modulecurator")):
            return False
        # Ignore base/FOB logistics props & friendly WEST support vehicles/crates
        if cls_l.startswith(("mco_", "b_", "land_", "flagpole", "box_", "cargo", "sign_")):
            return False
        pos = ed.get("pos") or []
        if (self.base_pos[0] != 0 or self.base_pos[1] != 0) and len(pos) >= 2:
            if math.hypot(float(pos[0]) - self.base_pos[0], float(pos[1]) - self.base_pos[1]) <= 500.0:
                return False
        return True

    def ingest_packet(self, pkt: dict[str, Any]) -> list[dict[str, Any]]:
        """Apply one SQF packet and return list of high-level derived signals."""
        kind = pkt.get("k", "")
        t = float(pkt.get("t", self.mission_time))
        if t >= 0:
            self.mission_time = t
        signals: list[dict[str, Any]] = []

        if kind == "scan_meta":
            is_resync = bool(pkt.get("resync", False))
            meta = pkt.get("meta") or {}
            pkt_epoch = str(pkt.get("ep") or meta.get("epoch") or self.epoch)
            if not is_resync:
                self.reset_for_op(seed=derive_epoch_seed(pkt_epoch), epoch=pkt_epoch)
                self.mission_time = t if t >= 0 else 0.0
            else:
                if pkt_epoch:
                    self.epoch = pkt_epoch
                self.assets.clear()
            self._scan_in_progress = True
            self.world = str(pkt.get("world", self.world))
            self.world_size = int(pkt.get("worldSize", self.world_size))
            if self.atlas is None or self.atlas.world.lower() != self.world.lower():
                self.atlas = IslandAtlas.load(self.world)
            self.mission = str(pkt.get("mission", ""))
            self.op_name = str(pkt.get("opName", ""))
            self.run_id = int(pkt.get("run_id", -1))
            self.has_mco_op = bool(pkt.get("has_mco_op", False))
            bp = pkt.get("base_pos", [0, 0])
            self.base_pos = [float(bp[0]), float(bp[1])]
            self.date = pkt.get("date", self.date)
            self.sun = float(pkt.get("sun", 1.0))
            if "lambs_radio_disabled" in pkt or "lambs_share_range" in pkt or "lambs_radio_shout" in pkt:
                if bool(pkt.get("lambs_radio_disabled", False)):
                    self.shout_range_m = 0.0
                else:
                    shout_vals: list[float] = []
                    for key in ("lambs_share_range", "lambs_radio_shout"):
                        val = pkt.get(key)
                        if val is not None:
                            try:
                                shout_vals.append(max(0.0, float(val)))
                            except (TypeError, ValueError):
                                pass
                    if shout_vals:
                        self.shout_range_m = min(shout_vals)
            self.markers = pkt.get("markers", [])
            self.tasks = [
                {"id": tk[0], "state": tk[1], "title": tk[2], "desc": tk[3] if len(tk) > 3 else "", "pos": tk[4] if len(tk) > 4 else []}
                for tk in pkt.get("tasks", [])
            ]
            # Restore raw MCO_CURATOR_Meta baseline on resync (unconfirmed at count=0 until scan_groups confirms live)
            self.op_start_time = float(meta.get("opStartTime", t))
            self.ambient_spawns_used = int(meta.get("ambientSpawns", 0))
            roster = meta.get("roster") or {}
            for gid_str, row in roster.items():
                gid = int(gid_str)
                start_cnt, start_pos, first_seen, fac, sd = int(row[0]), [float(v) for v in row[1]], float(row[2]), str(row[3]), str(row[4])
                if sd not in ("EAST", "GUER", "INDEP", "CIV"):
                    continue
                is_dyn = bool(row[5]) if len(row) > 5 else False
                tier, fcoef = self.catalog.faction_tier(fac)
                if gid not in self.groups:
                    self.groups[gid] = GroupState(
                        gid=gid,
                        side=sd,
                        faction=fac,
                        tier=tier,
                        fcoef=fcoef,
                        start_count=start_cnt,
                        start_pos=start_pos,
                        first_seen=first_seen,
                        count=0,
                        pos=list(start_pos),
                        is_dynamic_spawn=is_dyn,
                        confirmed=False,
                    )
            signals.append({"type": "scan_started", "resync": is_resync, "t": t})

        elif kind == "scan_groups":
            for gd in pkt.get("g", []):
                self._upsert_group(gd, from_scan=True)

        elif kind == "scan_assets":
            self.assets.extend(pkt.get("a", []))

        elif kind == "scan_done":
            self._scan_in_progress = False
            self.scan_completed = True
            self.rebuild_sites()
            self.snapshot_id += 1
            signals.append({"type": "scan_done", "resync": bool(pkt.get("resync", False)), "t": t})

        elif kind == "slice_a":
            seen_uids = set()
            for pd in pkt.get("p", []):
                uid = str(pd.get("uid", pd.get("n", "")))
                seen_uids.add(uid)
                prev = self.players.get(uid)
                ca = bool(pd.get("ca", False))
                ca_since = None
                if ca:
                    ca_since = prev.cardiac_since if (prev and prev.cardiac_since is not None) else t
                self.players[uid] = PlayerState(
                    uid=uid,
                    name=str(pd.get("n", "")),
                    pos=[float(v) for v in pd.get("p", [0, 0, 0])],
                    alive=bool(pd.get("a", True)),
                    unconscious=bool(pd.get("u", False)),
                    cardiac_arrest=ca,
                    cardiac_since=ca_since,
                    blood_volume=float(pd.get("bv", 6.0)),
                    bleeding=float(pd.get("bl", 0.0)),
                    open_wounds=int(pd.get("ow", 0)),
                    fracture=bool(pd.get("fr", False)),
                    limping=bool(pd.get("lm", False)),
                    pain=float(pd.get("pn", 0.0)),
                    medic_class=int(pd.get("md", 0)),
                    suppression=float(pd.get("sp", 0.0)),
                    vehicle=str(pd.get("vh", "")),
                    veh_dmg=float(pd.get("vd", 0.0)),
                    veh_fuel=float(pd.get("vf", 1.0)),
                )
            for gone in list(self.players.keys()):
                if gone not in seen_uids:
                    del self.players[gone]
            self.spectators = list(pkt.get("spec", []))
            self.spectator_time = int(pkt.get("spec_t", 240))
            self.fobs = list(pkt.get("fobs", []))
            self.rally_points = list(pkt.get("rps", []))
            self._update_isolation_clock(t)
            self.snapshot_id += 1

        elif kind == "slice_b":
            for gd in pkt.get("g", []):
                self._upsert_group(gd, from_scan=False)
            if pkt.get("fin", False):
                self.rebuild_sites()
                self.snapshot_id += 1
                signals.append({"type": "oob_sweep_done", "t": t})

        elif kind == "slice_c":
            self.fps = float(pkt.get("fps", self.fps))
            self.total_ai = int(pkt.get("ai", self.total_ai))
            self.sun = float(pkt.get("sun", self.sun))
            self.fog = float(pkt.get("fog", self.fog))
            self.rain = float(pkt.get("rain", self.rain))
            self.date = pkt.get("date", self.date)
            self.supplies = pkt.get("sup", self.supplies)
            if pkt.get("tasks"):
                prev_states = {tk["id"]: tk["state"] for tk in self.tasks}
                self.tasks = [
                    {"id": tk[0], "state": tk[1], "title": tk[2], "desc": "", "pos": tk[3] if len(tk) > 3 else []}
                    for tk in pkt.get("tasks", [])
                ]
                for tk in self.tasks:
                    if prev_states.get(tk["id"]) != tk["state"] and tk["state"] in ("SUCCEEDED", "FAILED"):
                        signals.append({"type": "task_resolved", "task": tk, "t": t})
            self.snapshot_id += 1

        elif kind == "events":
            for ev in pkt.get("ev", []):
                self.recent_events.append(ev)
                if len(self.recent_events) > 250:
                    self.recent_events.pop(0)
                ek = ev.get("e", "")
                ed = ev.get("d", {})
                et = float(ev.get("t", t))
                if ek == "zeus_edit":
                    if self._is_tactical_zeus_edit(ed):
                        self.last_zeus_edit_time = et
                    self.zeus_actions.append({"t": et, **ed})
                    if len(self.zeus_actions) > 100:
                        self.zeus_actions.pop(0)
                    zgid = int(ed.get("gid", -1))
                    if zgid >= 0:
                        self.zeus_touched_gids[zgid] = et
                    signals.append({"type": "zeus_edit", "data": ed, "t": et})
                elif ek == "unit_killed":
                    if ed.get("k_player") and ed.get("side") in ("EAST", "GUER", "INDEP"):
                        self.first_stealth_hostile_event = True
                    kgid = int(ed.get("gid", -1))
                    kg = self.groups.get(kgid)
                    if kg is not None and kg.side in ("EAST", "GUER", "INDEP"):
                        self._mark_combat_activity(kg, et, casualty=True)
                    signals.append({"type": "unit_killed", "data": ed, "t": et})
                elif ek == "civ_killed":
                    signals.append({"type": "civ_killed", "data": ed, "t": et})
                elif ek == "blast":
                    bpos = ed.get("pos") or [0, 0]
                    at_base = (
                        (self.base_pos[0] != 0 or self.base_pos[1] != 0)
                        and len(bpos) >= 2
                        and math.hypot(float(bpos[0]) - self.base_pos[0], float(bpos[1]) - self.base_pos[1]) <= 500.0
                    )
                    if ed.get("k_player") and not at_base:
                        self.first_stealth_hostile_event = True
                    signals.append({"type": "blast", "data": ed, "t": et})
                elif ek == "shot":
                    sgid = int(ed.get("gid", -1))
                    sg = self.groups.get(sgid)
                    if sg is not None and sg.side in ("EAST", "GUER", "INDEP"):
                        self._mark_combat_activity(sg, et, casualty=False)
                    signals.append({"type": "shot", "data": ed, "t": et})
                elif ek == "ace_uncon":
                    signals.append({"type": "ace_uncon", "data": ed, "t": et})

        elif kind == "los_result":
            req_id = str(pkt.get("req_id", ""))
            lkind = str(pkt.get("kind", ""))
            rows = pkt.get("r", [])
            if lkind == "static_sr":
                for pid, clear in rows:
                    self.static_sr_los[str(pid)] = bool(clear)
            elif lkind == "blast":
                bucket = self.blast_los.setdefault(req_id, {})
                for gid, clear in rows:
                    bucket[int(gid)] = bool(clear)
                self._blast_los_time[req_id] = t
                if len(self.blast_los) > 64:
                    for old_id in [k for k, bt in list(self._blast_los_time.items()) if (t - bt) > 300.0]:
                        self.blast_los.pop(old_id, None)
                        self._blast_los_time.pop(old_id, None)
                signals.append({"type": "blast_los_ready", "blast_id": req_id, "t": t})
            else:
                for pid, clear in rows:
                    pk = str(pid)
                    prev = self.relay_los.get(pk)
                    if prev is None or t >= prev[0]:
                        self.relay_los[pk] = (t, bool(clear))
                if len(self.relay_los) > 512:
                    newest = sorted(self.relay_los.items(), key=lambda kv: kv[1][0], reverse=True)[:256]
                    self.relay_los = dict(newest)
                signals.append({"type": "relay_los_ready", "req_id": req_id, "t": t})

        return signals

    def _upsert_group(self, gd: dict[str, Any], from_scan: bool) -> None:
        gid = int(gd.get("gid", -1))
        if gid < 0:
            return
        cnt = int(gd.get("n", 0))
        existing = self.groups.get(gid)
        if cnt == 0:
            if existing is not None:
                existing.count = 0
                existing.unconscious = 0
                existing.perceptions = []
            return

        sd = str(gd.get("sd", "EAST"))
        fac = str(gd.get("fac", ""))
        live_fcoef = gd.get("fcoef")
        if live_fcoef is None and existing is not None and fac == existing.faction:
            tier, fcoef = existing.tier, existing.fcoef
        else:
            tier, fcoef = self.catalog.faction_tier(fac, live_fcoef)
        pos = [float(v) for v in gd.get("p", [0, 0, 0])]
        veh_cls = str(gd.get("vc", ""))
        veh_cat = self.catalog.vehicle_category(veh_cls)

        if existing is None:
            is_dyn = (not from_scan) and self.scan_completed and sd in ("EAST", "GUER", "INDEP")
            if is_dyn:
                self.scripted_qrf_waves_seen += 1
            existing = GroupState(
                gid=gid,
                side=sd,
                faction=fac,
                tier=tier,
                fcoef=fcoef,
                start_count=cnt,
                start_pos=list(pos),
                first_seen=self.mission_time,
                count=cnt,
                pos=pos,
                is_dynamic_spawn=is_dyn,
                scripted_qrf_active=is_dyn,
                confirmed=True,
            )
            self.groups[gid] = existing

        existing.confirmed = True
        existing.side = sd
        if fac:
            existing.faction = fac
            existing.tier, existing.fcoef = tier, fcoef
        existing.count = cnt
        existing.unconscious = int(gd.get("uc", existing.unconscious))
        existing.captives = int(gd.get("cap", existing.captives))
        existing.pos = pos
        existing.behaviour = str(gd.get("b", existing.behaviour))
        existing.combat_mode = str(gd.get("cm", existing.combat_mode))
        existing.locked = bool(gd.get("lk", existing.locked))
        existing.lambs_tactic = str(gd.get("lt", existing.lambs_tactic))
        existing.lambs_task = str(gd.get("ut", existing.lambs_task))
        existing.lambs_contact_until = float(gd.get("lc", existing.lambs_contact_until))
        existing.veh_cls = veh_cls
        existing.veh_cat = veh_cat
        existing.veh_alt = float(gd.get("va", existing.veh_alt))
        existing.veh_spd = float(gd.get("vs", existing.veh_spd))
        existing.has_lr_pack = bool(gd.get("lrp", existing.has_lr_pack))
        if "srr" in gd:
            existing.has_sr_radio = bool(gd["srr"])
        existing.has_veh_radio = bool(gd.get("vr", existing.has_veh_radio))
        if gd.get("ldr"):
            existing.leader_cls = str(gd["ldr"])
        if gd.get("rnk"):
            existing.leader_rank = str(gd["rnk"])
        if "wp" in gd:
            existing.waypoints = int(gd["wp"])
        if "qt" in gd:
            existing.scripted_qrf_active = bool(gd["qt"])
        if gd.get("orig"):
            existing.origin = str(gd["orig"])

        if "k" in gd:
            perceps = []
            for row in gd["k"]:
                p_entry = {
                    "target": str(row[0]),
                    "knows": float(row[1]),
                    "known_by_grp": bool(row[2]),
                    "last_seen": float(row[3]),
                    "pos_error": float(row[4]),
                    "pos_asl": [float(v) for v in row[5]],
                }
                if len(row) >= 7:
                    p_entry["seen_age"] = float(row[6])
                perceps.append(p_entry)
            existing.perceptions = perceps

        existing.radio_tier = self._classify_radio(existing)
        existing.role = self._classify_role(existing)
        if not existing.initial_duty and existing.side in ("EAST", "GUER", "INDEP"):
            lt_l = existing.lambs_tactic.lower()
            ut_l = existing.lambs_task.lower()
            if existing.role == "SCREEN_PATROL" or "patrol" in lt_l:
                existing.initial_duty = "PATROL"
            elif existing.veh_cls == "" and ("garrison" in lt_l or "garrison" in ut_l or existing.waypoints <= 1):
                existing.initial_duty = "GARRISON"
            else:
                existing.initial_duty = "GUARD"

        if existing.side in ("EAST", "GUER", "INDEP") and existing.combat_effective > 0:
            now = self.mission_time
            active_percep = [
                p for p in existing.perceptions
                if p["knows"] >= 1.5 and is_fresh_visual(p, now, 45.0)
            ]
            if active_percep:
                min_d = 9999.0
                for p in active_percep:
                    tp = p.get("pos_asl")
                    if tp and len(tp) >= 2:
                        min_d = min(min_d, math.hypot(existing.pos[0] - tp[0], existing.pos[1] - tp[1]))
                self._mark_combat_activity(existing, now, casualty=False, contact_dist=min_d)
            elif existing.behaviour == "COMBAT" and not existing.in_combat_episode:
                self._mark_combat_activity(existing, now, casualty=False)

    def _mark_combat_activity(
        self,
        g: GroupState,
        t: float,
        casualty: bool = False,
        contact_dist: float | None = None,
    ) -> None:
        if not g.in_combat_episode:
            g.in_combat_episode = True
            g.combat_started_at = t
            g.last_combat_activity = t
            g.combat_duration_s = 0.0
            g.closest_contact_m = 9999.0
            g.episode_start_count = max(1, g.combat_effective + (1 if casualty else 0))
            g.episode_casualties = 0
        else:
            dt = max(0.0, min(60.0, t - g.last_combat_activity))
            g.combat_duration_s += dt
            g.last_combat_activity = max(g.last_combat_activity, t)

        if casualty:
            g.episode_casualties += 1

        if contact_dist is not None and contact_dist < g.closest_contact_m:
            g.closest_contact_m = contact_dist
        elif contact_dist is None:
            for p in self.players.values():
                if p.alive:
                    d = math.hypot(g.pos[0] - p.pos[0], g.pos[1] - p.pos[1])
                    if d < g.closest_contact_m:
                        g.closest_contact_m = d

    def compute_stand_down_delay(self, g: GroupState) -> tuple[float, float]:
        """Map combat intensity [0..1] to stand-down cooldown [210s (3.5m) .. 1800s (30m)]."""
        base_cnt = max(1, g.episode_start_count or g.start_count)
        ep_loss = max(0.0, g.episode_casualties / base_cnt)
        total_loss = max(0.0, (g.start_count - g.combat_effective) / max(1, g.start_count))
        eff_loss = max(ep_loss, total_loss * 0.8)

        cas_score = min(1.0, (eff_loss / 0.55) ** 0.9) if eff_loss > 0 else 0.0
        prox_score = 0.25 if g.closest_contact_m <= 120.0 else (0.12 if g.closest_contact_m <= 300.0 else 0.02)
        dur_score = min(0.20, (g.combat_duration_s / 300.0) * 0.20)
        intensity = min(1.0, max(cas_score, prox_score + dur_score) + (0.15 if eff_loss > 0 else 0.0))

        delay_s = 210.0 + (1800.0 - 210.0) * (intensity ** 1.15)
        return round(delay_s, 1), round(intensity, 2)

    def collect_due_stand_downs(self) -> list[dict[str, Any]]:
        """Return combat groups ready to relax to AWARE and resume patrol/garrison."""
        now = self.mission_time
        due: list[dict[str, Any]] = []
        for g in self.groups.values():
            if g.side not in ("EAST", "GUER", "INDEP") or g.combat_effective <= 0:
                continue
            if g.locked or g.role in ("LOCKED", "FIRE_SUPPORT", "SCRIPTED_QRF", "CIVILIAN"):
                continue
            if g.gid in self.zeus_touched_gids:
                continue
            if not g.in_combat_episode:
                continue
            if (now - g.last_stand_down) < 120.0:
                continue
            # Never stand down while still having fresh visual perception of players
            if any(
                p["knows"] >= 1.5 and is_fresh_visual(p, now, 60.0)
                for p in g.perceptions
            ):
                continue
            delay_s, intensity = self.compute_stand_down_delay(g)
            quiet_s = now - g.last_combat_activity
            if quiet_s < delay_s:
                continue

            g.in_combat_episode = False
            g.last_stand_down = now
            if g.behaviour == "COMBAT" or g.lambs_tactic in ("Contact!", "taskHunt", "taskAssault", "taskCreep"):
                due.append({
                    "kind": "stand_down_group",
                    "group_id": g.gid,
                    "duty": g.initial_duty or "GARRISON",
                    "home_pos": [round(g.start_pos[0]), round(g.start_pos[1])],
                    "intensity": intensity,
                    "quiet_s": round(quiet_s),
                    "delay_s": round(delay_s),
                })
        return due

    def _update_isolation_clock(self, now: float) -> None:
        dt = max(0.0, min(30.0, now - self._last_iso_check)) if self._last_iso_check > 0 else 0.0
        self._last_iso_check = now
        if self.squad_outside_base() and self.min_dist_to_enemy_ai() > 1200.0:
            self.isolation_seconds += dt
        else:
            self.isolation_seconds = max(0.0, self.isolation_seconds - dt * 2.0)

    def squad_centroid(self) -> list[float] | None:
        alive_p = [p for p in self.players.values() if p.alive]
        if not alive_p:
            return None
        cx = sum(p.pos[0] for p in alive_p) / len(alive_p)
        cy = sum(p.pos[1] for p in alive_p) / len(alive_p)
        cz = sum(p.pos[2] for p in alive_p) / len(alive_p)
        return [round(cx, 1), round(cy, 1), round(cz, 1)]

    def squad_outside_base(self) -> bool:
        c = self.squad_centroid()
        if not c:
            return False
        if self.base_pos[0] == 0 and self.base_pos[1] == 0:
            return True
        return math.hypot(c[0] - self.base_pos[0], c[1] - self.base_pos[1]) > 500.0

    def min_dist_to_enemy_ai(self) -> float:
        c = self.squad_centroid()
        if not c:
            return 0.0
        best = 99999.0
        for g in self.groups.values():
            if g.side in ("EAST", "GUER", "INDEP") and g.combat_effective > 0:
                d = math.hypot(g.pos[0] - c[0], g.pos[1] - c[1])
                if d < best:
                    best = d
        return best

    def ace_medical_summary(self) -> dict[str, Any]:
        total = max(1, len(self.players) + len(self.spectators))
        uncon = sum(1 for p in self.players.values() if p.alive and p.unconscious)
        cardiac = sum(1 for p in self.players.values() if p.alive and p.cardiac_arrest)
        bleeding = sum(1 for p in self.players.values() if p.alive and p.bleeding > 0.01)
        limping = sum(1 for p in self.players.values() if p.alive and p.limping)
        specs = len(self.spectators)
        medics = [p for p in self.players.values() if p.medic_class > 0]
        medic_down = bool(medics) and all((not m.alive) or m.unconscious for m in medics)
        ineffective_ratio = (uncon + specs) / total

        if cardiac > 0 or medic_down or ineffective_ratio >= 0.35 or (uncon >= 2 and bleeding >= 2):
            band = "CRITICAL_CASUALTIES"
        elif uncon > 0 or bleeding >= 2 or specs >= 2:
            band = "STRAINED"
        elif bleeding > 0 or limping > 0:
            band = "LIGHT_WOUNDS"
        else:
            band = "HEALTHY"

        return {
            "band": band,
            "total": total,
            "alive": sum(1 for p in self.players.values() if p.alive),
            "unconscious": uncon,
            "cardiac_arrest": cardiac,
            "bleeding": bleeding,
            "limping": limping,
            "spectators": specs,
            "medic_down": medic_down,
        }

    def enemy_loss_ratio(self) -> float:
        start = sum(g.start_count for g in self.groups.values() if g.side in ("EAST", "GUER", "INDEP"))
        cur = sum(g.combat_effective for g in self.groups.values() if g.side in ("EAST", "GUER", "INDEP"))
        if start <= 0:
            return 0.0
        return max(0.0, min(1.0, 1.0 - (cur / start)))

    def primary_tasks_complete(self) -> bool:
        if not self.tasks:
            return False
        return all(tk["state"] in ("SUCCEEDED", "FAILED", "CANCELED") for tk in self.tasks)
