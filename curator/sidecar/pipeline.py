"""Unified Curator Pipeline shared identically by live server.py and offline replay.py."""

from __future__ import annotations

import collections
import hashlib
import json
from dataclasses import asdict
from typing import Any

from atlas import IslandAtlas, ModpackCatalog
from battlefield import Battlefield, LocalReactionScheduler
from c2_engine import C2Engine
from commander_picture import CommanderPicture
from fsm import CuratorFSM, ProposalRecord
from gemini_client import GeminiCuratorClient, estimate_usage_cost
from schemas import EventLogEntry, PipelineStepResult, UiSnapshot
from world_model import GroupState, WorldModel, derive_epoch_seed, perception_seen_age

_SAFE_REJECT_PREFIXES = (
    "group_cooldown",
    "maneuver_budget_5m_exceeded",
    "duplicate_group_in_response",
    "zeus_yield_active",
    "zeus_touched",
    "unknown_order",
    "bad_pos",
    "mortar_group_required",
    "mortar_no_ammo_type",
    "relay_no_comms:diff_faction",
)


def _best_k_pos(g: GroupState, now: float) -> list[int] | None:
    best_knows = 0.0
    best_pos: list[int] | None = None
    for p in g.perceptions:
        kn = float(p.get("knows", 0.0))
        if kn < 1.0 or kn < best_knows:
            continue
        age = perception_seen_age(p, now)
        if age < 0.0 or age > 45.0:
            continue
        tp = p.get("pos_asl")
        if tp and len(tp) >= 2 and (tp[0] != 0.0 or tp[1] != 0.0):
            best_knows = kn
            best_pos = [round(float(tp[0])), round(float(tp[1]))]
    return best_pos


