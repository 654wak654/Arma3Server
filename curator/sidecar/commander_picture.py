"""Fog-of-War Enemy Commander Belief Picture (strict type boundary for Hat A).

Hat A's prompt builder and operational FSM transitions read ONLY from this object,
never from WorldModel. State here mutates strictly on:
  1. Initial mission scan baseline (op-start OOB)
  2. Delivered C2 radio relays (sender's self-reported status + reported contact/cue)
  3. Scheduled site radio check-ins (OK updates or MISSED check-in silence)
  4. Dynamic QRF radio check-in (once on arrival/dismount if it has comms)
  5. Confirmed command orders or failed Two-Way C2 order attempts
  6. Time-based jumpiness decay computed solely from believed strength
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from c2_engine import C2Engine, CommanderIntelItem
    from world_model import GroupState, WorldModel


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
    veh: str = ""
    tactic: str = "AWARE"
    last_report_t: float = 0.0
    last_order_time: float = -999.0
    status: str = "ACTIVE"  # ACTIVE | NO_RESPONSE | UNKNOWN
    believed_orderable: bool = False
    is_locked_or_qrf: bool = False


@dataclass
class BelievedSite:
    site_id: str
    name: str
    pos: list[int]
    terrain: str
    faction: str
    tier: str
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
        self.sites: dict[str, BelievedSite] = {}
        self.groups: dict[int, BelievedGroup] = {}
        self.intel_log: list[dict[str, Any]] = []
        self.qrf_waves_reported: int = 0
        self._reported_qrf_gids: set[int] = set()

    def reset(self, world: str = "Altis") -> None:
        self.world = world
        self.sites.clear()
        self.groups.clear()
        self.intel_log.clear()
        self.qrf_waves_reported = 0
        self._reported_qrf_gids.clear()

    def sync_from_scan(self, wm: WorldModel, c2: C2Engine, is_resync: bool = False) -> None:
        """Initialize HQ's baseline OOB from scan_done (never leaks silent wipes on resync)."""
        self.world = wm.world
        now = wm.mission_time
        if not is_resync:
            self.sites.clear()
            self.groups.clear()
            self.intel_log.clear()
            self.qrf_waves_reported = 0
            self._reported_qrf_gids.clear()

        for g in wm.groups.values():
            if g.side not in ("EAST", "GUER", "INDEP") or g.start_count <= 0:
                continue
            has_comms = c2.can_receive_order(g)
            if is_resync and g.gid in self.groups:
                # On resync, only groups with live comms refresh their believed status
                bg = self.groups[g.gid]
                bg.site_id = g.site_id
                if has_comms and g.combat_effective > 0:
                    bg.believed_eff = g.combat_effective
                    bg.believed_pos = [int(round(g.pos[0])), int(round(g.pos[1]))]
                    bg.radio = g.radio_tier
                    bg.tactic = g.lambs_tactic or g.lambs_task or g.behaviour
                    bg.last_report_t = now
                    bg.status = "ACTIVE"
                    bg.believed_orderable = g.radio_tier in ("SR", "LR")
                continue

            # Initial scan baseline (or resync discovery): silent groups start at baseline start OOB
            if is_resync and not has_comms:
                eff = g.start_count
                pos2 = [int(round(g.start_pos[0])), int(round(g.start_pos[1]))]
                tactic = "AWARE"
                status = "UNKNOWN"
            else:
                eff = g.combat_effective if g.confirmed else g.start_count
                pos_src = g.pos if g.confirmed else g.start_pos
                pos2 = [int(round(pos_src[0])), int(round(pos_src[1]))]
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
                veh=g.veh_cat or g.veh_cls,
                tactic=tactic,
                last_report_t=now,
                last_order_time=g.last_order_time,
                status=status,
                believed_orderable=has_comms and (g.radio_tier in ("SR", "LR")),
                is_locked_or_qrf=g.role in ("LOCKED", "SCRIPTED_QRF"),
            )

        for sid, sc in wm.sites.items():
            if is_resync and sid in self.sites:
                bs = self.sites[sid]
                bs.gids = list(sc.gids)
                bs.start_strength = max(bs.start_strength, sc.start_strength)
                self._recompute_site(bs)
                continue
            lc = wm.atlas.landcover_summary(sc.pos[0], sc.pos[1]) if wm.atlas else ""
            bs = BelievedSite(
                site_id=sid,
                name=sc.name,
                pos=[int(round(sc.pos[0])), int(round(sc.pos[1]))],
                terrain=lc,
                faction=sc.faction,
                tier=sc.tier,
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

    def check_qrf_checkins(self, wm: WorldModel, c2: C2Engine) -> None:
        """Allow newly arrived dynamic QRF groups with live comms to check in to HQ."""
        now = wm.mission_time
        for g in wm.groups.values():
            if not g.is_dynamic_spawn or g.side not in ("EAST", "GUER", "INDEP"):
                continue
            if g.gid in self._reported_qrf_gids:
                continue
            if g.combat_effective <= 0 or not c2.can_receive_order(g):
                continue
            self._reported_qrf_gids.add(g.gid)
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
                believed_pos=[int(round(g.pos[0])), int(round(g.pos[1]))],
                veh=g.veh_cat or g.veh_cls,
                tactic=g.lambs_tactic or g.lambs_task or g.behaviour,
                last_report_t=now,
                last_order_time=g.last_order_time,
                status="ACTIVE",
                believed_orderable=g.radio_tier in ("SR", "LR"),
                is_locked_or_qrf=g.role in ("LOCKED", "SCRIPTED_QRF"),
            )
            if g.site_id in self.sites:
                bs = self.sites[g.site_id]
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
                    bg.believed_pos = [int(round(item.sender_pos[0])), int(round(item.sender_pos[1]))]
                if item.sender_radio:
                    bg.radio = item.sender_radio
                if item.sender_tactic:
                    bg.tactic = item.sender_tactic
                if item.sender_role:
                    bg.role = item.sender_role
                    bg.is_locked_or_qrf = item.sender_role in ("LOCKED", "SCRIPTED_QRF")
                bg.last_report_t = now
                bg.status = "ACTIVE"
                bg.believed_orderable = bg.radio in ("SR", "LR")
                if bg.site_id in self.sites:
                    self._recompute_site(self.sites[bg.site_id])

        if item.kind == "contact":
            self._raise_site_jumpiness(item.source_site, "COMBAT_ALERT", now)
        elif item.kind == "blast":
            if item.reported_pos:
                self._raise_nearby_jumpiness(item.reported_pos, item.faction, 2200.0, "JUMPY", now)
            self._raise_site_jumpiness(item.source_site, "JUMPY", now)
        elif item.kind == "acoustic":
            self._raise_site_jumpiness(item.source_site, "JUMPY", now)
        elif item.kind == "missed_checkin":
            if item.reported_pos:
                self._raise_nearby_jumpiness(item.reported_pos, item.faction, 2000.0, "JUMPY", now)

    def apply_checkin_update(self, upd: dict[str, Any]) -> None:
        """Update HQ belief from a scheduled site radio check-in (OK or MISSED)."""
        sid = str(upd.get("site_id", ""))
        bs = self.sites.get(sid)
        if bs is None:
            return
        now = float(upd.get("t", 0.0))
        if upd.get("ok"):
            bs.checkin_status = "OK"
            bs.last_report_t = now
            reported_map = {int(r["gid"]): r for r in upd.get("reported_groups", [])}
            for gid in bs.gids:
                bg = self.groups.get(gid)
                if bg is None:
                    continue
                if gid in reported_map:
                    r = reported_map[gid]
                    bg.believed_eff = int(r["eff"])
                    bg.believed_pos = [int(round(r["pos"][0])), int(round(r["pos"][1]))]
                    bg.radio = str(r.get("radio") or bg.radio)
                    bg.tactic = str(r.get("tactic") or bg.tactic)
                    if r.get("role"):
                        bg.role = str(r["role"])
                        bg.is_locked_or_qrf = bg.role in ("LOCKED", "SCRIPTED_QRF")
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

    def record_order_sent(self, gid: int, kind: str, pos: list[float] | None, now: float) -> None:
        bg = self.groups.get(gid)
        if bg is None:
            return
        bg.last_order_time = now
        bg.tactic = kind
        if pos and len(pos) >= 2:
            bg.believed_pos = [int(round(pos[0])), int(round(pos[1]))]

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
        decay_steps = {
            "COMBAT_ALERT": ("JUMPY", 600.0),
            "JUMPY": ("WARY", 900.0),
            "WARY": ("COMPLACENT", 1200.0),
        }
        for bs in self.sites.values():
            if bs.jumpiness not in decay_steps or bs.believed_strength <= 0:
                continue
            next_lvl, base_wait = decay_steps[bs.jumpiness]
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

    def _recompute_site(self, bs: BelievedSite) -> None:
        if bs.checkin_status == "MISSED":
            bs.believed_strength = 0
            bs.cohesion = "DARK"
            return
        cur = sum(self.groups[g].believed_eff for g in bs.gids if g in self.groups)
        bs.believed_strength = cur
        ratio = cur / max(1, bs.start_strength)
        if ratio <= 0.25:
            bs.cohesion = "BROKEN"
        elif ratio <= (0.60 if bs.tier == "LOW" else 0.45):
            bs.cohesion = "SHAKEN"
        else:
            bs.cohesion = "STEADY"

    def _raise_site_jumpiness(self, site_id: str, level: str, now: float) -> None:
        order = ["COMPLACENT", "WARY", "JUMPY", "COMBAT_ALERT"]
        bs = self.sites.get(site_id)
        if bs is None:
            return
        if order.index(level) > order.index(bs.jumpiness):
            bs.jumpiness = level
        bs.last_alert_time = now

    def _raise_nearby_jumpiness(self, pos: list[float], faction: str, radius: float, level: str, now: float) -> None:
        for sid, bs in self.sites.items():
            if bs.faction != faction:
                continue
            if math.hypot(bs.pos[0] - pos[0], bs.pos[1] - pos[1]) <= radius:
                self._raise_site_jumpiness(sid, level, now)

    def to_hat_a_sections(self, now: float) -> dict[str, Any]:
        """Serialize strictly Fog-of-War sections for Hat A's Gemini prompt."""
        sites_view = [
            {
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
            for bs in sorted(self.sites.values(), key=lambda x: x.site_id)
        ]

        maneuverable = []
        fire_support = []
        for bg in sorted(self.groups.values(), key=lambda x: x.gid):
            if bg.believed_eff <= 0 or bg.status == "NO_RESPONSE" or bg.is_locked_or_qrf:
                continue
            if bg.role == "FIRE_SUPPORT":
                fire_support.append({
                    "gid": bg.gid,
                    "site": bg.site_id,
                    "faction": bg.faction,
                    "veh": bg.veh,
                    "radio": bg.radio,
                    "orderable": bg.believed_orderable,
                    "believed_pos": list(bg.believed_pos),
                })
                continue
            cd_left = max(0, int(180.0 - (now - bg.last_order_time)))
            maneuverable.append({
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
            })

        recent_intel = [
            {
                "id": it["id"],
                "age_s": int(max(0.0, now - it["t"])),
                "kind": it["kind"],
                "src_gid": it["src_gid"],
                "pos": it["pos"],
                "err_m": it["err_m"],
                "report": it["report"],
            }
            for it in self.intel_log[-10:]
        ]

        return {
            "sites": sites_view,
            "available_groups": maneuverable[:25],
            "fire_support": fire_support[:12],
            "fog_of_war_intel": recent_intel,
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
