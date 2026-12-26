"""Authoritative World Model: merges phased SQF slices, events, stable GIDs, sites, and ACE medical."""

from __future__ import annotations

import contextlib
import hashlib
import math
import random
from dataclasses import dataclass, field
from typing import Any

from atlas import IslandAtlas, ModpackCatalog
from schemas import AceMedicalSummary, PerceptionEntry

ENEMY_SIDES = ("EAST", "GUER", "INDEP")
TIER_CHECKIN_CALM = {"LOW": 1050.0, "NORM": 480.0, "HIGH": 240.0, "SUPER": 180.0}
TIER_CHECKIN_JUMPY = {"LOW": 240.0, "NORM": 150.0, "HIGH": 90.0, "SUPER": 90.0}
JUMPINESS_ORDER = ("COMPLACENT", "WARY", "JUMPY", "COMBAT_ALERT")
JUMPINESS_DECAY_STEPS = {
    "COMBAT_ALERT": ("JUMPY", 600.0),
    "JUMPY": ("WARY", 900.0),
    "WARY": ("COMPLACENT", 1200.0),
}


def is_looter_faction(faction: str) -> bool:
    u = faction.upper()
    return ("IND_L_F" in u) or ("LOOTER" in u)


def compute_cohesion(cur_strength: int, start_strength: int, tier: str) -> str:
    ratio = cur_strength / max(1, start_strength)
    if ratio <= 0.25:
        return "BROKEN"
    if ratio <= (0.60 if tier == "LOW" else 0.45):
        return "SHAKEN"
    return "STEADY"


def sector_leash_m(tier: str, is_mobile_veh: bool) -> float:
    return (2500.0 if tier == "LOW" else 3500.0) if is_mobile_veh else 2000.0


def derive_epoch_seed(epoch: str, default: int = 1337) -> int:
    if not epoch:
        return default
    return int(hashlib.sha256(epoch.encode("utf-8")).hexdigest()[:8], 16)


def perception_seen_age(p: PerceptionEntry, now: float) -> float:
    sat = p.get("seen_at")
    if sat is not None:
        sat_f = float(sat)
        return -1.0 if sat_f < 0.0 else max(0.0, now - sat_f)
    age = p.get("seen_age")
    if age is not None:
        return float(age)
    last_seen = float(p.get("last_seen", -1.0))
    if last_seen < 0.0:
        return -1.0
    return now - last_seen


def is_fresh_visual(p: PerceptionEntry, now: float, max_age: float, max_err: float = 25.0) -> bool:
    age = perception_seen_age(p, now)
    err = float(p.get("pos_error", 0.0))
    return (0.0 <= age <= max_age) and (err < max_err)


def _unwrap_task_str(val: Any) -> str:
    if isinstance(val, list):
        return str(val[0]) if val else ""
    return str(val) if val is not None else ""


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
    veh_id: str = ""
    veh_dmg: float = 0.0
    veh_fuel: float = 1.0
    group_id: str = ""
    team: str = "MAIN"
    direction: int = 0
    turret_dir: int | None = None
    spectator: bool = False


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
    direction: int = 0
    turret_dir: int | None = None
    units: list[list[Any]] = field(default_factory=list)
    behaviour: str = "AWARE"
    locked: bool = False
    lambs_tactic: str = ""
    lambs_task: str = ""
    veh_cls: str = ""
    veh_cat: str = ""
    veh_id: str = ""
    has_lr_pack: bool = False
    has_sr_radio: bool | None = None
    has_veh_radio: bool = False
    has_nvg: bool = False
    has_at: bool = False
    veh_can_move: bool = True
    veh_can_fire: bool = True
    mortar_ammo: int = -1
    mortar_types: list[str] = field(default_factory=list)
    leader_cls: str = ""
    leader_rank: str = "PRIVATE"
    waypoints: int = 0
    is_dynamic_spawn: bool = False
    scripted_qrf_active: bool = False
    role: str = "MOBILE_RESERVE"
    radio_tier: str = "NONE"
    site_id: str = ""
    perceptions: list[PerceptionEntry] = field(default_factory=list)
    last_order_time: float = -999.0
    last_ordered_pos: list[float] | None = None
    last_sweep_seen: int = -1
    missed_sweeps: int = 0
    last_obs_t: float = -1.0
    explicit_eff: int | None = None
    origin: str = "mission"
    initial_duty: str = ""  # "PATROL" | "GARRISON" | "GUARD"
    in_combat_episode: bool = False
    last_combat_activity: float = -1.0
    combat_duration_s: float = 0.0
    closest_contact_m: float = 9999.0
    episode_start_count: int = 0
    episode_casualties: int = 0
    last_stand_down: float = -999.0
    confirmed: bool = True
    lock_reason: str = ""      # raw SQF `lkr` (explicit|captive|sleeper|hvt|garrison|triggerman|spotter|pinned)
    lock_class: str = ""       # derived: "" | explicit | captive | sleeper | hvt | garrison | triggerman | spotter | core | satellite | pinned
    objective_id: str = ""
    objective_role: str = ""   # "core" | "satellite" | ""
    mission_role: str = ""     # explicit mission tag: "" | "reserve" | "c2_hub"
    last_order_kind: str = ""

    @property
    def combat_effective(self) -> int:
        if self.explicit_eff is not None:
            return max(0, min(self.count, self.explicit_eff))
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
    hq_known: bool = True


@dataclass
class Objective:
    obj_id: str
    name: str
    anchor: list[float]
    site_id: str
    source: str  # "task" | "hidden"
    radius: float


