#!/usr/bin/env python3
"""MCo AI Curator Sidecar Daemon & Zeus Web Dashboard Server.

Pure Python stdlib HTTP + SSE server (binds strictly to 127.0.0.1:18770 by default).
Handles:
  - Extension ingest & heartbeat (/api/ingest, /api/heartbeat -> NDJSON commands)
  - Off-thread Gemini Hat A / Hat B reasoning with snapshot_id staleness tracking
  - Full .jsonl per-op recording + Dashboard Replay timeline API
  - Dark Tactical Web Dashboard (static/) + SSE live stream (/api/stream)

Usage:
    python3 server.py [--host 127.0.0.1] [--port 18770] [--mode SHADOW] [--dry-mock]
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import queue
import sys
import threading
import time
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from atlas import IslandAtlas, ModpackCatalog
from c2_engine import C2Engine
from fsm import CuratorFSM, ProposalRecord
from gemini_client import GeminiCuratorClient
from recorder import OpRecorder, RECORDINGS_DIR
from world_model import WorldModel


STATIC_DIR = Path(__file__).resolve().parent / "static"


class CuratorApp:
    def __init__(
        self,
        model: str = "gemini-4-hydrogen",
        thinking: str = "high",
        mode: str = "SHADOW",
        token: str = "",
        dry_mock: bool = False,
    ) -> None:
        self.lock = threading.RLock()
        self.token = token
        self.catalog = ModpackCatalog.load()
        self.wm = WorldModel(self.catalog)
        self.wm.atlas = IslandAtlas.load("Altis")
        self.c2 = C2Engine(self.wm)
        self.fsm = CuratorFSM(self.wm, self.c2)
        self.fsm.mode = mode
        self.llm = GeminiCuratorClient(model=model, thinking_level=thinking, dry_mock=dry_mock)
        self.recorder = OpRecorder(enabled=True)

        self.arma_connected = False
        self.last_arma_wall = 0.0
        self.ext_stats: dict[str, Any] = {"ext": "", "sent": 0, "dropped": 0}
        self.command_queue: collections.deque[dict[str, Any]] = collections.deque(maxlen=64)
        self.event_log: collections.deque[dict[str, Any]] = collections.deque(maxlen=150)
        self.sse_clients: list[queue.Queue[str]] = []
        self._llm_busy = False
        self._resync_requested_on_boot = False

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

    def broadcast_sse(self, event_name: str, data: dict[str, Any]) -> None:
        msg = f"event: {event_name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
        with self.lock:
            dead = []
            for q in self.sse_clients:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                if q in self.sse_clients:
                    self.sse_clients.remove(q)

    def drain_commands_ndjson(self) -> str:
        lines = []
        with self.lock:
            while self.c2.pending_los_commands:
                self.command_queue.append(self.c2.pending_los_commands.pop(0))
            while self.command_queue:
                lines.append(json.dumps(self.command_queue.popleft(), separators=(",", ":")))
        return "\n".join(lines) + ("\n" if lines else "")

    def handle_heartbeat(self, body: dict[str, Any]) -> str:
        with self.lock:
            now_w = time.time()
            was_disc = not self.arma_connected
            self.arma_connected = True
            self.last_arma_wall = now_w
            self.ext_stats = body
            if was_disc and not self.wm.scan_completed and not self._resync_requested_on_boot:
                self._resync_requested_on_boot = True
                self.command_queue.append({"op": "resync"})
        self.broadcast_sse("health", self.health_summary())
        return self.drain_commands_ndjson()

    def handle_ingest(self, pkt: dict[str, Any]) -> str:
        wake_a = False
        wake_b = False
        with self.lock:
            self.arma_connected = True
            self.last_arma_wall = time.time()
            kind = pkt.get("k", "")
            if kind == "scan_meta":
                is_resync = bool(pkt.get("resync", False))
                if not is_resync or self.recorder.path is None:
                    self.recorder.start_new(str(pkt.get("world", "altis")), str(pkt.get("opName", "op")))
                if is_resync:
                    self.recorder.write("discontinuity", float(pkt.get("t", 0)), {"reason": "resync_scan"})

            self.recorder.write("raw_packet", float(pkt.get("t", self.wm.mission_time)), pkt)
            if kind == "action_audit":
                self.recorder.write("action_audit", float(pkt.get("t", self.wm.mission_time)), pkt)
                aid = str(pkt.get("action_id", ""))
                ok_flag = bool(pkt.get("ok", False))
                rsn = str(pkt.get("reason", ""))
                for pr in self.fsm.proposals:
                    if pr.action_id == aid and aid:
                        pr.sqf_audit = f"{'ok' if ok_flag else 'err'}:{rsn}"
                        if ok_flag:
                            pr.status = "executed"
                        elif pr.status in ("approved", "executed"):
                            pr.status = "rejected"
                        break
                self.broadcast_sse("state", self.ui_state())
                return self.drain_commands_ndjson()

            signals = self.wm.ingest_packet(pkt)
            new_intel = self.c2.step(signals)
            transitions = self.fsm.update(new_intel, signals)

            # Populate live UI event log from raw signals, C2 relays, FSM transitions, and stand-downs
            for sig in signals:
                st = sig.get("type", "")
                sd = sig.get("data") or {}
                spos = sd.get("pos")
                if st == "scan_done":
                    en = sum(1 for g in self.wm.groups.values() if g.side in ("EAST", "GUER", "INDEP") and g.combat_effective > 0)
                    cv = sum(1 for g in self.wm.groups.values() if g.side == "CIV" and g.count > 0)
                    self.log_event("SCAN", f"Scan complete: {en} enemy groups, {cv} civ groups, {len(self.wm.sites)} sites", t=sig.get("t"))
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
                    self.log_event("BLAST", f"Explosion ({cls}){self._place_suffix(spos)}", spos, sig.get("t"))
                elif st == "shot":
                    if sd.get("player"):
                        tag = "heavy" if sd.get("heavy") else ("suppressed" if sd.get("sup") else "loud")
                        self.log_event("SHOT", f"WEST {tag} gunfire{self._place_suffix(spos)}", spos, sig.get("t"))
                    else:
                        gid = sd.get("gid", -1)
                        grp = self.wm.groups.get(int(gid)) if gid is not None else None
                        fac = grp.faction if grp else sd.get("side", "AI")
                        self.log_event("SHOT", f"G{gid} ({fac}) fired{self._place_suffix(spos)}", spos, sig.get("t"))
                elif st == "ace_uncon":
                    self.log_event("ACE", f"{sd.get('name', 'Player')} {'unconscious' if sd.get('state') else 'conscious'}{self._place_suffix(spos)}", spos, sig.get("t"))
                elif st == "zeus_edit":
                    self.log_event("ZEUS", f"Zeus {sd.get('act', 'edit')} {sd.get('cls') or ('G' + str(sd.get('gid', '')))}{self._place_suffix(spos)}", spos, sig.get("t"))
                elif st == "task_resolved":
                    tk = sig.get("task") or {}
                    self.log_event("TASK", f"Task {tk.get('state', '')}: {tk.get('title') or tk.get('id', '')}", tk.get("pos"), sig.get("t"))

            for clog in self.c2.last_step_logs:
                self.log_event(clog["cat"], clog["text"], clog.get("pos"), clog.get("t"))

            for tr in transitions:
                self.recorder.write("fsm_transition", self.wm.mission_time, {"transition": tr, "state": self.fsm.state})
                self.log_event("FSM", f"Posture: {tr}")
            for it in new_intel:
                self.recorder.write("c2_intel", it.t, asdict(it))
                self.log_event("FOW", it.distorted_text, it.reported_pos, it.t)

            # Combat-intensity-scaled stand-down recovery (3.5m..30m quiet -> AWARE + resume patrol/garrison)
            if any(sig.get("type") == "oob_sweep_done" for sig in signals):
                for sd in self.wm.collect_due_stand_downs():
                    executed = self.fsm.mode in ("ASSISTANT", "AUTO")
                    self.recorder.write("stand_down", self.wm.mission_time, {**sd, "executed": executed})
                    self.log_event(
                        "STAND_DOWN",
                        f"G{sd['group_id']} stand-down ({round(sd['quiet_s']/60, 1)}m quiet, intensity={sd['intensity']}) -> AWARE {sd['duty']}{'' if executed else ' [shadow]'}",
                        sd.get("home_pos"),
                    )
                    if executed:
                        aid = f"sd_{sd['group_id']}_{int(self.wm.mission_time)}"
                        self.command_queue.append({
                            "op": "action",
                            "action_id": aid,
                            "snapshot_id": self.wm.snapshot_id,
                            "t": self.wm.mission_time,
                            **sd,
                        })

            if self.fsm.mode != "PAUSED" and not self._llm_busy:
                wake_a = self.fsm.should_wake_hat_a(new_intel, has_urgent_note=False)
                wake_b = (not wake_a) and self.fsm.should_wake_hat_b(signals, has_urgent_note=False)
                if wake_a:
                    self._llm_busy = True
                    self.fsm.last_hat_a_call = self.wm.mission_time
                elif wake_b:
                    self._llm_busy = True
                    self.fsm.last_hat_b_call = self.wm.mission_time

        self.broadcast_sse("state", self.ui_state())

        if wake_a:
            threading.Thread(target=self._run_llm_turn, args=("A",), daemon=True).start()
        elif wake_b:
            threading.Thread(target=self._run_llm_turn, args=("B",), daemon=True).start()

        return self.drain_commands_ndjson()

    def _run_llm_turn(self, hat: str) -> None:
        try:
            with self.lock:
                snap_id = self.wm.snapshot_id
                t_snap = self.wm.mission_time
                fsm_st = self.fsm.state
                cur_mode = self.fsm.mode
                if hat == "A":
                    payload = self.llm.build_hat_a_payload(self.wm, self.c2, self.fsm)
                    dist_intel = [it.distorted_text for it in self.c2.commander_inbox[-4:]]
                    gt = f"ACE={self.wm.ace_medical_summary()['band']}, EnemyLoss={self.wm.enemy_loss_ratio():.0%}, State={fsm_st}"
                else:
                    payload = self.llm.build_hat_b_payload(self.wm, self.fsm)
                    dist_intel = []
                    gt = f"Isolation={self.wm.isolation_seconds/60:.1f}m, MinEnemyDist={int(self.wm.min_dist_to_enemy_ai())}m"

            parsed, latency_ms, usage = self.llm.decide(hat, payload)

            with self.lock:
                rationale = str(parsed.get("rationale", ""))
                actions = parsed.get("actions") or [{"kind": "noop", "reason": "empty"}]
                for act in actions:
                    ok, reason = self.fsm.validate_action(hat, act, snap_id)
                    is_noop = act.get("kind") == "noop"
                    if is_noop:
                        status = "noop"
                    elif cur_mode == "SHADOW":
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

                    pr = ProposalRecord(
                        proposal_id=self.fsm.next_proposal_id(),
                        hat=hat,
                        t=t_snap,
                        snapshot_id=snap_id,
                        fsm_state=fsm_st,
                        mode=cur_mode,
                        model=self.llm.model,
                        thinking=self.llm.thinking_level,
                        latency_ms=latency_ms,
                        rationale=rationale,
                        distorted_intel=dist_intel,
                        ground_truth_summary=gt,
                        action=act,
                        guardrail_ok=ok,
                        guardrail_reason=reason,
                        status=status,
                        origin_tag="ambient_spawn" if act.get("kind") == "spawn_ambient_world" else "",
                    )
                    if status == "executed":
                        pr.action_id = self._dispatch_action_locked(act, snap_id, t_snap)
                    self.fsm.proposals.append(pr)
                    if len(self.fsm.proposals) > 120:
                        self.fsm.proposals.pop(0)
                    self.recorder.write(
                        "proposal",
                        t_snap,
                        {"proposal": asdict(pr), "prompt": payload, "response": parsed, "usage": usage},
                    )
                self.fsm.score_zeus_agreement()
        finally:
            with self.lock:
                self._llm_busy = False
        self.broadcast_sse("state", self.ui_state())

    def _dispatch_action_locked(self, act: dict[str, Any], snap_id: int, cmd_time: float) -> str:
        aid = f"act_{int(self.wm.mission_time)}_{len(self.fsm.executed_history) + 1}"
        cmd = {"op": "action", "action_id": aid, "snapshot_id": snap_id, "t": cmd_time, **act}
        if act.get("kind") == "relay_radio_intel":
            fg = self.wm.groups.get(int(act.get("from_group", -1)))
            if fg is not None:
                cmd["tier"] = fg.tier
        self.command_queue.append(cmd)
        self.fsm.executed_history.append({"t": int(self.wm.mission_time), "kind": act.get("kind"), "gid": act.get("group_id")})
        if act.get("kind") in ("dispatch_investigate", "task_maneuver_group", "tactical_withdraw"):
            self.fsm.maneuver_times.append(self.wm.mission_time)
            g = self.wm.groups.get(int(act.get("group_id", -1)))
            if g is not None:
                g.last_order_time = self.wm.mission_time
        if act.get("kind") == "spawn_ambient_world" and act.get("spawn_kind") != "civ_vehicle":
            self.wm.ambient_spawns_used += 1
        return aid

    def add_director_note(self, text: str, author: str) -> None:
        with self.lock:
            note = {"t": round(self.wm.mission_time, 1), "author": author, "text": text}
            self.fsm.director_notes.append(note)
            self.recorder.write("director_note", self.wm.mission_time, note)
            self.log_event("ZEUS", f"Note ({author}): {text}")
            should_wake = (self.fsm.mode != "PAUSED") and (not self._llm_busy) and (self.fsm.state not in ("STAGING", "CONCLUDED"))
            if should_wake:
                self._llm_busy = True
                self.fsm.last_hat_a_call = self.wm.mission_time
        self.broadcast_sse("state", self.ui_state())
        if should_wake:
            threading.Thread(target=self._run_llm_turn, args=("A",), daemon=True).start()

    def decide_proposal(self, prop_id: str, approve: bool, author: str) -> bool:
        with self.lock:
            for pr in self.fsm.proposals:
                if pr.proposal_id == prop_id and pr.status == "pending":
                    pr.decided_by = author
                    if approve and pr.guardrail_ok:
                        pr.status = "approved"
                        pr.action_id = self._dispatch_action_locked(pr.action, pr.snapshot_id, self.wm.mission_time)
                    else:
                        pr.status = "rejected"
                    self.recorder.write("proposal_decision", self.wm.mission_time, {"proposal_id": prop_id, "approved": approve, "by": author})
                    self.broadcast_sse("state", self.ui_state())
                    return True
        return False

    def rate_proposal(self, prop_id: str, rating: int, author: str) -> bool:
        with self.lock:
            for pr in self.fsm.proposals:
                if pr.proposal_id == prop_id:
                    pr.rating = max(-1, min(1, int(rating)))
                    self.recorder.write("proposal_rating", self.wm.mission_time, {"proposal_id": prop_id, "rating": pr.rating, "by": author})
                    self.broadcast_sse("state", self.ui_state())
                    return True
        return False

    def add_bookmark(self, label: str, author: str) -> dict[str, Any]:
        with self.lock:
            bm = {"t": round(self.wm.mission_time, 1), "label": label or "Bookmark", "author": author, "state": self.fsm.state}
            self.fsm.bookmarks.append(bm)
            self.recorder.write("bookmark", self.wm.mission_time, bm)
        self.broadcast_sse("state", self.ui_state())
        return bm

    def health_summary(self) -> dict[str, Any]:
        with self.lock:
            stale = (time.time() - self.last_arma_wall) > 12.0 if self.last_arma_wall > 0 else True
            arma_ok = self.arma_connected and not stale
            return {
                "arma_connected": arma_ok,
                "status_badge": "GEMINI_ERROR" if self.llm.last_error else ("CONNECTED" if arma_ok else "DISCONNECTED"),
                "ext": self.ext_stats,
                "fps": self.wm.fps,
                "ai": self.wm.total_ai,
                "llm_busy": self._llm_busy,
                "llm": self.llm.metrics(),
            }

    def ui_state(self) -> dict[str, Any]:
        with self.lock:
            eval_m = self.fsm.score_zeus_agreement()
            return {
                "world": self.wm.world,
                "op_name": self.wm.op_name or self.wm.mission,
                "mission_time": round(self.wm.mission_time, 1),
                "snapshot_id": self.wm.snapshot_id,
                "fsm_state": self.fsm.state,
                "mode": self.fsm.mode,
                "zeus_yield": self.fsm.is_zeus_yielding(),
                "sun": self.wm.sun,
                "fog": self.wm.fog,
                "health": self.health_summary(),
                "ace_summary": self.wm.ace_medical_summary(),
                "supplies": self.wm.supplies,
                "players": [asdict(p) for p in self.wm.players.values()],
                "spectators": self.wm.spectators,
                "fobs": self.wm.fobs,
                "rally_points": self.wm.rally_points,
                "tasks": self.wm.tasks,
                "markers": self.wm.markers,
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
                        "pos": g.pos,
                        "tactic": g.lambs_tactic or g.lambs_task or g.behaviour,
                        "veh": g.veh_cat or g.veh_cls,
                        "site": g.site_id,
                        "knows_max": max((p["knows"] for p in g.perceptions), default=0.0),
                    }
                    for g in self.wm.groups.values()
                    if g.count > 0
                ],
                "sites": [asdict(s) for s in self.wm.sites.values()],
                "comms_links": self.c2.comms_links,
                "fow_intel": [asdict(it) for it in self.c2.commander_inbox[-20:]],
                "pending_relays": [
                    {
                        "from_gid": r.from_gid,
                        "faction": r.faction,
                        "tier": r.tier,
                        "kind": r.kind,
                        "eta_s": max(0, int(round(r.deliver_at - self.wm.mission_time))),
                    }
                    for r in self.c2.pending_relays.values()
                    if not r.cancelled and not r.delivered
                ],
                "event_log": list(self.event_log)[-80:],
                "proposals": [asdict(pr) for pr in self.fsm.proposals[-40:]],
                "bookmarks": self.fsm.bookmarks[-30:],
                "director_notes": self.fsm.director_notes[-10:],
                "eval": eval_m,
                "recording_file": self.recorder.path.name if self.recorder.path else "",
            }


def make_handler(app: CuratorApp):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep stdout crisp; log only errors
            if args and str(args[1]).startswith(("4", "5")):
                sys.stderr.write(f"[HTTP] {self.address_string()} - {fmt % args}\n")

        def _zeus_author(self) -> str:
            return self.headers.get("Cf-Access-Authenticated-User-Email", "local-zeus")

        def _check_ext_token(self) -> bool:
            if not app.token:
                return True
            return self.headers.get("X-Curator-Token", "") == app.token

        def _read_json(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length", "0") or "0")
            if n <= 0:
                return {}
            raw = self.rfile.read(n)
            return json.loads(raw.decode("utf-8"))

        def _send_bytes(self, code: int, ctype: str, data: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, code: int, obj: Any) -> None:
            self._send_bytes(code, "application/json; charset=utf-8", json.dumps(obj, separators=(",", ":")).encode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(200, app.health_summary())
                return

            if path == "/api/state":
                self._send_json(200, app.ui_state())
                return

            if path == "/api/atlas":
                with app.lock:
                    atlas = app.wm.atlas or IslandAtlas.load("Altis")
                if atlas is None:
                    self._send_json(404, {"error": "atlas_not_found"})
                else:
                    self._send_json(200, atlas.ui_payload())
                return

            if path == "/api/recordings":
                recs = []
                if RECORDINGS_DIR.is_dir():
                    for p in sorted(RECORDINGS_DIR.glob("*.jsonl"), reverse=True)[:30]:
                        recs.append({"name": p.name, "bytes": p.stat().st_size})
                self._send_json(200, {"recordings": recs})
                return

            if path.startswith("/api/recordings/"):
                fname = Path(path.split("/api/recordings/", 1)[1]).name
                fp = RECORDINGS_DIR / fname
                if not fp.is_file():
                    self._send_json(404, {"error": "not_found"})
                    return
                # Return compact timeline frames for Replay Scrubber
                frames = []
                with open(fp, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            frames.append(json.loads(line))
                self._send_json(200, {"name": fname, "events": frames})
                return

            if path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-transform")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                def send_chunk(text: str) -> None:
                    raw = text.encode("utf-8")
                    self.wfile.write(f"{len(raw):x}\r\n".encode("ascii") + raw + b"\r\n")
                    self.wfile.flush()

                q: queue.Queue[str] = queue.Queue(maxsize=32)
                with app.lock:
                    app.sse_clients.append(q)
                try:
                    init_msg = f"event: state\ndata: {json.dumps(app.ui_state(), separators=(',', ':'))}\n\n"
                    send_chunk(init_msg)
                    while True:
                        try:
                            chunk = q.get(timeout=15.0)
                            send_chunk(chunk)
                        except queue.Empty:
                            send_chunk(": keepalive\n\n")
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with app.lock:
                        if q in app.sse_clients:
                            app.sse_clients.remove(q)
                return

            # Static Dashboard assets
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            if ".." in rel:
                self._send_bytes(403, "text/plain", b"Forbidden")
                return
            target = STATIC_DIR / rel
            if not target.is_file():
                self._send_bytes(404, "text/plain", b"Not Found")
                return
            ext_map = {
                ".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".svg": "image/svg+xml",
            }
            self._send_bytes(200, ext_map.get(target.suffix, "application/octet-stream"), target.read_bytes())

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path in ("/api/ingest", "/api/heartbeat"):
                if not self._check_ext_token():
                    self._send_bytes(401, "text/plain", b"Unauthorized")
                    return
                try:
                    body = self._read_json()
                except Exception as exc:
                    self._send_json(400, {"error": f"bad_json: {exc}"})
                    return
                ndjson = app.handle_heartbeat(body) if path == "/api/heartbeat" else app.handle_ingest(body)
                self._send_bytes(200, "application/x-ndjson", ndjson.encode("utf-8"))
                return

            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json(400, {"error": f"bad_json: {exc}"})
                return

            author = self._zeus_author()

            if path == "/api/mode":
                mode = str(body.get("mode", "")).upper()
                if mode not in ("SHADOW", "ASSISTANT", "AUTO", "PAUSED"):
                    self._send_json(400, {"error": "invalid_mode"})
                    return
                with app.lock:
                    app.fsm.mode = mode
                    app.recorder.write("mode_change", app.wm.mission_time, {"mode": mode, "by": author})
                app.broadcast_sse("state", app.ui_state())
                self._send_json(200, {"ok": True, "mode": mode})
                return

            if path == "/api/model":
                model = str(body.get("model", app.llm.model))
                thinking = str(body.get("thinking", app.llm.thinking_level))
                with app.lock:
                    app.llm.model = model
                    app.llm.thinking_level = thinking
                app.broadcast_sse("state", app.ui_state())
                self._send_json(200, {"ok": True, "model": model, "thinking": thinking})
                return

            if path == "/api/note":
                txt = str(body.get("text", "")).strip()
                if not txt:
                    self._send_json(400, {"error": "empty_note"})
                    return
                app.add_director_note(txt, author)
                self._send_json(200, {"ok": True})
                return

            if path == "/api/bookmark":
                bm = app.add_bookmark(str(body.get("label", "")), author)
                self._send_json(200, {"ok": True, "bookmark": bm})
                return

            if path == "/api/resync":
                with app.lock:
                    app.command_queue.append({"op": "resync"})
                self._send_json(200, {"ok": True})
                return

            if path.startswith("/api/proposal/") and path.endswith("/decide"):
                pid = path.split("/")[3]
                ok = app.decide_proposal(pid, bool(body.get("approve", False)), author)
                self._send_json(200 if ok else 404, {"ok": ok})
                return

            if path.startswith("/api/proposal/") and path.endswith("/rate"):
                pid = path.split("/")[3]
                ok = app.rate_proposal(pid, int(body.get("rating", 0)), author)
                self._send_json(200 if ok else 404, {"ok": ok})
                return

            self._send_json(404, {"error": "unknown_endpoint"})

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description="MCo AI Curator Sidecar & Zeus Web Dashboard")
    ap.add_argument("--host", default=os.environ.get("CURATOR_BIND", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("CURATOR_PORT", "18770")))
    ap.add_argument("--model", default=os.environ.get("CURATOR_MODEL", "gemini-4-hydrogen"))
    ap.add_argument("--thinking", default=os.environ.get("CURATOR_THINKING", "high"))
    ap.add_argument("--mode", default=os.environ.get("CURATOR_MODE", "SHADOW"))
    ap.add_argument("--token", default=os.environ.get("MCO_CURATOR_TOKEN", ""))
    ap.add_argument("--dry-mock", action="store_true", help="Run deterministic mock brain instead of calling Gemini API")
    args = ap.parse_args()

    app = CuratorApp(
        model=args.model,
        thinking=args.thinking,
        mode=args.mode.upper(),
        token=args.token,
        dry_mock=args.dry_mock,
    )
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    print(f"[MCO CURATOR] Listening on http://{args.host}:{args.port} (mode={app.fsm.mode}, model={app.llm.model}/{app.llm.thinking_level})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[MCO CURATOR] Shutting down...", flush=True)
    finally:
        app.recorder.close()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
