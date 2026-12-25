#!/usr/bin/env python3
"""Offline Replay Harness (no Arma required).

Re-feeds a recorded .jsonl op's raw telemetry stream through the exact same
CuratorPipeline.step() used by live server.py, with epoch-derived / recorded RNG
seeds, counterfactual history hygiene, and a deterministic decision-stream digest.

Usage:
    python3 replay.py <recording.jsonl[.zst]> [--model gemini-helium] [--thinking high]
                                              [--seed SEED] [--no-llm] [--out replay_out.jsonl]
                                              [--upsample-legacy-shots]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

from atlas import IslandAtlas, ModpackCatalog
from gemini_client import GeminiCuratorClient
from pipeline import CuratorPipeline


def _open_recording(recording_path: Path) -> Any:
    if recording_path.suffix == ".zst":
        return zstd.open(recording_path, "rt", encoding="utf-8")
    return recording_path.open("rt", encoding="utf-8")


def recording_has_modern_shots(recording_path: Path) -> bool:
    """True if a recording already carries post-f9bd26a per-unit (u_id) AI shots or multi-uid player bursts."""
    with _open_recording(recording_path) as f:
        for raw_line in f:
            if '"shot"' not in raw_line:
                continue
            try:
                entry = json.loads(raw_line)
            except ValueError:
                continue
            data = entry.get("data") or {}
            if entry.get("rec") != "raw_packet" or data.get("k") != "events":
                continue
            burst: list[tuple[float, float, float, str]] = []
            for ev in data.get("ev", []):
                if ev.get("e") != "shot":
                    continue
                sd = ev.get("d") or {}
                if not sd.get("player") and "u_id" in sd:
                    return True
                pos = sd.get("pos") or []
                if sd.get("player") and len(pos) >= 2:
                    burst.append((float(ev.get("t", 0.0)), float(pos[0]), float(pos[1]), str(sd.get("uid") or sd.get("name") or "")))
            for t0, x0, y0, _ in burst:
                uids = {u for t1, x1, y1, u in burst if abs(t1 - t0) <= 2.5 and math.hypot(x1 - x0, y1 - y0) <= 150.0}
                if len(uids) >= 3:
                    return True
    return False


class LegacyShotUpsampler:
    """Simulate the post-f9bd26a 2.5 s per-player / per-unit shot throttle on legacy recordings.

    Legacy SQF emitted at most one shot per Arma group x 300 m cell (players) or per group (AI)
    every 5 s. This expands each legacy shot into the plausible concurrent shooters + 2.5 s repeats
    using a seeded RNG (fully deterministic for a given replay seed). Lone suppressed shots are never
    expanded into loud multi-shooter bursts.
    """

    def __init__(self, seed: int) -> None:
        self.rng = random.Random((int(seed) * 2654435761 + 0x5A17) & 0xFFFFFFFF)
        self.players: dict[str, tuple[list[float], str, str]] = {}
        self.group_alive: dict[int, int] = {}
        self.source_shots = 0
        self.added_shots = 0

    def observe(self, pkt: dict[str, Any]) -> None:
        kind = pkt.get("k", "")
        if kind == "slice_a":
            self.players = {}
            for pd in pkt.get("p", []):
                if not pd.get("a", True) or pd.get("spc"):
                    continue
                uid = str(pd.get("uid") or pd.get("n") or "")
                pos = pd.get("p") or []
                if uid and len(pos) >= 2:
                    self.players[uid] = ([float(pos[0]), float(pos[1]), float(pos[2]) if len(pos) > 2 else 0.0], str(pd.get("grp") or ""), str(pd.get("n") or uid))
        elif kind in ("slice_b", "scan_groups"):
            for gd in pkt.get("g", []):
                gid = int(gd.get("gid", -1))
                if gid >= 0:
                    self.group_alive[gid] = int(gd.get("n", 0))

    def _jitter(self, pos: list[Any], r: float) -> list[int]:
        ang = self.rng.uniform(0.0, math.tau)
        d = self.rng.uniform(0.0, r)
        z = round(float(pos[2])) if len(pos) > 2 else 0
        return [round(float(pos[0]) + math.cos(ang) * d), round(float(pos[1]) + math.sin(ang) * d), z]

    def expand(self, pkt: dict[str, Any]) -> dict[str, Any]:
        if pkt.get("k") != "events":
            return pkt
        out_ev: list[dict[str, Any]] = []
        for ev in pkt.get("ev", []):
            out_ev.append(ev)
            if ev.get("e") != "shot":
                continue
            sd = ev.get("d") or {}
            pos = sd.get("pos") or []
            if len(pos) < 2:
                continue
            self.source_shots += 1
            et = float(ev.get("t", pkt.get("t", 0.0)))
            sup = bool(sd.get("sup")) and not bool(sd.get("heavy"))
            synth: list[tuple[float, dict[str, Any]]] = []
            if sup:
                # Lone suppressed shooter: at most one same-shooter repeat, never a loud burst
                if self.rng.random() < 0.5:
                    synth.append((et - 2.5, {**sd, "ups": 1}))
            elif sd.get("player"):
                shooter = str(sd.get("uid") or "")
                grp = self.players.get(shooter, ([], "", ""))[1]
                active: list[dict[str, Any]] = [sd]
                for uid, (ppos, pgrp, pname) in sorted(self.players.items()):
                    if uid == shooter or (grp and pgrp != grp):
                        continue
                    if math.hypot(ppos[0] - float(pos[0]), ppos[1] - float(pos[1])) > 150.0:
                        continue
                    if self.rng.random() < 0.5:
                        mate = {"player": True, "sup": False, "heavy": False, "dir": sd.get("dir", 0), "pos": [round(ppos[0]), round(ppos[1]), round(ppos[2])], "uid": uid, "name": pname, "ups": 1}
                        active.append(mate)
                        synth.append((et - self.rng.uniform(0.3, 2.4), mate))
                for a in active:
                    if self.rng.random() < 0.75:
                        synth.append((et - 2.5, {**a, "ups": 1}))
            else:
                n_alive = max(1, self.group_alive.get(int(sd.get("gid", -1)), 1))
                active = [sd]
                for _ in range(n_alive - 1):
                    if self.rng.random() < 0.5:
                        mate = {**sd, "pos": self._jitter(pos, 12.0), "ups": 1}
                        active.append(mate)
                        synth.append((et - self.rng.uniform(0.3, 2.4), mate))
                for a in active:
                    if self.rng.random() < 0.75:
                        synth.append((et - 2.5, {**a, "ups": 1}))
            for st, sdata in synth:
                out_ev.append({"e": "shot", "t": round(st, 2), "d": sdata})
            self.added_shots += len(synth)
        out_ev.sort(key=lambda x: float(x.get("t", pkt.get("t", 0.0))))
        return {**pkt, "ev": out_ev}

    def summary(self) -> dict[str, Any]:
        total = self.source_shots + self.added_shots
        return {
            "source": self.source_shots,
            "added": self.added_shots,
            "factor": round(total / max(1, self.source_shots), 2),
        }


def run_replay(
    recording_path: Path,
    model: str = "gemini-helium",
    thinking: str = "high",
    hat_b_model: str | None = None,
    hat_b_thinking: str | None = None,
    seed: int | None = None,
    no_llm: bool = False,
    out_path: Path | None = None,
    upsample_legacy_shots: bool = False,
) -> dict[str, Any]:
    catalog = ModpackCatalog.load()
    init_seed = seed if seed is not None else 1337
    pipe = CuratorPipeline(catalog, seed=init_seed, mode="SHADOW")
    llm = GeminiCuratorClient(
        model=model,
        thinking_level=thinking,
        hat_b_model=hat_b_model,
        hat_b_thinking_level=hat_b_thinking,
        dry_mock=no_llm,
    )

    rec_out = None
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        rec_out = out_path.open("w", encoding="utf-8", buffering=1)

    def emit(rec_type: str, t: float, data: dict[str, Any]) -> None:
        if rec_out is not None:
            rec_out.write(json.dumps({"rec": rec_type, "t": round(t, 3), "ep": pipe.wm.epoch, "data": data}, separators=(",", ":")) + "\n")

    raw_packets = 0
    original_proposals: list[dict[str, Any]] = []
    decision_stream: list[dict[str, Any]] = []
    recorded_seed: int | None = None
    recorded_mode: str = "SHADOW"
    busy_until_a: float = -1.0
    busy_until_b: float = -1.0
    sim_action_seq: int = 0
    upsampler: LegacyShotUpsampler | None = None
    upsample_status = "off"
    if upsample_legacy_shots:
        if recording_has_modern_shots(recording_path):
            upsample_status = "skipped_modern_recording"
            sys.stderr.write("[replay] --upsample-legacy-shots ignored: recording already carries per-unit shot telemetry\n")
        else:
            upsample_status = "on"

    def _run_hat_turn(hat: str) -> None:
        nonlocal busy_until_a, busy_until_b, sim_action_seq
        snap_id = pipe.wm.snapshot_id
        t_snap = pipe.wm.mission_time
        fsm_st = pipe.fsm.state
        if hat == "A":
            pipe.fsm.last_hat_a_call = t_snap
            payload = pipe.build_hat_a_payload(llm)
            pipe.last_hat_a_digest = pipe.hat_a_digest(payload)
            pipe.last_hat_a_digest_t = t_snap
            dist_intel = [it.distorted_text for it in pipe.c2.commander_inbox[-4:]]
            gt = f"ACE={pipe.wm.ace_medical_summary()['band']}, Loss={pipe.wm.enemy_loss_ratio():.0%}, BelievedLoss={pipe.picture.believed_loss_ratio():.0%}, State={fsm_st}"
        else:
            pipe.fsm.last_hat_b_call = t_snap
            payload = llm.build_hat_b_payload(pipe.wm, pipe.fsm)
            dist_intel = []
            gt = f"Isolation={pipe.wm.isolation_seconds/60:.1f}m, MinDist={int(pipe.wm.min_dist_to_enemy_ai())}m"

        parsed, latency_ms, usage = llm.decide(hat, payload)
        if not no_llm and latency_ms > 0:
            if hat == "A":
                busy_until_a = max(busy_until_a, t_snap + (latency_ms / 1000.0))
            else:
                busy_until_b = max(busy_until_b, t_snap + (latency_ms / 1000.0))
        if "error" not in usage:
            created = pipe.materialize_proposals(
                hat,
                parsed,
                latency_ms,
                llm,
                snap_id=snap_id,
                t_snap=t_snap,
                fsm_st=fsm_st,
                dist_intel=dist_intel,
                gt=gt,
                mode_override="REPLAY",
                usage=usage,
            )
            for idx, pr in enumerate(created):
                if recorded_mode == "AUTO" and pr.guardrail_ok and pr.action.get("kind") != "noop":
                    sim_action_seq += 1
                    aid = f"rep_{int(t_snap)}_{sim_action_seq}"
                    pic_snap = None
                    if pr.action.get("kind") in ("dispatch_investigate", "task_maneuver_group", "tactical_withdraw"):
                        ogid = pr.action.get("group_id")
                        if isinstance(ogid, int) and ogid >= 0:
                            pic_snap = pipe.picture.record_order_sent(ogid, str(pr.action.get("kind")), pr.action.get("pos"), t_snap)
                    used_amb = pr.action.get("kind") == "spawn_ambient_world" and pr.action.get("spawn_kind") != "civ_vehicle"
                    if used_amb:
                        pipe.wm.ambient_spawns_used += 1
                    pipe.fsm.record_dispatched(aid, pr.action, t_snap, pic_snap=pic_snap, used_ambient=used_amb)
                rec_usage = usage if idx == 0 else {"input": 0, "cached": 0, "output": 0, "thought": 0, "shared_turn": True}
                emit("proposal", t_snap, {"proposal": asdict(pr), "prompt": payload, "response": parsed, "usage": rec_usage})
                decision_stream.append({
                    "k": "prop",
                    "hat": hat,
                    "t": round(t_snap, 1),
                    "act": pr.action,
                    "ok": pr.guardrail_ok,
                    "rsn": pr.guardrail_reason,
                })

    with _open_recording(recording_path) as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            rtype = entry.get("rec", "")
            data = entry.get("data", {})

            if rtype == "session_header":
                hdr_mode = str(data.get("mode", "")).upper()
                if hdr_mode in ("SHADOW", "ASSISTANT", "AUTO", "PAUSED"):
                    recorded_mode = hdr_mode
                hdr_seed = data.get("seed")
                if seed is None and isinstance(hdr_seed, int) and hdr_seed > 0:
                    recorded_seed = hdr_seed
                    pipe.reset_for_epoch(
                        epoch=str(data.get("epoch", "")),
                        world=str(data.get("world", "Altis")),
                        seed=recorded_seed,
                    )
                continue
            if rtype == "session_update":
                if data.get("world"):
                    w = str(data["world"])
                    pipe.wm.world = w
                    if pipe.wm.atlas is None or pipe.wm.atlas.world.lower() != w.lower():
                        pipe.wm.atlas = IslandAtlas.load(w)
                if data.get("op_name"):
                    pipe.wm.op_name = str(data["op_name"])
                continue
            if rtype == "mode_change":
                m = str(data.get("mode", "")).upper()
                if m in ("SHADOW", "ASSISTANT", "AUTO", "PAUSED"):
                    recorded_mode = m
                continue
            if rtype == "proposal":
                original_proposals.append(data)
                continue
            if rtype == "director_note":
                pipe.fsm.director_notes.append(data)
                emit("director_note", float(entry.get("t", pipe.wm.mission_time)), data)
                if (
                    pipe.fsm.state not in ("STAGING", "CONCLUDED")
                    and pipe.wm.mission_time >= busy_until_a
                    and llm.is_ready
                    and not llm.in_backoff()
                ):
                    _run_hat_turn("A")
                continue
            if rtype != "raw_packet":
                continue

            raw_packets += 1
            kind = data.get("k", "")
            use_seed = seed if seed is not None else recorded_seed
            if upsample_status == "on":
                if upsampler is None:
                    upsampler = LegacyShotUpsampler(use_seed if use_seed is not None else 1337)
                upsampler.observe(data)
                data = upsampler.expand(data)
            pipe.sync_epoch_for_packet(data, seed=use_seed)

            emit("raw_packet", float(data.get("t", pipe.wm.mission_time)), data)
            if kind == "action_audit":
                continue

            busy_a = (not no_llm) and (pipe.wm.mission_time < busy_until_a)
            busy_b = (not no_llm) and (pipe.wm.mission_time < busy_until_b)
            res = pipe.step(data, llm, llm_busy_a=busy_a, llm_busy_b=busy_b, allow_stand_downs=True)
            for tr in res["transitions"]:
                emit("fsm_transition", pipe.wm.mission_time, {"transition": tr, "state": pipe.fsm.state})
                decision_stream.append({"k": "fsm", "t": round(pipe.wm.mission_time, 1), "tr": tr})
            for it in res["new_intel"]:
                emit("c2_intel", it.t, asdict(it))
                decision_stream.append({"k": "intel", "t": round(it.t, 1), "id": it.intel_id, "kind": it.kind, "src": it.source_gid})
            for sd in res["stand_downs"]:
                emit("stand_down", pipe.wm.mission_time, sd)
                decision_stream.append({"k": "stand_down", "t": round(pipe.wm.mission_time, 1), "gid": sd["group_id"], "duty": sd["duty"]})
            for lr in res["local_reacts"]:
                emit("local_react", pipe.wm.mission_time, lr)
                decision_stream.append({"k": "local_react", "t": round(pipe.wm.mission_time, 1), "gid": lr["group_id"], "reaction": lr["reaction"]})

            if res["wake_a"]:
                _run_hat_turn("A")
            if res["wake_b"]:
                _run_hat_turn("B")

    if rec_out is not None:
        rec_out.close()

    digest = hashlib.sha256(json.dumps(decision_stream, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    eval_metrics = pipe.fsm.score_zeus_agreement()
    return {
        "recording": str(recording_path),
        "seed": pipe.seed,
        "raw_packets": raw_packets,
        "final_fsm_state": pipe.fsm.state,
        "sites_discovered": len(pipe.wm.sites),
        "intel_delivered": len(pipe.c2.commander_inbox),
        "original_proposals": len(original_proposals),
        "decision_digest": digest,
        "replay_eval": eval_metrics,
        "llm_metrics": llm.metrics(),
        "out_path": str(out_path) if out_path else None,
        "upsample_legacy_shots": {"status": upsample_status, **(upsampler.summary() if upsampler is not None else {})},
        "battlefield": pipe.battlefield_summary(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline MCo AI Curator Replay Harness")
    ap.add_argument("recording", type=Path, help="Input .jsonl op recording")
    ap.add_argument("--model", default="gemini-helium")
    ap.add_argument("--thinking", default="high")
    ap.add_argument("--hat-b-model", default="gemini-helium")
    ap.add_argument("--hat-b-thinking", default="high")
    ap.add_argument("--seed", type=int, default=None, help="Override RNG seed (defaults to recording session_header / epoch seed)")
    ap.add_argument("--no-llm", action="store_true", help="Use deterministic mock brain (0 API calls)")
    ap.add_argument("--out", type=Path, default=None, help="Write replayed .jsonl stream for Dashboard Replay mode")
    ap.add_argument(
        "--upsample-legacy-shots",
        action="store_true",
        help="Simulate post-f9bd26a per-unit shot density on legacy recordings (auto-skipped for modern recordings)",
    )
    args = ap.parse_args()

    summary = run_replay(
        recording_path=args.recording,
        model=args.model,
        thinking=args.thinking,
        hat_b_model=args.hat_b_model,
        hat_b_thinking=args.hat_b_thinking,
        seed=args.seed,
        no_llm=args.no_llm,
        out_path=args.out,
        upsample_legacy_shots=args.upsample_legacy_shots,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