LOCK_STAY_CLASSES = ("explicit", "captive", "sleeper", "hvt", "garrison", "triggerman", "spotter", "overwatch", "core", "pinned")
OBJ_CORE_RADIUS_M = 250.0
OBJ_ORBIT_RADIUS_M = 800.0
_DONE_TASK_STATES = ("SUCCEEDED", "FAILED", "CANCELED")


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
        self.has_mco_op: bool = False
        self.enemy_sides: set[str] = set(ENEMY_SIDES)
        self.op_start_time: float = 0.0
        self.base_pos: list[float] = [0.0, 0.0]
        self.mission_time: float = 0.0
        self.snapshot_id: int = 0

        self.players: dict[str, PlayerState] = {}
        self._player_obs_t: dict[str, float] = {}
        self.spectators: list[str] = []
        self.fobs: list[list[Any]] = []
        self.rally_points: list[list[Any]] = []

        self.groups: dict[int, GroupState] = {}
        self.sites: dict[str, SiteCluster] = {}
        self.objectives: dict[str, Objective] = {}
        self.lkr_live: bool = False
        self.tasks: list[dict[str, Any]] = []
        self.markers: list[Any] = []
        self.class_names: dict[str, str] = {}
        self.packet_defaults: dict[str, dict[str, Any]] = {}
        self.assets: list[list[Any]] = []
        self.recent_ordnance: list[dict[str, Any]] = []
        self.recent_kills: list[dict[str, Any]] = []
        self.recent_shots: list[dict[str, Any]] = []
        self.recent_blasts: list[dict[str, Any]] = []
        self.recent_uncon: list[dict[str, Any]] = []
        self.player_trails: dict[str, list[list[Any]]] = {}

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
        self.scan_completed: bool = False
        self._completed_sweeps: int = 0

    def reset_for_op(self, seed: int | None = None, epoch: str = "") -> None:
        if seed is not None:
            self.rng = random.Random(seed)
        if epoch:
            self.epoch = epoch
        self.mission_time = 0.0
        self.snapshot_id = 0
        self.players.clear()
        self._player_obs_t.clear()
        self.spectators.clear()
        self.fobs.clear()
        self.rally_points.clear()
        self.groups.clear()
        self.sites.clear()
        self.objectives.clear()
        self.lkr_live = False
        self.tasks.clear()
        self.markers.clear()
        self.class_names.clear()
        self.packet_defaults.clear()
        self.assets.clear()
        self.recent_ordnance.clear()
        self.recent_kills.clear()
        self.recent_shots.clear()
        self.recent_blasts.clear()
        self.recent_uncon.clear()
        self.player_trails.clear()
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
        self.enemy_sides = set(ENEMY_SIDES)
        self.op_start_time = 0.0
        self.scan_completed = False
        self._completed_sweeps = 0

    def is_enemy_side(self, sd: str) -> bool:
        return sd in self.enemy_sides

    def _record_player_trail(self, uid: str, t: float, pos: list[float], veh: str, team: str, alive: bool) -> None:
        if not uid or len(pos) < 2 or (pos[0] == 0.0 and pos[1] == 0.0):
            return
        pt_t = round(float(t), 1)
        px = round(float(pos[0]))
        py = round(float(pos[1]))
        vh_flag = 1 if veh else 0
        tm = team or "MAIN"
        al_flag = 1 if alive else 0
        pts = self.player_trails.setdefault(uid, [])
        if pts:
            prev = pts[-1]
            if pt_t < float(prev[0]):
                return
            moved = math.hypot(px - float(prev[1]), py - float(prev[2]))
            if moved < 8.0 and prev[3] == vh_flag and prev[4] == tm and prev[5] == al_flag:
                return
        pts.append([pt_t, px, py, vh_flag, tm, al_flag])
        if len(pts) > 2400:
            pts.pop(0)

    def _find_player(self, uid: str, name: str) -> PlayerState | None:
        if uid and uid in self.players:
            return self.players[uid]
        if name:
            for p in self.players.values():
                if p.name == name:
                    return p
        return None

    @staticmethod
    def _valid_pos(pos: Any) -> list[float] | None:
        if not isinstance(pos, list) or len(pos) < 2:
            return None
        x, y = float(pos[0]), float(pos[1])
        if x == 0.0 and y == 0.0:
            return None
        return [x, y, float(pos[2])] if len(pos) > 2 else [x, y]

    @staticmethod
    def _prune_group_unit(
        units: list[list[Any]],
        pos: list[float] | None,
        target_count: int,
        max_dist: float = 25.0,
        unit_id: int | None = None,
    ) -> None:
        if not units:
            return
        if unit_id is not None and unit_id >= 0:
            for i, u in enumerate(units):
                if isinstance(u, list) and len(u) >= 6 and u[5] == unit_id:
                    units.pop(i)
                    return
        if pos is not None:
            best_i = -1
            best_d = 1e9
            for i, u in enumerate(units):
                if isinstance(u, list) and len(u) >= 2:
                    d = math.hypot(float(u[0]) - pos[0], float(u[1]) - pos[1])
                    if d < best_d:
                        best_d = d
                        best_i = i
            if best_i >= 0 and (best_d <= max_dist or len(units) > target_count):
                units.pop(best_i)
                return
        if len(units) > target_count:
            units.pop()

    @staticmethod
    def _set_group_unit_state(
        units: list[list[Any]],
        pos: list[float] | None,
        state: int,
        max_dist: float = 25.0,
        unit_id: int | None = None,
    ) -> None:
        if not units:
            return
        if unit_id is not None and unit_id >= 0:
            for i, u in enumerate(units):
                if isinstance(u, list) and len(u) >= 6 and u[5] == unit_id:
                    units[i] = list(units[i])
                    units[i][3] = state
                    return
        if pos is None:
            return
        best_i = -1
        best_d = max_dist
        for i, u in enumerate(units):
            if isinstance(u, list) and len(u) >= 4:
                d = math.hypot(float(u[0]) - pos[0], float(u[1]) - pos[1])
                if d <= best_d:
                    best_d = d
                    best_i = i
        if best_i >= 0:
            units[best_i] = list(units[best_i])
            units[best_i][3] = state

    def _anchor_player_pos(
        self,
        uid: str,
        name: str,
        pos: list[float] | None,
        et: float,
        direction: int | None = None,
        turret_dir: int | None = None,
    ) -> None:
        if pos is None:
            return
        p = self._find_player(uid, name)
        if p is None or not p.alive or et < self._player_obs_t.get(p.uid, -1.0):
            return
        p.pos = [pos[0], pos[1], pos[2] if len(pos) > 2 else p.pos[2]]
        if direction is not None and not p.vehicle:
            p.direction = direction
        if turret_dir is not None and p.vehicle:
            p.turret_dir = turret_dir
        self._player_obs_t[p.uid] = et
        if p.veh_id:
            for c in self.players.values():
                if c.uid != p.uid and c.alive and c.veh_id == p.veh_id and et >= self._player_obs_t.get(c.uid, -1.0):
                    c.pos = [pos[0], pos[1], pos[2] if len(pos) > 2 else c.pos[2]]
                    if turret_dir is not None:
                        c.turret_dir = turret_dir
                    self._player_obs_t[c.uid] = et

    def _apply_task_state(
        self,
        tid: str,
        state: str,
        title: str,
        desc: str,
        pos: Any,
    ) -> dict[str, Any] | None:
        if not tid or not state:
            return None
        pos_clean = list(pos) if isinstance(pos, list) and len(pos) >= 2 else []
        for tk in self.tasks:
            if tk["id"] == tid:
                prev_st = tk["state"]
                tk["state"] = state
                if title and (not tk.get("title") or tk["title"] == tid):
                    tk["title"] = title
                if desc:
                    tk["desc"] = desc
                if pos_clean and not tk.get("pos"):
                    tk["pos"] = pos_clean
                if prev_st != state and state in ("SUCCEEDED", "FAILED"):
                    return tk
                return None
        tk = {"id": tid, "state": state, "title": title or tid, "desc": desc, "pos": pos_clean}
        self.tasks.append(tk)
        return tk if state in ("SUCCEEDED", "FAILED") else None

    def _classify_radio(self, g: GroupState) -> str:
        """Hardware-first + role/faction-tier radio classification (per Milestone 0)."""
        if g.side in ("CIV", "WEST"):
            return "NONE"
        if g.has_lr_pack:
            return "LR"
        if g.has_veh_radio:
            if g.veh_cat in ("ARMORED_LR", "COMMAND_LR", "AIR_SENSOR", "UAV_SENSOR"):
                return "LR"
            return "SR" if g.tier == "LOW" else "LR"
        if g.has_sr_radio is None:
            # Legacy recording fallback (recordings without live srr/vr flags)
            if g.veh_cat in ("ARMORED_LR", "COMMAND_LR", "AIR_SENSOR", "UAV_SENSOR"):
                return "LR"
            if g.veh_cat == "ARMED_TECH":
                return "SR" if g.tier == "LOW" else "LR"

        # Physical inventory radio check (live srr from SQF) with fallback for legacy recordings
        if is_looter_faction(g.faction):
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
        if g.side == "WEST":
            return "FRIENDLY"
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
        if g.veh_cat in ("AIR_SENSOR", "UAV_SENSOR"):
            return "LOCKED"
        if g.lambs_tactic == "taskPatrol" or g.waypoints >= 3:
            return "SCREEN_PATROL"
        return "MOBILE_RESERVE"

    def rebuild_sites(self, baseline: bool = False) -> None:
        """Deterministically cluster enemy groups into tactical sites from raw roster."""
        prev_sites = dict(self.sites)
        enemy_grps = sorted(
            [g for g in self.groups.values() if self.is_enemy_side(g.side) and g.start_count > 0],
            key=lambda x: x.gid,
        )
        clusters: list[list[GroupState]] = []
        for g in enemy_grps:
            placed = False
            g_looter = is_looter_faction(g.faction)
            for cl in clusters:
                cx = sum(m.start_pos[0] for m in cl) / len(cl)
                cy = sum(m.start_pos[1] for m in cl) / len(cl)
                cl_looter = is_looter_faction(cl[0].faction)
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
            sid = f"site_{cl[0].gid}"
            start_str = sum(m.start_count for m in cl)
            cur_str = sum(m.combat_effective for m in cl)
            tier_pool = [m for m in cl if m.veh_cat not in ("AIR_SENSOR", "UAV_SENSOR")] or cl
            tier = max((m.tier for m in tier_pool), key=lambda t: tier_rank.get(t, 1))

            prev = prev_sites.get(sid)
            if prev is not None:
                sc = prev
                sc.gids = [m.gid for m in cl]
                sc.start_strength = max(sc.start_strength, start_str)
                sc.current_strength = cur_str
                if any(m.radio_tier in ("SR", "LR") for m in cl):
                    sc.had_comms = True
            else:
                cx = sum(m.start_pos[0] for m in cl) / len(cl)
                cy = sum(m.start_pos[1] for m in cl) / len(cl)
                cz = self.atlas.elevation_at(cx, cy) if self.atlas else cl[0].start_pos[2]
                label = self.atlas.describe_pos(cx, cy) if self.atlas else f"Site {idx}"
                fac_counts: dict[str, int] = {}
                for m in cl:
                    fac_counts[m.faction] = fac_counts.get(m.faction, 0) + m.start_count
                dom_fac = max(fac_counts, key=lambda f: fac_counts[f])
                calm_iv = 999999.0 if is_looter_faction(dom_fac) else TIER_CHECKIN_CALM.get(tier, 480.0)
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
                    hq_known=(baseline and any(not m.is_dynamic_spawn for m in cl)) or (not self.scan_completed),
                )

            sc.cohesion = compute_cohesion(sc.current_strength, sc.start_strength, tier)

            for m in cl:
                m.site_id = sid
            new_sites[sid] = sc

        self.sites = new_sites
        self.rebuild_objectives()

    def _site_fort_score(self, sc: SiteCluster) -> float:
        score = float(sc.start_strength)
        for gid in sc.gids:
            g = self.groups.get(gid)
            if g is None:
                continue
            if g.locked:
                score += 4.0
            if g.veh_cat == "STATIC_MORTAR":
                score += 8.0
            elif g.veh_cat in ("STATIC_MG", "STATIC_AA", "ARMORED_LR", "ARMED_TECH"):
                score += 3.0
        return score

    def _near_emplacement(self, g: GroupState, radius: float = 80.0) -> bool:
        """Legacy fallback: a pinned group posted at a static weapon emplacement (roadblock / outpost)."""
        for o in self.groups.values():
            if o.gid == g.gid or o.side != g.side or o.veh_cat not in ("STATIC_MG", "STATIC_AA"):
                continue
            if math.hypot(o.start_pos[0] - g.start_pos[0], o.start_pos[1] - g.start_pos[1]) <= radius:
                return True
        return False

    def rebuild_objectives(self) -> None:
        """Anchor main objectives to defended compound sites and classify each enemy group's lock purpose."""
        nai_radius: dict[str, float] = {}
        for m in self.markers:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id", ""))
            sz = m.get("sz")
            if mid.startswith("mco_nai_") and isinstance(sz, list) and len(sz) >= 2:
                with contextlib.suppress(TypeError, ValueError):
                    nai_radius[mid[len("mco_nai_"):]] = max(float(sz[0]), float(sz[1]))

        def _task_pos(tk: dict[str, Any]) -> list[float] | None:
            tp = tk.get("pos")
            if isinstance(tp, list) and len(tp) >= 2 and isinstance(tp[0], (int, float)) and isinstance(tp[1], (int, float)) and (tp[0] or tp[1]):
                return [float(tp[0]), float(tp[1])]
            return None

        enemy_sites = [sc for sc in self.sites.values() if sc.start_strength > 0 and not is_looter_faction(sc.faction)]
        objectives: dict[str, Objective] = {}
        anchored_sites: set[str] = set()
        done_pts: list[list[float]] = []
        done_anchors: list[list[float]] = []
        done_sites: set[str] = set()

        def _match_anchor(tid: str, tpos: list[float]) -> tuple[list[float], SiteCluster | None, float]:
            rad = nai_radius.get(tid, 0.0)
            search_r = rad + 150.0 if rad > 0.0 else 300.0
            best: SiteCluster | None = None
            best_score = -1.0
            for sc in enemy_sites:
                d_t = math.hypot(sc.pos[0] - tpos[0], sc.pos[1] - tpos[1])
                if d_t > search_r:
                    continue
                sc_score = self._site_fort_score(sc) / (1.0 + d_t / 300.0)
                if sc_score > best_score:
                    best_score = sc_score
                    best = sc
            anchor = [best.pos[0], best.pos[1]] if best is not None else tpos
            return anchor, best, rad

        for tk in self.tasks:
            tpos = _task_pos(tk)
            if tpos is None:
                continue
            tid = str(tk.get("id", ""))
            anchor, best, rad = _match_anchor(tid, tpos)
            if str(tk.get("state", "")) in _DONE_TASK_STATES:
                done_pts.append(tpos)
                done_anchors.append(anchor)
                if best is not None:
                    done_sites.add(best.site_id)
                continue
            # NAI circles are deliberately offset from the real compound; exact task markers sit on it
            if best is not None:
                anchored_sites.add(best.site_id)
            objectives[tid] = Objective(
                obj_id=tid,
                name=str(tk.get("title") or tid),
                anchor=anchor,
                site_id=best.site_id if best is not None else "",
                source="task",
                radius=rad if rad > 0.0 else 300.0,
            )
        # Major unrevealed fortified / mortar / HVT compounds (e.g. Tier-3 hidden objectives outside existing objective orbits)
        for sc in enemy_sites:
            if sc.site_id in anchored_sites or sc.site_id in done_sites:
                continue
            members = [self.groups[g] for g in sc.gids if g in self.groups]
            has_mortar = any(m.veh_cat == "STATIC_MORTAR" for m in members)
            has_armor = any(m.veh_cat == "ARMORED_LR" for m in members)
            has_hvt = any(m.lock_reason == "hvt" for m in members)
            min_str = 4 if (has_hvt or has_mortar) else 12
            if sc.start_strength < min_str:
                continue
            n_locked = sum(1 for m in members if m.locked)
            min_sep = 700.0 if (has_mortar or has_hvt) else OBJ_ORBIT_RADIUS_M
            if any(math.hypot(sc.pos[0] - o.anchor[0], sc.pos[1] - o.anchor[1]) <= min_sep for o in objectives.values()):
                continue
            if any(math.hypot(sc.pos[0] - p[0], sc.pos[1] - p[1]) <= min_sep for p in (*done_pts, *done_anchors)):
                continue
            if has_mortar or has_armor or has_hvt or n_locked >= 2:
                oid = f"hidden_{sc.site_id}"
                objectives[oid] = Objective(obj_id=oid, name=sc.name, anchor=[sc.pos[0], sc.pos[1]], site_id=sc.site_id, source="hidden", radius=500.0)
        self.objectives = objectives

        for g in self.groups.values():
            if not self.is_enemy_side(g.side) or g.start_count <= 0:
                continue
            if (g.site_id and g.site_id in done_sites) or any(
                math.hypot(g.start_pos[0] - da[0], g.start_pos[1] - da[1]) <= OBJ_CORE_RADIUS_M
                for da in done_anchors
            ):
                g.objective_id, g.objective_role = "", "done_core"
                g.lock_class = self._derive_lock_class(g)
                continue
            best_o: Objective | None = None
            best_d = 1e9
            for o in objectives.values():
                d = math.hypot(g.start_pos[0] - o.anchor[0], g.start_pos[1] - o.anchor[1])
                if d < best_d:
                    best_d = d
                    best_o = o
            if best_o is not None and (best_d <= OBJ_CORE_RADIUS_M or (best_o.site_id and g.site_id == best_o.site_id)):
                g.objective_id, g.objective_role = best_o.obj_id, "core"
            else:
                sc = self.sites.get(g.site_id) if g.site_id else None
                orbit_pos = sc.pos if (sc is not None and len(sc.gids) >= 2) else g.start_pos
                sat_o: Objective | None = None
                sat_d = 1e9
                for o in objectives.values():
                    d = math.hypot(orbit_pos[0] - o.anchor[0], orbit_pos[1] - o.anchor[1])
                    if d < sat_d:
                        sat_d = d
                        sat_o = o
                if sat_o is not None and sat_d <= OBJ_ORBIT_RADIUS_M:
                    g.objective_id, g.objective_role = sat_o.obj_id, "satellite"
                else:
                    g.objective_id, g.objective_role = "", ""
            g.lock_class = self._derive_lock_class(g)

    def _derive_lock_class(self, g: GroupState) -> str:
        if not g.locked:
            return ""
        r = g.lock_reason
        if r in ("explicit", "captive", "sleeper", "hvt", "triggerman", "spotter", "overwatch"):
            return r
        if g.count > 0 and g.captives >= g.count:
            return "captive"
        if not self.lkr_live:
            # Legacy recordings (no `lkr`): 1-man pins are IED triggermen, 2-man foot pins are FO spotter OPs
            if g.start_count <= 1 and not g.veh_cls:
                return "triggerman"
            if g.start_count == 2 and not g.veh_cls:
                return "spotter"
        if g.objective_role in ("core", "done_core"):
            return "core"
        if r == "garrison":
            return "garrison"
        if g.start_count <= 1 and not g.veh_cls:
            return "pinned" if self._near_emplacement(g, 50.0) else "triggerman"
        if g.objective_role == "satellite":
            # Legacy: only outposts posted at a weapon emplacement are releasable (keeps town sleepers put)
            if not self.lkr_live and not self._near_emplacement(g):
                return "pinned"
            return "satellite"
        return "pinned"

    def _is_tactical_zeus_edit(self, ed: dict[str, Any]) -> bool:
        """True if a Zeus edit touches enemy/civ groups or AO units (not base/admin/BLUFOR logistics)."""
        zside = str(ed.get("side") or "").upper()
        if zside == "WEST":
            return False
        zgid = int(ed.get("gid", -1))
        if zgid >= 0:
            zgrp = self.groups.get(zgid)
            return not (zgrp is not None and zgrp.side == "WEST")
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
        return not (
            (self.base_pos[0] != 0 or self.base_pos[1] != 0)
            and len(pos) >= 2
            and math.hypot(float(pos[0]) - self.base_pos[0], float(pos[1]) - self.base_pos[1]) <= 500.0
        )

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
            self.world = str(pkt.get("world", self.world))
            self.world_size = int(pkt.get("worldSize", self.world_size))
            if self.atlas is None or self.atlas.world.lower() != self.world.lower():
                self.atlas = IslandAtlas.load(self.world)
            self.mission = str(pkt.get("mission", ""))
            self.op_name = str(pkt.get("opName", ""))
            self.has_mco_op = bool(pkt.get("has_mco_op", False))
            if "enemy_sides" in pkt and isinstance(pkt["enemy_sides"], list):
                es: set[str] = set()
                for s_raw in pkt["enemy_sides"]:
                    su = str(s_raw).upper()
                    if su in ("GUER", "INDEP", "INDEPENDENT"):
                        es.update(("GUER", "INDEP"))
                    elif su:
                        es.add(su)
                self.enemy_sides = es
            if "opStartTime" in meta:
                self.op_start_time = float(meta.get("opStartTime", t))
            elif not is_resync:
                self.op_start_time = t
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
                            with contextlib.suppress(TypeError, ValueError):
                                shout_vals.append(max(0.0, float(val)))
                    if shout_vals:
                        self.shout_range_m = min(shout_vals)
            self.markers = pkt.get("markers", [])
            self.tasks = [
                {
                    "id": tk[0],
                    "state": tk[1],
                    "title": _unwrap_task_str(tk[2]),
                    "desc": _unwrap_task_str(tk[3]) if len(tk) > 3 else "",
                    "pos": tk[4] if len(tk) > 4 else [],
                }
                for tk in pkt.get("tasks", [])
            ]
            # Restore raw MCO_CURATOR_Meta baseline on resync (unconfirmed at count=0 until scan_groups confirms live)
            self.ambient_spawns_used = int(meta.get("ambientSpawns", 0))
            roster = meta.get("roster") or {}
            for gid_str, row in roster.items():
                gid = int(gid_str)
                start_cnt, start_pos, first_seen, fac, sd = int(row[0]), [float(v) for v in row[1]], float(row[2]), str(row[3]), str(row[4])
                if sd not in ("WEST", "EAST", "GUER", "INDEP", "CIV"):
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
            if isinstance(pkt.get("class_names"), dict):
                for cn_k, cn_v in pkt["class_names"].items():
                    if cn_k and cn_v:
                        self.class_names[str(cn_k)] = str(cn_v)
            raw_defs = pkt.get("defaults")
            if isinstance(raw_defs, dict):
                for dk in ("slice_a", "slice_b"):
                    dv = raw_defs.get(dk)
                    if isinstance(dv, dict):
                        self.packet_defaults[dk] = dict(dv)
                self.lkr_live = "lkr" in self.packet_defaults.get("slice_b", {})
            signals.append({"type": "scan_started", "resync": is_resync, "t": t})

        elif kind == "scan_groups":
            sb_defs = self.packet_defaults.get("slice_b")
            for raw_gd in pkt.get("g", []):
                gd = {**sb_defs, **raw_gd} if (sb_defs and int(raw_gd.get("n", 0)) > 0) else raw_gd
                self._upsert_group(gd, from_scan=True)

        elif kind == "scan_assets":
            self.assets.extend(pkt.get("a", []))

        elif kind == "scan_done":
            self.scan_completed = True
            self.rebuild_sites(baseline=True)
            self.snapshot_id += 1
            signals.append({"type": "scan_done", "resync": bool(pkt.get("resync", False)), "t": t})

        elif kind == "slice_a":
            self.spectators = list(pkt.get("spec", []))
            spec_names = set(self.spectators)
            seen_uids = set()
            sa_defs = self.packet_defaults.get("slice_a")
            for raw_pd in pkt.get("p", []):
                pd = {**sa_defs, **raw_pd} if sa_defs else raw_pd
                uid = str(pd.get("uid", pd.get("n", "")))
                pname = str(pd.get("n", ""))
                seen_uids.add(uid)
                prev = self.players.get(uid)
                ca = bool(pd.get("ca", False))
                ca_since = None
                if ca:
                    ca_since = prev.cardiac_since if (prev and prev.cardiac_since is not None) else t
                is_spec = bool(pd.get("spc", False)) or (pname in spec_names)
                self.players[uid] = PlayerState(
                    uid=uid,
                    name=pname,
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
                    veh_id=str(pd.get("vid", "")),
                    veh_dmg=float(pd.get("vd", 0.0)),
                    veh_fuel=float(pd.get("vf", 1.0)),
                    group_id=str(pd.get("grp", "")),
                    team=str(pd.get("tm", "MAIN") or "MAIN"),
                    direction=int(pd.get("dir", 0)),
                    turret_dir=int(pd["tdir"]) if "tdir" in pd else None,
                    spectator=is_spec,
                )
                self._player_obs_t[uid] = t
                if not is_spec:
                    p_cur = self.players[uid]
                    self._record_player_trail(uid, t, p_cur.pos, p_cur.vehicle, p_cur.team, p_cur.alive)
            for gone in list(self.players.keys()):
                if gone not in seen_uids:
                    del self.players[gone]
                    self._player_obs_t.pop(gone, None)
            self.fobs = list(pkt.get("fobs", []))
            self.rally_points = list(pkt.get("rps", []))
            self._update_isolation_clock(t)
            self.snapshot_id += 1

        elif kind == "slice_m":
            for gd in pkt.get("g", []):
                gid = int(gd.get("gid", -1))
                if gid < 0:
                    continue
                cnt = int(gd.get("n", 0))
                existing = self.groups.get(gid)
                if cnt == 0:
                    if existing is not None:
                        existing.count = 0
                        existing.unconscious = 0
                        existing.captives = 0
                        existing.explicit_eff = 0
                        existing.perceptions = []
                        existing.units = []
                        existing.last_sweep_seen = self._completed_sweeps
                        existing.missed_sweeps = 0
                        existing.last_obs_t = self.mission_time
                    continue
                if existing is None or not existing.confirmed:
                    self._upsert_group(gd, from_scan=False)
                else:
                    mpos = self._valid_pos(gd.get("p"))
                    if mpos is not None:
                        existing.pos = [mpos[0], mpos[1], mpos[2] if len(mpos) > 2 else existing.pos[2]]
                    if "dir" in gd:
                        existing.direction = int(gd["dir"])
                    if "tdir" in gd:
                        existing.turret_dir = int(gd["tdir"])
                    else:
                        existing.turret_dir = None
                    if "vc" in gd:
                        prev_vc = existing.veh_cls
                        new_vc = str(gd["vc"] or "")
                        existing.veh_cls = new_vc
                        if not new_vc:
                            existing.veh_cat = ""
                            existing.veh_id = ""
                            if prev_vc:
                                existing.units = []
                        elif new_vc != prev_vc or not existing.veh_cat:
                            existing.veh_cat = self.catalog.vehicle_category(new_vc)
                    if "vid" in gd and existing.veh_cls:
                        existing.veh_id = str(gd["vid"] or "")
                    if "b" in gd:
                        existing.behaviour = str(gd["b"])
                    if "u" in gd and isinstance(gd["u"], list):
                        existing.units = gd["u"]
                    existing.count = cnt
                    existing.confirmed = True
                    existing.last_obs_t = self.mission_time
                    existing.last_sweep_seen = self._completed_sweeps
                    existing.missed_sweeps = 0
            for pd in pkt.get("p", []):
                uid = str(pd.get("uid", ""))
                pl = self.players.get(uid)
                if pl is not None and t >= self._player_obs_t.get(uid, -1.0):
                    ppos = self._valid_pos(pd.get("p"))
                    if ppos is not None:
                        pl.pos = [ppos[0], ppos[1], ppos[2] if len(ppos) > 2 else pl.pos[2]]
                    if "dir" in pd:
                        pl.direction = int(pd["dir"])
                    if "tdir" in pd:
                        pl.turret_dir = int(pd["tdir"])
                    else:
                        pl.turret_dir = None
                    if "vh" in pd:
                        pl.vehicle = str(pd["vh"] or "")
                    if "vid" in pd:
                        pl.veh_id = str(pd["vid"] or "")
                    self._player_obs_t[uid] = t
                    if not pl.spectator:
                        self._record_player_trail(uid, t, pl.pos, pl.vehicle, pl.team, pl.alive)

        elif kind == "slice_b":
            sb_defs = self.packet_defaults.get("slice_b")
            for raw_gd in pkt.get("g", []):
                gd = {**sb_defs, **raw_gd} if (sb_defs and int(raw_gd.get("n", 0)) > 0) else raw_gd
                self._upsert_group(gd, from_scan=False)
            if pkt.get("fin", False):
                # Reap groups absent from 2 consecutive complete sweeps (deleted/auto-deleted or lost n=0 tombstone)
                cur_sw = self._completed_sweeps
                self._completed_sweeps += 1
                for g in self.groups.values():
                    if g.confirmed and g.count > 0:
                        if g.last_sweep_seen < cur_sw:
                            g.missed_sweeps += 1
                            if g.missed_sweeps >= 2:
                                g.count = 0
                                g.unconscious = 0
                                g.captives = 0
                                g.explicit_eff = 0
                                g.perceptions = []
                                g.units = []
                                touched_at = self.zeus_touched_gids.get(g.gid)
                                if g.origin in ("ambient_spawn", "zeus") or (touched_at is not None and (t - touched_at) < 900.0):
                                    g.start_count = 0
                        else:
                            g.missed_sweeps = 0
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
                prev_descs = {tk["id"]: tk.get("desc", "") for tk in self.tasks}
                self.tasks = [
                    {
                        "id": tk[0],
                        "state": tk[1],
                        "title": _unwrap_task_str(tk[2]),
                        "desc": (_unwrap_task_str(tk[4]) if len(tk) > 4 and tk[4] else prev_descs.get(tk[0], "")),
                        "pos": tk[3] if len(tk) > 3 else [],
                    }
                    for tk in pkt.get("tasks", [])
                ]
                for tk in self.tasks:
                    if prev_states.get(tk["id"]) != tk["state"] and tk["state"] in ("SUCCEEDED", "FAILED"):
                        signals.append({"type": "task_resolved", "task": tk, "t": t})
                if self.sites:
                    self.rebuild_objectives()
            self.snapshot_id += 1

        elif kind == "events":
            for ev in pkt.get("ev", []):
                ek = ev.get("e", "")
                ed = ev.get("d", {})
                et = float(ev.get("t", t))
                if ek == "class_names":
                    if isinstance(ed, dict):
                        for cn_k, cn_v in ed.items():
                            if cn_k and cn_v:
                                self.class_names[str(cn_k)] = str(cn_v)
                    continue
                self.recent_events.append(ev)
                if len(self.recent_events) > 400:
                    self.recent_events.pop(0)
                if ek == "zeus_edit":
                    is_tac = self._is_tactical_zeus_edit(ed)
                    if is_tac:
                        self.last_zeus_edit_time = et
                    zgid = int(ed.get("gid", -1))
                    zgrp = self.groups.get(zgid) if zgid >= 0 else None
                    zside = (zgrp.side if zgrp is not None else "") or str(ed.get("side") or "").upper()
                    self.zeus_actions.append({"t": et, "tactical": is_tac, "side": zside, **ed})
                    if len(self.zeus_actions) > 100:
                        self.zeus_actions.pop(0)
                    if zgid >= 0:
                        self.zeus_touched_gids[zgid] = et
                    if zgrp is not None and zgrp.count > 0 and et > zgrp.last_obs_t:
                        zact = str(ed.get("act", ""))
                        zcls = str(ed.get("cls") or "")
                        zpos = self._valid_pos(ed.get("pos"))
                        if zact == "object_deleted":
                            if zgrp.veh_cls and zcls == zgrp.veh_cls:
                                zgrp.veh_cls = ""
                                zgrp.veh_cat = ""
                                zgrp.veh_id = ""
                                zgrp.turret_dir = None
                                zgrp.veh_can_move = True
                                zgrp.veh_can_fire = True
                            else:
                                zgrp.count = max(0, zgrp.count - 1)
                                if zgrp.explicit_eff is not None:
                                    zgrp.explicit_eff = max(0, min(zgrp.count, zgrp.explicit_eff - 1))
                                self._prune_group_unit(zgrp.units, zpos, zgrp.count)
                                if zgrp.count == 0:
                                    zgrp.unconscious = 0
                                    zgrp.captives = 0
                                    zgrp.perceptions = []
                                    zgrp.units = []
                        elif zact == "object_edited" and zpos is not None and (zgrp.count == 1 or (zgrp.veh_cls and zcls == zgrp.veh_cls)):
                            zgrp.pos = [zpos[0], zpos[1], zpos[2] if len(zpos) > 2 else zgrp.pos[2]]
                    signals.append({"type": "zeus_edit", "data": ed, "t": et})
                elif ek == "unit_killed":
                    if ed.get("k_player") and self.is_enemy_side(str(ed.get("side", ""))):
                        self.first_stealth_hostile_event = True
                    kgid = int(ed.get("gid", -1))
                    kg = self.groups.get(kgid)
                    vpos = self._valid_pos(ed.get("pos"))
                    if ed.get("player"):
                        kp = self._find_player(str(ed.get("uid", "")), str(ed.get("name", "")))
                        if kp is not None and et >= self._player_obs_t.get(kp.uid, -1.0):
                            kp.alive = False
                            kp.unconscious = False
                            kp.cardiac_arrest = False
                            kp.cardiac_since = None
                            kp.bleeding = 0.0
                            kp.suppression = 0.0
                            if vpos is not None:
                                kp.pos = [vpos[0], vpos[1], vpos[2] if len(vpos) > 2 else kp.pos[2]]
                            self._player_obs_t[kp.uid] = et
                            self._record_player_trail(kp.uid, et, kp.pos, kp.vehicle, kp.team, kp.alive)
                    if kg is not None and not ed.get("player"):
                        if kg.count > 0 and et > kg.last_obs_t:
                            kg.count = max(0, kg.count - 1)
                            if kg.explicit_eff is not None:
                                dec = 0 if ed.get("uc") else 1
                                kg.explicit_eff = max(0, min(kg.count, kg.explicit_eff - dec))
                            self._prune_group_unit(
                                kg.units,
                                vpos,
                                kg.count,
                                unit_id=int(ed["u_id"]) if "u_id" in ed else None,
                            )
                            if kg.count == 0:
                                if vpos is not None:
                                    kg.pos = [vpos[0], vpos[1], vpos[2] if len(vpos) > 2 else kg.pos[2]]
                                kg.unconscious = 0
                                kg.captives = 0
                                kg.perceptions = []
                                kg.units = []
                        if self.is_enemy_side(kg.side):
                            self._mark_combat_activity(kg, et, casualty=True)
                    kpos = self._valid_pos(ed.get("k_pos"))
                    if ed.get("k_player"):
                        self._anchor_player_pos(str(ed.get("k_uid", "")), str(ed.get("k_name", "")), kpos, et)
                    else:
                        killer_gid = int(ed.get("k_gid", -1))
                        kgrp = self.groups.get(killer_gid) if killer_gid >= 0 else None
                        if kgrp is not None and kgrp.count > 0 and et > kgrp.last_obs_t:
                            kgrp.behaviour = "COMBAT"
                            if kpos is not None and (kgrp.veh_cls or kgrp.count == 1):
                                kgrp.pos = [kpos[0], kpos[1], kpos[2] if len(kpos) > 2 else kgrp.pos[2]]
                    self.recent_kills.append({"t": et, **ed})
                    if len(self.recent_kills) > 30:
                        self.recent_kills.pop(0)
                    signals.append({"type": "unit_killed", "data": ed, "t": et})
                elif ek == "civ_killed":
                    cgid = int(ed.get("gid", -1))
                    cg = self.groups.get(cgid)
                    vpos = self._valid_pos(ed.get("pos"))
                    if cg is not None and cg.count > 0 and et > cg.last_obs_t:
                        cg.count = max(0, cg.count - 1)
                        if cg.explicit_eff is not None:
                            dec = 0 if ed.get("uc") else 1
                            cg.explicit_eff = max(0, min(cg.count, cg.explicit_eff - dec))
                        self._prune_group_unit(
                            cg.units,
                            vpos,
                            cg.count,
                            unit_id=int(ed["u_id"]) if "u_id" in ed else None,
                        )
                        if cg.count == 0:
                            if vpos is not None:
                                cg.pos = [vpos[0], vpos[1], vpos[2] if len(vpos) > 2 else cg.pos[2]]
                            cg.unconscious = 0
                            cg.captives = 0
                            cg.perceptions = []
                            cg.units = []
                    if ed.get("k_player"):
                        self._anchor_player_pos(str(ed.get("k_uid", "")), str(ed.get("k_name", "")), self._valid_pos(ed.get("k_pos")), et)
                    self.recent_kills.append({"t": et, "civ": True, **ed})
                    if len(self.recent_kills) > 30:
                        self.recent_kills.pop(0)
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
                    vbpos = self._valid_pos(ed.get("pos"))
                    bcls = str(ed.get("cls", ""))
                    bgid = int(ed.get("gid", -1))
                    bgrp = self.groups.get(bgid) if bgid >= 0 else None
                    if bgrp is None and bcls and vbpos is not None:
                        best_d = 30.0
                        for g in self.groups.values():
                            if g.count > 0 and g.veh_cls == bcls:
                                d = math.hypot(g.pos[0] - vbpos[0], g.pos[1] - vbpos[1])
                                if d <= best_d:
                                    best_d = d
                                    bgrp = g
                    if bgrp is not None and bgrp.count > 0 and et > bgrp.last_obs_t:
                        bgrp.veh_can_move = False
                        bgrp.veh_can_fire = False
                        if vbpos is not None:
                            bgrp.pos = [vbpos[0], vbpos[1], vbpos[2] if len(vbpos) > 2 else bgrp.pos[2]]
                    bvid = str(ed.get("vid", ""))
                    if self.assets and (bvid or (bcls and vbpos is not None)):
                        ref_pts: list[list[float]] = []
                        if vbpos is not None:
                            ref_pts.append(vbpos)
                        if bgrp is not None and len(bgrp.start_pos) >= 2:
                            ref_pts.append(bgrp.start_pos)

                        self.assets = [
                            a
                            for a in self.assets
                            if not (
                                isinstance(a, list)
                                and len(a) >= 2
                                and (
                                    (bvid and len(a) >= 6 and str(a[5]) == bvid)
                                    or (
                                        bcls
                                        and str(a[0]) == bcls
                                        and isinstance(a[1], list)
                                        and len(a[1]) >= 2
                                        and any(math.hypot(float(a[1][0]) - rp[0], float(a[1][1]) - rp[1]) <= 30.0 for rp in ref_pts)
                                    )
                                )
                            )
                        ]
                    if vbpos is not None:
                        self.recent_blasts.append({"t": et, "pos": [round(vbpos[0]), round(vbpos[1])], "cls": bcls})
                        if len(self.recent_blasts) > 15:
                            self.recent_blasts.pop(0)
                    signals.append({"type": "blast", "data": ed, "t": et})
                elif ek == "shot":
                    spos = self._valid_pos(ed.get("pos"))
                    sdir = int(ed["dir"]) if "dir" in ed else None
                    if ed.get("player"):
                        self._anchor_player_pos(
                            str(ed.get("uid", "")),
                            str(ed.get("name", "")),
                            spos,
                            et,
                            direction=sdir,
                            turret_dir=sdir,
                        )
                    else:
                        sgid = int(ed.get("gid", -1))
                        sg = self.groups.get(sgid)
                        if sg is not None:
                            if self.is_enemy_side(sg.side):
                                self._mark_combat_activity(sg, et, casualty=False)
                            if sg.count > 0 and et > sg.last_obs_t:
                                sg.behaviour = "COMBAT"
                                if spos is not None and (sg.veh_cls or sg.count == 1):
                                    sg.pos = [spos[0], spos[1], spos[2] if len(spos) > 2 else sg.pos[2]]
                                    if sdir is not None:
                                        if sg.veh_cls:
                                            sg.turret_dir = sdir
                                        else:
                                            sg.direction = sdir
                                    if not sg.veh_cls and sg.units:
                                        suid = int(ed["u_id"]) if "u_id" in ed else None
                                        for u in sg.units:
                                            if isinstance(u, list) and len(u) >= 3 and (suid is None or (len(u) >= 6 and u[5] == suid)):
                                                u[0] = round(spos[0])
                                                u[1] = round(spos[1])
                                                if sdir is not None:
                                                    u[2] = sdir
                                                break
                                elif spos is not None and "u_id" in ed and sg.units:
                                    suid = int(ed["u_id"])
                                    for u in sg.units:
                                        if isinstance(u, list) and len(u) >= 6 and u[5] == suid:
                                            u[0] = round(spos[0])
                                            u[1] = round(spos[1])
                                            if sdir is not None:
                                                u[2] = sdir
                                            break
                    if spos is not None:
                        self.recent_shots.append({
                            "t": et,
                            "pos": [round(spos[0]), round(spos[1])],
                            "sup": bool(ed.get("sup")),
                            "heavy": bool(ed.get("heavy")),
                        })
                        if len(self.recent_shots) > 120:
                            self.recent_shots.pop(0)
                    signals.append({"type": "shot", "data": ed, "t": et})
                elif ek == "ace_uncon":
                    up = self._find_player(str(ed.get("uid", "")), str(ed.get("name", "")))
                    upos = self._valid_pos(ed.get("pos"))
                    if up is not None and up.alive and et >= self._player_obs_t.get(up.uid, -1.0):
                        up.unconscious = bool(ed.get("state", False))
                        if upos is not None:
                            up.pos = [upos[0], upos[1], upos[2] if len(upos) > 2 else up.pos[2]]
                        self._player_obs_t[up.uid] = et
                    if ed.get("state"):
                        rpos = upos or (up.pos if up is not None else None)
                        if rpos is not None and len(rpos) >= 2 and (rpos[0] != 0.0 or rpos[1] != 0.0):
                            self.recent_uncon.append({
                                "t": et,
                                "pos": [round(float(rpos[0])), round(float(rpos[1]))],
                                "name": str(ed.get("name") or (up.name if up is not None else "Player")),
                            })
                            if len(self.recent_uncon) > 15:
                                self.recent_uncon.pop(0)
                    signals.append({"type": "ace_uncon", "data": ed, "t": et})
                elif ek == "ace_captive":
                    cgid = int(ed.get("gid", -1))
                    cg = self.groups.get(cgid)
                    if cg is not None and cg.count > 0 and et > cg.last_obs_t:
                        cst = bool(ed.get("state", False))
                        cg.captives = min(cg.count, cg.captives + 1) if cst else max(0, cg.captives - 1)
                        if cg.explicit_eff is not None:
                            cg.explicit_eff = max(0, min(cg.count, cg.explicit_eff + (-1 if cst else 1)))
                        self._set_group_unit_state(
                            cg.units,
                            self._valid_pos(ed.get("pos")),
                            2 if cst else 0,
                            unit_id=int(ed["u_id"]) if "u_id" in ed else None,
                        )
                    signals.append({"type": "ace_captive", "data": ed, "t": et})
                elif ek == "player_respawn":
                    rp = self._find_player(str(ed.get("uid", "")), str(ed.get("name", "")))
                    if rp is not None and et >= self._player_obs_t.get(rp.uid, -1.0):
                        rp.alive = True
                        rp.unconscious = False
                        rp.cardiac_arrest = False
                        rp.cardiac_since = None
                        rp.blood_volume = 6.0
                        rp.bleeding = 0.0
                        rp.open_wounds = 0
                        rp.fracture = False
                        rp.limping = False
                        rp.pain = 0.0
                        rp.suppression = 0.0
                        rp.vehicle = ""
                        rp.veh_id = ""
                        rp.turret_dir = None
                        rp.spectator = False
                        rpos = self._valid_pos(ed.get("pos"))
                        if rpos is not None:
                            rp.pos = [rpos[0], rpos[1], rpos[2] if len(rpos) > 2 else rp.pos[2]]
                        if "dir" in ed:
                            rp.direction = int(ed["dir"])
                        if rp.name in self.spectators:
                            self.spectators = [s for s in self.spectators if s != rp.name]
                        self._player_obs_t[rp.uid] = et
                        self._record_player_trail(rp.uid, et, rp.pos, rp.vehicle, rp.team, rp.alive)
                    signals.append({"type": "player_respawn", "data": ed, "t": et})
                elif ek == "player_veh":
                    vp = self._find_player(str(ed.get("uid", "")), str(ed.get("name", "")))
                    if vp is not None and et >= self._player_obs_t.get(vp.uid, -1.0):
                        if "a" in ed:
                            vp.alive = bool(ed["a"])
                        if "u" in ed:
                            vp.unconscious = bool(ed["u"])
                        in_v = bool(ed.get("in", False))
                        vp.vehicle = str(ed.get("vh", "")) if in_v else ""
                        vp.veh_id = str(ed.get("vid", "")) if in_v else ""
                        if not in_v:
                            vp.turret_dir = None
                        vpos = self._valid_pos(ed.get("pos"))
                        if vpos is not None:
                            vp.pos = [vpos[0], vpos[1], vpos[2] if len(vpos) > 2 else vp.pos[2]]
                        if "dir" in ed:
                            vp.direction = int(ed["dir"])
                        self._player_obs_t[vp.uid] = et
                        if not vp.spectator:
                            self._record_player_trail(vp.uid, et, vp.pos, vp.vehicle, vp.team, vp.alive)
                    signals.append({"type": "player_veh", "data": ed, "t": et})
                elif ek == "task_state":
                    resolved_tk = self._apply_task_state(
                        str(ed.get("id", "")),
                        str(ed.get("state", "")),
                        _unwrap_task_str(ed.get("title", "")),
                        _unwrap_task_str(ed.get("desc", "")),
                        ed.get("pos"),
                    )
                    if resolved_tk is not None:
                        signals.append({"type": "task_resolved", "task": resolved_tk, "t": et})
                    if self.sites:
                        self.rebuild_objectives()
                elif ek == "marker_set":
                    mid = str(ed.get("id", ""))
                    if mid:
                        self._upsert_marker(ed)
                        if mid.startswith("mco_nai_") and self.sites:
                            self.rebuild_objectives()
                        signals.append({"type": "marker_set", "data": ed, "t": et})
                elif ek == "marker_del":
                    mid = str(ed.get("id", ""))
                    if mid:
                        self._delete_marker(mid)
                        if mid.startswith("mco_nai_") and self.sites:
                            self.rebuild_objectives()
                        signals.append({"type": "marker_del", "data": ed, "t": et})
                elif ek == "ordnance":
                    if ed.get("k") in ("rocket", "mortar", "shell", "bomb", "cannon"):
                        opos = self._valid_pos(ed.get("pos"))
                        odir = int(ed["dir"]) if "dir" in ed else None
                        if ed.get("player"):
                            self._anchor_player_pos(
                                str(ed.get("uid", "")),
                                str(ed.get("by", "")),
                                opos,
                                et,
                                direction=odir,
                                turret_dir=odir,
                            )
                        else:
                            ogid = int(ed.get("gid", -1))
                            if ogid < 0:
                                by_s = str(ed.get("by", ""))
                                if by_s.startswith("G") and by_s[1:].isdigit():
                                    ogid = int(by_s[1:])
                            og = self.groups.get(ogid) if ogid >= 0 else None
                            if og is not None and og.count > 0 and et > og.last_obs_t:
                                og.behaviour = "COMBAT"
                                if opos is not None and (og.veh_cls or og.count == 1):
                                    og.pos = [opos[0], opos[1], opos[2] if len(opos) > 2 else og.pos[2]]
                                    if odir is not None:
                                        if og.veh_cls:
                                            og.turret_dir = odir
                                        else:
                                            og.direction = odir
                    self.recent_ordnance.append({"t": et, **ed})
                    if len(self.recent_ordnance) > 40:
                        self.recent_ordnance.pop(0)
                    signals.append({"type": "ordnance", "data": ed, "t": et})
                elif ek == "ord_impact":
                    oid = ed.get("oid")
                    ipos = self._valid_pos(ed.get("pos"))
                    if oid is not None and ipos is not None:
                        for o in reversed(self.recent_ordnance):
                            if o.get("oid") == oid:
                                o["end_pos"] = ipos
                                o["impact_t"] = et
                                break
                    signals.append({"type": "ord_impact", "data": ed, "t": et})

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

    def _marker_id(self, m: Any) -> str:
        if isinstance(m, dict):
            return str(m.get("id", ""))
        if isinstance(m, list) and m:
            return str(m[0])
        return ""

    def _upsert_marker(self, mk: dict[str, Any]) -> None:
        mid = str(mk.get("id", ""))
        for i, existing in enumerate(self.markers):
            if self._marker_id(existing) == mid:
                if isinstance(existing, dict):
                    merged = dict(existing)
                    merged.update({k: v for k, v in mk.items() if not (k in ("by", "ch") and v in ("", -1))})
                    self.markers[i] = merged
                else:
                    self.markers[i] = dict(mk)
                return
        self.markers.append(dict(mk))

    def _delete_marker(self, mid: str) -> None:
        self.markers = [m for m in self.markers if self._marker_id(m) != mid]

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
                existing.captives = 0
                existing.explicit_eff = 0
                existing.perceptions = []
                existing.units = []
                existing.last_sweep_seen = self._completed_sweeps
                existing.missed_sweeps = 0
                existing.last_obs_t = self.mission_time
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
        veh_cat = self.catalog.vehicle_category(veh_cls) or str(gd.get("vk", ""))

        orig = str(gd.get("orig") or (existing.origin if existing is not None else "mission"))
        if existing is None:
            is_dyn = (
                (not from_scan)
                and self.scan_completed
                and (self.mission_time - self.op_start_time) > 90.0
                and self.is_enemy_side(sd)
            )
            is_scripted_qrf = is_dyn and (orig == "mission")
            if is_scripted_qrf:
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
                scripted_qrf_active=bool(gd.get("qt", is_scripted_qrf)),
                origin=orig,
                confirmed=True,
                last_sweep_seen=-1 if from_scan else self._completed_sweeps,
            )
            self.groups[gid] = existing

        existing.confirmed = True
        existing.last_obs_t = self.mission_time
        if not from_scan:
            existing.last_sweep_seen = self._completed_sweeps
            existing.missed_sweeps = 0
        existing.side = sd
        if fac:
            existing.faction = fac
            existing.tier, existing.fcoef = tier, fcoef
        existing.count = cnt
        existing.unconscious = int(gd.get("uc", existing.unconscious))
        existing.captives = int(gd.get("cap", existing.captives))
        existing.explicit_eff = int(gd["eff"]) if "eff" in gd else None
        existing.pos = pos
        if "dir" in gd:
            existing.direction = int(gd["dir"])
        if "tdir" in gd:
            existing.turret_dir = int(gd["tdir"])
        else:
            existing.turret_dir = None
        if "u" in gd and isinstance(gd["u"], list):
            existing.units = list(gd["u"])
        existing.behaviour = str(gd.get("b", existing.behaviour))
        existing.locked = True if sd == "WEST" else bool(gd.get("lk", existing.locked))
        if "lkr" in gd:
            existing.lock_reason = str(gd["lkr"] or "")
            self.lkr_live = True
        existing.lambs_tactic = str(gd.get("lt", existing.lambs_tactic))
        existing.lambs_task = str(gd.get("ut", existing.lambs_task))
        existing.veh_cls = veh_cls
        existing.veh_cat = veh_cat
        existing.veh_id = str(gd.get("vid", "")) if veh_cls else ""
        existing.has_lr_pack = bool(gd.get("lrp", existing.has_lr_pack))
        if "srr" in gd:
            existing.has_sr_radio = bool(gd["srr"])
        existing.has_veh_radio = bool(gd.get("vr", existing.has_veh_radio))
        if "nvg" in gd:
            existing.has_nvg = bool(gd["nvg"])
        if "at" in gd:
            existing.has_at = bool(gd["at"])
        if "vmob" in gd:
            existing.veh_can_move = bool(gd["vmob"])
        if "vgun" in gd:
            existing.veh_can_fire = bool(gd["vgun"])
        if "ma" in gd:
            existing.mortar_ammo = int(gd["ma"])
        if "mt" in gd and isinstance(gd["mt"], list):
            existing.mortar_types = [str(x) for x in gd["mt"] if isinstance(x, str)]
        if gd.get("ldr"):
            existing.leader_cls = str(gd["ldr"])
        if gd.get("rnk"):
            existing.leader_rank = str(gd["rnk"])
        if "wp" in gd:
            existing.waypoints = int(gd["wp"])
        was_qrf = existing.scripted_qrf_active
        if "qt" in gd:
            existing.scripted_qrf_active = bool(gd["qt"])
        if gd.get("orig"):
            existing.origin = str(gd["orig"])
        if "mr" in gd:
            existing.mission_role = str(gd["mr"] or "")

        if "k" in gd:
            perceps: list[PerceptionEntry] = []
            for row in gd["k"]:
                p_entry: PerceptionEntry = {
                    "target": str(row[0]),
                    "knows": float(row[1]),
                    "known_by_grp": bool(row[2]),
                    "last_seen": float(row[3]),
                    "pos_error": float(row[4]),
                    "pos_asl": [float(v) for v in row[5]],
                }
                if len(row) >= 7:
                    sa = float(row[6])
                    p_entry["seen_age"] = sa
                    p_entry["seen_at"] = (self.mission_time - sa) if sa >= 0.0 else -1.0
                if len(row) >= 8 and row[7]:
                    p_entry["veh_cls"] = str(row[7])
                perceps.append(p_entry)
            existing.perceptions = perceps

        existing.radio_tier = self._classify_radio(existing)
        existing.role = self._classify_role(existing)
        if was_qrf and not existing.scripted_qrf_active and existing.is_dynamic_spawn:
            existing.start_pos = list(existing.pos)
        if not existing.initial_duty and self.is_enemy_side(existing.side):
            lt_l = existing.lambs_tactic.lower()
            ut_l = existing.lambs_task.lower()
            if existing.role == "SCREEN_PATROL" or "patrol" in lt_l:
                existing.initial_duty = "PATROL"
            elif existing.veh_cls == "" and ("garrison" in lt_l or "garrison" in ut_l or existing.waypoints <= 1):
                existing.initial_duty = "GARRISON"
            else:
                existing.initial_duty = "GUARD"

        if self.is_enemy_side(existing.side) and existing.combat_effective > 0:
            now = self.mission_time
            active_percep = [
                p for p in existing.perceptions
                if p.get("knows", 0.0) >= 1.5 and is_fresh_visual(p, now, 45.0)
            ]
            if active_percep:
                min_d = 9999.0
                for p in active_percep:
                    tp = p.get("pos_asl")
                    if tp and len(tp) >= 2:
                        min_d = min(min_d, math.hypot(existing.pos[0] - tp[0], existing.pos[1] - tp[1]))
                self._mark_combat_activity(existing, now, casualty=False, contact_dist=min_d)
            elif existing.behaviour == "COMBAT" and not existing.in_combat_episode and (now - existing.last_stand_down) >= 600.0:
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
            if not self.is_enemy_side(g.side) or g.combat_effective <= 0:
                continue
            if g.locked or g.role in ("LOCKED", "FIRE_SUPPORT", "SCRIPTED_QRF", "CIVILIAN", "FRIENDLY"):
                continue
            touched_at = self.zeus_touched_gids.get(g.gid)
            if touched_at is not None and (now - touched_at) < 900.0:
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
            if (now - g.last_order_time) < delay_s:
                continue
            quiet_s = now - g.last_combat_activity
            if quiet_s < delay_s:
                continue

            g.in_combat_episode = False
            g.last_stand_down = now
            if g.behaviour == "COMBAT" or g.lambs_tactic in ("Contact!", "taskHunt", "taskAssault", "taskCreep"):
                hp = g.last_ordered_pos if (g.last_ordered_pos and len(g.last_ordered_pos) >= 2) else g.start_pos
                due.append({
                    "kind": "stand_down_group",
                    "group_id": g.gid,
                    "duty": g.initial_duty or "GARRISON",
                    "home_pos": [round(hp[0]), round(hp[1])],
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
        alive_p = [p for p in self.players.values() if p.alive and not p.spectator]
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
            if self.is_enemy_side(g.side) and g.combat_effective > 0:
                d = math.hypot(g.pos[0] - c[0], g.pos[1] - c[1])
                if d < best:
                    best = d
        return best

    def ace_medical_summary(self) -> AceMedicalSummary:
        active_p = [p for p in self.players.values() if not p.spectator]
        specs = max(len(self.spectators), sum(1 for p in self.players.values() if p.spectator))
        total = max(1, len(active_p) + specs)
        uncon = sum(1 for p in active_p if p.alive and p.unconscious)
        cardiac = sum(1 for p in active_p if p.alive and p.cardiac_arrest)
        bleeding = sum(1 for p in active_p if p.alive and p.bleeding > 0.01)
        limping = sum(1 for p in active_p if p.alive and p.limping)
        medics = [p for p in active_p if p.medic_class > 0]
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
            "alive": sum(1 for p in active_p if p.alive),
            "unconscious": uncon,
            "cardiac_arrest": cardiac,
            "bleeding": bleeding,
            "limping": limping,
            "spectators": specs,
            "medic_down": medic_down,
        }

    def enemy_loss_ratio(self) -> float:
        start = sum(g.start_count for g in self.groups.values() if self.is_enemy_side(g.side))
        cur = sum(g.combat_effective for g in self.groups.values() if self.is_enemy_side(g.side))
        if start <= 0:
            return 0.0
        return max(0.0, min(1.0, 1.0 - (cur / start)))

    def primary_tasks_complete(self) -> bool:
        if not self.tasks:
            return False
        return all(tk["state"] in ("SUCCEEDED", "FAILED", "CANCELED") for tk in self.tasks)
