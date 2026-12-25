"""Ground-truth battlefield sensing + deterministic local initiative (never fed to Hat A directly).

Battles are clustered from the RAW event stream (player + AI shots, blasts, ordnance launches/impacts,
smoke, flares) before C2Engine's 5 s / 300 m acoustic cell throttle. Every enemy group, radio or not,
evaluates what it can hear or see of each battle (atlas terrain LOS + forest attenuation). Radios only
decide what reaches HQ (C2Engine battle / local-move relays); local cells (live LAMBS shout range or
~200 m mutual LOS) react on their own initiative via `LocalReactionScheduler`.
"""

from __future__ import annotations

import collections
import math
from dataclasses import dataclass, field
from typing import Any

from world_model import (
    GroupState,
    Objective,
    WorldModel,
    compute_cohesion,
    is_fresh_visual,
    is_looter_faction,
    sector_leash_m,
)

HEAR_RANGE_M = {"sup": 175.0, "loud": 1200.0, "heavy": 1800.0, "blast": 3000.0}
LOUD_CLASSES = ("loud", "heavy", "blast")
SUSTAIN_MIN_S = 28.0
SUSTAIN_MIN_EVENTS = 6
SUSTAIN_GAP_S = 20.0
SUSTAIN_RANGE_BONUS = 1.25
RIDGE_FACTOR = 0.65
FOREST_FACTOR = 0.8
VIS_BATTLE_M = 1200.0
VIS_SMOKE_M = 2500.0
VIS_FLARE_M = 4000.0
SMOKE_PLUME_Z = 18.0
FLARE_Z = 120.0
EYE_Z = 1.6
BATTLE_MERGE_M = 300.0
BATTLE_END_S = 150.0
BATTLE_KEEP_S = 900.0
EVAL_INTERVAL_S = 5.0
AWARE_NAMES = ("UNAWARE", "HEARD", "CONCERNED", "ALERTED")
EXPLOSIVE_IMPACTS = ("mortar", "shell", "bomb", "rocket", "cannon")
STATIC_GUNS = ("STATIC_MG", "STATIC_AA")
HOLDING_STATES = ("holding", "shaken")
CELL_LOS_LINK_M = 200.0
RELAX_QUIET_S = 240.0
ENGAGED_TACTICS = ("Contact!", "Holding!", "Flanking", "Suppressing")
LOCAL_MARCH_FOOT_M = 800.0
LOCAL_MARCH_VEH_M = 1200.0
REACT_UPGRADES: dict[str, tuple[str, ...]] = {
    "stand_to_aware": ("stand_to", "march_to_guns"),
    "stand_to": ("march_to_guns",),
    "brace": ("release_and_cover",),
}


def _pos3(pos: Any) -> list[float] | None:
    if not isinstance(pos, (list, tuple)) or len(pos) < 2:
        return None
    try:
        x, y = float(pos[0]), float(pos[1])
        z = float(pos[2]) if len(pos) > 2 else 0.0
    except (TypeError, ValueError):
        return None
    if x == 0.0 and y == 0.0:
        return None
    return [x, y, z]


@dataclass
class Battle:
    battle_id: str
    pos: list[float]
    started: float
    last_t: float
    first_loud_t: float = -1.0
    last_loud_t: float = -1.0
    streak_start: float = -1.0
    streak_count: int = 0
    ever_sustained: bool = False
    ended: bool = False
    casualties: int = 0
    objective_id: str = ""
    events: collections.deque[tuple[float, str, str]] = field(default_factory=lambda: collections.deque(maxlen=6000))
    attackers: dict[str, float] = field(default_factory=dict)
    defenders: dict[int, float] = field(default_factory=dict)
    smokes: list[tuple[float, list[float]]] = field(default_factory=list)
    flares: list[tuple[float, list[float]]] = field(default_factory=list)
    blasts: list[tuple[float, list[float]]] = field(default_factory=list)
    origin_pos: list[float] = field(default_factory=list)
    def_pos_hist: collections.deque[tuple[float, dict[int, float]]] = field(default_factory=lambda: collections.deque(maxlen=24))

    def loud_count(self, t0: float, t1: float) -> int:
        return sum(1 for t, c, _ in self.events if c in LOUD_CLASSES and t0 < t <= t1)

    def trend(self, now: float) -> str:
        r1 = self.loud_count(now - 60.0, now)
        if r1 == 0:
            return "quiet"
        r0 = self.loud_count(now - 120.0, now - 60.0)
        if r1 >= max(4.0, 1.5 * r0):
            return "rising"
        if r0 >= 4 and r1 <= 0.5 * r0:
            return "fading"
        return "steady"

    def intensity(self, now: float) -> str:
        r1 = self.loud_count(now - 60.0, now)
        if r1 >= 40:
            return "heavy"
        if r1 >= 12:
            return "moderate"
        return "light"

    def sustained(self, now: float) -> bool:
        return self.ever_sustained and (now - self.last_loud_t) <= 45.0

    def duration(self, now: float) -> float:
        if self.first_loud_t < 0.0:
            return 0.0
        return max(0.0, min(now, self.last_loud_t + 30.0) - self.first_loud_t)

    def recent_classes(self, now: float, window: float = 30.0) -> set[str]:
        return {c for t, c, _ in self.events if (now - window) < t <= now + 1.0}

    def attacker_count(self, now: float) -> int:
        return sum(1 for t in self.attackers.values() if (now - t) <= 90.0)

    def cues(self, now: float) -> list[str]:
        cls = self.recent_classes(now, 90.0)
        out: list[str] = []
        if "loud" in cls:
            out.append("small arms")
        if "heavy" in cls:
            out.append("MG/heavy weapons")
        if "blast" in cls:
            out.append("explosions")
        if any((now - t) <= 120.0 for t, _ in self.smokes):
            out.append("smoke")
        if any((now - t) <= 90.0 for t, _ in self.flares):
            out.append("flares")
        return out