class CuratorPipeline:
    def __init__(self, catalog: ModpackCatalog, seed: int = 1337, mode: str = "SHADOW") -> None:
        self.catalog = catalog
        self.seed = seed
        self.wm = WorldModel(catalog, seed=seed)
        self.wm.atlas = IslandAtlas.load("Altis")
        self.c2 = C2Engine(self.wm, seed=seed + 100)
        self.battlefield = Battlefield(self.wm)
        self.c2.battlefield = self.battlefield
        self.reactions = LocalReactionScheduler(self.wm, self.battlefield)
        self.picture = CommanderPicture()
        self.fsm = CuratorFSM(self.wm, self.c2)
        self.fsm.mode = mode
        self.fsm.on_local_react_rollback = self._on_local_react_rollback
        self.event_log: collections.deque[EventLogEntry] = collections.deque(maxlen=150)
        self.last_hat_a_digest: str = ""
        self.last_hat_a_digest_t: float = -999.0
        self._last_enemy_shot_log: dict[int, float] = {}
        self._last_player_shot_log: dict[tuple[int, int, str], float] = {}

    def reset_for_epoch(self, epoch: str, world: str = "Altis", seed: int | None = None) -> int:
        s = seed if seed is not None else derive_epoch_seed(epoch, default=1337)
        self.seed = s
        self.wm.reset_for_op(seed=s, epoch=epoch)
        self.c2.reset(seed=s + 100)
        self.battlefield.reset()
        self.reactions.reset()
        self.picture.reset(world=world)
        self.fsm.reset()
        self.event_log.clear()
        self.last_hat_a_digest = ""
        self.last_hat_a_digest_t = -999.0
        self._last_enemy_shot_log.clear()
        self._last_player_shot_log.clear()
        return s

    def _on_local_react_rollback(self, info: dict[str, Any]) -> None:
        self.reactions.rollback(info)
        gid = int(info.get("gid", -1))
        if gid >= 0:
            self.c2.cancel_local_move(gid)

    def battlefield_summary(self) -> dict[str, Any]:
        return {**self.battlefield.summary(), "local_reacts": dict(sorted(self.reactions.stats.items()))}

    def sync_epoch_for_packet(
        self,
        pkt: dict[str, Any],
        *,
        seed: int | None = None,
        force_reset: bool = False,
        fallback_epoch: str = "",
    ) -> tuple[bool, bool, str, str]:
        """Detect op epoch start/change for a raw packet. Returns (reset_done, same_epoch_resync, world, op_name)."""
        kind = pkt.get("k", "")
        pkt_ep = str(pkt.get("ep") or ((pkt.get("meta") or {}).get("epoch") if kind == "scan_meta" else "") or "")
        if kind == "scan_meta":
            is_resync = bool(pkt.get("resync", False))
            epoch_changed = bool(pkt_ep and self.wm.epoch and pkt_ep != self.wm.epoch)
            world = str(pkt.get("world", self.wm.world or "Altis"))
            op_name = str(pkt.get("opName", "op"))
            if (not is_resync) or epoch_changed or force_reset:
                ep = pkt_ep or self.wm.epoch or fallback_epoch
                self.reset_for_epoch(epoch=ep, world=world, seed=seed)
                return True, False, world, op_name
            return False, is_resync and not epoch_changed, world, op_name
        if pkt_ep and pkt_ep != self.wm.epoch:
            world = self.wm.world or "Altis"
            op_name = self.wm.op_name or "op"
            self.reset_for_epoch(epoch=pkt_ep, world=world, seed=seed)
            self.fsm.awaiting_resync = True
            return True, False, world, op_name
        return False, False, self.wm.world, self.wm.op_name

    def ui_snapshot(
        self,
        *,
        health: dict[str, Any],
        mode_override: str | None = None,
        op_name_fallback: str = "",
        recording_file: str = "",
    ) -> UiSnapshot:
        """Canonical UI state payload shared identically by live server.py and replay keyframes."""
        return {
            "world": self.wm.world,
            "world_size": self.wm.world_size,
            "op_name": self.wm.op_name or self.wm.mission or op_name_fallback,
            "op_epoch": self.wm.epoch,
            "base_pos": list(self.wm.base_pos),
            "mission_time": round(self.wm.mission_time, 1),
            "snapshot_id": self.wm.snapshot_id,
            "fsm_state": self.fsm.state,
            "mode": mode_override if mode_override is not None else self.fsm.mode,
            "zeus_yield": self.fsm.is_zeus_yielding(),
            "sun": self.wm.sun,
            "fog": self.wm.fog,
            "health": health,
            "ace_summary": self.wm.ace_medical_summary(),
            "supplies": dict(self.wm.supplies),
            "players": [asdict(p) for p in self.wm.players.values()],
            "spectators": list(self.wm.spectators),
            "fobs": list(self.wm.fobs),
            "rally_points": list(self.wm.rally_points),
            "tasks": list(self.wm.tasks),
            "markers": list(self.wm.markers),
            "class_names": dict(self.wm.class_names),
            "ordnance": [o for o in self.wm.recent_ordnance if (self.wm.mission_time - float(o.get("t", 0))) <= 90.0],
            "recent_kills": [k for k in self.wm.recent_kills if (self.wm.mission_time - float(k.get("t", 0))) <= 70.0],
            "recent_shots": [s for s in self.wm.recent_shots if (self.wm.mission_time - float(s.get("t", 0))) <= 6.0],
            "recent_blasts": [b for b in self.wm.recent_blasts if (self.wm.mission_time - float(b.get("t", 0))) <= 20.0],
            "recent_uncon": [u for u in self.wm.recent_uncon if (self.wm.mission_time - float(u.get("t", 0))) <= 30.0],
            "groups": [
                {
                    "gid": g.gid,
                    "side": g.side,
                    "faction": g.faction,
                    "tier": g.tier,
                    "role": g.role,
                    "radio": g.radio_tier,
                    "count": g.count,
                    "eff": g.combat_effective,
                    "start": g.start_count,
                    "pos": list(g.pos),
                    "dir": g.direction,
                    "tdir": g.turret_dir,
                    "units": list(g.units),
                    "tactic": g.lambs_tactic or g.lambs_task or g.behaviour,
                    "behaviour": g.behaviour,
                    "veh": g.veh_cat or g.veh_cls,
                    "veh_cls": g.veh_cls,
                    "veh_id": g.veh_id,
                    "site": g.site_id,
                    "knows_max": max((p.get("knows", 0.0) for p in g.perceptions), default=0.0),
                    "k_pos": _best_k_pos(g, self.wm.mission_time),
                }
                for g in self.wm.groups.values()
                if g.count > 0
            ],
            "sites": [asdict(s) for s in self.wm.sites.values()],
            "commander_picture": self.picture.ui_payload(self.wm.mission_time),
            "comms_links": list(self.c2.comms_links),
            "fow_intel": [asdict(it) for it in self.c2.commander_inbox[-20:]],
            "pending_relays": [
                {
                    "from_gid": r.from_gid,
                    "faction": r.faction,
                    "tier": r.tier,
                    "kind": r.kind,
                    "eta_s": max(0, round(r.deliver_at - self.wm.mission_time)),
                }
                for r in self.c2.pending_relays.values()
                if not r.cancelled and not r.delivered
            ],
            "event_log": list(self.event_log)[-80:],
            "proposals": [asdict(pr) for pr in self.fsm.proposals[-40:]],
            "bookmarks": list(self.fsm.bookmarks[-30:]),
            "director_notes": list(self.fsm.director_notes[-10:]),
            "eval": self.fsm.score_zeus_agreement(),
            "recording_file": recording_file,
        }

    def log_event(self, cat: str, text: str, pos: list[Any] | None = None, t: float | None = None) -> None:
        p2 = [round(float(pos[0])), round(float(pos[1]))] if (pos and len(pos) >= 2) else None
        self.event_log.append({
            "t": round(float(self.wm.mission_time if t is None else t), 1),
            "cat": cat,
            "text": text,
            "pos": p2,
        })

    def _place_suffix(self, pos: list[Any] | None) -> str:
        if not pos or len(pos) < 2 or self.wm.atlas is None:
            return ""
        desc = self.wm.atlas.describe_pos(float(pos[0]), float(pos[1]))
        return f" near {desc}" if desc else ""

    def build_hat_a_payload(self, llm: GeminiCuratorClient) -> dict[str, Any]:
        now = self.wm.mission_time
        self.fsm.maneuver_times = [t for t in self.fsm.maneuver_times if 0.0 <= (now - t) <= 300.0]
        def _hist_entry(pr: ProposalRecord, status_lbl: str, safe_reason: str | None = None) -> dict[str, Any]:
            act = pr.action if isinstance(pr.action, dict) else {}
            kind = act.get("kind")
            row: dict[str, Any] = {"t": int(pr.t), "status": status_lbl, "kind": kind}
            if act.get("group_id") is not None:
                row["gid"] = act.get("group_id")
            if kind == "relay_radio_intel":
                if act.get("from_group") is not None:
                    row["from"] = act.get("from_group")
                if act.get("to_group") is not None:
                    row["to"] = act.get("to_group")
                if act.get("intel_id"):
                    row["intel_id"] = act.get("intel_id")
            elif kind == "task_maneuver_group" and act.get("order"):
                row["order"] = act.get("order")
            elif kind == "dispatch_investigate" and act.get("mode"):
                row["mode"] = act.get("mode")
            elif kind == "modulate_mortar" and act.get("action"):
                row["action"] = act.get("action")
            elif kind == "fire_signal_flare" and act.get("color"):
                row["color"] = act.get("color")
            if safe_reason is not None:
                row["reason"] = safe_reason
            return row

        history = []
        for pr in self.fsm.proposals[-8:]:
            if pr.hat != "A":
                continue
            if pr.status == "executed":
                history.append(_hist_entry(pr, "EXECUTED"))
            elif pr.status in ("shadow", "pending"):
                if pr.status == "shadow" and not pr.guardrail_ok:
                    raw_rsn = str(pr.guardrail_reason or "")
                    safe_rsn = next((p for p in _SAFE_REJECT_PREFIXES if raw_rsn.startswith(p)), None)
                    if safe_rsn is not None:
                        history.append(_hist_entry(pr, "REJECTED", safe_rsn))
                        continue
                history.append(_hist_entry(pr, "PROPOSED_NOT_EXECUTED"))
            elif pr.status == "rejected":
                raw_rsn = str(pr.guardrail_reason or "")
                safe_rsn = next((p for p in _SAFE_REJECT_PREFIXES if raw_rsn.startswith(p)), None)
                if safe_rsn is None and self.fsm.mode == "AUTO" and (raw_rsn.startswith("order_no_comms") or pr.sqf_audit == "err:order_no_comms"):
                    safe_rsn = "order_no_comms"
                if safe_rsn is not None:
                    history.append(_hist_entry(pr, "REJECTED", safe_rsn))
        active_notes = [n for n in self.fsm.director_notes[-3:] if (now - n["t"]) <= 600.0]
        return llm.build_hat_a_payload(
            self.picture,
            fsm_state=self.fsm.state,
            pacing_ceiling=self.wm.ace_medical_summary()["band"],
            maneuver_budget_used=len(self.fsm.maneuver_times),
            recent_history=history,
            director_notes=active_notes,
            snapshot_id=self.wm.snapshot_id,
            mission_time=now,
            light_sun=self.wm.sun,
            fog=self.wm.fog,
        )

    def hat_a_digest(self, payload: dict[str, Any]) -> str:
        core = {
            "fsm_state": payload.get("fsm_state"),
            "pacing_ceiling": payload.get("pacing_ceiling"),
            "sites": [
                [s.get("site_id"), s.get("believed_strength"), s.get("checkin"), s.get("jumpiness")]
                for s in payload.get("sites", [])
            ],
            "available_groups": [
                {k: v for k, v in g.items() if k not in ("cd_s", "report_age_s")}
                for g in payload.get("available_groups", [])
            ],
            "fire_support": payload.get("fire_support", []),
            "intel_ids": [it.get("id") for it in payload.get("fog_of_war_intel", [])],
            "timeline_len": len(payload.get("op_timeline", [])),
            "battles": [
                [b.get("battle_id"), b.get("trend"), b.get("defender_state")]
                for b in payload.get("battles", [])
                if b.get("trend") != "quiet"
            ],
            "notes": payload.get("zeus_director_notes"),
        }
        return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def step(
        self,
        pkt: dict[str, Any],
        llm: GeminiCuratorClient,
        *,
        llm_busy: bool = False,
        llm_busy_a: bool | None = None,
        llm_busy_b: bool | None = None,
        allow_stand_downs: bool = True,
    ) -> PipelineStepResult:
        """Advance WorldModel -> C2Engine -> CommanderPicture -> CuratorFSM for one telemetry packet."""
        signals = self.wm.ingest_packet(pkt)
        self.battlefield.ingest(signals)
        self.battlefield.update(self.wm.mission_time)
        new_intel = self.c2.step(signals)

        for sig in signals:
            if sig.get("type") == "scan_done":
                self.picture.sync_from_scan(self.wm, self.c2, is_resync=bool(sig.get("resync", False)))
            elif sig.get("type") == "oob_sweep_done":
                self.picture.check_qrf_checkins(self.wm, self.c2)
        for it in new_intel:
            self.picture.apply_delivered_intel(it)
        for upd in self.c2.last_checkin_updates:
            self.picture.apply_checkin_update(upd, wm=self.wm)
        self.picture.decay_jumpiness(self.wm.mission_time)

        transitions = self.fsm.update(new_intel, signals, self.picture)
        self.fsm.note_hat_b_signals(signals)

        for sig in signals:
            st = sig.get("type", "")
            sd = sig.get("data") or {}
            spos = sd.get("pos")
            if st == "scan_done":
                en = sum(1 for g in self.wm.groups.values() if self.wm.is_enemy_side(g.side) and g.combat_effective > 0)
                cv = sum(1 for g in self.wm.groups.values() if g.side == "CIV" and g.count > 0)
                blu = sum(1 for g in self.wm.groups.values() if g.side == "WEST" and g.count > 0)
                blu_txt = f", {blu} friendly AI" if blu > 0 else ""
                self.log_event("SCAN", f"Scan complete: {en} enemy groups, {cv} civ groups{blu_txt}, {len(self.wm.sites)} sites", t=sig.get("t"))
            elif st == "unit_killed":
                gid = sd.get("gid", -1)
                who = sd.get("name") if sd.get("player") else f"G{gid} ({sd.get('side', '?')})"
                by = " by player" if sd.get("k_player") else (f" by {sd.get('k_side')}" if sd.get("k_side") else "")
                self.log_event("KILL", f"{who} killed{by}{self._place_suffix(spos)}", spos, sig.get("t"))
            elif st == "civ_killed":
                by = " by player" if sd.get("k_player") else ""
                self.log_event("CIV_KILL", f"Civilian killed{by}{self._place_suffix(spos)}", spos, sig.get("t"))
            elif st == "blast":
                cls = sd.get("cls", "vehicle/object")
                cls_lbl = self.wm.class_names.get(str(cls), str(cls)) if cls else "vehicle/object"
                self.log_event("BLAST", f"Explosion ({cls_lbl}){self._place_suffix(spos)}", spos, sig.get("t"))
            elif st == "shot":
                sig_t = sig.get("t")
                et = float(sig_t) if isinstance(sig_t, (int, float)) else self.wm.mission_time
                if sd.get("player"):
                    tag = "heavy" if sd.get("heavy") else ("suppressed" if sd.get("sup") else "loud")
                    px = int(float(spos[0]) // 300) if isinstance(spos, list) and len(spos) >= 2 else 0
                    py = int(float(spos[1]) // 300) if isinstance(spos, list) and len(spos) >= 2 else 0
                    pkey = (px, py, tag)
                    if (et - self._last_player_shot_log.get(pkey, -999.0)) >= 5.0:
                        self._last_player_shot_log[pkey] = et
                        self.log_event("SHOT", f"WEST {tag} gunfire{self._place_suffix(spos)}", spos, sig_t)
                else:
                    gid = sd.get("gid", -1)
                    gid_int = int(gid) if gid is not None else -1
                    if (et - self._last_enemy_shot_log.get(gid_int, -999.0)) >= 60.0:
                        self._last_enemy_shot_log[gid_int] = et
                        grp = self.wm.groups.get(gid_int)
                        fac = grp.faction if grp else sd.get("side", "AI")
                        self.log_event("SHOT", f"G{gid_int} ({fac}) fired{self._place_suffix(spos)}", spos, sig_t)
            elif st == "ace_uncon":
                self.log_event("ACE", f"{sd.get('name', 'Player')} {'unconscious' if sd.get('state') else 'conscious'}{self._place_suffix(spos)}", spos, sig.get("t"))
            elif st == "ace_captive":
                gid = sd.get("gid", -1)
                who = f"G{gid} unit" if (gid is not None and int(gid) >= 0) else "Unit"
                self.log_event("ACE", f"{who} {'handcuffed' if sd.get('state') else 'released'}{self._place_suffix(spos)}", spos, sig.get("t"))
            elif st == "zeus_edit":
                self.log_event("ZEUS", f"Zeus {sd.get('act', 'edit')} {sd.get('cls') or ('G' + str(sd.get('gid', '')))}{self._place_suffix(spos)}", spos, sig.get("t"))
            elif st == "task_resolved":
                tk = sig.get("task") or {}
                self.log_event("TASK", f"Task {tk.get('state', '')}: {tk.get('title') or tk.get('id', '')}", tk.get("pos"), sig.get("t"))
            elif st == "ordnance":
                okind = str(sd.get("k", "ordnance"))
                ocol = f" {sd.get('col')}" if okind in ("smoke", "flare") and sd.get("col") else ""
                self.log_event("ORD", f"{sd.get('by', sd.get('side', 'Unit'))} deployed{ocol} {okind}{self._place_suffix(spos)}", spos, sig.get("t"))

        for clog in self.c2.last_step_logs:
            self.log_event(clog["cat"], clog["text"], clog.get("pos"), clog.get("t"))
        for blog in self.battlefield.new_logs:
            self.log_event(blog["cat"], blog["text"], blog.get("pos"), blog.get("t"))
        self.battlefield.new_logs.clear()
        for tr in transitions:
            self.log_event("FSM", f"Posture: {tr}")
        for it in new_intel:
            self.log_event("FOW", it.distorted_text, it.reported_pos, it.t)

        stand_downs: list[dict[str, Any]] = []
        if allow_stand_downs and any(sig.get("type") == "oob_sweep_done" for sig in signals) and not self.fsm.is_zeus_yielding():
            for sd in self.wm.collect_due_stand_downs():
                executed = self.fsm.mode in ("ASSISTANT", "AUTO")
                self.log_event(
                    "STAND_DOWN",
                    f"G{sd['group_id']} stand-down ({round(sd['quiet_s']/60, 1)}m quiet, intensity={sd['intensity']}) -> AWARE {sd['duty']}{'' if executed else ' [shadow]'}",
                    sd.get("home_pos"),
                )
                stand_downs.append({**sd, "executed": executed})

        # Deterministic local initiative (same mode/safety semantics as stand_down_group)
        local_reacts: list[dict[str, Any]] = []
        if (
            allow_stand_downs
            and self.fsm.mode != "PAUSED"
            and not self.fsm.awaiting_resync
            and not self.fsm.is_zeus_yielding()
        ):
            executed = self.fsm.mode in ("ASSISTANT", "AUTO")
            for lr in self.reactions.collect(self.wm.mission_time, execute=executed):
                gid = int(lr["group_id"])
                self.log_event(
                    "LOCAL",
                    f"G{gid} {lr['reaction']} ({lr['level']}, defenders {lr['defender_state'] or 'n/a'}, cell {lr['cell']}){'' if executed else ' [shadow]'}",
                    lr.get("pos"),
                )
                if executed and lr["reaction"] in ("march_to_guns", "release_and_cover"):
                    lg = self.wm.groups.get(gid)
                    if lg is not None:
                        self.c2.note_local_move(lg, str(lr["reaction"]), list(lr["pos"]), str(lr["battle_id"]))
                local_reacts.append({**lr, "executed": executed})

        wake_a = False
        wake_b = False
        busy_a = llm_busy if llm_busy_a is None else llm_busy_a
        busy_b = llm_busy if llm_busy_b is None else llm_busy_b
        if (
            not self.fsm.awaiting_resync
            and self.fsm.mode != "PAUSED"
            and not (self.fsm.mode == "AUTO" and self.fsm.is_zeus_yielding())
            and llm.is_ready
            and not llm.in_backoff()
        ):
            if not busy_a:
                wake_a = self.picture.has_orderable_assets() and self.fsm.should_wake_hat_a(new_intel, has_urgent_note=False)
                if wake_a and not self.fsm.has_waking_intel(new_intel):
                    cand_payload = self.build_hat_a_payload(llm)
                    cand_digest = self.hat_a_digest(cand_payload)
                    if cand_digest == self.last_hat_a_digest and (self.wm.mission_time - self.last_hat_a_digest_t) < 300.0:
                        wake_a = False
                        self.fsm.last_hat_a_call = self.wm.mission_time
            if not busy_b:
                wake_b = self.fsm.should_wake_hat_b(signals, has_urgent_note=False)

        return {
            "signals": signals,
            "new_intel": new_intel,
            "transitions": transitions,
            "stand_downs": stand_downs,
            "local_reacts": local_reacts,
            "wake_a": wake_a,
            "wake_b": wake_b,
        }

    def materialize_proposals(
        self,
        hat: str,
        parsed: dict[str, Any],
        latency_ms: int,
        llm: GeminiCuratorClient,
        *,
        snap_id: int,
        t_snap: float,
        fsm_st: str,
        dist_intel: list[str],
        gt: str,
        mode_override: str | None = None,
        usage: dict[str, Any] | None = None,
    ) -> list[ProposalRecord]:
        cur_mode = mode_override if mode_override is not None else self.fsm.mode
        rationale = str(parsed.get("rationale", ""))
        raw_actions = parsed.get("actions") or [{"kind": "noop", "reason": "empty"}]
        actions = raw_actions[: (2 if hat == "A" else 1)]
        created: list[ProposalRecord] = []
        claimed_gids: set[int] = set()
        extra_maneuvers = 0
        u_dict = usage if isinstance(usage, dict) else {}

        for idx, act in enumerate(actions):
            ok, reason = self.fsm.validate_action(hat, act, snap_id)
            if ok and isinstance(act, dict) and act.get("kind") in ("dispatch_investigate", "task_maneuver_group", "tactical_withdraw"):
                gid = act.get("group_id")
                if isinstance(gid, int) and gid in claimed_gids:
                    ok, reason = False, "duplicate_group_in_response"
                elif len(self.fsm.maneuver_times) + extra_maneuvers >= 2:
                    ok, reason = False, "maneuver_budget_5m_exceeded"
                else:
                    if isinstance(gid, int) and gid >= 0:
                        claimed_gids.add(gid)
                    extra_maneuvers += 1
            is_noop = isinstance(act, dict) and act.get("kind") == "noop"
            if is_noop:
                status = "noop"
            elif cur_mode in ("SHADOW", "REPLAY"):
                status = "shadow"
            elif cur_mode == "ASSISTANT":
                status = "pending" if ok else "rejected"
            elif cur_mode == "AUTO":
                if ok and not self.fsm.is_zeus_yielding():
                    status = "executed"
                else:
                    status = "rejected"
                    if ok and self.fsm.is_zeus_yielding():
                        reason = "zeus_yield_active"
                        ok = False
            else:
                status = "shadow"

            if not ok and reason == "order_no_comms" and cur_mode == "AUTO" and isinstance(act, dict):
                ogid = act.get("group_id")
                if isinstance(ogid, int) and ogid >= 0:
                    self.picture.record_order_unreachable(ogid, self.wm.mission_time)

            if hat == "B" and ok and isinstance(act, dict) and act.get("kind") in ("civ_react_area", "civ_divert_traffic"):
                raw_zpos = act.get("center_pos") or act.get("avoid_pos")
                zpos = [float(raw_zpos[0]), float(raw_zpos[1])] if isinstance(raw_zpos, list) and len(raw_zpos) >= 2 else None
                zmood = str(act.get("mood") or "divert")
                self.fsm.record_civ_zone(zpos, zmood, self.wm.mission_time)

            hat_model, hat_thinking = llm.model_for_hat(hat)
            u_in = int(u_dict.get("input", 0) or 0) if idx == 0 else 0
            u_cached = int(u_dict.get("cached", 0) or 0) if idx == 0 else 0
            u_out = int(u_dict.get("output", 0) or 0) if idx == 0 else 0
            u_thought = int(u_dict.get("thought", 0) or 0) if idx == 0 else 0
            u_cost = round(estimate_usage_cost(hat_model, u_dict), 6) if (idx == 0 and (u_in > 0 or u_out > 0 or u_thought > 0)) else 0.0
            pr = ProposalRecord(
                proposal_id=self.fsm.next_proposal_id(),
                hat=hat,
                t=t_snap,
                snapshot_id=snap_id,
                fsm_state=fsm_st,
                mode=cur_mode,
                model=f"{hat_model} [mock]" if llm.dry_mock else hat_model,
                thinking=hat_thinking,
                latency_ms=latency_ms,
                rationale=rationale,
                distorted_intel=dist_intel,
                ground_truth_summary=gt,
                action=act if isinstance(act, dict) else {"kind": "invalid"},
                guardrail_ok=ok,
                guardrail_reason=reason,
                status=status,
                origin_tag="ambient_spawn" if (isinstance(act, dict) and act.get("kind") == "spawn_ambient_world") else "",
                input_tokens=u_in,
                cached_tokens=u_cached,
                output_tokens=u_out,
                thought_tokens=u_thought,
                est_cost_usd=u_cost,
            )
            self.fsm.proposals.append(pr)
            if len(self.fsm.proposals) > 120:
                self.fsm.proposals.pop(0)
            created.append(pr)

        self.fsm.score_zeus_agreement()
        return created
