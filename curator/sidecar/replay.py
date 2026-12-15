#!/usr/bin/env python3
"""Offline Replay Harness (no Arma required).

Re-feeds a recorded .jsonl op's raw telemetry stream through the exact same
WorldModel -> C2Engine -> CuratorFSM -> GeminiCuratorClient pipeline in accelerated
mission time with deterministic C2 seeds and counterfactual history hygiene.

Usage:
    python3 replay.py <recording.jsonl> [--model gemini-4-hydrogen] [--thinking high]
                                        [--seed 42] [--no-llm] [--out replay_out.jsonl]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from atlas import ModpackCatalog
from c2_engine import C2Engine
from fsm import CuratorFSM, ProposalRecord
from gemini_client import GeminiCuratorClient
from recorder import OpRecorder
from world_model import WorldModel


def run_replay(
    recording_path: Path,
    model: str = "gemini-4-hydrogen",
    thinking: str = "high",
    seed: int = 42,
    no_llm: bool = False,
    out_path: Path | None = None,
) -> dict[str, Any]:
    catalog = ModpackCatalog.load()
    wm = WorldModel(catalog, seed=seed)
    c2 = C2Engine(wm, seed=seed + 100)
    fsm = CuratorFSM(wm, c2)
    fsm.mode = "SHADOW"  # Counterfactual history hygiene for identical-input per-decision scoring
    llm = GeminiCuratorClient(model=model, thinking_level=thinking, dry_mock=no_llm)

    rec_out = None
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        rec_out = open(out_path, "w", encoding="utf-8", buffering=1)

    def emit(rec_type: str, t: float, data: dict[str, Any]) -> None:
        if rec_out is not None:
            rec_out.write(json.dumps({"rec": rec_type, "t": round(t, 3), "data": data}, separators=(",", ":")) + "\n")

    raw_packets = 0
    original_proposals: list[dict[str, Any]] = []

    with open(recording_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            rtype = entry.get("rec", "")
            data = entry.get("data", {})

            if rtype == "proposal":
                original_proposals.append(data)
                continue
            if rtype == "director_note":
                fsm.director_notes.append(data)
                emit("director_note", float(entry.get("t", wm.mission_time)), data)
                continue
            if rtype != "raw_packet":
                continue

            raw_packets += 1
            emit("raw_packet", float(data.get("t", wm.mission_time)), data)
            signals = wm.ingest_packet(data)
            new_intel = c2.step(signals)
            transitions = fsm.update(new_intel, signals)
            for tr in transitions:
                emit("fsm_transition", wm.mission_time, {"transition": tr, "state": fsm.state})

            # Hat A decision window
            if fsm.should_wake_hat_a(new_intel, has_urgent_note=False):
                fsm.last_hat_a_call = wm.mission_time
                snap_id = wm.snapshot_id
                payload = llm.build_hat_a_payload(wm, c2, fsm)
                parsed, latency_ms, usage = llm.decide("A", payload)
                rationale = str(parsed.get("rationale", ""))
                dist_intel = [it.distorted_text for it in c2.commander_inbox[-4:]]
                gt = f"Squad={wm.ace_medical_summary()['band']}, Loss={wm.enemy_loss_ratio():.0%}, State={fsm.state}"
                for act in parsed.get("actions", [{"kind": "noop"}]):
                    ok, reason = fsm.validate_action("A", act, snap_id)
                    pr = ProposalRecord(
                        proposal_id=fsm.next_proposal_id(),
                        hat="A",
                        t=wm.mission_time,
                        snapshot_id=snap_id,
                        fsm_state=fsm.state,
                        mode="REPLAY",
                        model=llm.model,
                        thinking=llm.thinking_level,
                        latency_ms=latency_ms,
                        rationale=rationale,
                        distorted_intel=dist_intel,
                        ground_truth_summary=gt,
                        action=act,
                        guardrail_ok=ok,
                        guardrail_reason=reason,
                        status="noop" if act.get("kind") == "noop" else "shadow",
                    )
                    fsm.proposals.append(pr)
                    emit("proposal", wm.mission_time, {"proposal": asdict(pr), "prompt": payload, "usage": usage})

            # Hat B decision window
            if fsm.should_wake_hat_b(signals, has_urgent_note=False):
                fsm.last_hat_b_call = wm.mission_time
                snap_id = wm.snapshot_id
                payload = llm.build_hat_b_payload(wm, fsm)
                parsed, latency_ms, usage = llm.decide("B", payload)
                rationale = str(parsed.get("rationale", ""))
                for act in parsed.get("actions", [{"kind": "noop"}]):
                    ok, reason = fsm.validate_action("B", act, snap_id)
                    pr = ProposalRecord(
                        proposal_id=fsm.next_proposal_id(),
                        hat="B",
                        t=wm.mission_time,
                        snapshot_id=snap_id,
                        fsm_state=fsm.state,
                        mode="REPLAY",
                        model=llm.model,
                        thinking=llm.thinking_level,
                        latency_ms=latency_ms,
                        rationale=rationale,
                        distorted_intel=[],
                        ground_truth_summary=f"Isolation={wm.isolation_seconds/60:.1f}m, MinDist={int(wm.min_dist_to_enemy_ai())}m",
                        action=act,
                        guardrail_ok=ok,
                        guardrail_reason=reason,
                        status="noop" if act.get("kind") == "noop" else "shadow",
                        origin_tag="ambient_spawn" if act.get("kind") == "spawn_ambient_world" else "",
                    )
                    fsm.proposals.append(pr)
                    emit("proposal", wm.mission_time, {"proposal": asdict(pr), "prompt": payload, "usage": usage})

    if rec_out is not None:
        rec_out.close()

    eval_metrics = fsm.score_zeus_agreement()
    return {
        "recording": str(recording_path),
        "raw_packets": raw_packets,
        "final_fsm_state": fsm.state,
        "sites_discovered": len(wm.sites),
        "intel_delivered": len(c2.commander_inbox),
        "original_proposals": len(original_proposals),
        "replay_eval": eval_metrics,
        "llm_metrics": llm.metrics(),
        "out_path": str(out_path) if out_path else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline MCo AI Curator Replay Harness")
    ap.add_argument("recording", type=Path, help="Input .jsonl op recording")
    ap.add_argument("--model", default="gemini-4-hydrogen")
    ap.add_argument("--thinking", default="high")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-llm", action="store_true", help="Use deterministic mock brain (0 API calls)")
    ap.add_argument("--out", type=Path, default=None, help="Write replayed .jsonl stream for Dashboard Replay mode")
    args = ap.parse_args()

    summary = run_replay(
        recording_path=args.recording,
        model=args.model,
        thinking=args.thinking,
        seed=args.seed,
        no_llm=args.no_llm,
        out_path=args.out,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