@dataclass
class GroupAwareness:
    gid: int
    battle_id: str
    level: int
    dist: float
    heard: bool
    saw: str
    t: float


class Battlefield:
    """Raw-cue battle clustering and per-group hearing/sight (ground truth; Overseer/local-reaction input only)."""

    def __init__(self, wm: WorldModel) -> None:
        self.wm = wm
        self.battles: dict[str, Battle] = {}
        self.awareness: dict[int, GroupAwareness] = {}
        self.eval_seq = 0
        self.new_logs: list[dict[str, Any]] = []
        self._seq = 0
        self._last_eval = -999.0
        self._los_cache: dict[tuple[Any, ...], bool] = {}
        self.peak_aware: dict[str, int] = {}
        self.sustained_ids: set[str] = set()

    def reset(self) -> None:
        self.battles.clear()
        self.awareness.clear()
        self.eval_seq = 0
        self.new_logs.clear()
        self._seq = 0
        self._last_eval = -999.0
        self._los_cache.clear()
        self.peak_aware.clear()
        self.sustained_ids.clear()

    # ------------------------------------------------------------------ ingest
    def _at_base(self, pos: list[float]) -> bool:
        bp = self.wm.base_pos
        return (bp[0] != 0.0 or bp[1] != 0.0) and math.hypot(pos[0] - bp[0], pos[1] - bp[1]) <= 500.0

    def _shot_side(self, d: dict[str, Any]) -> str:
        if d.get("player"):
            return "atk"
        side = str(d.get("side") or "").upper()
        if not side:
            g = self.wm.groups.get(int(d.get("gid", -1)))
            side = g.side if g is not None else ""
        if side == "WEST":
            return "atk"
        if side not in ("CIV", "") and self.wm.is_enemy_side(side):
            return "def"
        return ""

    def _nearest_battle(self, pos: list[float], max_d: float) -> Battle | None:
        best: Battle | None = None
        best_d = max_d
        for b in self.battles.values():
            if b.ended:
                continue
            d = math.hypot(b.pos[0] - pos[0], b.pos[1] - pos[1])
            if d <= best_d:
                best_d = d
                best = b
        return best

    def _add_cue(self, t: float, pos: list[float], cls: str, side: str, sid: str | int | None) -> None:
        b = self._nearest_battle(pos, BATTLE_MERGE_M)
        if b is None:
            if cls not in LOUD_CLASSES and cls != "sup":
                return
            self._seq += 1
            b = Battle(battle_id=f"bt_{self._seq}", pos=list(pos), started=t, last_t=t, origin_pos=list(pos))
            self.battles[b.battle_id] = b
            place = self.wm.atlas.describe_pos(pos[0], pos[1]) if self.wm.atlas else ""
            self.new_logs.append({"t": t, "cat": "BATTLE", "text": f"Battle {b.battle_id} opened{(' near ' + place) if place else ''} ({cls})", "pos": [round(pos[0]), round(pos[1])]})
        alpha = 0.06 if cls in LOUD_CLASSES else 0.03
        nx = b.pos[0] + (pos[0] - b.pos[0]) * alpha
        ny = b.pos[1] + (pos[1] - b.pos[1]) * alpha
        ox, oy = (b.origin_pos[0], b.origin_pos[1]) if len(b.origin_pos) >= 2 else (b.pos[0], b.pos[1])
        drift = math.hypot(nx - ox, ny - oy)
        if drift > 200.0:
            scale = 200.0 / drift
            nx = ox + (nx - ox) * scale
            ny = oy + (ny - oy) * scale
        b.pos[0], b.pos[1] = nx, ny
        if pos[2] != 0.0:
            b.pos[2] = pos[2] if b.pos[2] == 0.0 else b.pos[2] + (pos[2] - b.pos[2]) * alpha
        b.last_t = max(b.last_t, t)
        b.events.append((t, cls, side))
        if side == "atk" and sid is not None:
            b.attackers[str(sid)] = max(t, b.attackers.get(str(sid), t))
        elif side == "def" and isinstance(sid, int) and sid >= 0:
            b.defenders[sid] = max(t, b.defenders.get(sid, t))
        if cls in LOUD_CLASSES:
            if b.first_loud_t < 0.0:
                b.first_loud_t = t
            if b.last_loud_t < 0.0 or (t - b.last_loud_t) > SUSTAIN_GAP_S:
                b.streak_start = t
                b.streak_count = 0
            b.streak_count += 1
            b.last_loud_t = max(b.last_loud_t, t)
            if (b.last_loud_t - b.streak_start) >= SUSTAIN_MIN_S and b.streak_count >= SUSTAIN_MIN_EVENTS:
                b.ever_sustained = True
                self.sustained_ids.add(b.battle_id)
            if cls == "blast":
                b.blasts.append((t, list(pos)))
                if len(b.blasts) > 30:
                    b.blasts.pop(0)

    def _add_visual(self, t: float, pos: list[float], kind: str) -> None:
        b = self._nearest_battle(pos, 400.0)
        if b is None:
            return
        lst = b.smokes if kind == "smoke" else b.flares
        lst.append((t, list(pos)))
        if len(lst) > 20:
            lst.pop(0)

    def ingest(self, signals: list[dict[str, Any]]) -> None:
        """Consume raw WorldModel signals (every shot, before C2's acoustic cell throttle)."""
        for sig in signals:
            st = sig.get("type", "")
            d = sig.get("data") or {}
            t_raw = sig.get("t")
            t = float(t_raw) if isinstance(t_raw, (int, float)) else self.wm.mission_time
            if st not in ("shot", "blast", "ordnance", "ord_impact", "unit_killed"):
                continue
            pos = _pos3(d.get("pos"))
            if pos is None or self._at_base(pos):
                continue
            if st == "shot":
                side = self._shot_side(d)
                if not side:
                    continue
                cls = "heavy" if d.get("heavy") else ("sup" if d.get("sup") else "loud")
                if d.get("player"):
                    sid: str | int | None = str(d.get("uid") or d.get("name") or "player")
                elif side == "atk":
                    sid = f"w{d.get('gid', -1)}"
                else:
                    sid = int(d.get("gid", -1))
                self._add_cue(t, pos, cls, side, sid)
            elif st == "blast":
                self._add_cue(t, pos, "blast", "", None)
            elif st == "ordnance":
                ok = str(d.get("k", ""))
                if ok in ("smoke", "flare"):
                    self._add_visual(t, pos, ok)
                elif ok in ("rocket", "mortar", "shell", "cannon"):
                    side = "atk" if d.get("player") or str(d.get("side") or "").upper() == "WEST" else "def"
                    self._add_cue(t, pos, "heavy", side, None)
            elif st == "ord_impact":
                okind = ""
                for o in reversed(self.wm.recent_ordnance):
                    if o.get("oid") == d.get("oid"):
                        okind = str(o.get("k", ""))
                        break
                if okind in EXPLOSIVE_IMPACTS:
                    self._add_cue(t, pos, "blast", "", None)
                elif okind == "grenade":
                    self._add_cue(t, pos, "heavy", "", None)
            elif st == "unit_killed":
                b = self._nearest_battle(pos, BATTLE_MERGE_M)
                if b is not None:
                    b.casualties += 1

    # --------------------------------------------------------------- sensing
    def _eye(self, pos: list[float], dz: float = EYE_Z) -> list[float]:
        z = float(pos[2]) if len(pos) > 2 and pos[2] else (self.wm.atlas.elevation_at(pos[0], pos[1]) if self.wm.atlas else 0.0)
        return [float(pos[0]), float(pos[1]), z + dz]

    def los(self, a: list[float], b: list[float], a_dz: float = EYE_Z, b_dz: float = 1.0) -> bool:
        atlas = self.wm.atlas
        if atlas is None:
            return True
        key = (round(a[0] / 25.0), round(a[1] / 25.0), round(a_dz, 1), round(b[0] / 25.0), round(b[1] / 25.0), round(b_dz, 1))
        hit = self._los_cache.get(key)
        if hit is None:
            hit = atlas.terrain_los_fallback(self._eye(a, a_dz), self._eye(b, b_dz))
            if len(self._los_cache) > 20000:
                self._los_cache.clear()
            self._los_cache[key] = hit
        return hit

    def active_battles(self, now: float, max_idle: float = 90.0) -> list[Battle]:
        return [b for b in self.battles.values() if not b.ended and (now - b.last_t) <= max_idle]

    def listeners(self) -> list[GroupState]:
        return [
            g for g in self.wm.groups.values()
            if self.wm.is_enemy_side(g.side) and g.side not in ("WEST", "CIV") and g.combat_effective > 0 and g.confirmed
        ]

    def _assess(self, g: GroupState, b: Battle, now: float, classes: set[str], sustained: bool, dur: float) -> tuple[int, float, bool, str]:
        d = math.hypot(g.pos[0] - b.pos[0], g.pos[1] - b.pos[1])
        if d > 4200.0:
            return 0, d, False, ""
        rng = 0.0
        for c in classes:
            r = HEAR_RANGE_M.get(c, 0.0)
            if c != "sup" and sustained:
                r *= SUSTAIN_RANGE_BONUS
            rng = max(rng, r)
        heard = False
        if rng > 0.0 and d <= rng:
            eff = rng
            if d > 120.0:
                if not self.los(g.pos, b.pos):
                    eff *= RIDGE_FACTOR
                if self.wm.atlas is not None and self.wm.atlas.forest_fraction_along(g.pos, b.pos) >= 0.4:
                    eff *= FOREST_FACTOR
            heard = d <= eff
        saw = ""
        if sustained and d <= VIS_BATTLE_M and self.los(g.pos, b.pos, EYE_Z, 2.0):
            saw = "battle"
        if not saw:
            for bt, bp in reversed(b.blasts):
                if (now - bt) > 30.0:
                    break
                if math.hypot(g.pos[0] - bp[0], g.pos[1] - bp[1]) <= HEAR_RANGE_M["blast"] and self.los(g.pos, bp, EYE_Z, 2.0):
                    saw = "blast"
                    break
        if not saw and self.wm.sun >= 0.25:
            for st_t, sp in reversed(b.smokes):
                if (now - st_t) > 90.0:
                    break
                if math.hypot(g.pos[0] - sp[0], g.pos[1] - sp[1]) <= VIS_SMOKE_M and self.los(g.pos, sp, EYE_Z, SMOKE_PLUME_Z):
                    saw = "smoke"
                    break
        if not saw and self.wm.sun < 0.5:
            for ft, fp in reversed(b.flares):
                if (now - ft) > 60.0:
                    break
                if math.hypot(g.pos[0] - fp[0], g.pos[1] - fp[1]) <= VIS_FLARE_M and self.los(g.pos, fp, EYE_Z, FLARE_Z):
                    saw = "flare"
                    break
        level = 1 if heard else 0
        if (heard and sustained) or saw:
            level = 2
        if level >= 2 and (d <= 800.0 or saw == "battle" or (heard and dur >= 90.0)):
            level = 3
        return level, d, heard, saw

    def _anchor_pos(self, b: Battle) -> list[float]:
        obj = self.wm.objectives.get(b.objective_id) if b.objective_id else None
        if obj is not None:
            return obj.anchor
        return b.origin_pos if len(b.origin_pos) >= 2 else b.pos

    def _evaluate(self, now: float) -> None:
        active = self.active_battles(now)
        for b in active:
            b.objective_id = self._battle_objective(b)
            anchor = self._anchor_pos(b)
            defs = self.defenders_of(b)
            pos_map: dict[int, float] = {}
            for g in defs:
                if g.combat_effective <= 0 or g.locked or g.veh_cat in (*STATIC_GUNS, "STATIC_MORTAR"):
                    continue
                gd = math.hypot(g.pos[0] - anchor[0], g.pos[1] - anchor[1])
                if gd <= 600.0:
                    pos_map[g.gid] = gd
            if pos_map:
                b.def_pos_hist.append((now, pos_map))
        fresh: dict[int, GroupAwareness] = {}
        if active:
            prep = [(b, b.recent_classes(now, 30.0), b.sustained(now), b.duration(now)) for b in active]
            for g in self.listeners():
                best: tuple[int, float, bool, str, Battle] | None = None
                for b, classes, sustained, dur in prep:
                    if not classes and not b.blasts and not b.smokes and not b.flares:
                        continue
                    lvl, d, heard, saw = self._assess(g, b, now, classes, sustained, dur)
                    if lvl <= 0:
                        continue
                    if best is None or (lvl, -d) > (best[0], -best[1]):
                        best = (lvl, d, heard, saw, b)
                if best is None:
                    continue
                lvl, d, heard, saw, b = best
                prev = self.awareness.get(g.gid)
                if prev is not None and prev.battle_id == b.battle_id and prev.level > lvl:
                    lvl = prev.level
                fresh[g.gid] = GroupAwareness(gid=g.gid, battle_id=b.battle_id, level=lvl, dist=round(d, 1), heard=heard, saw=saw, t=now)
                pk = b.battle_id
                self.peak_aware[pk] = max(self.peak_aware.get(pk, 0), sum(1 for a in fresh.values() if a.battle_id == pk and a.level >= 2))
        # Keep sticky awareness for a short while after a battle goes idle
        for gid, aw in self.awareness.items():
            if gid in fresh:
                continue
            b = self.battles.get(aw.battle_id)
            if b is not None and (now - b.last_t) <= 180.0:
                fresh[gid] = aw
        self.awareness = fresh

    def update(self, now: float) -> bool:
        for bid, b in list(self.battles.items()):
            if not b.ended and (now - b.last_t) > BATTLE_END_S:
                b.ended = True
                self.new_logs.append({"t": now, "cat": "BATTLE", "text": f"Battle {bid} went quiet after {round(b.duration(now) / 60.0, 1)}m", "pos": [round(b.pos[0]), round(b.pos[1])]})
            if b.ended and (now - b.last_t) > BATTLE_KEEP_S:
                self.battles.pop(bid, None)
                continue
            while b.events and b.events[0][0] < now - 240.0:
                b.events.popleft()
        if (now - self._last_eval) < EVAL_INTERVAL_S:
            return False
        self._last_eval = now
        self._evaluate(now)
        self.eval_seq += 1
        return True

    # ----------------------------------------------------------- objectives
    def _battle_objective(self, b: Battle) -> str:
        best = ""
        best_d = 800.0
        for o in self.wm.objectives.values():
            d = math.hypot(o.anchor[0] - b.pos[0], o.anchor[1] - b.pos[1])
            if d <= best_d:
                best_d = d
                best = o.obj_id
        return best

    def defenders_of(self, b: Battle) -> list[GroupState]:
        obj = self.wm.objectives.get(b.objective_id) if b.objective_id else None
        out: list[GroupState] = []
        for g in self.wm.groups.values():
            if not self.wm.is_enemy_side(g.side) or g.side in ("WEST", "CIV") or g.start_count <= 0 or is_looter_faction(g.faction):
                continue
            near = (
                math.hypot(g.start_pos[0] - b.pos[0], g.start_pos[1] - b.pos[1]) <= 350.0
                or g.gid in b.defenders
                or (g.combat_effective > 0 and math.hypot(g.pos[0] - b.pos[0], g.pos[1] - b.pos[1]) <= 300.0)
            )
            core = obj is not None and g.objective_id == obj.obj_id and g.objective_role == "core"
            if near or core:
                out.append(g)
        return out

    def defender_state(self, b: Battle, now: float) -> str:
        """holding | shaken | broken | overrun | retreating | none (existing compute_cohesion + retreat flag)."""
        defs = self.defenders_of(b)
        if not defs:
            return "none"
        start = sum(g.start_count for g in defs)
        cur = sum(g.combat_effective for g in defs)
        if cur <= 0:
            return "overrun"
        if any(
            g.combat_effective > 0 and g.last_order_kind == "tactical_withdraw" and (now - g.last_order_time) <= 300.0
            for g in defs
        ):
            return "retreating"
        if b.def_pos_hist:
            t_now, cur_map = b.def_pos_hist[-1]
            by_gid = {g.gid: g for g in defs if g.combat_effective > 0}
            for t_old, old_map in b.def_pos_hist:
                if not (30.0 <= (t_now - t_old) <= 75.0):
                    continue
                eff_rec = 0
                for gid, d_now in cur_map.items():
                    d_old = old_map.get(gid)
                    grp = by_gid.get(gid)
                    if d_old is None or grp is None:
                        continue
                    if (d_now - d_old) >= 80.0 and d_now >= 200.0:
                        eff_rec += grp.combat_effective
                if cur > 0 and eff_rec >= cur * 0.5:
                    return "retreating"
        tier = max(defs, key=lambda g: g.start_count).tier
        coh = compute_cohesion(cur, start, tier)
        if coh == "BROKEN":
            return "broken"
        return "holding" if coh == "STEADY" else "shaken"

    def summary(self) -> dict[str, Any]:
        return {
            "battles": self._seq,
            "sustained": len(self.sustained_ids),
        }


