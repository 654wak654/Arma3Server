"""Fog-of-War Enemy Commander Belief Picture (strict type boundary for Hat A).

Hat A's prompt builder reads ONLY from this object + static IslandAtlas (never WorldModel
directly; sanctioned non-positional scalar inputs passed separately are fsm_state,
pacing_ceiling, light_sun, and fog). State here mutates strictly on:
  1. Initial mission scan baseline (op-start OOB)
  2. Delivered C2 radio relays (sender's self-reported status + reported contact/cue)
  3. Scheduled site radio check-ins (OK updates or MISSED check-in silence)
  4. Dynamic QRF radio check-in (once on arrival/dismount if it has comms)
  5. Confirmed command orders or failed Two-Way C2 order attempts
  6. Time-based jumpiness decay computed solely from believed strength
  7. Delivered battle-level reports and local-initiative move reports (radio/shout path only)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from atlas import bearing_str
from world_model import (
    JUMPINESS_DECAY_STEPS,
    JUMPINESS_ORDER,
    compute_cohesion,
    sector_leash_m,
)

if TYPE_CHECKING:
    from atlas import IslandAtlas, ModpackCatalog
    from c2_engine import C2Engine, CommanderIntelItem
    from world_model import WorldModel


@dataclass
class BelievedGroup:
    gid: int
    site_id: str
    role: str
    faction: str
    tier: str
    radio: str
    start_count: int
    believed_eff: int
    believed_pos: list[int]
    start_pos: list[int] = field(default_factory=lambda: [0, 0])
    veh: str = ""
    veh_cls: str = ""
    tactic: str = "AWARE"
    has_nvg: bool = False
    has_at: bool = False
    veh_can_move: bool = True
    veh_can_fire: bool = True
    mortar_ammo: int = -1
    mortar_types: list[str] = field(default_factory=list)
    ordered_pos: list[int] | None = None
    last_report_t: float = 0.0
    last_order_time: float = -999.0
    status: str = "ACTIVE"  # ACTIVE | NO_RESPONSE | UNKNOWN
    believed_orderable: bool = False
    is_locked_or_qrf: bool = False
    lock_class: str = ""
    mission_role: str = ""


@dataclass
class BelievedSite:
    site_id: str
    name: str
    pos: list[int]
    terrain: str
    faction: str
    tier: str
    site_role: str = ""
    road: str = ""
    landmarks: list[str] = field(default_factory=list)
    high_ground: dict[str, Any] | None = None
    assets: list[str] = field(default_factory=list)
    gids: list[int] = field(default_factory=list)
    start_strength: int = 0
    believed_strength: int = 0
    jumpiness: str = "COMPLACENT"  # COMPLACENT | WARY | JUMPY | COMBAT_ALERT
    cohesion: str = "STEADY"       # STEADY | SHAKEN | BROKEN | DARK
    checkin_status: str = "OK"     # OK | MISSED | NO_RADIO
    last_report_t: float = 0.0
    last_alert_time: float = -999.0


class CommanderPicture:
    def __init__(self) -> None:
        self.world: str = "Altis"
        self.atlas: IslandAtlas | None = None
        self.catalog: ModpackCatalog | None = None
        self.sites: dict[str, BelievedSite] = {}
        self.groups: dict[int, BelievedGroup] = {}
        self.intel_log: list[dict[str, Any]] = []
        self.battles: dict[str, dict[str, Any]] = {}
        self.op_timeline: list[dict[str, Any]] = []
        self._timeline_seen: dict[str, float] = {}
        self.qrf_waves_reported: int = 0
        self._reported_qrf_gids: set[int] = set()

    def reset(self, world: str = "Altis") -> None:
        self.world = world
        self.atlas = None
        self.sites.clear()
        self.groups.clear()
        self.intel_log.clear()
        self.battles.clear()
        self.op_timeline.clear()
        self._timeline_seen.clear()
        self.qrf_waves_reported = 0
        self._reported_qrf_gids.clear()

    def _record_timeline(self, now: float, key: str, text: str, dedup_s: float = 180.0) -> None:
        prev_t = self._timeline_seen.get(key)
        if prev_t is not None and (now - prev_t) < dedup_s:
            return
        self._timeline_seen[key] = now
        self.op_timeline.append({"t": now, "key": key, "text": text})
        if len(self.op_timeline) > 12:
            self.op_timeline = self.op_timeline[-12:]

    def _summarize_site_assets(self, wm: WorldModel, sx: float, sy: float) -> list[str]:
        if not wm.assets:
            return []
        counts: dict[str, int] = {}
        for row in wm.assets:
            if not isinstance(row, (list, tuple)) or len(row) < 5:
                continue
            cls_name = str(row[0])
            apos = row[1]
            crew_cnt = int(row[2])
            dmg = float(row[4])
            if dmg >= 0.85 or not isinstance(apos, (list, tuple)) or len(apos) < 2:
                continue
            if math.hypot(float(apos[0]) - sx, float(apos[1]) - sy) > 220.0:
                continue
            cl = cls_name.lower()
            if cl.startswith(("b_", "mco_heli_", "mco_fob", "rhsusf_")):
                continue
            vcat = wm.catalog.vehicle_category(cls_name)
            if vcat in ("UNARMED_CIV", ""):
                continue
            tr = wm.catalog.vehicle_trait(cls_name)
            if vcat == "STATIC_AA" or (vcat == "STATIC_MG" and tr.get("aa")):
                vcat = "AA_GUN"
            if crew_cnt == 0:
                if vcat == "ARMORED_LR" and ("_hq" in cl or "command" in cl):
                    lbl = "empty COMMAND_VEH"
                else:
                    lbl = f"empty {vcat}"
            elif vcat in ("STATIC_MORTAR", "AA_GUN", "STATIC_MG", "ARMORED_LR", "ARMED_TECH"):
                lbl = vcat
            else:
                continue
            counts[lbl] = counts.get(lbl, 0) + 1
        return [f"{n}x {lbl}" for lbl, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4]]

    @staticmethod
    def _classify_site_role(wm: WorldModel, gids: list[int], site_id: str, site_assets: list[str]) -> str:
        """Infer own-side baseline strategic role strictly from baseline OOB & static assets."""
        members = [wm.groups[gid] for gid in gids if gid in wm.groups]
        has_hvt = any(m.lock_class == "hvt" or m.lock_reason == "hvt" for m in members)
        has_c2_hub = any(m.mission_role == "c2_hub" for m in members)
        has_explicit_res = any(not m.locked and m.mission_role == "reserve" for m in members)
        has_air = any("AIR_SENSOR" in a for a in site_assets)
        has_mortar = any(m.veh_cat == "STATIC_MORTAR" for m in members)
        has_aa = any(
            m.veh_cat == "STATIC_AA" or bool(wm.catalog.vehicle_trait(m.veh_cls).get("aa"))
            for m in members
        ) or any("AA_GUN" in a for a in site_assets)
        has_core_gar = any(m.lock_class in ("garrison", "core", "hvt") for m in members)
        is_obj_site = any(o.site_id == site_id for o in wm.objectives.values())
        has_stationary_asset = any(
            any(tok in a for tok in ("COMMAND_VEH", "empty ARMORED_LR", "empty AIR_SENSOR", "AA_GUN"))
            for a in site_assets
        )
        if has_hvt and has_air:
            return "hq_airbase"
        if has_hvt or has_c2_hub:
            return "command_hq"
        if has_air:
            return "airfield_hub"
        if has_mortar:
            return "fire_support_base"
        if is_obj_site or has_core_gar or has_aa or has_stationary_asset:
            return "fortified_post"
        mob_eff = sum(m.start_count for m in members if not m.locked and m.role in ("MOBILE_RESERVE", "SCREEN_PATROL"))
        has_mob_veh = any(
            not m.locked and m.veh_cat in ("ARMORED_LR", "ARMED_TECH", "TRANSPORT")
            for m in members
        )
        if has_explicit_res or mob_eff >= 6 or (mob_eff >= 4 and has_mob_veh):
            return "mobile_reserve"
        return "outpost"

    def _disambiguate_site_names(self) -> None:
        by_name: dict[str, list[BelievedSite]] = {}
        for bs in self.sites.values():
            by_name.setdefault(bs.name, []).append(bs)
        for base_name, group in by_name.items():
            if len(group) < 2:
                continue
            cx = sum(s.pos[0] for s in group) / len(group)
            cy = sum(s.pos[1] for s in group) / len(group)
            proposed: dict[str, str] = {}
            counts: dict[str, int] = {}
            for s in group:
                brg = bearing_str(s.pos[0] - cx, s.pos[1] - cy)
                cand = f"{base_name} ({brg})"
                proposed[s.site_id] = cand
                counts[cand] = counts.get(cand, 0) + 1
            for s in group:
                cand = proposed[s.site_id]
                if counts[cand] > 1:
                    s.name = f"{base_name} ({s.pos[0] // 100:03d}-{s.pos[1] // 100:03d})"
                else:
                    s.name = cand

    def sync_from_scan(self, wm: WorldModel, c2: C2Engine, is_resync: bool = False) -> None:
        """Initialize HQ's baseline OOB from scan_done (never leaks silent wipes on resync)."""
        self.world = wm.world
        self.atlas = wm.atlas
        self.catalog = wm.catalog
        now = wm.mission_time
        if not is_resync:
            self.sites.clear()
            self.groups.clear()
            self.intel_log.clear()
            self.battles.clear()
            self.op_timeline.clear()
            self._timeline_seen.clear()
            self.qrf_waves_reported = 0
            self._reported_qrf_gids.clear()

        for g in wm.groups.values():
            if not wm.is_enemy_side(g.side) or g.start_count <= 0:
                continue
            has_comms = c2.can_receive_order(g)
            if is_resync and g.gid in self.groups:
                # On resync, only groups with live comms refresh their believed status
                bg = self.groups[g.gid]
                bg.site_id = g.site_id
                if has_comms and g.combat_effective > 0:
                    bg.role = g.role
                    bg.is_locked_or_qrf = g.role in ("LOCKED", "SCRIPTED_QRF")
                    bg.believed_eff = g.combat_effective
                    bg.believed_pos = [round(g.pos[0]), round(g.pos[1])]
                    bg.start_pos = [round(g.start_pos[0]), round(g.start_pos[1])]
                    bg.radio = g.radio_tier
                    bg.tactic = g.lambs_tactic or g.lambs_task or g.behaviour
                    bg.veh = g.veh_cat or g.veh_cls
                    bg.veh_cls = g.veh_cls
                    bg.has_nvg = g.has_nvg
                    bg.has_at = g.has_at
                    bg.veh_can_move = g.veh_can_move
                    bg.veh_can_fire = g.veh_can_fire
                    bg.mortar_ammo = g.mortar_ammo
                    bg.mortar_types = list(g.mortar_types)
                    bg.ordered_pos = None
                    bg.last_report_t = now
                    bg.status = "ACTIVE"
                    bg.believed_orderable = g.radio_tier in ("SR", "LR")
                    bg.mission_role = g.mission_role
                continue

            # Initial scan baseline (or resync discovery): silent groups start at baseline start OOB
            if is_resync and not has_comms:
                eff = g.start_count
                pos2 = [round(g.start_pos[0]), round(g.start_pos[1])]
                tactic = "AWARE"
                status = "UNKNOWN"
            else:
                eff = g.combat_effective if g.confirmed else g.start_count
                pos_src = g.pos if g.confirmed else g.start_pos
                pos2 = [round(pos_src[0]), round(pos_src[1])]
                tactic = (g.lambs_tactic or g.lambs_task or g.behaviour) if g.confirmed else "AWARE"
                status = "ACTIVE" if eff > 0 else "NO_RESPONSE"

            self.groups[g.gid] = BelievedGroup(
                gid=g.gid,
                site_id=g.site_id,
                role=g.role,
                faction=g.faction,
                tier=g.tier,
                radio=g.radio_tier,
                start_count=g.start_count,
                believed_eff=eff,
                believed_pos=pos2,
                start_pos=[round(g.start_pos[0]), round(g.start_pos[1])],
                veh=g.veh_cat or g.veh_cls,
                veh_cls=g.veh_cls,
                tactic=tactic,
                has_nvg=g.has_nvg,
                has_at=g.has_at,
                veh_can_move=True if (is_resync and not has_comms) else g.veh_can_move,
                veh_can_fire=True if (is_resync and not has_comms) else g.veh_can_fire,
                mortar_ammo=-1 if (is_resync and not has_comms) else g.mortar_ammo,
                mortar_types=[] if (is_resync and not has_comms) else list(g.mortar_types),
                last_report_t=now,
                last_order_time=g.last_order_time,
                status=status,
                believed_orderable=has_comms and (g.radio_tier in ("SR", "LR")),
                is_locked_or_qrf=g.role in ("LOCKED", "SCRIPTED_QRF"),
                lock_class=g.lock_class,
                mission_role=g.mission_role,
            )

        for sid, sc in wm.sites.items():
            if is_resync and sid in self.sites:
                bs = self.sites[sid]
                bs.gids = list(sc.gids)
                bs.start_strength = max(bs.start_strength, sc.start_strength)
                self._recompute_site(bs)
                continue
            lc = wm.atlas.landcover_summary(sc.pos[0], sc.pos[1]) if wm.atlas else ""
            rd = wm.atlas.road_summary(sc.pos[0], sc.pos[1]) if wm.atlas else ""
            lms = wm.atlas.nearby_landmarks(sc.pos[0], sc.pos[1]) if wm.atlas else []
            hg = wm.atlas.nearest_high_ground(sc.pos[0], sc.pos[1]) if wm.atlas else None
            site_has_comms = any(
                c2.group_can_reach_command(wm.groups[gid])
                for gid in sc.gids
                if gid in wm.groups
            )
            site_assets = [] if (is_resync and not site_has_comms) else self._summarize_site_assets(wm, sc.pos[0], sc.pos[1])
            s_role = self._classify_site_role(wm, sc.gids, sid, site_assets)
            bs = BelievedSite(
                site_id=sid,
                name=sc.name,
                pos=[round(sc.pos[0]), round(sc.pos[1])],
                terrain=lc,
                faction=sc.faction,
                tier=sc.tier,
                site_role=s_role,
                road=rd,
                landmarks=lms,
                high_ground=hg,
                assets=site_assets,
                gids=list(sc.gids),
                start_strength=sc.start_strength,
                believed_strength=sc.start_strength,
                jumpiness="COMPLACENT",
                cohesion="STEADY",
                checkin_status="OK" if sc.had_comms else "NO_RADIO",
                last_report_t=now,
            )
            self._recompute_site(bs)
            self.sites[sid] = bs
        if not is_resync:
            self._disambiguate_site_names()

    def _ensure_site(self, wm: WorldModel, sid: str, now: float) -> BelievedSite | None:
        """Lazily create a BelievedSite for a post-scan site once its units genuinely check in."""
        if not sid:
            return None
        existing = self.sites.get(sid)
        if existing is not None:
            return existing
        sc = wm.sites.get(sid)
        if sc is None:
            return None
        lc = wm.atlas.landcover_summary(sc.pos[0], sc.pos[1]) if wm.atlas else ""
        rd = wm.atlas.road_summary(sc.pos[0], sc.pos[1]) if wm.atlas else ""
        lms = wm.atlas.nearby_landmarks(sc.pos[0], sc.pos[1]) if wm.atlas else []
        hg = wm.atlas.nearest_high_ground(sc.pos[0], sc.pos[1]) if wm.atlas else None
        bs = BelievedSite(
            site_id=sid,
            name=sc.name,
            pos=[round(sc.pos[0]), round(sc.pos[1])],
            terrain=lc,
            faction=sc.faction,
            tier=sc.tier,
            road=rd,
            landmarks=lms,
            high_ground=hg,
            assets=[],
            gids=[],
            start_strength=0,
            believed_strength=0,
            jumpiness="COMPLACENT",
            cohesion="STEADY",
            checkin_status="OK",
            last_report_t=now,
        )
        self.sites[sid] = bs
        return bs

    def check_qrf_checkins(self, wm: WorldModel, c2: C2Engine) -> None:
        """Allow newly arrived dynamic QRF groups with live comms to check in to HQ."""
        now = wm.mission_time
        for g in wm.groups.values():
            if not g.is_dynamic_spawn or not wm.is_enemy_side(g.side):
                continue
            if g.combat_effective <= 0 or not c2.can_receive_order(g):
                continue
            if g.gid in self._reported_qrf_gids:
                bg = self.groups.get(g.gid)
                if bg is None or bg.role != "SCRIPTED_QRF" or g.role == "SCRIPTED_QRF":
                    continue
                old_sid = bg.site_id
                bg.site_id = g.site_id
                bg.role = g.role
                bg.radio = g.radio_tier
                bg.believed_eff = g.combat_effective
                bg.believed_pos = [round(g.pos[0]), round(g.pos[1])]
                bg.start_pos = [round(g.start_pos[0]), round(g.start_pos[1])]
                bg.veh = g.veh_cat or g.veh_cls
                bg.veh_cls = g.veh_cls
                bg.tactic = g.lambs_tactic or g.lambs_task or g.behaviour
                bg.has_nvg = g.has_nvg
                bg.has_at = g.has_at
                bg.veh_can_move = g.veh_can_move
                bg.veh_can_fire = g.veh_can_fire
                bg.mortar_ammo = g.mortar_ammo
                bg.mortar_types = list(g.mortar_types)
                bg.last_report_t = now
                bg.status = "ACTIVE"
                bg.believed_orderable = g.radio_tier in ("SR", "LR")
                bg.is_locked_or_qrf = g.role in ("LOCKED", "SCRIPTED_QRF")
                bg.mission_role = g.mission_role
                if old_sid != g.site_id:
                    old_bs = self.sites.get(old_sid)
                    if old_bs is not None and g.gid in old_bs.gids:
                        old_bs.gids.remove(g.gid)
                        old_bs.start_strength = max(0, old_bs.start_strength - bg.start_count)
                        if old_bs.gids:
                            self._recompute_site(old_bs)
                        else:
                            del self.sites[old_sid]
                    bs = self._ensure_site(wm, g.site_id, now)
                    if bs is not None:
                        sc = wm.sites.get(g.site_id)
                        if sc is not None:
                            sc.hq_known = True
                            sc.missed_checkin_reported = False
                        bs.checkin_status = "OK"
                        bs.last_report_t = now
                        if g.gid not in bs.gids:
                            bs.gids.append(g.gid)
                            bs.start_strength += bg.start_count
                        self._recompute_site(bs)
                elif old_sid in self.sites:
                    self._recompute_site(self.sites[old_sid])
                continue
            self._reported_qrf_gids.add(g.gid)
            if g.origin == "mission":
                self.qrf_waves_reported += 1
            self.groups[g.gid] = BelievedGroup(
                gid=g.gid,
                site_id=g.site_id,
                role=g.role,
                faction=g.faction,
                tier=g.tier,
                radio=g.radio_tier,
                start_count=g.start_count,
                believed_eff=g.combat_effective,
                believed_pos=[round(g.pos[0]), round(g.pos[1])],
                start_pos=[round(g.start_pos[0]), round(g.start_pos[1])],
                veh=g.veh_cat or g.veh_cls,
                veh_cls=g.veh_cls,
                tactic=g.lambs_tactic or g.lambs_task or g.behaviour,
                has_nvg=g.has_nvg,
                has_at=g.has_at,
                veh_can_move=g.veh_can_move,
                veh_can_fire=g.veh_can_fire,
                mortar_ammo=g.mortar_ammo,
                mortar_types=list(g.mortar_types),
                last_report_t=now,
                last_order_time=g.last_order_time,
                status="ACTIVE",
                believed_orderable=g.radio_tier in ("SR", "LR"),
                is_locked_or_qrf=g.role in ("LOCKED", "SCRIPTED_QRF"),
                lock_class=g.lock_class,
                mission_role=g.mission_role,
            )
            if g.origin == "mission":
                place = wm.atlas.describe_pos(g.pos[0], g.pos[1]) if wm.atlas else g.site_id
                self._record_timeline(now, f"qrf:{place}", f"Reinforcements checked in near {place}", dedup_s=120.0)
            bs = self._ensure_site(wm, g.site_id, now)
            if bs is not None:
                sc = wm.sites.get(g.site_id)
                if sc is not None:
                    sc.hq_known = True
                    sc.missed_checkin_reported = False
                bs.checkin_status = "OK"
                bs.last_report_t = now
                if g.gid not in bs.gids:
                    bs.gids.append(g.gid)
                    bs.start_strength += g.start_count
                self._recompute_site(bs)

    def apply_delivered_intel(self, item: CommanderIntelItem) -> None:
        """Update HQ belief from a delivered C2 radio report."""
        now = item.t
        self.intel_log.append({
            "id": item.intel_id,
            "t": now,
            "kind": item.kind,
            "src_gid": item.source_gid,
            "site_id": item.source_site,
            "faction": item.faction,
            "tier": item.tier,
            "pos": list(item.reported_pos) if item.reported_pos else None,
            "err_m": item.uncertainty_m,
            "report": item.distorted_text,
        })
        if len(self.intel_log) > 30:
            self.intel_log = self.intel_log[-30:]

        if item.kind != "missed_checkin" and item.source_gid >= 0:
            bg = self.groups.get(item.source_gid)
            if bg is not None:
                if item.sender_eff is not None:
                    bg.believed_eff = item.sender_eff
                if item.sender_pos is not None:
                    bg.believed_pos = [round(item.sender_pos[0]), round(item.sender_pos[1])]
                    bg.ordered_pos = None
                if item.sender_radio:
                    bg.radio = item.sender_radio
                if item.sender_tactic:
                    bg.tactic = item.sender_tactic
                if item.sender_role:
                    bg.role = item.sender_role
                    bg.is_locked_or_qrf = item.sender_role in ("LOCKED", "SCRIPTED_QRF")
                if item.sender_veh_cls is not None:
                    bg.veh_cls = item.sender_veh_cls
                    if self.catalog is not None:
                        bg.veh = self.catalog.vehicle_category(item.sender_veh_cls) or item.sender_veh_cls
                if item.sender_at is not None:
                    bg.has_at = item.sender_at
                if item.sender_veh_mob is not None:
                    bg.veh_can_move = item.sender_veh_mob
                if item.sender_veh_gun is not None:
                    bg.veh_can_fire = item.sender_veh_gun
                if item.sender_mortar_ammo is not None:
                    bg.mortar_ammo = item.sender_mortar_ammo
                if item.sender_mortar_types is not None:
                    bg.mortar_types = list(item.sender_mortar_types)
                bg.last_report_t = now
                bg.status = "ACTIVE"
                bg.believed_orderable = bg.radio in ("SR", "LR")
                if item.kind == "local_move" and item.reported_pos:
                    bg.ordered_pos = [round(item.reported_pos[0]), round(item.reported_pos[1])]
                    bg.last_order_time = now
                if bg.site_id in self.sites:
                    bs = self.sites[bg.site_id]
                    if bs.checkin_status == "MISSED":
                        bs.checkin_status = "OK"
                    bs.last_report_t = now
                    self._recompute_site(bs)

        src_bs = self.sites.get(item.source_site)
        src_lbl = src_bs.name if src_bs is not None else (item.source_site or "sector")
        if item.kind == "contact":
            self._raise_site_jumpiness(item.source_site, "COMBAT_ALERT", now)
            self._record_timeline(now, f"contact:{item.source_site}", f"{src_lbl}: confirmed enemy contact (G{item.source_gid})", dedup_s=240.0)
        elif item.kind == "blast":
            if item.reported_pos:
                self._raise_nearby_jumpiness(item.reported_pos, item.faction, 2200.0, "JUMPY", now)
            self._raise_site_jumpiness(item.source_site, "JUMPY", now)
            self._record_timeline(now, f"blast:{item.source_site}", f"{src_lbl}: explosion/smoke reported", dedup_s=180.0)
        elif item.kind == "acoustic":
            self._raise_site_jumpiness(item.source_site, "JUMPY", now)
        elif item.kind == "battle" and item.battle_id:
            if item.reported_pos and item.battle_trend != "quiet":
                self._raise_nearby_jumpiness(item.reported_pos, item.faction, 1500.0, "JUMPY", now)
            prev = self.battles.get(item.battle_id)
            heard_by = sorted({*(prev["heard_by"] if prev else []), item.source_gid})
            near = ""
            if self.atlas is not None and item.reported_pos:
                near = self.atlas.describe_pos(float(item.reported_pos[0]), float(item.reported_pos[1]))
            if item.battle_trend != "quiet":
                b_lbl = near or src_lbl
                if prev is None or item.battle_state in ("shaken", "broken", "overrun", "retreating") or item.battle_intensity == "heavy":
                    self._record_timeline(
                        now,
                        f"battle:{item.battle_id}:{item.battle_state}:{item.battle_intensity}",
                        f"{b_lbl}: {item.battle_intensity} firefight ({item.battle_state})",
                        dedup_s=180.0,
                    )
            self.battles[item.battle_id] = {
                "battle_id": item.battle_id,
                "intel_id": item.intel_id,
                "faction": item.faction,
                "near": near,
                "pos": list(item.reported_pos) if item.reported_pos else None,
                "err_m": item.uncertainty_m,
                "intensity": item.battle_intensity,
                "trend": item.battle_trend,
                "defender_state": item.battle_state,
                "reported_duration_s": item.battle_duration_s,
                "t": now,
                "heard_by": heard_by,
            }
        elif item.kind == "missed_checkin" and item.reported_pos:
            self._raise_nearby_jumpiness(item.reported_pos, item.faction, 2000.0, "JUMPY", now)
            self._record_timeline(now, f"dark:{item.source_site}", f"{src_lbl}: went dark (missed radio check-in)", dedup_s=300.0)

    def apply_checkin_update(self, upd: dict[str, Any], wm: WorldModel | None = None) -> None:
        """Update HQ belief from a scheduled site radio check-in (OK or MISSED)."""
        sid = str(upd.get("site_id", ""))
        now = float(upd.get("t", 0.0))
        bs = self.sites.get(sid)
        if bs is None:
            if upd.get("ok") and upd.get("reported_groups") and wm is not None:
                bs = self._ensure_site(wm, sid, now)
            if bs is None:
                return
        if upd.get("ok"):
            bs.checkin_status = "OK"
            bs.last_report_t = now
            reported_map = {int(r["gid"]): r for r in upd.get("reported_groups", [])}
            for rgid, r in reported_map.items():
                if rgid not in self.groups and wm is not None and rgid in wm.groups:
                    wg = wm.groups[rgid]
                    self.groups[rgid] = BelievedGroup(
                        gid=wg.gid,
                        site_id=sid,
                        role=str(r.get("role") or wg.role),
                        faction=wg.faction,
                        tier=wg.tier,
                        radio=str(r.get("radio") or wg.radio_tier),
                        start_count=wg.start_count,
                        believed_eff=int(r["eff"]),
                        believed_pos=[round(r["pos"][0]), round(r["pos"][1])],
                        start_pos=[round(wg.start_pos[0]), round(wg.start_pos[1])],
                        veh=wg.veh_cat or wg.veh_cls,
                        veh_cls=str(r.get("veh_cls") or wg.veh_cls),
                        tactic=str(r.get("tactic") or wg.behaviour),
                        has_nvg=wg.has_nvg,
                        has_at=bool(r.get("at", wg.has_at)),
                        veh_can_move=bool(r.get("vmob", wg.veh_can_move)),
                        veh_can_fire=bool(r.get("vgun", wg.veh_can_fire)),
                        mortar_ammo=int(r.get("ma", wg.mortar_ammo)),
                        mortar_types=[str(x) for x in r["mt"]] if isinstance(r.get("mt"), list) else list(wg.mortar_types),
                        last_report_t=now,
                        last_order_time=wg.last_order_time,
                        status="ACTIVE",
                        believed_orderable=str(r.get("radio") or wg.radio_tier) in ("SR", "LR"),
                        is_locked_or_qrf=str(r.get("role") or wg.role) in ("LOCKED", "SCRIPTED_QRF"),
                        lock_class=wg.lock_class,
                    )
                if rgid not in bs.gids and rgid in self.groups:
                    bs.gids.append(rgid)
                    bs.start_strength += self.groups[rgid].start_count
            for gid in bs.gids:
                bg = self.groups.get(gid)
                if bg is None:
                    continue
                if gid in reported_map:
                    r = reported_map[gid]
                    bg.believed_eff = int(r["eff"])
                    bg.believed_pos = [round(r["pos"][0]), round(r["pos"][1])]
                    bg.ordered_pos = None
                    bg.radio = str(r.get("radio") or bg.radio)
                    bg.tactic = str(r.get("tactic") or bg.tactic)
                    if r.get("role"):
                        bg.role = str(r["role"])
                        bg.is_locked_or_qrf = bg.role in ("LOCKED", "SCRIPTED_QRF")
                    if "veh_cls" in r:
                        bg.veh_cls = str(r["veh_cls"] or "")
                        if self.catalog is not None:
                            bg.veh = self.catalog.vehicle_category(bg.veh_cls) or bg.veh_cls
                    if "at" in r:
                        bg.has_at = bool(r["at"])
                    if "vmob" in r:
                        bg.veh_can_move = bool(r["vmob"])
                    if "vgun" in r:
                        bg.veh_can_fire = bool(r["vgun"])
                    if "ma" in r:
                        bg.mortar_ammo = int(r["ma"])
                    if isinstance(r.get("mt"), list):
                        bg.mortar_types = [str(x) for x in r["mt"]]
                    bg.last_report_t = now
                    bg.status = "ACTIVE"
                    bg.believed_orderable = bg.radio in ("SR", "LR")
                elif bg.believed_orderable:
                    # Previously radio-equipped group failed to answer site check-in
                    bg.believed_eff = 0
                    bg.status = "NO_RESPONSE"
                    bg.believed_orderable = False
            self._recompute_site(bs)
        else:
            bs.checkin_status = "MISSED"
            bs.believed_strength = 0
            bs.cohesion = "DARK"
            for gid in bs.gids:
                bg = self.groups.get(gid)
                if bg is not None:
                    bg.believed_eff = 0
                    bg.status = "NO_RESPONSE"
                    bg.believed_orderable = False

    def record_order_sent(self, gid: int, kind: str, pos: list[float] | None, now: float) -> dict[str, Any] | None:
        bg = self.groups.get(gid)
        if bg is None:
            return None
        prev = {
            "gid": gid,
            "t": now,
            "prev_order_t": bg.last_order_time,
            "prev_tactic": bg.tactic,
            "prev_ordered_pos": list(bg.ordered_pos) if bg.ordered_pos else None,
        }
        bg.last_order_time = now
        bg.tactic = kind
        if pos and len(pos) >= 2:
            bg.ordered_pos = [round(pos[0]), round(pos[1])]
        return prev

    def rollback_order(self, snap: dict[str, Any] | None) -> None:
        if not snap:
            return
        bg = self.groups.get(int(snap.get("gid", -1)))
        if bg is None or bg.last_order_time != snap.get("t"):
            return
        bg.last_order_time = float(snap["prev_order_t"])
        bg.tactic = str(snap["prev_tactic"])
        prev_pos = snap.get("prev_ordered_pos")
        bg.ordered_pos = list(prev_pos) if prev_pos else None

    def record_order_unreachable(self, gid: int, now: float) -> None:
        """Two-Way C2 feedback: HQ attempted to radio a group and got no ack."""
        bg = self.groups.get(gid)
        if bg is None:
            return
        bg.status = "NO_RESPONSE"
        bg.believed_orderable = False
        bg.believed_eff = 0
        if bg.site_id in self.sites:
            self._recompute_site(self.sites[bg.site_id])

    def decay_jumpiness(self, now: float) -> None:
        for bs in self.sites.values():
            if bs.jumpiness not in JUMPINESS_DECAY_STEPS or bs.believed_strength <= 0:
                continue
            next_lvl, base_wait = JUMPINESS_DECAY_STEPS[bs.jumpiness]
            loss_frac = max(0.0, (bs.start_strength - bs.believed_strength) / max(1, bs.start_strength))
            wait_s = base_wait * (1.0 + loss_frac)
            if (now - bs.last_alert_time) >= wait_s:
                bs.jumpiness = next_lvl
                bs.last_alert_time = now

    def believed_loss_ratio(self) -> float:
        start = sum(bs.start_strength for bs in self.sites.values())
        if start <= 0:
            return 0.0
        cur = sum(bs.believed_strength for bs in self.sites.values())
        return max(0.0, min(1.0, 1.0 - (cur / start)))

    def newly_battered_sites(self, already_reported: set[str]) -> list[str]:
        out = []
        for sid, bs in self.sites.items():
            if sid in already_reported:
                continue
            if bs.start_strength >= 3 and bs.believed_strength > 0 and (bs.believed_strength / bs.start_strength) < 0.40:
                out.append(sid)
        return out

    def has_orderable_assets(self) -> bool:
        """True if HQ believes at least one live, non-locked group or fire-support asset can receive radio orders."""
        return any(
            bg.believed_orderable and bg.believed_eff > 0 and bg.status != "NO_RESPONSE" and not bg.is_locked_or_qrf
            for bg in self.groups.values()
        )

    def _recompute_site(self, bs: BelievedSite) -> None:
        if bs.checkin_status == "MISSED":
            bs.believed_strength = 0
            bs.cohesion = "DARK"
            return
        cur = sum(self.groups[g].believed_eff for g in bs.gids if g in self.groups)
        bs.believed_strength = cur
        bs.cohesion = compute_cohesion(cur, bs.start_strength, bs.tier)

    def _raise_site_jumpiness(self, site_id: str, level: str, now: float) -> None:
        bs = self.sites.get(site_id)
        if bs is None:
            return
        if JUMPINESS_ORDER.index(level) > JUMPINESS_ORDER.index(bs.jumpiness):
            bs.jumpiness = level
        bs.last_alert_time = now

    def _raise_nearby_jumpiness(self, pos: list[float], faction: str, radius: float, level: str, now: float) -> None:
        for sid, bs in self.sites.items():
            if bs.faction != faction:
                continue
            if math.hypot(bs.pos[0] - pos[0], bs.pos[1] - pos[1]) <= radius:
                self._raise_site_jumpiness(sid, level, now)

    def to_hat_a_sections(self, now: float, light_sun: float = 1.0) -> dict[str, Any]:
        """Serialize strictly Fog-of-War sections for Hat A's Gemini prompt."""
        # Reserve intel window for threat/sitrep reports; cap local_move items at 2 so they never crowd out contacts/battles
        non_lmv = [(i, it) for i, it in enumerate(self.intel_log) if it["kind"] != "local_move"][-8:]
        lmv = [(i, it) for i, it in enumerate(self.intel_log) if it["kind"] == "local_move"][-2:]
        picked_intel = [it for _, it in sorted(non_lmv + lmv, key=lambda x: x[0])][-10:]
        recent_intel: list[dict[str, Any]] = [
            {
                "id": it["id"],
                "age_s": int(max(0.0, now - it["t"])),
                "kind": it["kind"],
                "src_gid": it["src_gid"],
                "pos": it["pos"],
                "err_m": it["err_m"],
                "report": it["report"],
            }
            for it in picked_intel
        ]
        battles_view: list[dict[str, Any]] = []
        for bt in sorted(self.battles.values(), key=lambda x: (-x["t"], x["battle_id"])):
            if (now - bt["t"]) > 600.0:
                continue
            battles_view.append({
                "battle_id": bt["battle_id"],
                "intel_id": bt["intel_id"],
                "faction": bt.get("faction", ""),
                "near": bt["near"],
                "pos": bt["pos"],
                "err_m": bt["err_m"],
                "intensity": bt["intensity"],
                "trend": bt["trend"],
                "defender_state": bt["defender_state"],
                "reported_duration_s": bt["reported_duration_s"],
                "age_s": int(max(0.0, now - bt["t"])),
                "heard_by": list(bt["heard_by"]),
            })
            if len(battles_view) >= 4:
                break

        # Two-tier sites: full detail near intel/battles, alarmed, or hosting an orderable group; else stub/omit
        focus_pts: list[list[float]] = [
            [float(it["pos"][0]), float(it["pos"][1])]
            for it in recent_intel
            if isinstance(it.get("pos"), list) and len(it["pos"]) >= 2
        ]
        focus_pts += [[float(b["pos"][0]), float(b["pos"][1])] for b in battles_view if isinstance(b.get("pos"), list) and len(b["pos"]) >= 2]
        orderable_sites = {
            bg.site_id
            for bg in self.groups.values()
            if bg.believed_orderable and bg.believed_eff > 0 and bg.status != "NO_RESPONSE" and not bg.is_locked_or_qrf
        }
        all_sites = sorted(self.sites.values(), key=lambda x: x.site_id)
        sites_view = []
        for bs in all_sites:
            detailed = (
                bs.site_id in orderable_sites
                or bs.checkin_status == "MISSED"
                or bs.jumpiness == "COMBAT_ALERT"
                or bs.cohesion in ("SHAKEN", "BROKEN", "DARK")
                or any(math.hypot(p[0] - bs.pos[0], p[1] - bs.pos[1]) <= 700.0 for p in focus_pts)
            )
            if not detailed:
                if bs.checkin_status == "NO_RADIO" and bs.jumpiness in ("COMPLACENT", "WARY"):
                    continue
                stub: dict[str, Any] = {
                    "site_id": bs.site_id,
                    "name": bs.name,
                    "pos": list(bs.pos),
                    "believed_strength": f"{bs.believed_strength}/{bs.start_strength}",
                    "checkin": bs.checkin_status,
                    "jumpiness": bs.jumpiness,
                }
                if bs.site_role:
                    stub["site_role"] = bs.site_role
                sites_view.append(stub)
                continue
            # Nearest 3 sites (within 4km) with bearing, terrain LOS, and road distance if linked
            nbrs = []
            for ob in all_sites:
                if ob.site_id == bs.site_id:
                    continue
                d = math.hypot(ob.pos[0] - bs.pos[0], ob.pos[1] - bs.pos[1])
                if d <= 4000.0:
                    nbrs.append((d, ob))
            nbrs.sort(key=lambda x: x[0])
            nbr_rows = []
            for d, ob in nbrs[: (3 if bs.site_id in orderable_sites else 2)]:
                entry: dict[str, Any] = {
                    "site_id": ob.site_id,
                    "dist_m": round(d),
                    "brg": bearing_str(ob.pos[0] - bs.pos[0], ob.pos[1] - bs.pos[1]),
                }
                if self.atlas is not None:
                    entry["los"] = self.atlas.terrain_los_fallback(bs.pos, ob.pos)
                    rt = self.atlas.road_route(bs.pos, ob.pos, max_dist=5000.0)
                    if rt is not None:
                        entry["road_m"] = rt["road_m"]
                        entry["via"] = rt["via"]
                        if rt["bridge"]:
                            entry["bridge"] = True
                nbr_rows.append(entry)

            gar_eff = 0
            mob_eff = 0
            relay_garrisons: list[int] = []
            for gid in bs.gids:
                bg = self.groups.get(gid)
                if bg is None or bg.believed_eff <= 0 or bg.status == "NO_RESPONSE":
                    continue
                if bg.role in ("LOCKED", "FIRE_SUPPORT"):
                    gar_eff += bg.believed_eff
                    if (
                        bg.role == "LOCKED"
                        and bg.believed_orderable
                        and bg.lock_class not in ("explicit", "captive", "sleeper", "triggerman")
                        and bg.veh not in ("AIR_SENSOR", "UAV_SENSOR")
                    ):
                        relay_garrisons.append(bg.gid)
                elif not bg.is_locked_or_qrf:
                    mob_eff += bg.believed_eff
            s_obj: dict[str, Any] = {
                "site_id": bs.site_id,
                "name": bs.name,
                "pos": list(bs.pos),
                "terrain": bs.terrain,
                "faction": bs.faction,
                "tier": bs.tier,
                "believed_strength": f"{bs.believed_strength}/{bs.start_strength}",
                "checkin": bs.checkin_status,
                "report_age_s": int(max(0.0, now - bs.last_report_t)),
                "jumpiness": bs.jumpiness,
                "cohesion": bs.cohesion,
            }
            if bs.site_role:
                s_obj["site_role"] = bs.site_role
            if gar_eff > 0 or mob_eff > 0:
                s_obj["garrison_eff"] = gar_eff
                s_obj["mobile_eff"] = mob_eff
            if relay_garrisons:
                s_obj["garrison_gids"] = sorted(relay_garrisons)[:6]
            if bs.road:
                s_obj["road"] = bs.road
            if bs.landmarks:
                s_obj["landmarks"] = list(bs.landmarks)
            if bs.high_ground:
                s_obj["high_ground"] = dict(bs.high_ground)
            if bs.assets:
                s_obj["assets"] = list(bs.assets)
            if nbr_rows:
                s_obj["neighbors"] = nbr_rows
            sites_view.append(s_obj)

        latest_intel_pos: list[float] | None = None
        for it in reversed(recent_intel):
            pos_val = it.get("pos")
            if it.get("kind") == "contact" and isinstance(pos_val, list) and len(pos_val) >= 2:
                latest_intel_pos = [float(pos_val[0]), float(pos_val[1])]
                break
        if latest_intel_pos is None:
            for it in reversed(recent_intel):
                pos_val = it.get("pos")
                if it.get("kind") != "local_move" and isinstance(pos_val, list) and len(pos_val) >= 2:
                    latest_intel_pos = [float(pos_val[0]), float(pos_val[1])]
                    break
        if latest_intel_pos is None:
            for it in reversed(recent_intel):
                pos_val = it.get("pos")
                if isinstance(pos_val, list) and len(pos_val) >= 2:
                    latest_intel_pos = [float(pos_val[0]), float(pos_val[1])]
                    break

        maneuverable = []
        fire_support = []
        for bg in sorted(self.groups.values(), key=lambda x: x.gid):
            if bg.believed_eff <= 0 or bg.status == "NO_RESPONSE" or bg.is_locked_or_qrf:
                continue
            if bg.role == "FIRE_SUPPORT":
                if not bg.believed_orderable:
                    continue
                fs_obj: dict[str, Any] = {
                    "gid": bg.gid,
                    "site": bg.site_id,
                    "faction": bg.faction,
                    "veh": bg.veh,
                    "radio": bg.radio,
                    "orderable": bg.believed_orderable,
                    "believed_pos": list(bg.believed_pos),
                }
                if bg.mortar_ammo >= 0:
                    fs_obj["ammo"] = bg.mortar_ammo
                if bg.mortar_types:
                    fs_obj["ammo_types"] = list(bg.mortar_types)
                if not bg.veh_can_fire:
                    fs_obj["gun_disabled"] = True
                m_range = None
                if self.catalog is not None and bg.veh_cls:
                    tags = self.catalog.vehicle_trait_tags(bg.veh_cls)
                    if tags:
                        fs_obj["veh_traits"] = tags
                    tr = self.catalog.vehicle_trait(bg.veh_cls)
                    if tr.get("mortar_range"):
                        m_range = tr["mortar_range"]
                        fs_obj["mortar_range"] = m_range
                if latest_intel_pos is not None:
                    d_i = math.hypot(latest_intel_pos[0] - bg.believed_pos[0], latest_intel_pos[1] - bg.believed_pos[1])
                    fs_obj["dist_to_intel_m"] = round(d_i)
                    if m_range is not None and len(m_range) == 2:
                        fs_obj["in_range"] = float(m_range[0]) <= d_i <= float(m_range[1])
                fire_support.append(fs_obj)
                continue
            cd_left = max(0, int(180.0 - (now - bg.last_order_time)))
            g_obj: dict[str, Any] = {
                "gid": bg.gid,
                "site": bg.site_id,
                "role": bg.role,
                "faction": bg.faction,
                "tier": bg.tier,
                "radio": bg.radio,
                "orderable": bg.believed_orderable,
                "believed_eff": bg.believed_eff,
                "believed_pos": list(bg.believed_pos),
                "report_age_s": int(max(0.0, now - bg.last_report_t)),
                "veh": bg.veh,
                "tactic": bg.tactic,
                "cd_s": cd_left,
            }
            if bg.has_at:
                g_obj["at"] = True
            if bg.mission_role:
                g_obj["mission_role"] = bg.mission_role
            if bg.veh_cls and not bg.veh_can_move:
                g_obj["veh_immobile"] = True
            if bg.veh_cls and not bg.veh_can_fire:
                g_obj["veh_no_gun"] = True
            if self.catalog is not None and bg.veh_cls:
                tags = self.catalog.vehicle_trait_tags(bg.veh_cls)
                if tags:
                    g_obj["veh_traits"] = tags
            if light_sun < 0.5:
                g_obj["nvg"] = bg.has_nvg
            if bg.ordered_pos is not None:
                g_obj["ordered_to"] = list(bg.ordered_pos)
            if latest_intel_pos is not None and bg.believed_orderable:
                d_cur = math.hypot(latest_intel_pos[0] - bg.believed_pos[0], latest_intel_pos[1] - bg.believed_pos[1])
                d_home = math.hypot(latest_intel_pos[0] - bg.start_pos[0], latest_intel_pos[1] - bg.start_pos[1])
                is_veh = bool(bg.veh) and bg.veh not in ("STATIC_MORTAR", "STATIC_AA", "STATIC_MG")
                max_leash = sector_leash_m(bg.tier, is_veh)
                ti: dict[str, Any] = {
                    "dist_m": round(d_cur),
                    "brg": bearing_str(latest_intel_pos[0] - bg.believed_pos[0], latest_intel_pos[1] - bg.believed_pos[1]),
                    "in_leash": max(d_cur, d_home) <= max_leash,
                }
                if self.atlas is not None:
                    e_grp = self.atlas.elevation_at(bg.believed_pos[0], bg.believed_pos[1])
                    e_int = self.atlas.elevation_at(latest_intel_pos[0], latest_intel_pos[1])
                    ti["d_elev_m"] = round(e_int - e_grp)
                    ti["los"] = self.atlas.terrain_los_fallback(bg.believed_pos, latest_intel_pos)
                    if self.atlas.max_slope_along(bg.believed_pos, latest_intel_pos) > 22.0:
                        ti["steep"] = True
                    if d_cur <= 3500.0:
                        rt = self.atlas.road_route(bg.believed_pos, latest_intel_pos, max_dist=5000.0)
                        if rt is not None:
                            ti["road_m"] = rt["road_m"]
                            ti["via"] = rt["via"]
                g_obj["to_intel"] = ti
            maneuverable.append(g_obj)

        if latest_intel_pos is not None:
            maneuverable.sort(key=lambda g: (g["to_intel"]["dist_m"] if "to_intel" in g else 1_000_000, g["gid"]))

        fac_totals: dict[str, tuple[int, str]] = {}
        for bs in all_sites:
            prev_s, prev_t = fac_totals.get(bs.faction, (0, bs.tier))
            fac_totals[bs.faction] = (prev_s + bs.start_strength, prev_t)
        fac_labels: list[str] = []
        for fac, (_, tier) in sorted(fac_totals.items(), key=lambda kv: (-kv[1][0], kv[0])):
            info = self.catalog.factions.get(fac) if self.catalog is not None else None
            fname = str(info["name"]) if (isinstance(info, dict) and info.get("name")) else fac
            fac_labels.append(f"{fname} ({fac}, {tier})")
        tot_start = sum(bs.start_strength for bs in all_sites)
        tot_cur = sum(bs.believed_strength for bs in all_sites)
        key_roles = ("hq_airbase", "command_hq", "airfield_hub", "fire_support_base", "fortified_post", "mobile_reserve")
        key_sites = [
            f"{bs.site_id} {bs.name} [{bs.site_role}] ({bs.believed_strength}/{bs.start_strength}, {bs.cohesion})"
            for bs in sorted(all_sites, key=lambda s: (-s.start_strength, s.site_id))
            if bs.site_role in key_roles
        ][:8]
        commander_brief: dict[str, Any] = {
            "factions": fac_labels,
            "believed_force": f"{tot_cur}/{tot_start} ({round(self.believed_loss_ratio() * 100)}% lost)",
            "sites_alerted": sum(1 for bs in all_sites if bs.jumpiness in ("JUMPY", "COMBAT_ALERT")),
            "sites_dark": sum(1 for bs in all_sites if bs.checkin_status == "MISSED"),
            "key_sites": key_sites,
        }
        timeline_view = [
            f"{max(0, round((now - float(ev['t'])) / 60.0))}m ago: {ev['text']}"
            for ev in self.op_timeline[-8:]
        ]

        return {
            "commander_brief": commander_brief,
            "op_timeline": timeline_view,
            "sites": sites_view,
            "available_groups": maneuverable[:25],
            "fire_support": fire_support[:12],
            "fog_of_war_intel": recent_intel,
            "battles": battles_view,
            "qrf_waves_reported": self.qrf_waves_reported,
        }

    def ui_payload(self, now: float) -> dict[str, Any]:
        """Serialize HQ's mental map for the Dashboard's FOW layer."""
        return {
            "believed_loss_pct": round(self.believed_loss_ratio() * 100.0, 1),
            "sites": [
                {
                    "site_id": bs.site_id,
                    "name": bs.name,
                    "pos": list(bs.pos),
                    "believed_strength": bs.believed_strength,
                    "start_strength": bs.start_strength,
                    "checkin": bs.checkin_status,
                    "jumpiness": bs.jumpiness,
                    "cohesion": bs.cohesion,
                    "report_age_s": int(max(0.0, now - bs.last_report_t)),
                }
                for bs in self.sites.values()
            ],
            "groups": [
                {
                    "gid": bg.gid,
                    "site": bg.site_id,
                    "role": bg.role,
                    "faction": bg.faction,
                    "radio": bg.radio,
                    "orderable": bg.believed_orderable,
                    "eff": bg.believed_eff,
                    "start": bg.start_count,
                    "pos": list(bg.believed_pos),
                    "status": bg.status,
                    "report_age_s": int(max(0.0, now - bg.last_report_t)),
                }
                for bg in self.groups.values()
            ],
        }