class LocalReactionScheduler:
    """Deterministic local initiative: cells of nearby same-side groups pool what their best observer sees."""

    def __init__(self, wm: WorldModel, bf: Battlefield) -> None:
        self.wm = wm
        self.bf = bf
        self.done: dict[tuple[int, str], str] = {}
        self.done_exec: dict[tuple[int, str], str] = {}
        self.braced: dict[int, str] = {}
        self.braced_exec: set[int] = set()
        self.backoff: dict[int, float] = {}
        self.moved_at: dict[int, float] = {}
        self.moved_exec: set[int] = set()
        self.released: dict[int, float] = {}
        self.released_exec: set[int] = set()
        self.cells: list[list[int]] = []
        self._last_seq = -1
        self._last_exec = False
        self.stats: collections.Counter[str] = collections.Counter()

    def reset(self) -> None:
        self.done.clear()
        self.done_exec.clear()
        self.braced.clear()
        self.braced_exec.clear()
        self.backoff.clear()
        self.moved_at.clear()
        self.moved_exec.clear()
        self.released.clear()
        self.released_exec.clear()
        self.cells = []
        self._last_seq = -1
        self._last_exec = False
        self.stats.clear()

    def _build_cells(self, groups: list[GroupState]) -> list[list[GroupState]]:
        parent = {g.gid: g.gid for g in groups}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        shout = max(0.0, self.wm.shout_range_m)
        for i, a in enumerate(groups):
            for b in groups[i + 1:]:
                if a.side != b.side or is_looter_faction(a.faction) != is_looter_faction(b.faction):
                    continue
                d = math.hypot(a.pos[0] - b.pos[0], a.pos[1] - b.pos[1])
                if (shout > 0.0 and d <= shout) or (d <= CELL_LOS_LINK_M and self.bf.los(a.pos, b.pos, EYE_Z, EYE_Z)):
                    parent[find(a.gid)] = find(b.gid)
        cells: dict[int, list[GroupState]] = {}
        for g in groups:
            cells.setdefault(find(g.gid), []).append(g)
        return [sorted(c, key=lambda x: x.gid) for c in sorted(cells.values(), key=lambda c: min(x.gid for x in c))]

    @staticmethod
    def _unit(dx: float, dy: float) -> tuple[float, float]:
        n = math.hypot(dx, dy)
        if n < 1.0:
            return 0.0, 1.0
        return dx / n, dy / n

    def _perimeter(self, obj: Objective, b: Battle, g: GroupState) -> list[int]:
        ax, ay = obj.anchor[0], obj.anchor[1]
        if math.hypot(b.pos[0] - ax, b.pos[1] - ay) >= 150.0:
            ux, uy = self._unit(b.pos[0] - ax, b.pos[1] - ay)
        else:
            ux, uy = self._unit(g.pos[0] - ax, g.pos[1] - ay)
        return [round(ax + ux * 130.0), round(ay + uy * 130.0)]

    def _standoff(self, b: Battle, g: GroupState) -> list[int]:
        d = math.hypot(g.pos[0] - b.pos[0], g.pos[1] - b.pos[1])
        if d <= 350.0:
            return [round(b.pos[0]), round(b.pos[1])]
        ux, uy = self._unit(g.pos[0] - b.pos[0], g.pos[1] - b.pos[1])
        return [round(b.pos[0] + ux * 250.0), round(b.pos[1] + uy * 250.0)]

    def _static_covers(self, g: GroupState, obj: Objective, b: Battle) -> bool:
        for tgt in (obj.anchor, b.pos):
            tp = [tgt[0], tgt[1], tgt[2] if len(tgt) > 2 else 0.0]
            if math.hypot(tp[0] - g.pos[0], tp[1] - g.pos[1]) <= 1500.0 and self.bf.los(g.pos, tp, 2.0, 3.0):
                return True
        return False

    def _fresh_contact(self, g: GroupState, now: float) -> bool:
        return any(p.get("knows", 0.0) >= 1.5 and is_fresh_visual(p, now, 30.0) for p in g.perceptions) or g.lambs_tactic in ENGAGED_TACTICS

    def _zeus_touched(self, g: GroupState, now: float) -> bool:
        touched_at = self.wm.zeus_touched_gids.get(g.gid)
        return touched_at is not None and (now - touched_at) < 900.0

    def _cooldown_active(self, table: dict[int, float], exec_set: set[int], gid: int, now: float, window: float, execute: bool) -> bool:
        t0 = table.get(gid)
        if t0 is None or (now - t0) >= window:
            return False
        return (gid in exec_set) if execute else True

    def collect(self, now: float, *, execute: bool = True) -> list[dict[str, Any]]:
        """Return due local reactions (one per group per battle, upgrades only) when awareness was re-evaluated."""
        if self.bf.eval_seq == self._last_seq and not (execute and not self._last_exec):
            return []
        self._last_seq = self.bf.eval_seq
        self._last_exec = execute
        out: list[dict[str, Any]] = []
        ace_critical = self.wm.ace_medical_summary()["band"] == "CRITICAL_CASUALTIES"
        groups = sorted(self.bf.listeners(), key=lambda g: g.gid)
        cells = self._build_cells(groups)
        self.cells = [[g.gid for g in c] for c in cells if len(c) > 1]

        for cell in cells:
            aware = [(self.bf.awareness[g.gid], g) for g in cell if g.gid in self.bf.awareness and self.bf.awareness[g.gid].level >= 2]
            if not aware:
                continue
            best_aw, observer = max(aware, key=lambda x: (x[0].level, -x[0].dist, -x[1].gid))
            b = self.bf.battles.get(best_aw.battle_id)
            if b is None:
                continue
            cell_level = best_aw.level
            state = self.bf.defender_state(b, now)
            holding = state in HOLDING_STATES
            obj = self.wm.objectives.get(b.objective_id) if b.objective_id else None
            movers = [
                g for g in cell
                if g.role not in ("SCRIPTED_QRF", "CIVILIAN", "FRIENDLY")
                and not self._zeus_touched(g, now)
                and not is_looter_faction(g.faction)
                and (
                    (not g.locked and g.veh_cat not in (*STATIC_GUNS, "STATIC_MORTAR"))
                    or (g.lock_class == "satellite" and g.veh_cat not in (*STATIC_GUNS, "STATIC_MORTAR"))
                )
            ]
            cell_eff = sum(g.combat_effective for g in movers) + (2 if any(g.has_at for g in movers) else 0)
            has_sat = obj is not None and any(
                g.lock_class == "satellite"
                and g.veh_cat not in (*STATIC_GUNS, "STATIC_MORTAR")
                and g.objective_id == obj.obj_id
                and not is_looter_faction(g.faction)
                and not self._zeus_touched(g, now)
                for g in cell
            )
            seen_enemy = sum(1 for p in observer.perceptions if p.get("knows", 0.0) >= 1.0)
            enemy_est = max(2, b.attacker_count(now), seen_enemy)
            ratio = 0.6 if observer.tier == "LOW" else 0.5
            confident = cell_eff >= (3 if has_sat else 4) and cell_eff >= ratio * enemy_est
            push_ok = cell_level >= 3 and holding and confident and not ace_critical
            releasing = push_ok and has_sat
            cell_ids = [g.gid for g in cell]

            for g in cell:
                if g.role in ("SCRIPTED_QRF", "CIVILIAN", "FRIENDLY") or self._zeus_touched(g, now):
                    continue
                if now < self.backoff.get(g.gid, -1.0):
                    continue
                reaction = ""
                target: list[int] = [round(b.pos[0]), round(b.pos[1])]
                dismount = False
                if self._cooldown_active(self.released, self.released_exec, g.gid, now, 900.0, execute):
                    continue
                if g.locked and g.lock_class in ("explicit", "captive", "sleeper", "triggerman"):
                    continue
                if g.locked and g.lock_class == "pinned" and not self.wm.lkr_live:
                    continue  # legacy recordings cannot tell town sleepers apart: never touch them
                if g.veh_cat == "STATIC_MORTAR":
                    continue
                if is_looter_faction(g.faction):
                    reaction = "brace" if g.locked else "stand_to"
                elif g.veh_cat in STATIC_GUNS:
                    is_aa = g.veh_cat == "STATIC_AA" or bool(self.wm.catalog.vehicle_trait(g.veh_cls).get("aa"))
                    if (
                        releasing
                        and not is_aa
                        and obj is not None
                        and g.objective_role == "satellite"
                        and g.objective_id == obj.obj_id
                        and (not g.locked or g.lock_class == "satellite")
                        and not self._static_covers(g, obj, b)
                    ):
                        reaction = "release_and_cover"
                        target = self._perimeter(obj, b, g)
                        dismount = True
                    else:
                        reaction = "brace"
                elif g.locked:
                    if releasing and obj is not None and g.lock_class == "satellite" and g.objective_id == obj.obj_id:
                        reaction = "release_and_cover"
                        target = self._perimeter(obj, b, g)
                    else:
                        reaction = "brace"
                elif (
                    self._fresh_contact(g, now)
                    or (now - g.last_order_time) < 180.0
                    or (g.last_order_kind == "tactical_withdraw" and (now - g.last_order_time) < 600.0)
                    or self._cooldown_active(self.moved_at, self.moved_exec, g.gid, now, 180.0, execute)
                ):
                    continue
                elif (
                    push_ok
                    and 80.0 < math.hypot(g.pos[0] - b.pos[0], g.pos[1] - b.pos[1]) <= (LOCAL_MARCH_VEH_M if g.veh_cls else LOCAL_MARCH_FOOT_M)
                    and not (g.objective_id and b.objective_id and g.objective_id != b.objective_id)
                    and not (g.objective_id and not b.objective_id and math.hypot(b.pos[0] - g.start_pos[0], b.pos[1] - g.start_pos[1]) > 900.0)
                ):
                    # Local initiative stays within local radius; cross-sector redeployments belong to Hat A
                    target = self._standoff(b, g)
                    is_mobile_veh = bool(g.veh_cls)
                    leash = sector_leash_m(g.tier, is_mobile_veh)
                    lead = max(
                        math.hypot(target[0] - g.pos[0], target[1] - g.pos[1]),
                        math.hypot(target[0] - g.start_pos[0], target[1] - g.start_pos[1]),
                    )
                    if lead <= leash and not (g.veh_cls and not g.veh_can_move):
                        reaction = "march_to_guns"
                    else:
                        reaction = "stand_to"
                        target = [round(b.pos[0]), round(b.pos[1])]
                else:
                    reaction = "stand_to"
                if reaction == "stand_to" and g.behaviour == "COMBAT":
                    continue
                done_tag = "stand_to_aware" if (reaction == "stand_to" and cell_level < 3) else reaction
                key = (g.gid, b.battle_id)
                prev = self.done_exec.get(key) if execute else self.done.get(key)
                if prev == done_tag or (prev is not None and done_tag not in REACT_UPGRADES.get(prev, ())):
                    continue
                if reaction == "brace" and g.gid in self.braced and (not execute or g.gid in self.braced_exec):
                    # Already braced for an adjacent battle: just re-key, no new command
                    self.braced[g.gid] = b.battle_id
                    self.done[key] = done_tag
                    if execute:
                        self.done_exec[key] = done_tag
                    continue
                self.done[key] = done_tag
                if execute:
                    self.done_exec[key] = done_tag
                if reaction == "brace":
                    self.braced[g.gid] = b.battle_id
                    if execute:
                        self.braced_exec.add(g.gid)
                elif execute:
                    self.braced.pop(g.gid, None)
                    self.braced_exec.discard(g.gid)
                elif g.gid not in self.braced_exec:
                    self.braced.pop(g.gid, None)
                if reaction in ("march_to_guns", "release_and_cover"):
                    self.moved_at[g.gid] = now
                    if execute:
                        self.moved_exec.add(g.gid)
                if reaction == "release_and_cover":
                    self.released[g.gid] = now
                    if execute:
                        self.released_exec.add(g.gid)
                self.stats[reaction] += 1
                out.append({
                    "kind": "local_react",
                    "group_id": g.gid,
                    "reaction": reaction,
                    "pos": target,
                    "dismount": dismount,
                    "battle_id": b.battle_id,
                    "objective": obj.obj_id if obj is not None else "",
                    "level": AWARE_NAMES[cell_level],
                    "defender_state": state,
                    "cell": cell_ids,
                    "observer": observer.gid,
                    "prev_reaction": prev or "",
                })

        # Post-battle posture relax for still-locked braced groups (stand_down_group skips protected groups)
        for gid, bid in list(self.braced.items()):
            if execute and gid not in self.braced_exec:
                self.braced.pop(gid, None)
                continue
            g = self.wm.groups.get(gid)
            b = self.bf.battles.get(bid)
            if g is None or g.combat_effective <= 0:
                self.braced.pop(gid, None)
                self.braced_exec.discard(gid)
                continue
            quiet = b is None or b.ended or (now - b.last_loud_t) >= RELAX_QUIET_S
            aw = self.bf.awareness.get(gid)
            if not quiet or (aw is not None and aw.level >= 2 and aw.battle_id != bid):
                continue
            if not g.locked and g.veh_cat not in STATIC_GUNS:
                self.braced.pop(gid, None)
                self.braced_exec.discard(gid)
                continue
            if self._fresh_contact(g, now) or self._zeus_touched(g, now) or now < self.backoff.get(gid, -1.0):
                continue
            self.braced.pop(gid, None)
            self.braced_exec.discard(gid)
            self.stats["relax"] += 1
            out.append({
                "kind": "local_react",
                "group_id": gid,
                "reaction": "relax",
                "pos": [round(g.pos[0]), round(g.pos[1])],
                "dismount": False,
                "battle_id": bid,
                "objective": g.objective_id,
                "level": "UNAWARE",
                "defender_state": "",
                "cell": [gid],
                "observer": gid,
                "prev_reaction": "brace",
            })
        return out

    def rollback(self, info: dict[str, Any]) -> None:
        """SQF reject / audit timeout: forget the reaction so it may be retried after a short backoff."""
        gid = int(info.get("gid", -1))
        bid = str(info.get("battle_id", ""))
        reaction = str(info.get("reaction", ""))
        done_tag = "stand_to_aware" if (reaction == "stand_to" and str(info.get("level", "")) == "CONCERNED") else reaction
        key = (gid, bid)
        prev = str(info.get("prev_reaction", ""))
        if self.done_exec.get(key) == done_tag:
            if prev:
                self.done_exec[key] = prev
            else:
                self.done_exec.pop(key, None)
        if self.done.get(key) == done_tag:
            if prev:
                self.done[key] = prev
            else:
                self.done.pop(key, None)
        if reaction == "brace":
            self.braced.pop(gid, None)
            self.braced_exec.discard(gid)
        elif reaction == "relax" and bid:
            self.braced[gid] = bid
            self.braced_exec.add(gid)
        elif reaction == "release_and_cover":
            self.released.pop(gid, None)
            self.released_exec.discard(gid)
            if prev == "brace" and bid:
                self.braced[gid] = bid
                self.braced_exec.add(gid)
        if reaction in ("march_to_guns", "release_and_cover"):
            self.moved_at.pop(gid, None)
            self.moved_exec.discard(gid)
        self.backoff[gid] = self.wm.mission_time + 60.0
