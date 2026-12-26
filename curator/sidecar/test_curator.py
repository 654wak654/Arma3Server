#!/usr/bin/env python3
"""Automated regression & metamorphic verification suite for MCo AI Curator.

Covers:
  1. Metamorphic Fog-of-War leak test (Idea 1 & #5)
  2. Two-Way C2 & RTO-kill test + intel_id-locked relay_radio_intel (Idea 2 & #6)
  3. Op epoch lifecycle reset & CONCLUDED -> STAGING (#2, #4, Idea 3)
  4. Resync ghost elimination, seen_age == -1 guard, visual-upgrading-acoustic (P1s)
  5. Unconfigured API key, null Gemini JSON safety, digest idle-skip, error non-recording (#7, #24)
  6. Assistant approvals, mid-flight mode switch, Option B stand-down + ZEUS_YIELD (#8)
  7. Split-port HTTP security, Cf-* rejection, token auth, CSRF, bidirectional seq/ack (#13, #20)
  8. Golden --no-llm replay digest reproducibility (Idea 6)
"""

from __future__ import annotations

import copy
import gzip
import http.client
import json
import math
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

SIDECAR_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SIDECAR_DIR))

from atlas import ModpackCatalog  # noqa: E402
from gemini_client import GeminiCuratorClient  # noqa: E402
from pipeline import CuratorPipeline  # noqa: E402
from replay import run_replay  # noqa: E402
from server import CuratorApp, make_handler  # noqa: E402


def _make_base_packets(epoch: str = "CO33_MCo_Base:123:1") -> list[dict]:
    return [
        {
            "k": "scan_meta",
            "t": 100.0,
            "ep": epoch,
            "resync": False,
            "world": "Altis",
            "worldSize": 30720,
            "mission": "CO33_MCo_Base",
            "opName": "TestOp",
            "run_id": 1,
            "has_mco_op": True,
            "base_pos": [20777, 7239],
            "meta": {"epoch": epoch, "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [],
            "tasks": [["t1", "ASSIGNED", "Clear Kore", "", [7141, 16428]]],
        },
        {
            "k": "scan_groups",
            "t": 101.0,
            "ep": epoch,
            "g": [
                # G1: radio NONE patrol at Kore
                {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [7141, 16428, 80], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_AR_F", "lt": "taskPatrol", "wp": 4},
                # G2: radio SR at Amoni (~540m away)
                {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [7600, 16700, 80], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
                # G3: radio SR at Amfissa (~580m from G2)
                {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [8100, 17000, 80], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_TL_F", "lt": "", "wp": 1},
            ],
        },
        {"k": "scan_done", "t": 102.0, "ep": epoch, "resync": False},
        {
            "k": "slice_a",
            "t": 150.0,
            "ep": epoch,
            "p": [{"uid": "p1", "n": "Ozan", "p": [12000, 14000, 40], "a": True}],
            "spec": [],
            "fobs": [],
            "rps": [],
        },
    ]


class TestCuratorRemediation(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = ModpackCatalog.load()

    def test_01_metamorphic_fow_leak(self) -> None:
        """Perturbing unperceived ground truth MUST produce byte-identical Hat A prompts."""
        llm = GeminiCuratorClient(dry_mock=True)

        def run_scenario(perturb: bool) -> tuple[str, str]:
            pipe = CuratorPipeline(self.catalog, seed=777, mode="ASSISTANT")
            pipe.reset_for_epoch("ep_fow_1", world="Altis", seed=777)
            for pkt in _make_base_packets("ep_fow_1"):
                pipe.step(pkt, llm)

            if perturb:
                # 1. Teleport unseen players far across Altis
                pipe.step({
                    "k": "slice_a", "t": 180.0, "ep": "ep_fow_1",
                    "p": [{"uid": "p1", "n": "Ozan", "p": [4200, 21000, 50], "a": True}],
                    "spec": [], "fobs": [], "rps": [],
                }, llm)
                # 2. Silently wipe NONE-radio G1 (4 -> 0) and kill 3 of 4 in G2 BEFORE G2's check-in fires!
                pipe.step({
                    "k": "events", "t": 185.0, "ep": "ep_fow_1",
                    "ev": [{"t": 185.0, "e": "unit_killed", "d": {"gid": 1, "side": "GUER", "k_player": True, "pos": [7141, 16428, 80]}}],
                }, llm)
                pipe.step({
                    "k": "slice_b", "t": 190.0, "ep": "ep_fow_1", "sw": 1, "fin": True,
                    "g": [
                        {"gid": 1, "sd": "GUER", "n": 0},
                        {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 1, "p": [7650, 16720, 80], "b": "AWARE", "srr": True, "k": []},
                        {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [8150, 17050, 80], "b": "AWARE", "srr": True, "k": []},
                    ],
                }, llm)
            else:
                pipe.step({
                    "k": "slice_a", "t": 180.0, "ep": "ep_fow_1",
                    "p": [{"uid": "p1", "n": "Ozan", "p": [12000, 14000, 40], "a": True}],
                    "spec": [], "fobs": [], "rps": [],
                }, llm)
                pipe.step({
                    "k": "slice_b", "t": 190.0, "ep": "ep_fow_1", "sw": 1, "fin": True,
                    "g": [
                        {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7141, 16428, 80], "b": "AWARE", "srr": False, "k": []},
                        {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7600, 16700, 80], "b": "AWARE", "srr": True, "k": []},
                        {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [8100, 17000, 80], "b": "AWARE", "srr": True, "k": []},
                    ],
                }, llm)

            # Materialize a rejected Hat A proposal targeting G1 (order_no_comms vs group_dead_or_missing) — MUST NOT leak into recent_history!
            pipe.materialize_proposals(
                "A",
                {"rationale": "Shift G1", "actions": [{"kind": "task_maneuver_group", "group_id": 1, "order": "patrol_shift", "pos": [7200, 16450]}]},
                30, llm, snap_id=pipe.wm.snapshot_id, t_snap=191.0, fsm_st=pipe.fsm.state, dist_intel=[], gt="",
            )
            payload = pipe.build_hat_a_payload(llm)
            # Strip snapshot_id (which increments per slice_a/b packet); check ALL tactical content bytes!
            payload.pop("snapshot_id", None)
            return json.dumps(payload, sort_keys=True, separators=(",", ":")), pipe.fsm.state

        base_bytes, base_state = run_scenario(perturb=False)
        pert_bytes, pert_state = run_scenario(perturb=True)
        self.assertEqual(base_state, pert_state)
        self.assertEqual(base_bytes, pert_bytes, "Fog-of-War leaked unperceived ground truth into Hat A prompt!")

        # Metamorphic battle variant: an active sustained battle heard/reacted to ONLY by an isolated radio-less group
        def run_battle_scenario(with_battle: bool) -> str:
            pipe = CuratorPipeline(self.catalog, seed=778, mode="ASSISTANT")
            pipe.reset_for_epoch("ep_fow_2", world="Altis", seed=778)
            for pkt in _make_base_packets("ep_fow_2"):
                pipe.step(pkt, llm)
            pipe.step({
                "k": "slice_b", "t": 190.0, "ep": "ep_fow_2", "sw": 1, "fin": True,
                "g": [{"gid": 9, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 6, "p": [16000, 17000, 60], "b": "AWARE", "srr": False, "lk": False, "lt": "taskPatrol", "wp": 4, "k": []}],
            }, llm)
            reacted = False
            t = 200.0
            while t <= 320.0:
                ev: list[dict] = []
                if with_battle:
                    ev = [
                        {"e": "shot", "t": t, "d": {"player": True, "sup": False, "heavy": False, "uid": "p1", "name": "Ozan", "pos": [16250, 17150, 60]}},
                        {"e": "shot", "t": t, "d": {"player": False, "sup": False, "heavy": True, "gid": 9, "side": "GUER", "pos": [16000, 17000, 60]}},
                    ]
                    if int(t) % 20 == 0:
                        ev.append({"e": "blast", "t": t, "d": {"pos": [16200, 17100, 60], "cls": ""}})
                res = pipe.step({"k": "events", "t": t, "ep": "ep_fow_2", "ev": ev}, llm)
                reacted = reacted or any(r["group_id"] == 9 for r in res["local_reacts"])
                t += 4.0
            if with_battle:
                self.assertGreaterEqual(pipe.battlefield.awareness[9].level, 2)
                self.assertTrue(reacted)
                self.assertEqual(pipe.picture.battles, {})
            payload = pipe.build_hat_a_payload(llm)
            payload.pop("snapshot_id", None)
            return json.dumps(payload, sort_keys=True, separators=(",", ":"))

        self.assertEqual(run_battle_scenario(False), run_battle_scenario(True), "Radio-less local battle awareness leaked into Hat A prompt!")

    def test_02_two_way_c2_and_relay_intel_id(self) -> None:
        """Killing RTO blocks both relays and incoming orders; relay_radio_intel requires real intel_id."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=42, mode="AUTO")
        pipe.reset_for_epoch("ep_c2", world="Altis", seed=42)
        for pkt in _make_base_packets("ep_c2"):
            pipe.step(pkt, llm)

        # G2 (SR) can receive orders; G1 (NONE) cannot!
        ok1, rsn1 = pipe.fsm.validate_action("A", {"kind": "dispatch_investigate", "group_id": 1, "pos": [7200, 16500]}, 1)
        self.assertFalse(ok1)
        self.assertEqual(rsn1, "order_no_comms")
        ok2, _ = pipe.fsm.validate_action("A", {"kind": "dispatch_investigate", "group_id": 2, "pos": [7200, 16500]}, 1)
        self.assertTrue(ok2)

        # G2 spots player -> starts relay
        pipe.step({
            "k": "slice_b", "t": 200.0, "ep": "ep_c2", "sw": 1, "fin": True,
            "g": [
                {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7600, 16700, 80], "b": "COMBAT", "srr": True, "k": [["Ozan", 3.8, True, 198.0, 4.0, [7450, 16600, 80], 2.0]]},
                {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [8100, 17000, 80], "b": "AWARE", "srr": True, "k": []},
            ],
        }, llm)
        # Advance clock past max LOW relay delay (90s) -> intel delivered
        res = pipe.step({
            "k": "slice_b", "t": 310.0, "ep": "ep_c2", "sw": 2, "fin": True,
            "g": [
                {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7600, 16700, 80], "b": "COMBAT", "srr": True, "k": []},
                {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [8100, 17000, 80], "b": "AWARE", "srr": True, "k": []},
            ],
        }, llm)
        self.assertTrue(len(res["new_intel"]) >= 1)
        intel = res["new_intel"][0]

        # Fabricated intel_id rejected
        ok_bad, rsn_bad = pipe.fsm.validate_action("A", {"kind": "relay_radio_intel", "from_group": 2, "to_group": 3, "intel_id": "fake_999", "pos": [1, 1]}, 2)
        self.assertFalse(ok_bad)
        self.assertEqual(rsn_bad, "relay_invalid_intel_id")

        # Valid intel_id snaps hallucinated pos [1, 1] to intel.reported_pos!
        act_good = {"kind": "relay_radio_intel", "from_group": 2, "to_group": 3, "intel_id": intel.intel_id, "pos": [1, 1]}
        ok_good, _ = pipe.fsm.validate_action("A", act_good, 2)
        self.assertTrue(ok_good)
        self.assertEqual(act_good["pos"], [float(intel.reported_pos[0]), float(intel.reported_pos[1])])

        # Now kill G2's RTO (srr=False) -> G2 can no longer receive orders!
        pipe.step({
            "k": "slice_b", "t": 340.0, "ep": "ep_c2", "sw": 3, "fin": True,
            "g": [{"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [7600, 16700, 80], "b": "COMBAT", "srr": False, "k": []}],
        }, llm)
        ok_after, rsn_after = pipe.fsm.validate_action("A", {"kind": "dispatch_investigate", "group_id": 2, "pos": [7200, 16500]}, 3)
        self.assertFalse(ok_after)
        self.assertEqual(rsn_after, "order_no_comms")

    def test_03_epoch_reset_and_concluded_exit(self) -> None:
        """New op epoch resets FSM (including CONCLUDED -> STAGING), C2, and budgets after restart."""
        app = CuratorApp(mode="SHADOW", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        for pkt in _make_base_packets("ep_1"):
            app.handle_ingest(pkt)
        # Complete task -> CONCLUDED, exhaust budgets and set future last_hat_a_call
        app.handle_ingest({"k": "slice_c", "t": 3500.0, "ep": "ep_1", "fps": 50, "ai": 12, "tasks": [["t1", "SUCCEEDED", "Clear Kore", [7141, 16428]]]})
        self.assertEqual(app.fsm.state, "CONCLUDED")
        app.fsm.last_hat_a_call = 3600.0
        app.fsm.maneuver_times = [3550.0, 3580.0]

        # Mission restart: CBA_missionTime returns to 5.0 with new epoch!
        for pkt in _make_base_packets("ep_2"):
            p = copy.deepcopy(pkt)
            p["t"] = 5.0 if p["k"] == "scan_meta" else 6.0
            app.handle_ingest(p)
        self.assertEqual(app.wm.epoch, "ep_2")
        self.assertEqual(app.fsm.state, "LIVING_WORLD")  # reset STAGING -> slice_a outside base -> LIVING_WORLD
        self.assertEqual(app.fsm.maneuver_times, [])
        self.assertLess(app.fsm.last_hat_a_call, 0.0)

    def test_04_resync_ghosts_seen_age_neg1_and_visual_upgrade(self) -> None:
        """Roster-only dead groups start at count=0; seen_age=-1 isn't fresh; visual upgrades acoustic."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=99, mode="ASSISTANT")
        # Resync with dead G9 in roster (not in scan_groups)
        pipe.step({
            "k": "scan_meta", "t": 500.0, "ep": "ep_resync", "resync": True,
            "world": "Altis", "worldSize": 30720, "base_pos": [20777, 7239],
            "meta": {"epoch": "ep_resync", "opStartTime": 100.0, "roster": {"9": [4, [7000, 16000, 50], 100.0, "IND_G_F", "GUER", False]}},
            "markers": [], "tasks": [],
        }, llm)
        pipe.step({"k": "scan_done", "t": 501.0, "ep": "ep_resync", "resync": True}, llm)
        self.assertEqual(pipe.wm.groups[9].count, 0)
        self.assertFalse(pipe.wm.groups[9].confirmed)

        # Fresh op with G2 + G3; test seen_age == -1 doesn't trigger combat episode or block stand-down
        pipe.reset_for_epoch("ep_vis", world="Altis", seed=99)
        for pkt in _make_base_packets("ep_vis"):
            pipe.step(pkt, llm)
        pipe.step({
            "k": "slice_b", "t": 200.0, "ep": "ep_vis", "sw": 1, "fin": True,
            "g": [{"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7600, 16700, 80], "b": "AWARE", "srr": True, "k": [["Ozan", 2.0, False, -1.0, 50.0, [7500, 16600, 80], -1.0]]}],
        }, llm)
        self.assertFalse(pipe.wm.groups[2].in_combat_episode)

        # Acoustic shot at t=210, then visual contact at t=214 -> visual MUST NOT be throttled by acoustic!
        pipe.step({
            "k": "events", "t": 210.0, "ep": "ep_vis",
            "ev": [{"t": 210.0, "e": "shot", "d": {"player": True, "sup": False, "heavy": False, "pos": [7500, 16650, 80]}}],
        }, llm)
        acou_relays = [r for r in pipe.c2.pending_relays.values() if r.kind == "acoustic_fire" and not r.cancelled]
        self.assertEqual(len(acou_relays), 1)

        pipe.step({
            "k": "slice_b", "t": 214.0, "ep": "ep_vis", "sw": 2, "fin": True,
            "g": [{"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7600, 16700, 80], "b": "COMBAT", "srr": True, "k": [["Ozan", 3.6, True, 212.0, 2.0, [7500, 16650, 80], 2.0]]}],
        }, llm)
        vis_relays = [r for r in pipe.c2.pending_relays.values() if r.kind == "visual_contact" and not r.cancelled]
        self.assertEqual(len(vis_relays), 1)
        self.assertTrue(acou_relays[0].cancelled)

    def test_05_unconfigured_key_and_null_action_validation(self) -> None:
        """Missing API key never runs mock, forces SHADOW + UNCONFIGURED; null JSON fields never crash."""
        app = CuratorApp(mode="AUTO", dry_mock=False, allow_unauthenticated=True)
        app.llm.api_key = ""
        app.llm.sdk_client = None
        if not app.llm.is_ready:
            app.fsm.mode = "SHADOW"
        self.assertEqual(app.health_summary()["status_badge"], "UNCONFIGURED")
        parsed, _, usage = app.llm.decide("A", {})
        self.assertIn("error", usage)
        self.assertEqual(parsed["actions"][0]["kind"], "noop")

        # Verify default all-helium routing, explicit split-hat override, and per-hat official pricing
        dh = GeminiCuratorClient(dry_mock=True)
        self.assertEqual(dh.model_for_hat("A"), ("gemini-helium", "high"))
        self.assertEqual(dh.model_for_hat("B"), ("gemini-helium", "medium"))
        sh = GeminiCuratorClient(model="gemini-4-neon", thinking_level="high", hat_b_model="", dry_mock=True)
        self.assertEqual(sh.model_for_hat("A"), ("gemini-4-neon", "high"))
        self.assertEqual(sh.model_for_hat("B"), ("gemini-helium", "medium"))
        sh._record_usage({"input": 1_000_000, "cached": 0, "output": 0, "thought": 0}, model=sh.model_for_hat("A")[0])
        sh._record_usage({"input": 1_000_000, "cached": 0, "output": 0, "thought": 0}, model=sh.model_for_hat("B")[0])
        self.assertAlmostEqual(sh.est_cost_usd, 4.50, places=4)

        # Null fields must validate cleanly to False instead of raising TypeError
        ok, rsn = app.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": None, "pos": None}, 1)
        self.assertFalse(ok)
        self.assertEqual(rsn, "missing_group_id")
        ok2, rsn2 = app.fsm.validate_action("A", {"kind": "fire_signal_flare", "pos": [None, 500]}, 1)
        self.assertFalse(ok2)
        self.assertEqual(rsn2, "bad_pos")

    def test_06_assistant_approvals_and_option_b_stand_down(self) -> None:
        """Stale/over-budget approvals rejected; Option B stand-down runs in ASSISTANT & pauses on ZEUS_YIELD."""
        app = CuratorApp(mode="ASSISTANT", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        for pkt in _make_base_packets("ep_asst"):
            app.handle_ingest(pkt)

        # Create 3 pending proposals on G2/G3
        for idx, gid in enumerate((2, 3, 2), start=1):
            app.pipeline.materialize_proposals(
                "A",
                {"rationale": f"test {idx}", "actions": [{"kind": "dispatch_investigate", "group_id": gid, "pos": [7500, 16600]}]},
                10,
                app.llm,
                snap_id=1,
                t_snap=150.0,
                fsm_st="ALERT_INVESTIGATING",
                dist_intel=[],
                gt="",
            )

        # Approve prop_1 (ok) -> dispatches with pr.t = 150.0
        ok1, rsn1 = app.decide_proposal("prop_1", True, "zeus@mcore.xyz")
        self.assertTrue(ok1, rsn1)
        # Approve prop_3 on same G2 -> rejected on 180s per-group cooldown!
        ok3, rsn3 = app.decide_proposal("prop_3", True, "zeus@mcore.xyz")
        self.assertFalse(ok3)
        self.assertTrue(rsn3.startswith("group_cooldown"))

        # Advance time +105s -> still within 120s Assistant approval window (high-thinking headroom)
        app.wm.mission_time = 255.0
        app.pipeline.materialize_proposals(
            "B",
            {"rationale": "shelter", "actions": [{"kind": "civ_react_area", "center_pos": [7500, 16600], "radius": 300, "mood": "shelter_indoors"}]},
            10,
            app.llm,
            snap_id=1,
            t_snap=150.0,
            fsm_st="ALERT_INVESTIGATING",
            dist_intel=[],
            gt="",
        )
        ok_b, rsn_b = app.decide_proposal("prop_4", True, "zeus@mcore.xyz")
        self.assertTrue(ok_b, rsn_b)
        self.assertEqual(app.fsm.proposals[-1].model, "gemini-helium [mock]")

        # Advance time +200s -> prop_2 is now stale (>120s) -> rejected!
        app.wm.mission_time = 350.0
        ok2, rsn2 = app.decide_proposal("prop_2", True, "zeus@mcore.xyz")
        self.assertFalse(ok2)
        self.assertTrue(rsn2.startswith("expired_card"))

        # Option B stand-down: G1 enters combat at t=400, quiet until t=900 -> auto-dispatches in ASSISTANT
        app.handle_ingest({
            "k": "slice_b", "t": 400.0, "ep": "ep_asst", "sw": 2, "fin": True,
            "g": [{"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7141, 16428, 80], "b": "COMBAT", "srr": False, "k": [["Ozan", 3.0, True, 398.0, 5.0, [7500, 16600, 80], 2.0]]}],
        })
        # While ZEUS_YIELD active (t=900, last_zeus_edit=850), stand-down pauses!
        app.wm.last_zeus_edit_time = 850.0
        nd_yield = app.handle_ingest({
            "k": "slice_b", "t": 900.0, "ep": "ep_asst", "sw": 3, "fin": True,
            "g": [{"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7141, 16428, 80], "b": "COMBAT", "srr": False, "k": []}],
        })
        self.assertNotIn("stand_down_group", nd_yield)
        # Once ZEUS_YIELD clears (t=1000 > 850+120), Option B stand-down executes automatically in ASSISTANT!
        nd_ok = app.handle_ingest({
            "k": "slice_b", "t": 1000.0, "ep": "ep_asst", "sw": 4, "fin": True,
            "g": [{"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7141, 16428, 80], "b": "COMBAT", "srr": False, "k": []}],
        })
        self.assertIn("stand_down_group", nd_ok)

    def test_07_http_security_split_port_csrf_and_seq_ack(self) -> None:
        """UI blocks /api/ingest, Ingest blocks Cf-* and bad token, CSRF blocks text/plain, seq/ack deduplicates."""
        app = CuratorApp(mode="SHADOW", token="secret_tok_123", dry_mock=True)
        app.recorder.enabled = False
        ui_srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, role="ui"))
        ing_srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, role="ingest"))
        ui_port = ui_srv.server_address[1]
        ing_port = ing_srv.server_address[1]
        threading.Thread(target=ui_srv.serve_forever, daemon=True).start()
        threading.Thread(target=ing_srv.serve_forever, daemon=True).start()
        def _post(port: int, path: str, body: str, headers: dict[str, str]) -> tuple[int, str]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request("POST", path, body=body, headers=headers)
                resp = conn.getresponse()
                return resp.status, resp.read().decode("utf-8")
            finally:
                conn.close()

        try:
            # 1. UI port must return 404 on /api/ingest
            st, _ = _post(ui_port, "/api/ingest", "{}", {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123"})
            self.assertEqual(st, 404)

            # 2. UI port CSRF: text/plain rejected (415), cross-origin rejected (403)
            st, _ = _post(ui_port, "/api/mode", '{"mode":"AUTO"}', {"Content-Type": "text/plain"})
            self.assertEqual(st, 415)
            st, _ = _post(ui_port, "/api/mode", '{"mode":"AUTO"}', {"Content-Type": "application/json", "Origin": "https://evil.example"})
            self.assertEqual(st, 403)

            # 3. Ingest port: Cf-* header rejected (403), missing/wrong token rejected (401)
            st, _ = _post(ing_port, "/api/heartbeat", "{}", {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123", "CF-Connecting-IP": "1.2.3.4"})
            self.assertEqual(st, 403)
            st, _ = _post(ing_port, "/api/heartbeat", "{}", {"Content-Type": "application/json"})
            self.assertEqual(st, 401)

            # 4. Bidirectional seq + ack: resync command retained until X-Curator-Ack arrives
            st1, b1 = _post(ing_port, "/api/heartbeat", '{"ext":"0.3.0"}', {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123", "X-Curator-Ack": "0"})
            self.assertEqual(st1, 200)
            cmd1 = json.loads(b1.strip())
            self.assertEqual(cmd1["op"], "resync")
            cseq = cmd1["_cseq"]

            # Next heartbeat still with Ack=0 -> command re-delivered!
            st2, b2 = _post(ing_port, "/api/heartbeat", '{"ext":"0.3.0"}', {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123", "X-Curator-Ack": "0"})
            self.assertEqual(st2, 200)
            self.assertIn(f'"_cseq":{cseq}', b2)

            # Heartbeat with Ack=cseq -> command cleared!
            st3, b3 = _post(ing_port, "/api/heartbeat", '{"ext":"0.3.0"}', {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123", "X-Curator-Ack": str(cseq)})
            self.assertEqual(st3, 200)
            self.assertEqual(b3, "")

            # Duplicate seq retry does not re-ingest; skipped seq logs GAP
            pkt = json.dumps({"k": "slice_c", "t": 10.0, "fps": 48, "ai": 10})
            st4, _ = _post(ing_port, "/api/ingest", pkt, {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123", "X-Curator-Seq": "1", "X-Curator-Ack": str(cseq)})
            self.assertEqual(st4, 200)
            snap_after_1 = app.wm.snapshot_id
            st5, _ = _post(ing_port, "/api/ingest", pkt, {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123", "X-Curator-Seq": "1", "X-Curator-Ack": str(cseq)})
            self.assertEqual(st5, 200)
            self.assertEqual(app.wm.snapshot_id, snap_after_1)  # deduplicated!
            st6, _ = _post(ing_port, "/api/ingest", pkt, {"Content-Type": "application/json", "X-Curator-Token": "secret_tok_123", "X-Curator-Seq": "5", "X-Curator-Ack": str(cseq)})
            self.assertEqual(st6, 200)
            self.assertTrue(any(e["cat"] == "GAP" for e in app.event_log))
        finally:
            ui_srv.shutdown()
            ui_srv.server_close()
            ing_srv.shutdown()
            ing_srv.server_close()

    def test_08_golden_replay_digest_reproducible(self) -> None:
        """Replaying the same recording twice with --no-llm produces byte-identical decision digests."""
        rec = SIDECAR_DIR.parent / "recordings" / "20261215_023834_altis_Briarwood_II.jsonl"
        if not rec.is_file():
            self.skipTest("Sample recording not present")
        s1 = run_replay(rec, no_llm=True, seed=1337)
        s2 = run_replay(rec, no_llm=True, seed=1337)
        self.assertEqual(s1["decision_digest"], s2["decision_digest"])
        self.assertGreater(s1["raw_packets"], 0)

    def test_09_sim_lab_empirical_fixes(self) -> None:
        """Verify empirical live-sim fixes: lambs_danger_contact +600s, audio pos_error, sole-SR C2, side clustering, modpack vehicles."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=99, mode="AUTO")
        pipe.reset_for_epoch("ep_sim9", world="Altis", seed=99)

        # 1. Sole SR radio operator (G102) + nearby NONE (G101) + co-located IND_C_F MT-LB (G103) at Poliakko
        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_sim9", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "Sim9",
            "run_id": 9, "has_mco_op": True, "base_pos": [20777, 7239],
            "meta": {"epoch": "ep_sim9", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [["t1", "ASSIGNED", "Clear Poliakko", "", [10980, 13430]]],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_sim9",
            "g": [
                {"gid": 101, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [10960, 13430, 20], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 102, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [11005, 13445, 20], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
                {"gid": 103, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 2, "p": [11025, 13410, 20], "lk": False, "vc": "CUP_I_MTLB_pk_SYNDIKAT", "lrp": False, "srr": False, "vr": True, "ldr": "I_C_Soldier_Para_1_F", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_sim9", "resync": False}, llm)

        # Co-located IND_G_F + IND_C_F on same side cluster into ONE Poliakko site
        self.assertEqual(len(pipe.wm.sites), 1)
        self.assertEqual(sorted(next(iter(pipe.wm.sites.values())).gids), [101, 102, 103])
        # Even without an LR unit, sole SR operator G102 MUST be orderable!
        pipe.wm.groups[103].count = 0
        self.assertTrue(pipe.c2.can_receive_order(pipe.wm.groups[102]))

        # 2. Blind gunfire behind wall (pos_error=85.4m, seen_age=2.4s) MUST NOT count as fresh visual!
        pipe.step({
            "k": "slice_b", "t": 200.0, "ep": "ep_sim9", "sw": 1, "fin": True,
            "g": [
                {"gid": 102, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [11005, 13445, 20], "b": "AWARE", "srr": True, "lc": 0.0,
                 "k": [["Ozan", 2.1, True, 197.6, 85.4, [10920, 13445, 20], 2.4]]},
            ],
        }, llm)
        self.assertEqual(len(pipe.c2.pending_relays), 0)
        self.assertFalse(pipe.wm.groups[102].in_combat_episode)

        # 3. lambs_danger_contact = now + 600s MUST NOT extend combat or block stand_down_group!
        pipe.step({
            "k": "slice_b", "t": 300.0, "ep": "ep_sim9", "sw": 2, "fin": True,
            "g": [
                {"gid": 102, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [11005, 13445, 20], "b": "COMBAT", "srr": True, "lc": 900.0,
                 "k": [["Ozan", 4.0, True, 299.0, 0.2, [10850, 13445, 20], 1.0]]},
            ],
        }, llm)
        self.assertTrue(pipe.wm.groups[102].in_combat_episode)
        # 6 minutes later (t=660s): lambs_danger_contact is STILL 900.0 (> now!), stale ka=4.0 with seen_age=361s -> MUST stand down!
        res = pipe.step({
            "k": "slice_b", "t": 660.0, "ep": "ep_sim9", "sw": 3, "fin": True,
            "g": [
                {"gid": 102, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [11005, 13445, 20], "b": "COMBAT", "srr": True, "lc": 900.0,
                 "k": [["Ozan", 4.0, True, 299.0, 0.2, [10850, 13445, 20], 361.0]]},
            ],
        }, llm)
        self.assertEqual(len(res["stand_downs"]), 1)
        self.assertEqual(res["stand_downs"][0]["group_id"], 102)

        # 4. Unarmed vehicles MUST NOT be classified as ARMED_TECH in modpack.json!
        self.assertNotEqual(self.catalog.vehicle_category("I_G_Offroad_01_F"), "ARMED_TECH")
        self.assertNotEqual(self.catalog.vehicle_category("CUP_C_Pickup_unarmed_CIV"), "ARMED_TECH")
        self.assertEqual(self.catalog.vehicle_category("I_G_Offroad_01_armed_F"), "ARMED_TECH")
        self.assertEqual(self.catalog.vehicle_category("CUP_I_MTLB_pk_SYNDIKAT"), "ARMORED_LR")

    def test_10_lambs_shout_range_from_scan_meta(self) -> None:
        """C2 shout links and reachability follow live LAMBS combatShareRange / radioShout / radioDisabled."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=101, mode="AUTO")
        pipe.reset_for_epoch("ep_shout10", world="Altis", seed=101)

        # 1. MCo 60m LAMBS config: G201 (NONE) at 50m from G202 (SR), G203 (NONE) at 120m from G202,
        #    G204 (IND_C_F MT-LB LR) at 120m from G201 and 50m from G205 (NONE IND_G_F).
        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_shout10", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "Shout10",
            "run_id": 10, "has_mco_op": True, "base_pos": [20777, 7239],
            "lambs_radio_disabled": False, "lambs_share_range": 60, "lambs_radio_shout": 60,
            "meta": {"epoch": "ep_shout10", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_shout10",
            "g": [
                {"gid": 201, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [10000, 10000, 20], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 202, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [10050, 10000, 20], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
                {"gid": 203, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [10170, 10000, 20], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 204, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 2, "p": [10000, 10120, 20], "lk": False, "vc": "CUP_I_MTLB_pk_SYNDIKAT", "lrp": False, "srr": False, "vr": True, "ldr": "I_C_Soldier_Para_1_F", "lt": "", "wp": 1},
                {"gid": 205, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [10000, 10170, 20], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 206, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [10500, 10000, 20], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_shout10", "resync": False}, llm)

        self.assertEqual(pipe.wm.shout_range_m, 60.0)
        g201, g202, g203 = pipe.wm.groups[201], pipe.wm.groups[202], pipe.wm.groups[203]
        g204, g205, g206 = pipe.wm.groups[204], pipe.wm.groups[205], pipe.wm.groups[206]

        # Within 60m -> shout_60m works (both same-faction and allied same-side faction)
        self.assertEqual(pipe.c2.can_communicate(g201, g202), (True, "shout_60m"))
        self.assertEqual(pipe.c2.can_communicate(g205, g204), (True, "shout_60m"))
        self.assertTrue(pipe.c2.group_can_reach_command(g201))
        self.assertTrue(pipe.c2.group_can_reach_command(g205))

        # 120m (old 60-200m gap) -> blocked!
        self.assertEqual(pipe.c2.can_communicate(g203, g202), (False, "no_radio"))
        self.assertEqual(pipe.c2.can_communicate(g201, g204), (False, "diff_faction"))
        self.assertFalse(pipe.c2.group_can_reach_command(g203))

        # 2. Custom asymmetric LAMBS ranges use min(combatShareRange, radioShout)
        pipe.step({
            "k": "scan_meta", "t": 110.0, "ep": "ep_shout10", "resync": True,
            "world": "Altis", "worldSize": 30720, "base_pos": [20777, 7239],
            "lambs_radio_disabled": False, "lambs_share_range": 150, "lambs_radio_shout": 130,
            "meta": {"epoch": "ep_shout10", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [],
        }, llm)
        self.assertEqual(pipe.wm.shout_range_m, 130.0)
        self.assertEqual(pipe.c2.can_communicate(g203, g202), (True, "shout_130m"))
        self.assertTrue(pipe.c2.group_can_reach_command(g203))

        # 3. lambs_main_radioDisabled = true disables shout completely, leaving real radio links intact
        pipe.step({
            "k": "scan_meta", "t": 120.0, "ep": "ep_shout10", "resync": True,
            "world": "Altis", "worldSize": 30720, "base_pos": [20777, 7239],
            "lambs_radio_disabled": True, "lambs_share_range": 60, "lambs_radio_shout": 60,
            "meta": {"epoch": "ep_shout10", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [],
        }, llm)
        self.assertEqual(pipe.wm.shout_range_m, 0.0)
        self.assertEqual(pipe.c2.can_communicate(g201, g202), (False, "no_radio"))
        self.assertEqual(pipe.c2.can_communicate(g205, g204), (False, "diff_faction"))
        self.assertFalse(pipe.c2.group_can_reach_command(g201))
        ok_sr, mode_sr = pipe.c2.can_communicate(g202, g206)
        self.assertTrue(ok_sr)
        self.assertTrue(mode_sr.startswith("SR"))

    def test_11_briarwood1_postop_tuning(self) -> None:
        """Verify Hat B per-area cooldown + civ_killed bypass, NONE-radio believed_orderable, FIRE_SUPPORT split, Zeus filter."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=111, mode="AUTO")
        pipe.reset_for_epoch("ep_bw1", world="Altis", seed=111)

        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_bw1", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "BW1",
            "run_id": 11, "has_mco_op": True, "base_pos": [20793, 7249],
            "lambs_radio_disabled": False, "lambs_share_range": 60, "lambs_radio_shout": 60,
            "meta": {"epoch": "ep_bw1", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_bw1",
            "g": [
                # G301: SR squad; G302: NONE walking patrol 40m away; G303: FIRE_SUPPORT static HMG; G304: CIV
                {"gid": 301, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [8620, 18260, 180], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
                {"gid": 302, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [8655, 18275, 180], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "taskPatrol", "wp": 4},
                {"gid": 303, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 1, "p": [8630, 18265, 180], "lk": False, "vc": "I_G_HMG_02_high_F", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 304, "sd": "CIV", "fac": "CIV_F", "fcoef": 1.0, "n": 1, "p": [8640, 18250, 180], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "C_man_1", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_bw1", "resync": False}, llm)
        pipe.step({
            "k": "slice_a", "t": 120.0, "ep": "ep_bw1",
            "p": [{"uid": "p1", "n": "Ozan", "p": [9200, 18250, 180], "a": True}],
            "spec": [], "fobs": [], "rps": [],
        }, llm)

        # 1. Hat A sections: G301 orderable, G302 (NONE) NOT orderable despite 40m proximity, G303 in fire_support not available_groups
        sec = pipe.picture.to_hat_a_sections(120.0)
        avail = {g["gid"]: g for g in sec["available_groups"]}
        fs = {g["gid"]: g for g in sec["fire_support"]}
        self.assertTrue(avail[301]["orderable"])
        self.assertFalse(avail[302]["orderable"])
        self.assertNotIn(303, avail)
        self.assertIn(303, fs)

        # 2. Hat B per-area cooldown: shot wakes once -> civ_react_area recorded -> repeat shot at +40s suppressed -> civ_killed bypasses!
        r1 = pipe.step({
            "k": "events", "t": 200.0, "ep": "ep_bw1",
            "ev": [{"t": 200.0, "e": "shot", "d": {"player": True, "sup": False, "heavy": False, "pos": [8650, 18240, 180]}}],
        }, llm)
        self.assertTrue(r1["wake_b"])
        pipe.fsm.last_hat_b_call = 200.0
        pipe.materialize_proposals(
            "B",
            {"rationale": "shelter", "actions": [{"kind": "civ_react_area", "center_pos": [8640, 18250], "radius": 300, "mood": "shelter_indoors"}]},
            10, llm, snap_id=1, t_snap=200.0, fsm_st="LIVING_WORLD", dist_intel=[], gt="",
        )
        r2 = pipe.step({
            "k": "events", "t": 240.0, "ep": "ep_bw1",
            "ev": [{"t": 240.0, "e": "shot", "d": {"player": True, "sup": False, "heavy": False, "pos": [8660, 18260, 180]}}],
        }, llm)
        self.assertFalse(r2["wake_b"])
        # civ_killed immediately bypasses shelter_indoors cooldown!
        pipe.fsm.last_hat_a_call = 265.0
        r3 = pipe.step({
            "k": "events", "t": 270.0, "ep": "ep_bw1",
            "ev": [{"t": 270.0, "e": "civ_killed", "d": {"pos": [8645, 18255, 180], "k_player": True}}],
        }, llm)
        self.assertTrue(r3["wake_b"])
        pipe.fsm.last_hat_b_call = 270.0
        pipe.materialize_proposals(
            "B",
            {"rationale": "flee", "actions": [{"kind": "civ_react_area", "center_pos": [8645, 18255], "radius": 400, "mood": "flee_away"}]},
            10, llm, snap_id=2, t_snap=270.0, fsm_st="LIVING_WORLD", dist_intel=[], gt="",
        )
        # Second civ_killed 30s later in same zone does NOT double-fire flee_away
        r4 = pipe.step({
            "k": "events", "t": 300.0, "ep": "ep_bw1",
            "ev": [{"t": 300.0, "e": "civ_killed", "d": {"pos": [8645, 18255, 180], "k_player": True}}],
        }, llm)
        self.assertFalse(r4["wake_b"])
        # After 240s cooldown expires (t=520), shots wake Hat B again
        pipe.fsm.last_hat_a_call = 515.0
        r5 = pipe.step({
            "k": "events", "t": 520.0, "ep": "ep_bw1",
            "ev": [{"t": 520.0, "e": "shot", "d": {"player": True, "sup": False, "heavy": False, "pos": [8650, 18240, 180]}}],
        }, llm)
        self.assertTrue(r5["wake_b"])

        # 3. ZEUS_YIELD filter: base/logistics edits do NOT yield; combat/civ edits DO yield
        pipe.wm.last_zeus_edit_time = -999.0
        pipe.step({
            "k": "events", "t": 600.0, "ep": "ep_bw1",
            "ev": [
                {"t": 600.0, "e": "zeus_edit", "d": {"act": "object_placed", "cls": "zen_modules_moduleTeleportPlayers", "pos": [11618, 11918, 23], "gid": -1}},
                {"t": 601.0, "e": "zeus_edit", "d": {"act": "object_placed", "cls": "zen_modules_moduleHeal", "pos": [20796, 7264, 30], "gid": -1}},
                {"t": 602.0, "e": "zeus_edit", "d": {"act": "object_placed", "cls": "MCo_Heli_Transport_01_DAP_F", "pos": [11579, 11908, 23], "gid": -1}},
                {"t": 603.0, "e": "zeus_edit", "d": {"act": "object_edited", "cls": "B_Truck_01_ammo_F", "pos": [11600, 11920, 23], "gid": -1}},
            ],
        }, llm)
        self.assertEqual(len(pipe.wm.zeus_actions), 4)
        self.assertFalse(pipe.fsm.is_zeus_yielding())

        pipe.step({
            "k": "events", "t": 610.0, "ep": "ep_bw1",
            "ev": [{"t": 610.0, "e": "zeus_edit", "d": {"act": "waypoint_placed", "cls": "", "pos": [8600, 18200, 0], "gid": 304}}],
        }, llm)
        self.assertTrue(pipe.fsm.is_zeus_yielding())

    def test_12_briarwood1_doctrine_and_combat_guards(self) -> None:
        """Verify knowsAbout >= 1.5 visual relay, combat probe block, sector leash, and downed aircraft blast label."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=121, mode="AUTO")
        pipe.reset_for_epoch("ep_bw1_d", world="Altis", seed=121)

        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_bw1_d", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "BW1D",
            "run_id": 12, "has_mco_op": True, "base_pos": [20793, 7249],
            "lambs_radio_disabled": False, "lambs_share_range": 60, "lambs_radio_shout": 60,
            "meta": {"epoch": "ep_bw1_d", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_bw1_d",
            "g": [
                # G401: LOW armed technical at Krya Nera; G402: LOW infantry SR at Galati; G403: LOW armed Offroad near Thronos
                {"gid": 401, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 3, "p": [10045, 21957, 44], "lk": False, "vc": "I_C_Offroad_02_LMG_F", "lrp": False, "srr": False, "vr": True, "ldr": "I_C_Soldier_Bandit_1_F", "lt": "", "wp": 1},
                {"gid": 402, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 5, "p": [10238, 19064, 127], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
                {"gid": 403, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 3, "p": [5768, 22174, 190], "lk": False, "vc": "I_G_Offroad_01_armed_F", "lrp": False, "srr": True, "vr": True, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_bw1_d", "resync": False}, llm)

        # 1. Sector leash: Krya Nera tech -> Syrta (3.9km) blocked; Galati inf -> Syrta (1.8km) allowed!
        ok_far, rsn_far = pipe.fsm.validate_action("A", {"kind": "dispatch_investigate", "group_id": 401, "pos": [8640, 18277]}, 1)
        self.assertFalse(ok_far)
        self.assertTrue(rsn_far.startswith("sector_leash_exceeded"))
        ok_near, _ = pipe.fsm.validate_action("A", {"kind": "dispatch_investigate", "group_id": 402, "pos": [8640, 18277]}, 1)
        self.assertTrue(ok_near)

        # 2. G403 spots player at knowsAbout=1.86 (COMBAT / Holding!) -> starts visual relay AND blocks dispatch_investigate!
        pipe.step({
            "k": "slice_b", "t": 200.0, "ep": "ep_bw1_d", "sw": 1, "fin": True,
            "g": [
                {"gid": 403, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [5768, 22174, 190], "b": "COMBAT", "srr": True, "vr": True, "vc": "I_G_Offroad_01_armed_F", "lt": "Holding!",
                 "k": [["Oktay S", 1.86, True, 195.0, 0.1, [5583, 21817, 284], 5.0]]},
            ],
        }, llm)
        vis_relays = [r for r in pipe.c2.pending_relays.values() if r.from_gid == 403 and r.kind == "visual_contact"]
        self.assertEqual(len(vis_relays), 1)
        ok_cbt, rsn_cbt = pipe.fsm.validate_action("A", {"kind": "dispatch_investigate", "group_id": 403, "pos": [5858, 21593]}, 2)
        self.assertFalse(ok_cbt)
        self.assertEqual(rsn_cbt, "group_already_in_combat")

        # 3. Downed BLUFOR heli blast visually seen by G403 reports aircraft crash context!
        pipe.step({
            "k": "events", "t": 300.0, "ep": "ep_bw1_d",
            "ev": [{"t": 300.0, "e": "blast", "d": {"id": "blast_heli1", "cls": "MCo_Heli_Transport_01_DAP_F", "pos": [5094, 22142, 531], "k_player": False, "k_side": "GUER"}}],
        }, llm)
        pipe.step({
            "k": "los_result", "t": 301.0, "ep": "ep_bw1_d",
            "req_id": "blast_heli1", "kind": "blast", "r": [[403, True]],
        }, llm)
        res = pipe.step({"k": "slice_c", "t": 420.0, "ep": "ep_bw1_d", "fps": 50, "ai": 12}, llm)
        crash_intel = [it for it in res["new_intel"] if it.kind == "blast"]
        self.assertEqual(len(crash_intel), 1)
        self.assertIn("Downed aircraft/helicopter crash", crash_intel[0].distorted_text)

    def test_13_spatial_context_and_cross_system_parity(self) -> None:
        """Verify fire_support in Hat A payload, Atlas road/intel geometry, Two-Way C2 alignment, rollbacks, and Zeus metrics."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=131, mode="AUTO")
        pipe.reset_for_epoch("ep_par13", world="Altis", seed=131)

        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_par13", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "Par13",
            "run_id": 13, "has_mco_op": True, "base_pos": [20793, 7249],
            "lambs_radio_disabled": False, "lambs_share_range": 60, "lambs_radio_shout": 60,
            "meta": {"epoch": "ep_par13", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [["t1", "ASSIGNED", "Clear Syrta", "Detailed task brief", [8620, 18260]]],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_par13",
            "g": [
                # G501: LR squad at Syrta (NVG=False); G502: NONE patrol 35m away; G503: LR mortar at Galati; G504: LR squad at Galati
                {"gid": 501, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 6, "p": [8620, 18260, 180], "lk": False, "vc": "", "lrp": True, "srr": True, "vr": False, "nvg": False, "ldr": "I_G_Soldier_SL_F", "rnk": "SERGEANT", "lt": "", "wp": 1},
                {"gid": 502, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [8650, 18275, 180], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "nvg": False, "ldr": "I_G_Soldier_F", "lt": "taskPatrol", "wp": 4},
                {"gid": 503, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 2, "p": [10238, 19064, 127], "lk": False, "vc": "I_G_Mortar_01_F", "lrp": True, "srr": True, "vr": False, "nvg": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 504, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 5, "p": [10250, 19080, 127], "lk": False, "vc": "", "lrp": True, "srr": True, "vr": False, "nvg": True, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_par13", "resync": False}, llm)

        # 1. Two-Way C2 parity: NONE-radio G502 35m from G501 can shout outbound, CANNOT be directly radio-ordered!
        self.assertTrue(pipe.c2.group_can_reach_command(pipe.wm.groups[502]))
        self.assertFalse(pipe.c2.can_receive_order(pipe.wm.groups[502]))
        self.assertTrue(pipe.c2.can_receive_order(pipe.wm.groups[501]))

        # 2. slice_c preserves task description, and Hat A payload includes fire_support + road/neighbors + NVG at night!
        pipe.step({"k": "slice_c", "t": 120.0, "ep": "ep_par13", "fps": 50, "ai": 17, "sun": 0.2, "tasks": [["t1", "ASSIGNED", "Clear Syrta", [8620, 18260]]]}, llm)
        self.assertEqual(pipe.wm.tasks[0]["desc"], "Detailed task brief")

        # Deliver visual intel from G501 so to_intel populates
        pipe.step({
            "k": "slice_b", "t": 140.0, "ep": "ep_par13", "sw": 1, "fin": True,
            "g": [{"gid": 501, "sd": "GUER", "fac": "IND_G_F", "n": 6, "p": [8620, 18260, 180], "b": "COMBAT", "srr": True, "k": [["Ozan", 3.5, True, 138.0, 3.0, [8800, 18300, 180], 2.0]]}],
        }, llm)
        res_deliv = pipe.step({"k": "slice_c", "t": 250.0, "ep": "ep_par13", "fps": 50, "ai": 17, "sun": 0.2}, llm)
        self.assertGreaterEqual(len(res_deliv["new_intel"]), 1)
        intel_id = res_deliv["new_intel"][0].intel_id

        payload = pipe.build_hat_a_payload(llm)
        self.assertIn("fire_support", payload)
        self.assertEqual([f["gid"] for f in payload["fire_support"]], [503])
        sites_by_id = {s["site_id"]: s for s in payload["sites"]}
        self.assertTrue(any("road" in s and "neighbors" in s for s in sites_by_id.values()))
        g504_view = next(g for g in payload["available_groups"] if g["gid"] == 504)
        self.assertTrue(g504_view["nvg"])
        self.assertIn("to_intel", g504_view)
        self.assertIn("road_m", g504_view["to_intel"])

        # 3. relay_radio_intel clamps delay_s to [3, 15], dispatch_investigate normalizes mode, modulate_mortar validates group_id
        rel_act = {"kind": "relay_radio_intel", "from_group": 501, "to_group": 504, "intel_id": intel_id, "delay_s": 85}
        ok_r, _ = pipe.fsm.validate_action("A", rel_act, 2)
        self.assertTrue(ok_r)
        self.assertEqual(rel_act["delay_s"], 15.0)

        inv_act = {"kind": "dispatch_investigate", "group_id": 504, "pos": [8800, 18300], "mode": "scout_pair"}
        ok_i, _ = pipe.fsm.validate_action("A", inv_act, 2)
        self.assertTrue(ok_i)
        self.assertEqual(inv_act["mode"], "scout_pair")

        ok_m_bad, rsn_m_bad = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "group_id": 504, "action": "illum", "pos": [8800, 18300]}, 2)
        self.assertFalse(ok_m_bad)
        self.assertIn("invalid_mortar_group", rsn_m_bad)
        ok_m_good, _ = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "group_id": 503, "action": "illum", "pos": [8800, 18300]}, 2)
        self.assertTrue(ok_m_good)

        # 4. Curator-origin scout_split & ambient_spawn MUST NOT inflate scripted_qrf_waves_seen!
        qrf_before = pipe.wm.scripted_qrf_waves_seen
        pipe.step({
            "k": "slice_b", "t": 260.0, "ep": "ep_par13", "sw": 2, "fin": True,
            "g": [{"gid": 505, "sd": "GUER", "fac": "IND_G_F", "n": 2, "p": [9500, 18600, 140], "b": "AWARE", "srr": False, "orig": "scout_split", "k": []}],
        }, llm)
        self.assertEqual(pipe.wm.scripted_qrf_waves_seen, qrf_before)
        self.assertNotEqual(pipe.wm.groups[505].role, "SCRIPTED_QRF")

        # 5. zeus_touched_gids expires after 900s, and score_zeus_agreement ignores base admin edits!
        pipe.step({
            "k": "events", "t": 270.0, "ep": "ep_par13",
            "ev": [
                {"t": 270.0, "e": "zeus_edit", "d": {"act": "object_placed", "cls": "zen_modules_moduleTeleportPlayers", "pos": [20790, 7250, 30], "gid": -1}},
                {"t": 271.0, "e": "ace_captive", "d": {"gid": 502, "state": True, "pos": [8650, 18275, 180]}},
            ],
        }, llm)
        self.assertEqual(pipe.fsm.score_zeus_agreement()["zeus_only_misses"], 0)
        self.assertTrue(any(e["cat"] == "ACE" and "handcuffed" in e["text"] for e in pipe.event_log))
        pipe.wm.zeus_touched_gids[501] = 270.0
        pipe.wm.groups[501].in_combat_episode = True
        pipe.wm.groups[501].last_combat_activity = 200.0
        pipe.wm.groups[501].perceptions = []
        pipe.wm.mission_time = 700.0
        self.assertEqual(pipe.wm.collect_due_stand_downs(), [])  # still within 900s window
        pipe.wm.mission_time = 1300.0
        self.assertEqual(len(pipe.wm.collect_due_stand_downs()), 1)  # expired -> allowed to stand down

    def test_14_rollback_atlas_guard_and_replay_frames(self) -> None:
        """Verify SQF rejection rolls back CommanderPicture & ambient budget, /api/atlas rejects uncached worlds, and replay builds map frames."""
        app = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        for pkt in _make_base_packets("ep_rb14"):
            app.handle_ingest(pkt)

        # 1. Dispatch maneuver on G2 -> believed_pos stays intact, ordered_pos set, then SQF rejects -> full rollback!
        orig_pos = list(app.picture.groups[2].believed_pos)
        aid = app._dispatch_action_locked({"kind": "dispatch_investigate", "group_id": 2, "pos": [7300, 16500], "mode": "cautious_probe"}, 1, 150.0)
        self.assertEqual(app.picture.groups[2].believed_pos, orig_pos)
        self.assertEqual(app.picture.groups[2].ordered_pos, [7300, 16500])
        app.handle_ingest({"k": "action_audit", "t": 152.0, "ep": "ep_rb14", "action_id": aid, "kind": "dispatch_investigate", "ok": False, "reason": "already_in_combat"})
        self.assertIsNone(app.picture.groups[2].ordered_pos)
        self.assertLess(app.picture.groups[2].last_order_time, 0.0)

        # Ambient spawn rollback
        amb_aid = app._dispatch_action_locked({"kind": "spawn_ambient_world", "spawn_kind": "enemy_scout_pair", "from_pos": [9000, 14000], "to_pos": [10000, 14000]}, 1, 155.0)
        self.assertEqual(app.wm.ambient_spawns_used, 1)
        app.handle_ingest({"k": "action_audit", "t": 156.0, "ep": "ep_rb14", "action_id": amb_aid, "kind": "spawn_ambient_world", "ok": False, "reason": "spawn_in_player_los"})
        self.assertEqual(app.wm.ambient_spawns_used, 0)

        # 2. /api/atlas MUST return 404 on uncached world (never serve Altis under Tanoa!)
        app._tile_meta_url = ""
        ui_srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, role="ui"))
        ui_port = ui_srv.server_address[1]
        threading.Thread(target=ui_srv.serve_forever, daemon=True).start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", ui_port, timeout=3)
            conn.request("GET", "/api/atlas?world=Tanoa")
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 404)

            conn.request("GET", "/api/atlas?world=Altis", headers={"Accept-Encoding": "gzip, zstd"})
            resp = conn.getresponse()
            zst_body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("Content-Encoding"), "zstd")
            self.assertEqual(json.loads(zstd.decompress(zst_body))["world"], "Altis")

            conn.request("GET", "/api/atlas?world=Altis", headers={"Accept-Encoding": "gzip"})
            resp = conn.getresponse()
            gz_body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("Content-Encoding"), "gzip")
            self.assertEqual(json.loads(gzip.decompress(gz_body))["world"], "Altis")
            conn.close()
        finally:
            ui_srv.shutdown()
            ui_srv.server_close()

        # 3. build_replay_frames reconstructs actual player/group positions
        rec = SIDECAR_DIR.parent / "recordings" / "20261215_023834_altis_Briarwood_II.jsonl"
        if rec.is_file():
            from server import build_replay_frames
            rep = build_replay_frames(rec, self.catalog)
            self.assertGreater(len(rep["frames"]), 0)
            self.assertTrue(any(len(f["groups"]) > 0 for f in rep["frames"]))

    def test_15_atlas_v2_traits_readiness_and_threat_class(self) -> None:
        """Verify observed player vehicle class, group readiness (AT/vmob/vgun/mortar ammo), vehicle_traits, landmarks, slope/crest, and wm.assets."""
        cat = copy.deepcopy(self.catalog)
        cat.vehicle_traits["I_G_Mortar_01_F"] = {"mortar_range": [120, 3800]}
        cat.vehicle_traits["I_G_Offroad_01_armed_F"] = {"aa": True, "ti": True, "seats": 2}
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(cat, seed=151, mode="AUTO")
        pipe.reset_for_epoch("ep_v2_15", world="Altis", seed=151)

        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_v2_15", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "V2Test",
            "run_id": 15, "has_mco_op": True, "base_pos": [20793, 7249],
            "meta": {"epoch": "ep_v2_15", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [],
        }, llm)
        # Inject synthetic schema-2 landmarks onto loaded Altis atlas (restore via addCleanup to keep cache clean)
        assert pipe.wm.atlas is not None
        orig_landmarks = pipe.wm.atlas.landmarks
        self.addCleanup(setattr, pipe.wm.atlas, "landmarks", orig_landmarks)
        pipe.wm.atlas.landmarks = [["watchtower", 8660, 18350, 195], ["radio_tower", 8720, 18240, 190]]
        pipe.step({
            "k": "scan_assets", "t": 100.5, "ep": "ep_v2_15",
            "a": [
                ["I_G_Offroad_01_F", [8635, 18270, 180], 0, 0, 0.0],
                ["B_Truck_01_ammo_F", [8630, 18265, 180], 0, 0, 0.0],  # WEST asset excluded
            ],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_v2_15",
            "g": [
                {"gid": 601, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [8620, 18260, 180], "lk": False, "vc": "", "lrp": True, "srr": True, "vr": False, "at": True, "vmob": True, "vgun": True, "ma": -1, "ldr": "I_G_Soldier_SL_F", "rnk": "SERGEANT", "lt": "", "wp": 1},
                {"gid": 602, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 2, "p": [8640, 18280, 180], "lk": False, "vc": "I_G_Offroad_01_armed_F", "lrp": True, "srr": True, "vr": True, "at": False, "vmob": False, "vgun": True, "ma": -1, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 603, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 2, "p": [8680, 18290, 180], "lk": False, "vc": "I_G_Mortar_01_F", "lrp": True, "srr": True, "vr": False, "at": False, "vmob": True, "vgun": True, "ma": 8, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_v2_15", "resync": False}, llm)

        # 1. Observed player helicopter in targetKnowledge flows into C2 visual report text
        pipe.step({
            "k": "slice_b", "t": 140.0, "ep": "ep_v2_15", "sw": 1, "fin": True,
            "g": [
                {"gid": 601, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [8620, 18260, 180], "b": "COMBAT", "lrp": True, "srr": True, "at": True,
                 "k": [["Ozan", 3.6, True, 138.0, 4.0, [9400, 18600, 260], 2.0, "MCo_Heli_Transport_01_DAP_F"]]},
            ],
        }, llm)
        res = pipe.step({"k": "slice_c", "t": 250.0, "ep": "ep_v2_15", "fps": 50, "ai": 8}, llm)
        self.assertGreaterEqual(len(res["new_intel"]), 1)
        self.assertIn("helicopter/aircraft", res["new_intel"][0].distorted_text)

        # 2. Hat A payload surfaces landmarks, high_ground, assets, AT, veh_immobile, veh_traits, and mortar ammo/in_range
        pl = pipe.build_hat_a_payload(llm)
        site = pl["sites"][0]
        self.assertTrue(any("watchtower" in lm for lm in site.get("landmarks", [])))
        self.assertIn("high_ground", site)
        self.assertEqual(site.get("assets"), ["1x empty TRANSPORT"])
        g601 = next(g for g in pl["available_groups"] if g["gid"] == 601)
        g602 = next(g for g in pl["available_groups"] if g["gid"] == 602)
        g603 = next(f for f in pl["fire_support"] if f["gid"] == 603)
        self.assertTrue(g601.get("at"))
        self.assertTrue(g602.get("veh_immobile"))
        self.assertEqual(g602.get("veh_traits"), ["AA", "TI", "seats:2"])
        self.assertEqual(g603.get("ammo"), 8)
        self.assertEqual(g603.get("mortar_range"), [120, 3800])
        self.assertTrue(g603.get("in_range"))

        # 3. Guardrails: immobilized vehicle crew blocked; mortar range & ammo enforced!
        ok_imm, rsn_imm = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 602, "order": "patrol_shift", "pos": [9200, 18500]}, 2)
        self.assertFalse(ok_imm)
        self.assertEqual(rsn_imm, "vehicle_immobilized")

        ok_far, rsn_far = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "group_id": 603, "action": "suppress", "pos": [15000, 18290]}, 2)
        self.assertFalse(ok_far)
        self.assertTrue(rsn_far.startswith("mortar_out_of_range"))

        pipe.wm.groups[603].mortar_ammo = 0
        ok_dry, rsn_dry = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "group_id": 603, "action": "suppress", "pos": [9400, 18600]}, 2)
        self.assertFalse(ok_dry)
        self.assertEqual(rsn_dry, "mortar_out_of_ammo")

    def test_16_aar_telemetry_and_immediate_r2_upload(self) -> None:
        """Verify slice_a grp/dir/vid parsing and immediate zstd R2 upload on recording close."""
        import tempfile
        from unittest import mock

        import recorder

        pipe = CuratorPipeline(self.catalog, mode="SHADOW", seed=16)
        llm = GeminiCuratorClient(dry_mock=True)
        pipe.step({
            "k": "slice_a", "t": 20.0, "ep": "ep_aar_16",
            "p": [{"uid": "u1", "n": "Ozan", "grp": "Alpha 1-1", "dir": 135, "p": [8600, 18200, 180], "a": True, "vh": "MCo_Heli_Transport_01_DAP_F", "vid": "2:42"}],
        }, llm)
        pl = pipe.wm.players["u1"]
        self.assertEqual(pl.group_id, "Alpha 1-1")
        self.assertEqual(pl.direction, 135)
        self.assertEqual(pl.veh_id, "2:42")

        uploaded: list[tuple[str, bytes, str]] = []

        def fake_put(**kwargs: object) -> None:
            body = kwargs["body"]
            assert isinstance(body, (bytes, bytearray))
            uploaded.append((str(kwargs["key"]), bytes(body), str(kwargs.get("content_type", ""))))

        with tempfile.TemporaryDirectory() as td:
            cfg: recorder.R2Config = {
                "endpoint": "https://acct.r2.cloudflarestorage.com",
                "bucket": "mts2",
                "access_key": "ak",
                "secret_key": "sk",
                "prefix": "curator-recordings",
                "min_bytes": 256,
            }
            with mock.patch.object(recorder, "_sigv4_put", side_effect=fake_put):
                rec = recorder.OpRecorder(out_dir=Path(td), enabled=True, r2_cfg=cfg, auto_upload=True)
                p1 = rec.start_new("Altis", "Op_One", epoch="ep1", seed=1)
                assert p1 is not None
                for i in range(10):
                    rec.write("raw_packet", float(i), {"k": "slice_a", "t": i, "pad": "x" * 40})
                # Rotating to Op_Two closes Op_One and immediately uploads Op_One.jsonl.zst!
                p2 = rec.start_new("Altis", "Op_Two", epoch="ep2", seed=2)
                assert p2 is not None
                # Leave Op_Two tiny (< 256 bytes) -> should NOT upload stub!
                rec.close(wait_upload=True)

            self.assertEqual(len(uploaded), 1)
            self.assertTrue(uploaded[0][0].startswith("curator-recordings/"))
            self.assertTrue(uploaded[0][0].endswith("_altis_Op_One.jsonl.zst"))
            self.assertEqual(uploaded[0][2], "application/zstd")
            self.assertIn("Op_One", zstd.decompress(uploaded[0][1]).decode("utf-8"))
            self.assertTrue(Path(str(p1) + ".uploaded").is_file())
            self.assertFalse(Path(str(p2) + ".uploaded").is_file())

    def test_17_tactical_gfx_telemetry_markers_units_ordnance(self) -> None:
        """Verify fireteam tm, zoomed enemy units/dir, timed markers, and special ordnance events."""
        pipe = CuratorPipeline(self.catalog, mode="SHADOW", seed=17)
        llm = GeminiCuratorClient(dry_mock=True)
        pipe.step({
            "k": "scan_meta", "t": 10.0, "ep": "ep_gfx_17", "world": "Altis", "worldSize": 30720,
            "markers": [{"id": "m_perm", "sh": "ELLIPSE", "tp": "", "br": "Border", "col": [0.9, 0.5, 0.1, 1], "txt": "NAI 1", "pos": [8600, 18200], "sz": [200, 200], "dir": 0, "al": 1, "perm": True}],
        }, llm)
        pipe.step({
            "k": "slice_a", "t": 20.0, "ep": "ep_gfx_17",
            "p": [{"uid": "u1", "n": "Ozan", "tm": "RED", "dir": 120, "p": [8600, 18200, 180], "a": True, "vh": "", "vid": ""}],
        }, llm)
        pipe.step({
            "k": "slice_b", "t": 22.0, "ep": "ep_gfx_17", "fin": True,
            "g": [{"gid": 701, "sd": "GUER", "fac": "IND_G_F", "n": 2, "p": [8800, 18300, 185], "dir": 270, "u": [[8800, 18300, 270, 0, "L"], [8812, 18308, 255, 0, "A"]], "b": "AWARE"}],
        }, llm)
        pipe.step({
            "k": "events", "t": 25.0, "ep": "ep_gfx_17",
            "ev": [
                {"e": "marker_set", "t": 24.0, "d": {"id": "m_sl1", "sh": "ICON", "tp": "mil_ambush", "col": [0.9, 0.1, 0.1, 1], "txt": "MG", "pos": [8750, 18260], "sz": [1, 1], "dir": 45, "al": 1, "by": "Ozan", "ch": 1, "perm": False}},
                {"e": "marker_set", "t": 24.5, "d": {"id": "m_sl1", "sh": "ICON", "tp": "mil_ambush", "col": [0.9, 0.1, 0.1, 1], "txt": "MG NEST", "pos": [8760, 18265], "sz": [1, 1], "dir": 90, "al": 1, "by": "", "ch": -1, "perm": False}},
                {"e": "ordnance", "t": 25.0, "d": {"k": "smoke", "col": "green", "cls": "SmokeShellGreen", "side": "WEST", "player": True, "by": "Ozan", "dir": 120, "pos": [8620, 18210, 180]}},
            ],
        }, llm)
        snap = pipe.ui_snapshot(health={})
        self.assertEqual(snap["players"][0]["team"], "RED")
        self.assertEqual(snap["groups"][0]["dir"], 270)
        self.assertEqual(len(snap["groups"][0]["units"]), 2)
        m_sl1 = next(m for m in snap["markers"] if isinstance(m, dict) and m["id"] == "m_sl1")
        self.assertEqual(m_sl1["txt"], "MG NEST")
        self.assertEqual(m_sl1["by"], "Ozan")
        self.assertEqual(len(snap["ordnance"]), 1)
        self.assertEqual(snap["ordnance"][0]["col"], "green")

        # Deleting m_sl1 removes it while permanent m_perm remains
        pipe.step({"k": "events", "t": 30.0, "ep": "ep_gfx_17", "ev": [{"e": "marker_del", "t": 30.0, "d": {"id": "m_sl1"}}]}, llm)
        ids = [m["id"] for m in pipe.wm.markers if isinstance(m, dict)]
        self.assertEqual(ids, ["m_perm"])

    def test_18_capture_tiles_helpers(self) -> None:
        tools_dir = str(SIDECAR_DIR.parent / "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import capture_tiles

        # Auto zoom targets ~0.35-0.5 m/px across standard Arma 3 terrains
        self.assertEqual(capture_tiles.auto_max_zoom(8192), 6)    # Stratis
        self.assertEqual(capture_tiles.auto_max_zoom(12800), 7)   # Malden / Livonia / Takistan
        self.assertEqual(capture_tiles.auto_max_zoom(15360), 7)   # Tanoa / Chernarus
        self.assertEqual(capture_tiles.auto_max_zoom(30720), 8)   # Altis

        # ElevationMask detects land vs open ocean and handles landlocked maps gracefully
        island_mask = capture_tiles.ElevationMask(1000, 11, 11, 100, [-50] * 121)
        island_mask.elev[5 * 11 + 5] = 25
        self.assertTrue(island_mask.has_land_or_coast(450, 450, 550, 550, pad=50))
        self.assertFalse(island_mask.has_land_or_coast(0, 0, 100, 100, pad=50))
        self.assertIsNotNone(island_mask.deep_sea_point())

        landlocked = capture_tiles.ElevationMask(1000, 11, 11, 100, [120] * 121)
        self.assertTrue(landlocked.has_land_or_coast(0, 0, 100, 100, pad=0))
        self.assertIsNone(landlocked.deep_sea_point())

        merged = capture_tiles.merge_meta(
            {"layers": ["sat"], "layerExts": {"sat": "jpg"}, "maxZoom": 5},
            {
                "world": "tanoa",
                "worldSize": 15360,
                "worldSpan": 15360.0,
                "tileSize": 256,
                "maxZoom": 6,
                "ext": "webp",
                "oceanColor": "#94a8c4",
                "nativeGridZooms": {"6": 100},
            },
            "tanoa",
            "topo",
        )
        self.assertEqual(merged["layers"], ["sat", "topo"])
        self.assertEqual(merged["maxZoom"], 6)
        self.assertEqual(merged["layerExts"], {"sat": "jpg", "topo": "webp"})

    def test_19_sidecar_restart_cseq_recording_assistant_and_sse(self) -> None:
        """Verify sidecar-restart _cseq fast-forward, first-packet epoch adoption, Assistant replay audit link, PAUSED guard, and SSE drop-oldest."""
        import queue as q_mod
        import tempfile

        from server import build_replay_frames

        with tempfile.TemporaryDirectory() as td:
            app = CuratorApp(mode="ASSISTANT", dry_mock=True, allow_unauthenticated=True)
            app.recorder.out_dir = Path(td)
            app.recorder.auto_upload = False

            # 1. Sidecar restart: extension sends high X-Curator-Ack: 500 -> resync MUST get _cseq > 500 and NOT be popped!
            nd = app.handle_heartbeat({"ext": "0.3.0"}, ack_cseq=500)
            cmds = [json.loads(ln) for ln in nd.strip().splitlines() if ln.strip()]
            self.assertEqual(len(cmds), 1)
            self.assertEqual(cmds[0]["op"], "resync")
            self.assertGreater(cmds[0]["_cseq"], 500)
            resync_seq = cmds[0]["_cseq"]
            # Still retained until extension acks resync_seq
            nd_retry = app.handle_heartbeat({"ext": "0.3.0"}, ack_cseq=500)
            self.assertIn(f'"_cseq":{resync_seq}', nd_retry)
            self.assertEqual(app.handle_heartbeat({"ext": "0.3.0"}, ack_cseq=resync_seq), "")

            # 2. First buffered slice_a (players OUTSIDE base) adopts epoch, holds awaiting_resync, and resync infers ACTIVE_CONTACT
            app.handle_ingest({"k": "slice_a", "t": 200.0, "ep": "ep_restart_19", "p": [{"uid": "p1", "n": "Ozan", "p": [12000, 14000, 40], "a": True}]}, ext_seq=50, ack_cseq=resync_seq)
            self.assertEqual(app.wm.epoch, "ep_restart_19")
            self.assertEqual(app.recorder.epoch, "ep_restart_19")
            self.assertTrue(app.fsm.awaiting_resync)
            rec_path = app.recorder.path
            assert rec_path is not None
            app.handle_ingest({
                "k": "scan_meta", "t": 201.0, "ep": "ep_restart_19", "resync": True,
                "world": "Altis", "worldSize": 30720, "mission": "M", "opName": "RestartOp",
                "has_mco_op": True, "base_pos": [14000, 16000],
                "meta": {"epoch": "ep_restart_19", "opStartTime": 100.0, "roster": {}},
            }, ext_seq=51, ack_cseq=resync_seq)
            self.assertTrue(app.fsm.awaiting_resync)
            app.handle_ingest({
                "k": "scan_groups", "t": 202.0, "ep": "ep_restart_19",
                "g": [
                    {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [12500, 14000, 40], "b": "AWARE", "srr": True, "lrp": True, "ldr": "I_G_Soldier_SL_F", "rnk": "SERGEANT", "k": [["Ozan", 3.0, True, 200.0, 5.0, [12000, 14000, 40], 2.0]]},
                    {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [12800, 14200, 40], "b": "AWARE", "srr": True, "lrp": True, "ldr": "I_G_Soldier_SL_F", "rnk": "SERGEANT", "k": []},
                ],
            }, ext_seq=52, ack_cseq=resync_seq)
            app.handle_ingest({"k": "scan_done", "t": 203.0, "ep": "ep_restart_19", "resync": True}, ext_seq=53, ack_cseq=resync_seq)
            self.assertFalse(app.fsm.awaiting_resync)
            self.assertEqual(app.fsm.state, "ACTIVE_CONTACT")
            self.assertIsNotNone(app.recorder.path)
            assert app.recorder.path is not None
            self.assertTrue(app.recorder.path.name.endswith("_altis_RestartOp.jsonl"))
            rec_path = app.recorder.path
            self.assertEqual(len(list(Path(td).glob("*.jsonl"))), 1)

            # 2b. Ingest-first cold boot (no prior heartbeat) on non-Altis world requests resync immediately & updates replay world via session_update
            app2 = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
            app2.recorder.out_dir = Path(td)
            app2.recorder.auto_upload = False
            nd_ing = app2.handle_ingest({"k": "slice_a", "t": 300.0, "ep": "ep_ing_first", "p": [{"uid": "p1", "n": "Ozan", "p": [5000, 5000, 20], "a": True}]}, ext_seq=10, ack_cseq=900)
            ing_cmds = [json.loads(ln) for ln in nd_ing.strip().splitlines() if ln.strip()]
            self.assertEqual(len(ing_cmds), 1)
            self.assertEqual(ing_cmds[0]["op"], "resync")
            self.assertGreater(ing_cmds[0]["_cseq"], 900)
            self.assertTrue(app2.fsm.awaiting_resync)
            app2_path = app2.recorder.path
            assert app2_path is not None
            app2.handle_ingest({
                "k": "scan_meta", "t": 301.0, "ep": "ep_ing_first", "resync": True,
                "world": "Malden", "worldSize": 12800, "mission": "M", "opName": "MaldenOp",
                "has_mco_op": True, "base_pos": [1000, 1000],
                "meta": {"epoch": "ep_ing_first", "opStartTime": 100.0, "roster": {}},
            }, ext_seq=11, ack_cseq=ing_cmds[0]["_cseq"])
            app2.handle_ingest({"k": "scan_done", "t": 302.0, "ep": "ep_ing_first", "resync": True}, ext_seq=12, ack_cseq=ing_cmds[0]["_cseq"])
            self.assertFalse(app2.fsm.awaiting_resync)
            self.assertEqual(app2.fsm.state, "LIVING_WORLD")
            self.assertIsNotNone(app2.recorder.path)
            assert app2.recorder.path is not None
            self.assertTrue(app2.recorder.path.name.endswith("_malden_MaldenOp.jsonl"))
            app2_path = app2.recorder.path
            app2.recorder.close(wait_upload=False)
            rep2 = build_replay_frames(app2_path, app2.catalog)
            self.assertEqual(rep2["world"], "Malden")

            # 3. Assistant approval blocked when PAUSED, succeeds in ASSISTANT, and links action_id -> sqf_audit in build_replay_frames
            created = app.pipeline.materialize_proposals(
                "A",
                {"rationale": "Probe ridge", "actions": [{"kind": "dispatch_investigate", "group_id": 3, "pos": [12600, 14000], "mode": "cautious_probe"}]},
                50, app.llm, snap_id=app.wm.snapshot_id, t_snap=203.0, fsm_st="ACTIVE_CONTACT", dist_intel=[], gt="",
            )
            pr = created[0]
            app.recorder.write("proposal", 203.0, {"proposal": json.loads(json.dumps(pr.__dict__)), "prompt": {}, "response": {}, "usage": {}})
            app.fsm.mode = "PAUSED"
            ok_p, rsn_p = app.decide_proposal(pr.proposal_id, True, "ozan")
            self.assertFalse(ok_p)
            self.assertEqual(rsn_p, "paused")
            app.fsm.mode = "ASSISTANT"
            ok_a, rsn_a = app.decide_proposal(pr.proposal_id, True, "ozan")
            self.assertTrue(ok_a, rsn_a)
            self.assertTrue(pr.action_id)
            app.handle_ingest({"k": "action_audit", "t": 205.0, "ep": "ep_restart_19", "action_id": pr.action_id, "snapshot_id": pr.snapshot_id, "kind": "dispatch_investigate", "ok": True, "reason": "investigate_cautious_probe"}, ext_seq=54, ack_cseq=resync_seq)
            app.recorder.close(wait_upload=False)

            rep = build_replay_frames(rec_path, app.catalog)
            last_props = rep["frames"][-1]["proposals"]
            linked = next(p for p in last_props if p["proposal_id"] == pr.proposal_id)
            self.assertEqual(linked["action_id"], pr.action_id)
            self.assertEqual(linked["status"], "executed")
            self.assertEqual(linked["sqf_audit"], "ok:investigate_cautious_probe")

            # 4. Slow SSE client drops oldest instead of getting evicted
            slow_q: q_mod.Queue[str] = q_mod.Queue(maxsize=2)
            app.sse_clients.append(slow_q)
            app.broadcast_sse("state", {"seq": 1})
            app.broadcast_sse("state", {"seq": 2})
            app.broadcast_sse("state", {"seq": 3})
            self.assertIn(slow_q, app.sse_clients)
            items = [slow_q.get_nowait(), slow_q.get_nowait()]
            self.assertIn('"seq":3', items[-1])

    def test_20_auto_single_response_budget_audit_ttl_and_relay_source(self) -> None:
        """Verify AUTO single-response budget/duplicate/cap guards, relay source_gid propagation, and lost-audit TTL rollback."""
        app = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        app._llm_busy = True  # keep deterministic; no background mock turn racing the assertions
        for pkt in _make_base_packets("ep_auto20"):
            app.handle_ingest(pkt)
        # Upgrade G1 to LR and give visual contact near G1/G2/G3 (within 2 km sector leash)
        app.handle_ingest({
            "k": "slice_b", "t": 160.0, "ep": "ep_auto20", "sw": 1, "fin": True,
            "g": [
                {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7141, 16428, 80], "b": "AWARE", "lrp": True, "srr": True, "ldr": "I_G_Soldier_SL_F", "rnk": "SERGEANT", "k": [["Ozan", 3.5, True, 158.0, 2.0, [7400, 16500, 80], 2.0]]},
                {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7600, 16700, 80], "b": "AWARE", "lrp": True, "srr": True, "ldr": "I_G_Soldier_SL_F", "rnk": "SERGEANT", "k": []},
                {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [8100, 17000, 80], "b": "AWARE", "lrp": True, "srr": True, "ldr": "I_G_Soldier_SL_F", "rnk": "SERGEANT", "k": []},
            ],
        })
        app.handle_ingest({"k": "slice_c", "t": 250.0, "ep": "ep_auto20", "fps": 50, "ai": 12})
        self.assertGreaterEqual(len(app.c2.commander_inbox), 1)
        intel = app.c2.commander_inbox[-1]

        # 1. relay_radio_intel from rebroadcaster G2 != intel.source_gid (G1) stamps source_gid=1
        rel_act = {"kind": "relay_radio_intel", "from_group": 2, "to_group": 3, "intel_id": intel.intel_id}
        ok_r, rsn_r = app.fsm.validate_action("A", rel_act, app.wm.snapshot_id)
        self.assertTrue(ok_r, rsn_r)
        self.assertEqual(rel_act["source_gid"], intel.source_gid)

        # 2. AUTO single-response with 1 prior maneuver + 3 proposed actions -> capped at 2, only 1 executed
        app.fsm.maneuver_times = [240.0]
        created = app.pipeline.materialize_proposals(
            "A",
            {
                "rationale": "Over-budget batch",
                "actions": [
                    {"kind": "task_maneuver_group", "group_id": 2, "order": "creep_flank", "pos": [7400, 16500]},
                    {"kind": "dispatch_investigate", "group_id": 2, "pos": [7400, 16500], "mode": "cautious_probe"},
                    {"kind": "task_maneuver_group", "group_id": 3, "order": "patrol_shift", "pos": [7900, 16800]},
                ],
            },
            40, app.llm, snap_id=app.wm.snapshot_id, t_snap=250.0, fsm_st="ACTIVE_CONTACT", dist_intel=[], gt="",
        )
        self.assertEqual(len(created), 2)
        self.assertEqual(created[0].status, "executed")
        self.assertEqual(created[1].status, "rejected")
        self.assertEqual(created[1].guardrail_reason, "duplicate_group_in_response")

        # Also check distinct groups exceeding budget within same response
        created2 = app.pipeline.materialize_proposals(
            "A",
            {
                "rationale": "Two distinct maneuvers when 1/2 already used",
                "actions": [
                    {"kind": "task_maneuver_group", "group_id": 2, "order": "creep_flank", "pos": [7400, 16500]},
                    {"kind": "task_maneuver_group", "group_id": 3, "order": "patrol_shift", "pos": [7900, 16800]},
                ],
            },
            40, app.llm, snap_id=app.wm.snapshot_id, t_snap=250.0, fsm_st="ACTIVE_CONTACT", dist_intel=[], gt="",
        )
        self.assertEqual(created2[0].status, "executed")
        self.assertEqual(created2[1].status, "rejected")
        self.assertEqual(created2[1].guardrail_reason, "maneuver_budget_5m_exceeded")

        # 3. Lost SQF audit TTL rolls back maneuver_times, ordered_pos, and ambient_spawns_used
        app.fsm.maneuver_times.clear()
        aid = app._dispatch_action_locked({"kind": "task_maneuver_group", "group_id": 2, "order": "creep_flank", "pos": [7400, 16500]}, app.wm.snapshot_id, 250.0, max_age=65)
        app.fsm.proposals[-1].action_id = aid
        app.fsm.proposals[-1].status = "executed"
        amb_aid = app._dispatch_action_locked({"kind": "spawn_ambient_world", "spawn_kind": "enemy_scout_pair", "from_pos": [5000, 5000], "to_pos": [6000, 5000]}, app.wm.snapshot_id, 250.0, max_age=65)
        self.assertEqual(len(app.fsm.maneuver_times), 1)
        self.assertEqual(app.wm.ambient_spawns_used, 1)
        self.assertIsNotNone(app.picture.groups[2].ordered_pos)
        app.handle_ingest({"k": "slice_c", "t": 360.0, "ep": "ep_auto20", "fps": 50, "ai": 12})
        self.assertEqual(len(app.fsm.maneuver_times), 0)
        self.assertEqual(app.wm.ambient_spawns_used, 0)
        self.assertIsNone(app.picture.groups[2].ordered_pos)
        self.assertEqual(app.fsm.proposals[-1].sqf_audit, "err:audit_lost")
        self.assertNotIn(amb_aid, app.fsm._action_meta)

    def test_21_ghost_reaping_late_sites_and_resync_guard(self) -> None:
        """Verify deleted/auto-deleted ghost reaping, post-scan site creation without FOW missed_checkin leak, and mid-op resync stability."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=21, mode="SHADOW")
        for pkt in _make_base_packets("ep_ghost21"):
            pipe.step(pkt, llm)

        # 0. Baseline scan sites start with hq_known=True so silent wipe before first check-in still surfaces missed_checkin
        sc2 = pipe.wm.sites["site_2"]
        self.assertTrue(sc2.hq_known)

        # 1. unit_killed immediately decrements group count; stale kill event (et <= last_obs_t) does NOT double-decrement
        pipe.step({"k": "events", "t": 110.0, "ep": "ep_ghost21", "ev": [{"e": "unit_killed", "t": 110.0, "d": {"gid": 1, "side": "GUER", "player": False, "k_player": True, "pos": [12500, 14000, 40]}}]}, llm)
        self.assertEqual(pipe.wm.groups[1].count, 3)
        # Sweep 1 includes G1 only (G2 missed 1 sweep -> still alive); stale kill from t=139 after slice_b at t=140 must not double-decrement!
        pipe.step({"k": "slice_b", "t": 140.0, "ep": "ep_ghost21", "sw": 1, "fin": True, "g": [{"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "lrp": True, "srr": True, "k": []}]}, llm)
        pipe.step({"k": "events", "t": 141.0, "ep": "ep_ghost21", "ev": [{"e": "unit_killed", "t": 139.0, "d": {"gid": 1, "side": "GUER", "player": False, "k_player": True, "pos": [12500, 14000, 40]}}]}, llm)
        self.assertEqual(pipe.wm.groups[1].count, 3)
        self.assertEqual(pipe.wm.groups[2].count, 4)
        # Sweep 2 omits G2 again (2 missed sweeps -> reaped, and baseline site_2 surfaces missed_checkin!)
        pipe.step({"k": "slice_b", "t": 170.0, "ep": "ep_ghost21", "sw": 2, "fin": True, "g": [{"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "lrp": True, "srr": True, "k": []}]}, llm)
        self.assertEqual(pipe.wm.groups[2].count, 0)
        self.assertFalse(pipe.c2.group_can_reach_command(pipe.wm.groups[2]))
        sc2.next_checkin = 171.0
        res_base_wipe = pipe.step({"k": "slice_c", "t": 175.0, "ep": "ep_ghost21", "fps": 50, "ai": 3}, llm)
        self.assertTrue(any(it.kind == "missed_checkin" and it.source_site == "site_2" for it in res_base_wipe["new_intel"]))

        # 1b. Reaped ambient_spawn/zeus group clears start_count=0 so despawns don't inflate losses
        pipe.step({"k": "slice_b", "t": 180.0, "ep": "ep_ghost21", "sw": 3, "fin": True, "g": [
            {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "lrp": True, "srr": True, "k": []},
            {"gid": 88, "sd": "GUER", "fac": "IND_G_F", "n": 2, "p": [5000, 19000, 40], "b": "AWARE", "orig": "ambient_spawn", "k": []},
        ]}, llm)
        pipe.step({"k": "slice_b", "t": 190.0, "ep": "ep_ghost21", "sw": 4, "fin": True, "g": [{"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "lrp": True, "srr": True, "k": []}]}, llm)
        pipe.step({"k": "slice_b", "t": 200.0, "ep": "ep_ghost21", "sw": 5, "fin": True, "g": [{"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "lrp": True, "srr": True, "k": []}]}, llm)
        self.assertEqual(pipe.wm.groups[88].count, 0)
        self.assertEqual(pipe.wm.groups[88].start_count, 0)

        # 2. Post-scan QRF site: if killed before ever checking in -> MUST NOT emit missed_checkin FOW leak!
        pipe.step({
            "k": "slice_b", "t": 220.0, "ep": "ep_ghost21", "sw": 3, "fin": True,
            "g": [
                {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "lrp": True, "srr": True, "k": []},
                {"gid": 99, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [6000, 18000, 50], "b": "AWARE", "srr": True, "lrp": False, "k": []},
            ],
        }, llm)
        # Force G99's new site (site_99) to look dark before check-in
        sc99 = pipe.wm.sites["site_99"]
        self.assertFalse(sc99.hq_known)
        sc99.had_comms = True
        pipe.wm.groups[99].count = 0
        sc99.next_checkin = 225.0
        res_dark = pipe.step({"k": "slice_c", "t": 230.0, "ep": "ep_ghost21", "fps": 50, "ai": 3}, llm)
        self.assertFalse(any(it.kind == "missed_checkin" and it.source_site == "site_99" for it in res_dark["new_intel"]))

        # 3. Post-scan site WITH comms that checks in OK creates a BelievedSite in CommanderPicture
        pipe.step({
            "k": "slice_b", "t": 240.0, "ep": "ep_ghost21", "sw": 4, "fin": True,
            "g": [
                {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "lrp": True, "srr": True, "k": []},
                {"gid": 100, "sd": "GUER", "fac": "IND_G_F", "n": 4, "p": [7000, 18000, 50], "b": "AWARE", "lrp": True, "srr": True, "k": []},
            ],
        }, llm)
        self.assertIn("site_100", pipe.picture.sites)
        self.assertTrue(pipe.wm.sites["site_100"].hq_known)

        # 4. Same-epoch mid-op resync does NOT reset active FSM posture
        pipe.fsm.state = "REORGANIZE"
        pipe.fsm.last_hat_a_call = 230.0
        res_rs = pipe.step({"k": "scan_done", "t": 250.0, "ep": "ep_ghost21", "resync": True}, llm)
        self.assertEqual(pipe.fsm.state, "REORGANIZE")
        self.assertEqual(res_rs["transitions"], [])

    def test_22_non_homing_hat_b_ordnance_and_quantization(self) -> None:
        """Verify spawn_ambient_world blocks homing to_pos/chord, Hat B quantizes event coords, and ordnance wakes Hat B."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=22, mode="SHADOW")
        for pkt in _make_base_packets("ep_hb22"):
            pipe.step(pkt, llm)
        pipe.fsm.state = "LIVING_WORLD"
        pipe.wm.isolation_seconds = 1000.0
        pipe.wm.total_ai = 10
        # Move enemies far away (>1.2 km) from player at (12000, 14000)
        for g in pipe.wm.groups.values():
            g.pos = [5000.0, 5000.0, 40.0]

        # 1. to_pos right on player -> rejected
        ok1, r1 = pipe.fsm.validate_action("B", {"kind": "spawn_ambient_world", "spawn_kind": "enemy_scout_pair", "from_pos": [10500, 14000], "to_pos": [12100, 14000]}, 1)
        self.assertFalse(ok1)
        self.assertEqual(r1, "spawn_homing_to_player")
        # 2. chord passes straight over player at (12000, 14000) -> rejected
        ok2, r2 = pipe.fsm.validate_action("B", {"kind": "spawn_ambient_world", "spawn_kind": "enemy_road_patrol", "from_pos": [11000, 14000], "to_pos": [13000, 14000]}, 1)
        self.assertFalse(ok2)
        self.assertEqual(r2, "spawn_homing_to_player")
        # 3. genuinely non-homing lateral corridor (>650m endpoints, >350m chord clearance) -> allowed
        ok3, r3 = pipe.fsm.validate_action("B", {"kind": "spawn_ambient_world", "spawn_kind": "enemy_scout_pair", "from_pos": [11000, 15000], "to_pos": [13000, 15000]}, 1)
        self.assertTrue(ok3, r3)

        # 4. Mortar ordnance near civilians wakes Hat B and recent_local_events quantizes coords to 500m
        pipe.step({"k": "slice_b", "t": 150.0, "ep": "ep_hb22", "sw": 1, "fin": True, "g": [{"gid": 80, "sd": "CIV", "fac": "CIV_F", "n": 2, "p": [12123, 14234, 40], "b": "AWARE", "k": []}]}, llm)
        res_ord = pipe.step({"k": "events", "t": 160.0, "ep": "ep_hb22", "ev": [{"e": "ordnance", "t": 160.0, "d": {"k": "mortar", "pos": [12137, 14261, 40], "by": "G3"}}]}, llm)
        self.assertTrue(res_ord["wake_b"])
        hb_payload = llm.build_hat_b_payload(pipe.wm, pipe.fsm)
        self.assertTrue(any(e["e"] == "ordnance" and e["pos"] == [12000, 14500] for e in hb_payload["recent_local_events"]))

    def test_23_perception_aging_live_fcoef_enemy_sides_and_spectators(self) -> None:
        """Verify seen_age ages over time, live fcoef precedence + 0.95 LOW parity, dynamic enemy_sides, spectators, and vk/eff."""
        from world_model import is_fresh_visual

        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=23, mode="SHADOW")
        # Live fcoef overrides catalog and aligns < 0.95 as LOW
        self.assertEqual(self.catalog.faction_tier("OPF_F", 0.92)[0], "LOW")
        self.assertEqual(self.catalog.faction_tier("IND_G_F", 1.15)[0], "HIGH")

        # scan_meta with enemy_sides=["EAST"] -> GUER is allied, excluded from sites & orders
        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_23", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "M", "opName": "AlliedGuer",
            "has_mco_op": True, "enemy_sides": ["EAST"], "base_pos": [14000, 16000],
            "meta": {"epoch": "ep_23", "opStartTime": 100.0, "roster": {}},
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_23",
            "g": [
                {"gid": 1, "sd": "GUER", "fac": "IND_F", "n": 4, "p": [12500, 14000, 40], "b": "AWARE", "srr": True, "lrp": True},
                {"gid": 2, "sd": "EAST", "fac": "OPF_F", "n": 4, "eff": 3, "uc": 1, "cap": 1, "p": [12600, 14000, 40], "b": "AWARE", "vc": "Custom_Scope1_Mortar", "vk": "STATIC_MORTAR", "srr": True, "lrp": True},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_23", "resync": False}, llm)
        self.assertEqual(len(pipe.wm.sites), 1)
        self.assertEqual(pipe.wm.groups[2].role, "FIRE_SUPPORT")
        self.assertEqual(pipe.wm.groups[2].combat_effective, 3)  # explicit eff avoids double-subtracting uc+cap
        ok_ally, rsn_ally = pipe.fsm.validate_action("A", {"kind": "dispatch_investigate", "group_id": 1, "pos": [12550, 14000]}, 1)
        self.assertFalse(ok_ally)
        self.assertIn("invalid_target_side", rsn_ally)

        # Perception seen_age ages between sweeps
        pipe.step({
            "k": "slice_b", "t": 200.0, "ep": "ep_23", "sw": 1, "fin": True,
            "g": [{"gid": 2, "sd": "EAST", "fac": "OPF_F", "n": 4, "p": [12600, 14000, 40], "b": "AWARE", "srr": True, "lrp": True, "k": [["Ozan", 3.0, True, 198.0, 2.0, [12000, 14000, 40], 2.0]]}],
        }, llm)
        p_row = pipe.wm.groups[2].perceptions[0]
        self.assertTrue(is_fresh_visual(p_row, 205.0, 30.0))
        self.assertFalse(is_fresh_visual(p_row, 240.0, 30.0))

        # ACE spectator player excluded from centroid and not double-counted in ace_medical_summary
        pipe.step({
            "k": "slice_a", "t": 210.0, "ep": "ep_23",
            "p": [
                {"uid": "p1", "n": "Ozan", "p": [10000, 10000, 40], "a": True, "spc": False},
                {"uid": "p2", "n": "DeadSpec", "p": [14000, 16000, 40], "a": True, "spc": True},
            ],
            "spec": ["DeadSpec"],
        }, llm)
        self.assertEqual(pipe.wm.squad_centroid(), [10000.0, 10000.0, 40.0])
        ace = pipe.wm.ace_medical_summary()
        self.assertEqual(ace["total"], 2)
        self.assertEqual(ace["alive"], 1)
        self.assertEqual(ace["spectators"], 1)
        self.assertEqual(ace["band"], "CRITICAL_CASUALTIES")

    def test_24_guardrails_standdown_blast_order_atlas_ui_and_zst_replay(self) -> None:
        """Verify vehicle cqb/garrison block, withdraw leash, multi-mortar pause guard, zeus_touched maneuver block, blast LOS ordering, atlas UI layers, and .jsonl.zst replay."""
        import tempfile

        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=24, mode="SHADOW")
        # Non-MCO_OP Eden mission: acoustic cue leaves STAGING -> ALERT_INVESTIGATING
        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_24", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "EdenOp", "opName": "EdenOp",
            "has_mco_op": False, "base_pos": [14000, 16000],
            "meta": {"epoch": "ep_24", "opStartTime": 100.0, "roster": {}},
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_24",
            "g": [
                {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 3, "p": [12500, 14000, 40], "b": "AWARE", "vc": "CUP_I_MTLB_pk_SYNDIKAT", "lrp": True, "srr": True},
                {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 2, "p": [12600, 14000, 40], "b": "AWARE", "vc": "I_G_Mortar_01_F", "ma": 8, "lrp": True, "srr": True},
                {"gid": 3, "sd": "GUER", "fac": "IND_G_F", "n": 2, "p": [12700, 14000, 40], "b": "AWARE", "vc": "I_G_Mortar_01_F", "ma": 8, "lrp": True, "srr": True},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_24", "resync": False}, llm)

        # 1. Vehicle cqb_clear / defend_garrison rejected; withdraw leash enforced; immobilized crew CAN withdraw; multi-mortar pause requires group_id
        ok_v, r_v = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 1, "order": "defend_garrison", "pos": [12600, 14000]}, 1)
        self.assertFalse(ok_v)
        self.assertEqual(r_v, "order_invalid_for_vehicle")
        ok_w, r_w = pipe.fsm.validate_action("A", {"kind": "tactical_withdraw", "group_id": 1, "pos": [19000, 14000]}, 1)
        self.assertFalse(ok_w)
        self.assertIn("sector_leash_exceeded", r_w)
        pipe.wm.groups[1].veh_can_move = False
        ok_wi, r_wi = pipe.fsm.validate_action("A", {"kind": "tactical_withdraw", "group_id": 1, "pos": [12700, 14000]}, 1)
        self.assertTrue(ok_wi, r_wi)
        pipe.wm.groups[1].veh_can_move = True
        ok_mp, r_mp = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "pause"}, 1)
        self.assertFalse(ok_mp)
        self.assertEqual(r_mp, "mortar_group_required")
        # Live fcoef=-1 sentinel falls back to catalog (IND_G_F -> LOW), not 1.0 NORM
        self.assertEqual(self.catalog.faction_tier("IND_G_F", -1)[0], "LOW")
        # Offensive/investigate orders do NOT overwrite last_ordered_pos; patrol_shift/withdraw DO; late OK re-applies expired budget
        pipe.wm.groups[1].last_ordered_pos = None
        pipe.fsm.record_dispatched("act_inv", {"kind": "dispatch_investigate", "group_id": 1, "pos": [12800, 14000]}, 105.0, max_age=65.0)
        self.assertIsNone(pipe.wm.groups[1].last_ordered_pos)
        pipe.fsm.sweep_stale_actions(210.0)
        self.assertEqual(len(pipe.fsm.maneuver_times), 0)
        pipe.fsm.ack_action_ok("act_inv")
        self.assertEqual(len(pipe.fsm.maneuver_times), 1)
        pipe.fsm.maneuver_times.clear()
        pipe.fsm.record_dispatched("act_wd", {"kind": "tactical_withdraw", "group_id": 1, "pos": [12900, 14200]}, 106.0, max_age=65.0)
        self.assertEqual(pipe.wm.groups[1].last_ordered_pos, [12900.0, 14200.0])
        pipe.fsm.ack_action_ok("act_wd")
        pipe.fsm.maneuver_times.clear()

        # 2. zeus_touched blocks maneuver; stand-down respects recent last_order_time and returns to last_ordered_pos
        pipe.wm.zeus_touched_gids[1] = 102.0
        ok_z, r_z = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 1, "order": "patrol_shift", "pos": [12600, 14000]}, 1)
        self.assertFalse(ok_z)
        self.assertEqual(r_z, "zeus_touched")
        pipe.wm.zeus_touched_gids.clear()
        pipe.wm.groups[1].in_combat_episode = True
        pipe.wm.groups[1].behaviour = "COMBAT"
        pipe.wm.groups[1].last_combat_activity = 100.0
        pipe.wm.groups[1].last_order_time = 500.0
        pipe.wm.groups[1].last_ordered_pos = [12900.0, 14200.0]
        pipe.wm.mission_time = 550.0
        self.assertEqual(pipe.wm.collect_due_stand_downs(), [])  # ordered 50s ago
        pipe.wm.mission_time = 900.0
        sds = pipe.wm.collect_due_stand_downs()
        self.assertEqual(len(sds), 1)
        self.assertEqual(sds[0]["home_pos"], [12900, 14200])

        # 3. Blast LOS arriving BEFORE blast event processes immediately on blast event & leaves STAGING -> ALERT_INVESTIGATING
        pipe.step({"k": "los_result", "t": 901.0, "ep": "ep_24", "req_id": "blast_9010_1", "kind": "blast", "r": [[1, True]]}, llm)
        pipe.step({"k": "events", "t": 901.5, "ep": "ep_24", "ev": [{"e": "blast", "t": 901.5, "d": {"id": "blast_9010_1", "cls": "I_Truck_02_F", "k_player": False, "lc": 1, "pos": [12400, 14000, 40]}}]}, llm)
        self.assertTrue(pipe.c2._pending_blasts["blast_9010_1"]["processed"])
        pipe.step({"k": "slice_c", "t": 990.0, "ep": "ep_24", "fps": 50, "ai": 7}, llm)
        self.assertEqual(pipe.fsm.state, "ALERT_INVESTIGATING")

        # 4. IslandAtlas.ui_payload includes forest_u8_b64 and buildings (when present in Altis atlas)
        if pipe.wm.atlas is not None:
            ui_at = pipe.wm.atlas.ui_payload()
            if pipe.wm.atlas.forest:
                self.assertIn("forest_u8_b64", ui_at["grid"])
            if pipe.wm.atlas.buildings:
                self.assertIn("buildings", ui_at)

        # 5. replay.py reads .jsonl.zst and wakes Hat A on director_note
        with tempfile.TemporaryDirectory() as td:
            zst_path = Path(td) / "sample.jsonl.zst"
            lines = [
                {"rec": "session_header", "t": 0.0, "ep": "ep_zst", "data": {"world": "Altis", "op_name": "ZstTest", "epoch": "ep_zst", "seed": 99}},
                *[{"rec": "raw_packet", "t": p["t"], "ep": "ep_zst", "data": p} for p in _make_base_packets("ep_zst")],
                {"rec": "director_note", "t": 110.0, "ep": "ep_zst", "data": {"t": 110.0, "author": "ozan", "text": "Focus north ridge"}},
            ]
            with zstd.open(zst_path, "wt", encoding="utf-8", level=19) as zf:
                for row in lines:
                    zf.write(json.dumps(row) + "\n")
            summary = run_replay(zst_path, no_llm=True)
            self.assertEqual(summary["seed"], 99)
            self.assertGreaterEqual(summary["llm_metrics"]["calls"], 1)

    def test_25_live_campaign_fixes(self) -> None:
        """Verify live-test campaign fixes: Hilux comms parity, SQF order_no_comms rollback, task array unwrap, Hat B detained/busy/sanitization, rich history, 260 AI cap, and shot log throttle."""
        llm = GeminiCuratorClient(dry_mock=True)
        app = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        app._llm_busy = True

        # 1. Task title/desc array unwrap in scan_meta and slice_c
        app.handle_ingest({
            "k": "scan_meta", "t": 100.0, "ep": "ep_25", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "FixTest25",
            "run_id": 25, "has_mco_op": True, "base_pos": [20777, 7239],
            "meta": {"epoch": "ep_25", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [],
            "tasks": [["t1", "ASSIGNED", ["Investigate Negades"], ["Search town for intel"], [4900, 16100]]],
        })
        self.assertEqual(app.wm.tasks[0]["title"], "Investigate Negades")
        self.assertEqual(app.wm.tasks[0]["desc"], "Search town for intel")

        # 2. Hilux without TFAR vehicle radio or crew radio -> NONE (parity with SQF _hasComms);
        #    Detained hostage civ (eff=0, lk=True) vs free civ (eff=2, lk=False)
        app.handle_ingest({
            "k": "scan_groups", "t": 101.0, "ep": "ep_25",
            "g": [
                {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 2, "p": [5500, 16100, 50], "lk": False, "vc": "CUP_I_Hilux_DSHKM_IND_G_F", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 2},
                {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [5200, 16100, 50], "lk": False, "vc": "", "lrp": True, "srr": True, "vr": False, "ldr": "I_G_Soldier_SL_F", "lt": "", "wp": 1},
                {"gid": 3, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 4, "p": [5400, 16150, 50], "lk": False, "vc": "", "lrp": True, "srr": True, "vr": False, "ldr": "I_C_Soldier_Para_1_F", "lt": "", "wp": 1},
                {"gid": 10, "sd": "CIV", "fac": "CIV_F", "n": 4, "eff": 0, "cap": 4, "p": [4100, 15500, 20], "lk": True, "vc": "", "ldr": "C_IDAP_Man_EOD_01_F", "lt": "", "wp": 1},
                {"gid": 11, "sd": "CIV", "fac": "CIV_F", "n": 2, "eff": 2, "cap": 0, "p": [4900, 16100, 40], "lk": False, "vc": "", "ldr": "C_man_1", "lt": "", "wp": 1},
            ],
        })
        app.handle_ingest({"k": "scan_done", "t": 102.0, "ep": "ep_25", "resync": False})
        app.handle_ingest({
            "k": "slice_a", "t": 120.0, "ep": "ep_25",
            "p": [{"uid": "p1", "n": "Ozan", "p": [4200, 15550, 20], "a": True}],
        })
        self.assertEqual(app.wm.groups[1].radio_tier, "NONE")
        self.assertFalse(app.picture.groups[1].believed_orderable)

        # SQF order_no_comms audit marks group unreachable in CommanderPicture!
        aid = app._dispatch_action_locked({"kind": "dispatch_investigate", "group_id": 2, "pos": [5000, 16100], "mode": "cautious_probe"}, app.wm.snapshot_id, 120.0)
        self.assertTrue(app.picture.groups[2].believed_orderable)
        app.handle_ingest({"k": "action_audit", "t": 122.0, "ep": "ep_25", "action_id": aid, "kind": "dispatch_investigate", "ok": False, "reason": "order_no_comms"})
        self.assertFalse(app.picture.groups[2].believed_orderable)
        self.assertEqual(app.picture.groups[2].status, "NO_RESPONSE")

        # 3. slice_c unwraps array title and updates desc when provided
        app.handle_ingest({
            "k": "slice_c", "t": 130.0, "ep": "ep_25", "fps": 55, "ai": 190,
            "tasks": [["t1", "ASSIGNED", ["Investigate Negades"], [4900, 16100], ["Updated task desc"]]],
        })
        self.assertEqual(app.wm.tasks[0]["title"], "Investigate Negades")
        self.assertEqual(app.wm.tasks[0]["desc"], "Updated task desc")

        # 4. Detained hostages (G10 @ 4100,15500) MUST NOT wake Hat B or appear in Hat B payload
        app.fsm.state = "LIVING_WORLD"
        r_hostage = app.pipeline.step({
            "k": "events", "t": 140.0, "ep": "ep_25",
            "ev": [{"t": 140.0, "e": "shot", "d": {"player": True, "sup": False, "heavy": False, "pos": [4110, 15510, 20]}}],
        }, llm, llm_busy=False)
        self.assertFalse(r_hostage["wake_b"])
        hb_pl = llm.build_hat_b_payload(app.wm, app.fsm)
        self.assertEqual([c["gid"] for c in hb_pl["civilian_groups"]], [11])

        # 5. Transient civ_killed arriving while llm_busy=True is buffered and wakes Hat B once free,
        #    and survives >24 intervening enemy gunfire events in build_hat_b_payload!
        r_busy = app.pipeline.step({
            "k": "events", "t": 160.0, "ep": "ep_25",
            "ev": [{"t": 160.0, "e": "civ_killed", "d": {"gid": 11, "pos": [4910, 16110, 40], "k_player": True}}],
        }, llm, llm_busy=True)
        self.assertFalse(r_busy["wake_b"])
        # Flood 30 enemy shots from G2/G3 (also testing #13b enemy SHOT event_log 60s throttle!)
        shot_evs = [{"t": 161.0 + i * 0.5, "e": "shot", "d": {"player": False, "gid": 2, "side": "GUER", "pos": [5200, 16100, 50]}} for i in range(30)]
        app.pipeline.step({"k": "events", "t": 176.0, "ep": "ep_25", "ev": shot_evs}, llm, llm_busy=True)
        g2_shot_logs = [e for e in app.event_log if e["cat"] == "SHOT" and "G2 " in e["text"]]
        self.assertEqual(len(g2_shot_logs), 1)
        # Now llm becomes free -> buffered civ_killed wakes Hat B immediately and appears in Hat B payload!
        r_free = app.pipeline.step({"k": "slice_a", "t": 180.0, "ep": "ep_25", "p": [{"uid": "p1", "n": "Ozan", "p": [4900, 16100, 40], "a": True}]}, llm, llm_busy=False)
        self.assertTrue(r_free["wake_b"])
        hb_pl2 = llm.build_hat_b_payload(app.wm, app.fsm)
        self.assertTrue(any(e["e"] == "civ_killed" for e in hb_pl2["recent_local_events"]))

        # 6. Action field sanitizer strips leaked cross-kind fields + fallback rationale handles empty/"wait"
        dirty_civ = {"kind": "civ_react_area", "center_pos": [4900, 16100], "radius": 300, "mood": "flee_away", "from_pos": [0, 0], "spawn_kind": "civ_vehicle"}
        ok_dc, rsn_dc = app.fsm.validate_action("B", dirty_civ, app.wm.snapshot_id)
        self.assertTrue(ok_dc, rsn_dc)
        self.assertNotIn("from_pos", dirty_civ)
        self.assertNotIn("spawn_kind", dirty_civ)
        self.assertGreaterEqual(len(llm._fallback_rationale([dirty_civ])), 15)

        # 7. Rich FOW-safe recent_history records relay from/to/intel_id & diff_faction safe rejection
        app.pipeline.materialize_proposals(
            "A",
            {"rationale": "Relay test", "actions": [{"kind": "relay_radio_intel", "from_group": 2, "to_group": 3, "intel_id": "acou_9"}]},
            20, llm, snap_id=app.wm.snapshot_id, t_snap=182.0, fsm_st="ACTIVE_CONTACT", dist_intel=[], gt="",
        )
        # Force an executed relay proposal to verify from/to/intel_id fields in recent_history
        app.fsm.proposals[-1].status = "executed"
        ha_pl = app.pipeline.build_hat_a_payload(llm)
        self.assertTrue(any(h.get("kind") == "relay_radio_intel" and h.get("from") == 2 and h.get("to") == 3 and h.get("intel_id") == "acou_9" for h in ha_pl["recent_history"]))

        # 8. Raised 260 AI cap allows ambient civ_vehicle at 190 AI and blocks at 260 AI
        app.wm.total_ai = 190
        ok_190, rsn_190 = app.fsm.validate_action("B", {"kind": "spawn_ambient_world", "spawn_kind": "civ_vehicle", "from_pos": [6000, 16100], "to_pos": [7000, 16100]}, app.wm.snapshot_id)
        self.assertTrue(ok_190, rsn_190)
        app.wm.total_ai = 260
        ok_260, rsn_260 = app.fsm.validate_action("B", {"kind": "spawn_ambient_world", "spawn_kind": "civ_vehicle", "from_pos": [6000, 16100], "to_pos": [7000, 16100]}, app.wm.snapshot_id)
        self.assertFalse(ok_260)
        self.assertTrue(rsn_260.startswith("ai_cap_reached"))

        # 9. Player unit_killed and ace_uncon immediately sync PlayerState without waiting for next slice_a
        app.handle_ingest({
            "k": "slice_a", "t": 190.0, "ep": "ep_25",
            "p": [
                {"uid": "p1", "n": "Ozan", "p": [4900, 16100, 40], "a": True, "u": False, "bl": 0.2},
                {"uid": "p2", "n": "Kadircan B", "p": [5546, 21781, 295], "a": True, "u": False},
            ],
        })
        # ace_uncon by uid updates pos + unconscious immediately
        app.handle_ingest({
            "k": "events", "t": 192.0, "ep": "ep_25",
            "ev": [{"t": 191.5, "e": "ace_uncon", "d": {"uid": "p1", "name": "Ozan", "state": True, "pos": [4912, 16115, 41]}}],
        })
        self.assertTrue(app.wm.players["p1"].unconscious)
        self.assertEqual(app.wm.players["p1"].pos, [4912.0, 16115.0, 41.0])
        # unit_killed by name fallback (legacy recording without uid) flips alive=False and snaps pos immediately
        app.handle_ingest({
            "k": "events", "t": 193.0, "ep": "ep_25",
            "ev": [
                {"t": 192.5, "e": "unit_killed", "d": {"name": "Kadircan B", "side": "WEST", "player": True, "pos": [5540, 21772, 298]}},
                {"t": 192.5, "e": "ace_uncon", "d": {"uid": "p2", "name": "Kadircan B", "state": False, "pos": [5540, 21772, 298]}},
            ],
        })
        self.assertFalse(app.wm.players["p2"].alive)
        self.assertFalse(app.wm.players["p2"].unconscious)
        self.assertEqual(app.wm.players["p2"].pos, [5540.0, 21772.0, 298.0])
        # Stale event older than latest slice_a must NOT revert alive state after respawn
        app.handle_ingest({
            "k": "slice_a", "t": 200.0, "ep": "ep_25",
            "p": [{"uid": "p2", "n": "Kadircan B", "p": [20773, 7239, 29], "a": True, "u": False}],
        })
        app.handle_ingest({
            "k": "events", "t": 201.0, "ep": "ep_25",
            "ev": [{"t": 199.0, "e": "unit_killed", "d": {"uid": "p2", "name": "Kadircan B", "side": "WEST", "player": True, "pos": [5540, 21772, 298]}}],
        })
        self.assertTrue(app.wm.players["p2"].alive)
        self.assertEqual(app.wm.players["p2"].pos, [20773.0, 7239.0, 29.0])

        # 10. Event-driven sync for group kills/u-pruning, captives, vehicle shots/blasts, Zeus edits, player veh/respawn, killer/rocket anchors, and task_state
        app.handle_ingest({
            "k": "slice_b", "t": 210.0, "ep": "ep_25", "sw": 2, "fin": True,
            "g": [
                {"gid": 1, "sd": "GUER", "fac": "IND_G_F", "n": 2, "eff": 2, "p": [5500, 16100, 50], "b": "AWARE", "vc": "CUP_I_Hilux_DSHKM_IND_G_F", "vmob": True, "vgun": True, "u": [[5500, 16100, 90, 0, "L"], [5502, 16101, 90, 0, "V"]]},
                {"gid": 2, "sd": "GUER", "fac": "IND_G_F", "n": 3, "eff": 3, "p": [5200, 16100, 50], "b": "AWARE", "vc": "", "u": [[5200, 16100, 0, 0, "L"], [5215, 16105, 0, 0, ""], [5230, 16110, 0, 0, ""]]},
            ],
        })
        app.wm.assets = [["CUP_I_Hilux_DSHKM_IND_G_F", [5500, 16100, 50], 2, 0, 0.0]]
        app.handle_ingest({
            "k": "slice_a", "t": 211.0, "ep": "ep_25",
            "p": [
                {"uid": "p1", "n": "Ozan", "p": [4900, 16100, 40], "a": True, "u": False, "vh": "", "vid": ""},
                {"uid": "p2", "n": "Kadircan B", "p": [4905, 16100, 40], "a": False, "u": False, "spc": True},
            ],
            "spec": ["Kadircan B"],
        })
        app.handle_ingest({
            "k": "events", "t": 215.0, "ep": "ep_25",
            "ev": [
                # Vehicle shot steers vehicle group pos + COMBAT immediately
                {"t": 212.0, "e": "shot", "d": {"player": False, "gid": 1, "side": "GUER", "pos": [5530, 16120, 50]}},
                # Multi-man foot squad shot flips COMBAT without jittering group leader pos
                {"t": 212.2, "e": "shot", "d": {"player": False, "gid": 2, "side": "GUER", "pos": [5230, 16110, 50]}},
                # Player AT launch anchors shooter pos & dir (while smoke landing pos does NOT!)
                {"t": 212.5, "e": "ordnance", "d": {"k": "rocket", "player": True, "uid": "p1", "by": "Ozan", "dir": 75, "pos": [4920, 16108, 40]}},
                {"t": 212.8, "e": "ordnance", "d": {"k": "smoke", "player": True, "uid": "p1", "by": "Ozan", "dir": 75, "pos": [4980, 16150, 40]}},
                # Partial kill prunes nearest u entry and anchors killer pos
                {"t": 213.0, "e": "unit_killed", "d": {"gid": 2, "side": "GUER", "player": False, "k_player": True, "k_uid": "p1", "k_name": "Ozan", "k_pos": [4924, 16110, 40], "pos": [5215, 16105, 50]}},
                # Handcuff decrements effective count & marks u state=2
                {"t": 213.2, "e": "ace_captive", "d": {"gid": 2, "state": True, "pos": [5230, 16110, 50]}},
                # Vehicle blast marks vmob/vgun=False and removes from wm.assets
                {"t": 213.5, "e": "blast", "d": {"id": "b_sync", "gid": 1, "cls": "CUP_I_Hilux_DSHKM_IND_G_F", "k_player": True, "lc": 0, "pos": [5535, 16125, 50]}},
                # Player mount & respawn sync immediately
                {"t": 214.0, "e": "player_veh", "d": {"uid": "p1", "name": "Ozan", "in": True, "vh": "B_MRAP_01_F", "vid": "2:99", "a": True, "u": False, "dir": 180, "pos": [4930, 16112, 40]}},
                {"t": 214.2, "e": "player_respawn", "d": {"uid": "p2", "name": "Kadircan B", "dir": 90, "pos": [20777, 7239, 28]}},
                # Immediate task_state resolves task without waiting 50s for slice_c
                {"t": 214.5, "e": "task_state", "d": {"id": "t1", "state": "SUCCEEDED", "title": "Investigate Negades", "desc": "", "pos": [4900, 16100]}},
            ],
        })
        self.assertEqual(app.wm.groups[1].behaviour, "COMBAT")
        self.assertEqual(app.wm.groups[1].pos[:2], [5535.0, 16125.0])
        self.assertFalse(app.wm.groups[1].veh_can_move)
        self.assertFalse(app.wm.groups[1].veh_can_fire)
        self.assertEqual(app.wm.assets, [])
        self.assertEqual(app.wm.groups[2].behaviour, "COMBAT")
        self.assertEqual(app.wm.groups[2].pos[:2], [5200.0, 16100.0])  # multi-man foot squad leader not jittered
        self.assertEqual(app.wm.groups[2].count, 2)
        self.assertEqual(app.wm.groups[2].captives, 1)
        self.assertEqual(app.wm.groups[2].combat_effective, 1)
        self.assertEqual(len(app.wm.groups[2].units), 2)
        self.assertEqual(app.wm.groups[2].units[1][3], 2)
        self.assertEqual(app.wm.players["p1"].vehicle, "B_MRAP_01_F")
        self.assertEqual(app.wm.players["p1"].veh_id, "2:99")
        self.assertEqual(app.wm.players["p1"].pos[:2], [4930.0, 16112.0])
        self.assertTrue(app.wm.players["p2"].alive)
        self.assertFalse(app.wm.players["p2"].spectator)
        self.assertNotIn("Kadircan B", app.wm.spectators)
        self.assertEqual(app.wm.tasks[0]["state"], "SUCCEEDED")
        self.assertTrue(any(e["cat"] == "TASK" and "SUCCEEDED" in e["text"] for e in app.event_log))

        # 11. Live-server fixes: dark-site reactivation on dynamic QRF/Zeus reinforcement, stray-field strip on rejected actions, and SHADOW safe rejections in recent_history
        pipe = CuratorPipeline(self.catalog, seed=77, mode="SHADOW")
        pipe.step({"k": "scan_meta", "t": 0.0, "ep": "ep_dark", "world": "Altis", "worldSize": 30720, "base_pos": [0, 0]}, llm)
        pipe.step({
            "k": "scan_groups", "t": 1.0, "ep": "ep_dark",
            "g": [{"gid": 4, "sd": "GUER", "fac": "IND_F", "n": 4, "eff": 4, "p": [20587, 8456, 28], "srr": True, "ldr": "I_Soldier_SL_F", "b": "AWARE"}],
        }, llm)
        pipe.step({"k": "scan_done", "t": 2.0, "ep": "ep_dark", "resync": False}, llm)
        # Wipe G4 and expire site_4 check-in -> site_4 goes MISSED/DARK
        pipe.step({"k": "slice_b", "t": 50.0, "ep": "ep_dark", "sw": 1, "fin": True, "g": [{"gid": 4, "sd": "GUER", "n": 0}]}, llm)
        pipe.wm.sites["site_4"].next_checkin = 60.0
        r_miss1 = pipe.step({"k": "slice_a", "t": 65.0, "ep": "ep_dark", "p": []}, llm)
        self.assertTrue(any(it.kind == "missed_checkin" and it.source_site == "site_4" for it in r_miss1["new_intel"]))
        self.assertEqual(pipe.picture.sites["site_4"].checkin_status, "MISSED")
        self.assertTrue(pipe.wm.sites["site_4"].missed_checkin_reported)
        # Dynamic reinforcement G12 spawns near dark site_4 (>90s after op start) -> must re-activate site_4 cleanly!
        pipe.step({
            "k": "slice_b", "t": 120.0, "ep": "ep_dark", "sw": 2, "fin": True,
            "g": [{"gid": 12, "sd": "GUER", "fac": "IND_F", "n": 4, "eff": 4, "p": [20650, 8520, 25], "srr": True, "ldr": "I_Soldier_TL_F", "b": "AWARE", "orig": "zeus"}],
        }, llm)
        self.assertEqual(pipe.wm.groups[12].site_id, "site_4")
        self.assertEqual(pipe.picture.sites["site_4"].checkin_status, "OK")
        self.assertEqual(pipe.picture.sites["site_4"].believed_strength, 4)
        self.assertFalse(pipe.wm.sites["site_4"].missed_checkin_reported)
        # Now wipe G12 before next check-in -> site_4 MUST fire a second missed_checkin and clear G12 (no permanent zombie!)
        pipe.step({"k": "slice_b", "t": 150.0, "ep": "ep_dark", "sw": 3, "fin": True, "g": [{"gid": 12, "sd": "GUER", "n": 0}]}, llm)
        pipe.wm.sites["site_4"].next_checkin = 160.0
        r_miss2 = pipe.step({"k": "slice_a", "t": 165.0, "ep": "ep_dark", "p": []}, llm)
        self.assertTrue(any(it.kind == "missed_checkin" and it.source_site == "site_4" for it in r_miss2["new_intel"]))
        self.assertEqual(pipe.picture.sites["site_4"].checkin_status, "MISSED")
        self.assertEqual(pipe.picture.groups[12].believed_eff, 0)
        self.assertEqual(pipe.picture.groups[12].status, "NO_RESPONSE")
        self.assertFalse(pipe.picture.groups[12].believed_orderable)

        # Stray schema fields stripped even on rejected actions (e.g., zeus_touched / group_dead)
        rej_withdraw = {"kind": "tactical_withdraw", "group_id": 12, "pos": [20587, 8456], "pop_smoke": True, "rounds": 0}
        ok_rw, _rsn_rw = pipe.fsm.validate_action("A", rej_withdraw, pipe.wm.snapshot_id)
        self.assertFalse(ok_rw)
        self.assertNotIn("rounds", rej_withdraw)
        rej_relay = {"kind": "relay_radio_intel", "from_group": 12, "to_group": 4, "intel_id": r_miss2["new_intel"][0].intel_id, "delay_s": 8, "pop_smoke": False, "rounds": 0}
        ok_rr, _rsn_rr = pipe.fsm.validate_action("A", rej_relay, pipe.wm.snapshot_id)
        self.assertFalse(ok_rr)
        self.assertNotIn("pop_smoke", rej_relay)
        self.assertNotIn("rounds", rej_relay)

        # SHADOW mode recent_history surfaces safe rejections (zeus_touched) while masking ground-truth rejections as PROPOSED_NOT_EXECUTED
        pipe.step({
            "k": "slice_b", "t": 180.0, "ep": "ep_dark", "sw": 4, "fin": True,
            "g": [{"gid": 15, "sd": "GUER", "fac": "IND_F", "n": 4, "eff": 4, "p": [20587, 8456, 28], "srr": True, "ldr": "I_Soldier_SL_F", "b": "AWARE", "orig": "zeus"}],
        }, llm)
        pipe.wm.zeus_touched_gids[15] = 175.0
        pipe.materialize_proposals(
            "A",
            {
                "rationale": "Test zeus_touched and dead group in shadow history",
                "actions": [
                    {"kind": "tactical_withdraw", "group_id": 15, "pos": [20500, 8400], "pop_smoke": True, "rounds": 0},
                    {"kind": "tactical_withdraw", "group_id": 12, "pos": [20500, 8400], "pop_smoke": True, "rounds": 0},
                ],
            },
            15, llm, snap_id=pipe.wm.snapshot_id, t_snap=185.0, fsm_st="ALERT_INVESTIGATING", dist_intel=[], gt="",
        )
        sh_hist = pipe.build_hat_a_payload(llm)["recent_history"]
        self.assertTrue(any(h.get("gid") == 15 and h.get("status") == "REJECTED" and h.get("reason") == "zeus_touched" for h in sh_hist))
        self.assertTrue(any(h.get("gid") == 12 and h.get("status") == "PROPOSED_NOT_EXECUTED" and "reason" not in h for h in sh_hist))

        # 12. Cold-RESYNC placeholder recording rename (op -> real opName when scan_meta arrives)
        import tempfile

        from recorder import OpRecorder

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            rec = OpRecorder(out_dir=td_p, enabled=True, auto_upload=False)
            p_init = rec.start_new("Altis", "op", epoch="ep_resync", seed=1, mode="AUTO")
            self.assertIsNotNone(p_init)
            assert p_init is not None
            self.assertTrue(p_init.name.endswith("_altis_op.jsonl"))
            rec.write("raw_packet", 10.0, {"k": "slice_a"})
            p_ren = rec.rename_if_placeholder("Altis", "Operation BRIARWOOD II")
            self.assertIsNotNone(p_ren)
            assert p_ren is not None
            self.assertTrue(p_ren.name.endswith("_altis_Operation_BRIARWOOD_II.jsonl"))
            self.assertFalse(p_init.exists())
            self.assertTrue(p_ren.exists())
            rec.write("raw_packet", 12.0, {"k": "scan_meta"})
            # Non-placeholder name must not be renamed again
            self.assertEqual(rec.rename_if_placeholder("Altis", "Other Op"), p_ren)
            rec.close()
            self.assertEqual(len(p_ren.read_text(encoding="utf-8").splitlines()), 3)

    def test_26_friendly_blufor_ai_slice_m_ord_impact_and_uid(self) -> None:
        """Verify non-player WEST AI tracking + FOW isolation, slice_m kinematics, ord_impact linking, exact u_id matching, and shot dir."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=202, mode="AUTO")
        pipe.reset_for_epoch("ep_blu20", world="Altis", seed=202)

        pipe.step(
            {
                "k": "scan_meta",
                "t": 100.0,
                "ep": "ep_blu20",
                "resync": False,
                "world": "Altis",
                "worldSize": 30720,
                "mission": "CO33_MCo_Base",
                "opName": "BluAI20",
                "run_id": 20,
                "has_mco_op": True,
                "base_pos": [20793, 7249],
                "lambs_radio_disabled": False,
                "lambs_share_range": 60,
                "lambs_radio_shout": 60,
                "meta": {"epoch": "ep_blu20", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
                "markers": [],
                "tasks": [],
            },
            llm,
        )
        pipe.step(
            {
                "k": "scan_groups",
                "t": 101.0,
                "ep": "ep_blu20",
                "g": [
                    {
                        "gid": 1,
                        "sd": "GUER",
                        "fac": "IND_G_F",
                        "fcoef": 0.85,
                        "n": 3,
                        "p": [8620, 18260, 180],
                        "lk": False,
                        "vc": "",
                        "lrp": True,
                        "srr": True,
                        "vr": False,
                        "ldr": "I_G_Soldier_SL_F",
                        "lt": "",
                        "wp": 1,
                        "u": [
                            [8620, 18260, 90, 0, "L", 101],
                            [8621, 18260, 90, 0, "A", 102],
                            [8621, 18260, 90, 0, "", 103],
                        ],
                    },
                    {
                        "gid": 2,
                        "sd": "CIV",
                        "fac": "CIV_F",
                        "fcoef": 1.0,
                        "n": 2,
                        "p": [8640, 18250, 180],
                        "lk": False,
                        "vc": "",
                        "lrp": False,
                        "srr": False,
                        "vr": False,
                        "ldr": "C_man_1",
                        "lt": "",
                        "wp": 1,
                    },
                    {
                        "gid": 50,
                        "sd": "WEST",
                        "fac": "BLU_F",
                        "fcoef": 1.0,
                        "n": 4,
                        "p": [9200, 18300, 160],
                        "dir": 270,
                        "tdir": 285,
                        "lk": True,
                        "vc": "B_MBT_01_cannon_F",
                        "lrp": True,
                        "srr": True,
                        "vr": True,
                        "ldr": "B_crew_F",
                        "lt": "",
                        "wp": 1,
                    },
                ],
            },
            llm,
        )
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_blu20", "resync": False}, llm)
        pipe.step(
            {
                "k": "slice_a",
                "t": 104.0,
                "ep": "ep_blu20",
                "p": [{"uid": "p1", "n": "Ozan", "p": [9300, 18350, 160], "dir": 180, "tdir": 210, "vh": "B_MRAP_01_F", "vid": "2:9", "a": True}],
                "spec": [],
                "fobs": [],
                "rps": [],
            },
            llm,
        )

        # 1. Non-player WEST AI group tracked in wm + UI state, strictly isolated from sites, C2, Hat A, and ZEUS_YIELD
        self.assertIn(50, pipe.wm.groups)
        g50 = pipe.wm.groups[50]
        self.assertEqual(g50.role, "FRIENDLY")
        self.assertEqual(g50.radio_tier, "NONE")
        self.assertEqual(g50.site_id, "")
        self.assertEqual(g50.turret_dir, 285)
        self.assertNotIn(50, pipe.picture.groups)
        self.assertFalse(any(50 in s.gids for s in pipe.wm.sites.values()))
        ui = pipe.ui_snapshot(health={})
        ui_g50 = next((g for g in ui["groups"] if g["gid"] == 50), None)
        self.assertIsNotNone(ui_g50)
        assert ui_g50 is not None
        self.assertEqual(ui_g50["side"], "WEST")
        self.assertEqual(ui_g50["role"], "FRIENDLY")
        self.assertEqual(ui_g50["tdir"], 285)

        # 2. Metamorphic FOW isolation: Hat A prompt MUST NOT change when WEST AI moves or CAS jet spawns via slice_m
        hat_a_before = json.dumps(pipe.build_hat_a_payload(llm), sort_keys=True)
        pipe.step(
            {
                "k": "slice_m",
                "t": 104.0,
                "ep": "ep_blu20",
                "g": [
                    {"gid": 50, "sd": "WEST", "fac": "BLU_F", "n": 4, "p": [9160, 18310, 160], "dir": 265, "tdir": 295, "v": [-20, 5], "vc": "B_MBT_01_cannon_F", "b": "COMBAT"},
                    {"gid": 51, "sd": "WEST", "fac": "BLU_F", "orig": "zeus", "n": 1, "p": [7000, 18000, 450], "dir": 85, "v": [140, 12], "vc": "B_Plane_CAS_01_dynamicLoadout_F", "b": "COMBAT"},
                ],
                "p": [{"uid": "p1", "n": "Ozan", "p": [9280, 18355, 160], "dir": 175, "tdir": 225, "vh": "B_MRAP_01_F", "vid": "2:9"}],
            },
            llm,
        )
        hat_a_after = json.dumps(pipe.build_hat_a_payload(llm), sort_keys=True)
        self.assertEqual(hat_a_before, hat_a_after)
        self.assertIn(51, pipe.wm.groups)
        self.assertEqual(pipe.wm.groups[51].role, "FRIENDLY")
        self.assertEqual(pipe.wm.groups[50].turret_dir, 295.0)
        self.assertEqual(pipe.wm.players["p1"].turret_dir, 225.0)

        # Zeus placing/editing a WEST AI group must NOT trigger ZEUS_YIELD
        pipe.wm.last_zeus_edit_time = -999.0
        pipe.step(
            {
                "k": "events",
                "t": 107.0,
                "ep": "ep_blu20",
                "ev": [{"t": 107.0, "e": "zeus_edit", "d": {"act": "object_placed", "cls": "B_Plane_CAS_01_dynamicLoadout_F", "pos": [7000, 18000, 450], "gid": 51, "side": "WEST"}}],
            },
            llm,
        )
        self.assertFalse(pipe.fsm.is_zeus_yielding())

        # 3. CAS gun ordnance + ord_impact links end_pos/impact_t and wakes Hat B near civilians
        pipe.step(
            {
                "k": "events",
                "t": 108.0,
                "ep": "ep_blu20",
                "ev": [
                    {"t": 108.0, "e": "ordnance", "d": {"oid": 42, "k": "cannon", "air": True, "cls": "ACE_Gatling_30mm_Sub_CM51", "side": "WEST", "player": False, "gid": 51, "by": "G51", "dir": 85, "pos": [7600, 18100, 320]}},
                ],
            },
            llm,
        )
        res_imp = pipe.step(
            {
                "k": "events",
                "t": 110.2,
                "ep": "ep_blu20",
                "ev": [{"t": 110.2, "e": "ord_impact", "d": {"oid": 42, "pos": [8635, 18255, 180]}}],
            },
            llm,
        )
        ord42 = next((o for o in pipe.wm.recent_ordnance if o.get("oid") == 42), None)
        self.assertIsNotNone(ord42)
        assert ord42 is not None
        self.assertEqual(ord42["end_pos"], [8635, 18255, 180])
        self.assertAlmostEqual(ord42["impact_t"], 110.2)
        self.assertTrue(res_imp["wake_b"])

        # 4. Exact u_id pruning & captive state on overlapping unit positions + player shot dir update
        pipe.step(
            {
                "k": "events",
                "t": 112.0,
                "ep": "ep_blu20",
                "ev": [
                    {"t": 111.0, "e": "unit_killed", "d": {"gid": 1, "side": "GUER", "player": False, "u_id": 103, "pos": [8621, 18260, 180]}},
                    {"t": 111.5, "e": "ace_captive", "d": {"gid": 1, "state": True, "u_id": 102, "pos": [8621, 18260, 180]}},
                    {"t": 111.8, "e": "shot", "d": {"player": True, "uid": "p1", "name": "Ozan", "side": "WEST", "pos": [9275, 18356, 160], "dir": 300}},
                ],
            },
            llm,
        )
        rem_uids = [u[5] for u in pipe.wm.groups[1].units]
        self.assertEqual(rem_uids, [101, 102])
        self.assertEqual(pipe.wm.groups[1].units[1][3], 2)
        self.assertEqual(pipe.wm.players["p1"].turret_dir, 300.0)

        # 5. slice_m n=0 despawn tombstone marks CAS jet dead immediately; dismount clears stale units & turret_dir
        pipe.step({"k": "slice_m", "t": 114.0, "ep": "ep_blu20", "g": [{"gid": 51, "n": 0}], "p": []}, llm)
        self.assertEqual(pipe.wm.groups[51].count, 0)
        self.assertEqual(pipe.wm.groups[51].combat_effective, 0)
        self.assertTrue(pipe.wm.groups[51].locked)
        # slice_m must preserve vk-derived veh_cat when veh_cls is unchanged and not in modpack.json
        pipe.wm.groups[50].veh_cls = "Custom_Unknown_Tank_F"
        pipe.wm.groups[50].veh_cat = "ARMORED_LR"
        pipe.wm.groups[50].veh_id = "2:50"
        pipe.step({"k": "slice_m", "t": 115.0, "ep": "ep_blu20", "g": [{"gid": 50, "sd": "WEST", "fac": "BLU_F", "n": 4, "p": [9120, 18315, 160], "dir": 265, "tdir": 280, "vc": "Custom_Unknown_Tank_F", "vid": "2:50", "v": [-10, 0]}], "p": []}, llm)
        self.assertEqual(pipe.wm.groups[50].veh_cat, "ARMORED_LR")
        # Zeus deleting a vehicle clears veh_id & turret_dir immediately
        pipe.step({"k": "events", "t": 115.5, "ep": "ep_blu20", "ev": [{"t": 115.5, "e": "zeus_edit", "d": {"act": "object_deleted", "cls": "Custom_Unknown_Tank_F", "pos": [9120, 18315, 160], "gid": 50, "side": "WEST"}}]}, llm)
        self.assertEqual(pipe.wm.groups[50].veh_cls, "")
        self.assertEqual(pipe.wm.groups[50].veh_id, "")
        self.assertIsNone(pipe.wm.groups[50].turret_dir)
        pipe.wm.groups[50].veh_cls = "B_MBT_01_cannon_F"
        pipe.wm.groups[50].veh_id = "2:50"
        pipe.wm.groups[50].units = [[9200, 18300, 270, 0, "L", 501]]
        pipe.step({"k": "slice_m", "t": 116.0, "ep": "ep_blu20", "g": [{"gid": 50, "sd": "WEST", "fac": "BLU_F", "n": 4, "p": [9100, 18320, 160], "dir": 265, "vc": "", "v": [0, 0]}], "p": []}, llm)
        self.assertEqual(pipe.wm.groups[50].units, [])
        self.assertIsNone(pipe.wm.groups[50].turret_dir)
        self.assertEqual(pipe.wm.groups[50].veh_id, "")
        pipe.step({"k": "events", "t": 117.0, "ep": "ep_blu20", "ev": [{"t": 117.0, "e": "player_veh", "d": {"uid": "p1", "name": "Ozan", "in": False, "pos": [9275, 18356, 160], "dir": 90}}]}, llm)
        self.assertIsNone(pipe.wm.players["p1"].turret_dir)

    def test_27_proposal_token_tracking_and_replay_turn_dedup(self) -> None:
        """Verify per-proposal token/cost stamping and non-double-counted replay totals for multi-action turns."""
        import tempfile
        from dataclasses import asdict

        from server import build_replay_frames

        app = CuratorApp(mode="SHADOW", dry_mock=True, allow_unauthenticated=True)
        usage = {"input": 8000, "cached": 1000, "output": 200, "thought": 2000}
        parsed = {
            "rationale": "Coordinate two separate squads on northern ridge contact.",
            "actions": [
                {"kind": "noop", "reason": "hold_1"},
                {"kind": "noop", "reason": "hold_2"},
            ],
        }
        created = app.pipeline.materialize_proposals(
            "A",
            parsed,
            12000,
            app.llm,
            snap_id=7,
            t_snap=300.0,
            fsm_st="ACTIVE_CONTACT",
            dist_intel=[],
            gt="",
            usage=usage,
        )
        self.assertEqual(len(created), 2)
        self.assertEqual(created[0].input_tokens, 8000)
        self.assertEqual(created[0].cached_tokens, 1000)
        self.assertEqual(created[0].output_tokens, 200)
        self.assertEqual(created[0].thought_tokens, 2000)
        self.assertGreater(created[0].est_cost_usd, 0.0)
        # Second action from same LLM turn must not double-count tokens or cost
        self.assertEqual(created[1].input_tokens, 0)
        self.assertEqual(created[1].output_tokens, 0)
        self.assertEqual(created[1].thought_tokens, 0)
        self.assertEqual(created[1].est_cost_usd, 0.0)

        # Replay deduplicates both legacy duplicate-usage multi-action turns and new shared_turn records
        with tempfile.TemporaryDirectory() as td:
            rec_path = Path(td) / "20261223_000000_altis_TokTest.jsonl"
            p0 = asdict(created[0])
            p1 = asdict(created[1])
            # Simulate legacy recording where ProposalRecord lacked token fields and both lines had full usage
            for p_dict in (p0, p1):
                for k in ("input_tokens", "cached_tokens", "output_tokens", "thought_tokens", "est_cost_usd"):
                    p_dict.pop(k, None)
            lines = [
                {"rec": "session_header", "t": 0.0, "ep": "ep_tok", "data": {"world": "Altis", "op_name": "TokTest", "seed": 42}},
                {"rec": "proposal", "t": 300.0, "ep": "ep_tok", "data": {"proposal": p0, "usage": usage}},
                {"rec": "proposal", "t": 300.0, "ep": "ep_tok", "data": {"proposal": p1, "usage": usage}},
                {
                    "rec": "proposal",
                    "t": 420.0,
                    "ep": "ep_tok",
                    "data": {
                        "proposal": {**asdict(created[0]), "proposal_id": "prop_3", "t": 420.0, "latency_ms": 9000},
                        "usage": usage,
                    },
                },
                {
                    "rec": "proposal",
                    "t": 420.0,
                    "ep": "ep_tok",
                    "data": {
                        "proposal": {**asdict(created[1]), "proposal_id": "prop_4", "t": 420.0, "latency_ms": 9000},
                        "usage": {"input": 0, "cached": 0, "output": 0, "thought": 0, "shared_turn": True},
                    },
                },
            ]
            rec_path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            rep = build_replay_frames(rec_path, app.catalog)
            llm_m = rep["frames"][-1]["health"]["llm"]
            self.assertEqual(llm_m["calls"], 2)
            self.assertEqual(llm_m["input_tokens"], 16000)
            self.assertEqual(llm_m["cached_tokens"], 2000)
            self.assertEqual(llm_m["output_tokens"], 400)
            self.assertEqual(llm_m["thought_tokens"], 4000)
            self.assertAlmostEqual(llm_m["est_cost_usd"], round(created[0].est_cost_usd * 2, 4), places=4)
            # Legacy first-of-turn proposal is backfilled with token counts; second stays 0
            props = rep["frames"][-1]["proposals"]
            self.assertEqual(props[0]["input_tokens"], 8000)
            self.assertEqual(props[1]["input_tokens"], 0)

    def test_28_map_parity_trails_fx_modpack_and_r2_atlas(self) -> None:
        """Verify map-parity endpoints (/api/modpack, /api/trails, R2 /api/atlas fallback) and live map FX fields."""
        from http.server import BaseHTTPRequestHandler

        from atlas import IslandAtlas

        app = CuratorApp(mode="SHADOW", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        app._tile_meta_url = ""
        for pkt in _make_base_packets("ep_map28"):
            app.handle_ingest(pkt)

        # Move player >= 8m, then send gunfire, blast, ACE uncon, and fresh enemy perception
        app.handle_ingest({
            "k": "slice_a",
            "t": 160.0,
            "ep": "ep_map28",
            "p": [{"uid": "p1", "n": "Ozan", "tm": "RED", "dir": 90, "p": [7150, 16260, 100], "a": True, "vh": "", "vid": ""}],
        })
        app.handle_ingest({
            "k": "slice_b",
            "t": 161.0,
            "ep": "ep_map28",
            "fin": True,
            "g": [{
                "gid": 2,
                "sd": "GUER",
                "fac": "IND_G_F",
                "n": 4,
                "p": [7200, 16300, 100],
                "b": "COMBAT",
                "k": [["p1", 2.4, True, 160.0, 8.0, [7150, 16260, 100], 1.0]],
            }],
        })
        app.handle_ingest({
            "k": "events",
            "t": 162.0,
            "ep": "ep_map28",
            "ev": [
                {"e": "shot", "t": 161.5, "d": {"player": True, "uid": "p1", "name": "Ozan", "pos": [7150, 16260], "sup": True, "heavy": False}},
                {"e": "blast", "t": 161.7, "d": {"pos": [7190, 16290], "cls": "I_G_Offroad_01_armed_F"}},
                {"e": "ace_uncon", "t": 161.9, "d": {"uid": "p1", "name": "Ozan", "state": True, "pos": [7150, 16260]}},
            ],
        })

        snap = app.ui_state()
        self.assertEqual(snap["op_epoch"], "ep_map28")
        self.assertEqual(snap["base_pos"], [20777, 7239])
        self.assertEqual(len(snap["recent_shots"]), 1)
        self.assertTrue(snap["recent_shots"][0]["sup"])
        self.assertEqual(len(snap["recent_blasts"]), 1)
        self.assertEqual(snap["recent_blasts"][0]["cls"], "I_G_Offroad_01_armed_F")
        self.assertEqual(len(snap["recent_uncon"]), 1)
        self.assertEqual(snap["recent_uncon"][0]["name"], "Ozan")
        g2 = next(g for g in snap["groups"] if g["gid"] == 2)
        self.assertEqual(g2["behaviour"], "COMBAT")
        self.assertEqual(g2["k_pos"], [7150, 16260])

        # Stub R2 meta server returning a valid zstd-compressed atlas for a fake world
        fake_atlas_obj = {
            "world": "TestIsland",
            "worldSize": 4096,
            "grid": {"nx": 2, "ny": 2, "step": 2048, "elev_i16_b64": "AAAAAAAAAAA="},
            "locations": [],
        }
        fake_zst = zstd.compress(json.dumps(fake_atlas_obj).encode("utf-8"))

        class _StubR2Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/curator-maps/testisland.json.zst":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zstd")
                    self.send_header("Content-Length", str(len(fake_zst)))
                    self.end_headers()
                    self.wfile.write(fake_zst)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        r2_srv = ThreadingHTTPServer(("127.0.0.1", 0), _StubR2Handler)
        r2_port = r2_srv.server_address[1]
        threading.Thread(target=r2_srv.serve_forever, daemon=True).start()
        app._tile_meta_url = f"http://127.0.0.1:{r2_port}"

        ui_srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, role="ui"))
        ui_port = ui_srv.server_address[1]
        threading.Thread(target=ui_srv.serve_forever, daemon=True).start()
        try:
            IslandAtlas._cache.pop("testisland", None)
            IslandAtlas._miss_cache.pop("testisland", None)
            conn = http.client.HTTPConnection("127.0.0.1", ui_port, timeout=3)

            conn.request("GET", "/api/modpack")
            resp = conn.getresponse()
            mp_data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(resp.status, 200)
            self.assertIn("vehicles", mp_data)

            conn.request("GET", "/api/trails")
            resp = conn.getresponse()
            tr_data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(resp.status, 200)
            self.assertEqual(tr_data["op_epoch"], "ep_map28")
            self.assertGreaterEqual(len(tr_data["trails"].get("p1", [])), 2)

            conn.request("GET", "/api/atlas?world=TestIsland")
            resp = conn.getresponse()
            at_data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(resp.status, 200)
            self.assertEqual(at_data["world"], "TestIsland")
            self.assertEqual(at_data["worldSize"], 4096)

            conn.request("GET", "/api/atlas?world=NoSuchWorld99")
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 404)
            conn.close()
        finally:
            IslandAtlas._cache.pop("testisland", None)
            IslandAtlas._miss_cache.pop("testisland", None)
            ui_srv.shutdown()
            ui_srv.server_close()
            r2_srv.shutdown()
            r2_srv.server_close()

    def test_29_briarwood2_c2_fsm_firesupport_and_wake_gate(self) -> None:
        """Verify cross-faction SR leak fix, ACTIVE_CONTACT dwell/pre-battered guard, orderable fire_support filter, and Hat A zero-orderable wake gate."""
        from c2_engine import CommanderIntelItem

        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=29, mode="SHADOW")
        pipe.reset_for_epoch("ep_bw2_29", world="Altis", seed=29)

        pipe.step({
            "k": "scan_meta", "t": 100.0, "ep": "ep_bw2_29", "resync": False,
            "world": "Altis", "worldSize": 30720, "mission": "CO33_MCo_Base", "opName": "BW2_29",
            "run_id": 29, "has_mco_op": True, "base_pos": [20793, 7249],
            "lambs_radio_disabled": False, "lambs_share_range": 60, "lambs_radio_shout": 60,
            "meta": {"epoch": "ep_bw2_29", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [], "tasks": [],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 101.0, "ep": "ep_bw2_29",
            "g": [
                # G10: IND_C_F SR at Factory; G13: IND_G_F NONE shouting distance (30m) from G10; G17: IND_C_F LR 4km away (out of SR range)
                {"gid": 10, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 6, "p": [6050, 16220, 44], "lk": False, "vc": "", "lrp": False, "srr": True, "vr": False, "ldr": "I_C_Soldier_Para_1_F", "lt": "", "wp": 1},
                {"gid": 13, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 6, "p": [6075, 16230, 44], "lk": False, "vc": "", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 17, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 2, "p": [9500, 19500, 70], "lk": False, "vc": "CUP_I_MTLB_pk_SYNDIKAT", "lrp": False, "srr": True, "vr": True, "ldr": "I_C_Soldier_Para_1_F", "lt": "", "wp": 1},
                # G15: orderable SR mortar; G19: radio-less NONE mortar (should be omitted from fire_support)
                {"gid": 15, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 1, "p": [5414, 17918, 77], "lk": False, "vc": "I_G_Mortar_01_F", "lrp": False, "srr": True, "vr": False, "ma": 40, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 19, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 1, "p": [5414, 17904, 77], "lk": False, "vc": "I_G_Mortar_01_F", "lrp": False, "srr": False, "vr": False, "ma": 46, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                # G21: radio-less NONE static MG (also omitted from fire_support)
                {"gid": 21, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 1, "p": [5618, 16131, 67], "lk": False, "vc": "I_G_HMG_02_high_F", "lrp": False, "srr": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_bw2_29", "resync": False}, llm)

        # 1. Cross-faction SR leak fix: IND_C_F has live LR (G17) out of range -> neither G10 nor shouting IND_G_F G13 reaches command!
        self.assertFalse(pipe.c2.group_can_reach_command(pipe.wm.groups[10]))
        self.assertFalse(pipe.c2.group_can_reach_command(pipe.wm.groups[13]))
        # Once G17 dies, IND_C_F has no LR -> G10 falls back to SR net and G13 shouting to G10 reaches command cleanly
        pipe.wm.groups[17].count = 0
        pipe.c2.invalidate_reach_cache()
        self.assertTrue(pipe.c2.group_can_reach_command(pipe.wm.groups[10]))
        self.assertTrue(pipe.c2.group_can_reach_command(pipe.wm.groups[13]))

        # 2. Radio-less fire_support (G19 mortar, G21 static MG) omitted from Hat A fire_support; orderable G15 mortar included
        sec = pipe.picture.to_hat_a_sections(120.0)
        fs_gids = [f["gid"] for f in sec["fire_support"]]
        self.assertEqual(fs_gids, [15])

        # 3. ACTIVE_CONTACT ignores pre-existing battered sites and enforces 30s dwell before REORGANIZE
        pipe.fsm.state = "ALERT_INVESTIGATING"
        pipe.fsm.state_entered_at = 110.0
        sites_list = list(pipe.picture.sites.values())
        s_pre, s_other, s_keep = sites_list[0], sites_list[1], sites_list[2]
        s_keep.start_strength = 40
        s_keep.believed_strength = 40
        s_pre.start_strength = 10
        s_pre.believed_strength = 2
        pipe.wm.mission_time = 200.0
        c_item = CommanderIntelItem(
            intel_id="rel_t1", t=200.0, kind="contact", source_gid=15, source_site=pipe.wm.groups[15].site_id,
            faction="IND_G_F", tier="LOW", reported_pos=[5500.0, 17500.0], uncertainty_m=150.0,
            distorted_text="Contact!", ground_truth_text="gt",
        )
        tr_enter = pipe.fsm.update([c_item], [], picture=pipe.picture)
        self.assertEqual(tr_enter, ["ALERT_INVESTIGATING -> ACTIVE_CONTACT"])
        # 1 second later: pre-battered site must NOT bounce ACTIVE_CONTACT -> REORGANIZE
        pipe.wm.mission_time = 201.0
        self.assertEqual(pipe.fsm.update([], [], picture=pipe.picture), [])
        self.assertEqual(pipe.fsm.state, "ACTIVE_CONTACT")
        # A different site newly battered at +10s waits for the 30s dwell before transitioning to REORGANIZE
        s_other.start_strength = 10
        s_other.believed_strength = 3
        pipe.wm.mission_time = 210.0
        self.assertEqual(pipe.fsm.update([], [], picture=pipe.picture), [])
        pipe.wm.mission_time = 231.0
        self.assertEqual(pipe.fsm.update([], [], picture=pipe.picture), ["ACTIVE_CONTACT -> REORGANIZE"])

        # 4. Hat A wake gate skips LLM when zero orderable assets remain, then resumes immediately when one checks in
        for bg in pipe.picture.groups.values():
            bg.believed_orderable = False
        self.assertFalse(pipe.picture.has_orderable_assets())
        pipe.fsm.state = "ALERT_INVESTIGATING"
        pipe.fsm.last_hat_a_call = 0.0
        res_empty = pipe.step({"k": "slice_c", "t": 350.0, "ep": "ep_bw2_29", "fps": 50, "ai": 5}, llm)
        self.assertFalse(res_empty["wake_a"])
        # Re-enable an orderable unit -> Hat A wakes immediately on the next tick
        pipe.picture.groups[15].believed_orderable = True
        self.assertTrue(pipe.picture.has_orderable_assets())
        res_ready = pipe.step({"k": "slice_c", "t": 355.0, "ep": "ep_bw2_29", "fps": 50, "ai": 5}, llm)
        self.assertTrue(res_ready["wake_a"])

    def test_30_fast_combat_units_turret_and_shot_dedup(self) -> None:
        """Verify slice_m COMBAT u[] updates (FOW-safe), AI shot u_id anchoring, and C2/log 300m acoustic dedup."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=30, mode="SHADOW")
        pipe.reset_for_epoch("ep_30", world="Altis", seed=30)

        pipe.step(
            {
                "k": "scan_meta",
                "t": 100.0,
                "ep": "ep_30",
                "resync": False,
                "world": "Altis",
                "worldSize": 30720,
                "mission": "CO33_MCo_Base",
                "opName": "Test30",
                "run_id": 30,
                "has_mco_op": True,
                "base_pos": [20793, 7249],
                "meta": {"epoch": "ep_30", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
                "markers": [],
                "tasks": [],
            },
            llm,
        )
        pipe.step(
            {
                "k": "scan_groups",
                "t": 101.0,
                "ep": "ep_30",
                "g": [
                    {
                        "gid": 1,
                        "sd": "GUER",
                        "fac": "IND_G_F",
                        "fcoef": 0.85,
                        "n": 2,
                        "p": [5100, 16100, 50],
                        "dir": 90,
                        "b": "AWARE",
                        "lk": False,
                        "vc": "",
                        "lrp": True,
                        "srr": True,
                        "vr": False,
                        "ldr": "I_G_Soldier_SL_F",
                        "lt": "",
                        "wp": 1,
                        "u": [[5100, 16100, 90, 0, "L", 101], [5110, 16105, 90, 0, "G", 102]],
                    },
                    {
                        "gid": 2,
                        "sd": "GUER",
                        "fac": "IND_G_F",
                        "fcoef": 0.85,
                        "n": 2,
                        "p": [5200, 16100, 50],
                        "dir": 180,
                        "tdir": 180,
                        "b": "AWARE",
                        "lk": False,
                        "vc": "I_G_HMG_02_high_F",
                        "lrp": False,
                        "srr": True,
                        "vr": False,
                        "ldr": "I_G_Soldier_F",
                        "lt": "",
                        "wp": 1,
                        "u": [[5200, 16100, 180, 0, "LV", 201], [5204, 16102, 180, 0, "", 202]],
                    },
                ],
            },
            llm,
        )
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_30", "resync": False}, llm)
        pipe.step(
            {
                "k": "slice_a",
                "t": 104.0,
                "ep": "ep_30",
                "p": [
                    {"uid": "p1", "n": "Ozan", "p": [4950, 16100, 45], "dir": 90, "a": True},
                    {"uid": "p2", "n": "Bora", "p": [4965, 16108, 45], "dir": 85, "a": True},
                ],
            },
            llm,
        )

        # 1. slice_m COMBAT foot u[] and stationary static tdir update WorldModel + UI with ZERO Hat A FOW leak
        hat_a_before = json.dumps(pipe.build_hat_a_payload(llm), sort_keys=True)
        pipe.step(
            {
                "k": "slice_m",
                "t": 104.0,
                "ep": "ep_30",
                "g": [
                    {
                        "gid": 1,
                        "sd": "GUER",
                        "fac": "IND_G_F",
                        "n": 2,
                        "p": [5080, 16104, 50],
                        "dir": 270,
                        "v": [-4.0, 0.5],
                        "vc": "",
                        "b": "COMBAT",
                        "u": [[5080, 16104, 270, 0, "L", 101], [5092, 16110, 265, 0, "G", 102]],
                    },
                    {
                        "gid": 2,
                        "sd": "GUER",
                        "fac": "IND_G_F",
                        "n": 2,
                        "p": [5200, 16100, 50],
                        "dir": 180,
                        "tdir": 255,
                        "vc": "I_G_HMG_02_high_F",
                        "vid": "2:22",
                        "b": "COMBAT",
                    },
                ],
                "p": [],
            },
            llm,
        )
        self.assertEqual(hat_a_before, json.dumps(pipe.build_hat_a_payload(llm), sort_keys=True))
        self.assertEqual(pipe.wm.groups[1].units, [[5080, 16104, 270, 0, "L", 101], [5092, 16110, 265, 0, "G", 102]])
        self.assertEqual(pipe.wm.groups[2].turret_dir, 255)
        self.assertEqual(len(pipe.wm.groups[2].units), 2)

        # 2. AI shot with u_id updates only that soldier in u[] without moving multi-man group pos
        pipe.step(
            {
                "k": "events",
                "t": 109.5,
                "ep": "ep_30",
                "ev": [{"t": 109.5, "e": "shot", "d": {"player": False, "gid": 1, "u_id": 102, "side": "GUER", "dir": 240, "pos": [5088, 16114, 50]}}],
            },
            llm,
        )
        self.assertEqual(pipe.wm.groups[1].pos[:2], [5080.0, 16104.0])
        self.assertEqual(pipe.wm.groups[1].units[1][:3], [5088, 16114, 240])

        # 3. Rapid per-player shots in same 300m cell dedup C2 acoustic relays & event_log (1 relay, 1 log) while recording both shots + player anchors
        pipe.step(
            {
                "k": "events",
                "t": 112.0,
                "ep": "ep_30",
                "ev": [
                    {"t": 111.0, "e": "shot", "d": {"player": True, "uid": "p1", "name": "Ozan", "pos": [4955, 16102, 45], "dir": 92, "sup": False, "heavy": False}},
                    {"t": 111.5, "e": "shot", "d": {"player": True, "uid": "p2", "name": "Bora", "pos": [4970, 16112, 45], "dir": 88, "sup": False, "heavy": False}},
                ],
            },
            llm,
        )
        acou_relays = [r for r in pipe.c2.pending_relays.values() if r.kind == "acoustic_fire"]
        self.assertEqual(len(acou_relays), 1)
        west_shot_logs = [e for e in pipe.event_log if e["cat"] == "SHOT" and e["text"].startswith("WEST loud")]
        self.assertEqual(len(west_shot_logs), 1)
        self.assertEqual(pipe.wm.players["p1"].direction, 92)
        self.assertEqual(pipe.wm.players["p2"].direction, 88)
        self.assertGreaterEqual(len(pipe.wm.recent_shots), 3)

        # 4. Hat B payload preserves civ_killed even after 100 rapid shot events
        pipe.step(
            {
                "k": "events",
                "t": 120.0,
                "ep": "ep_30",
                "ev": [{"t": 120.0, "e": "civ_killed", "d": {"gid": 99, "pos": [4990, 16105, 45], "k_player": True}}],
            },
            llm,
        )
        flood_shots = [
            {"t": 121.0 + i * 0.2, "e": "shot", "d": {"player": False, "gid": 1, "u_id": 101, "side": "GUER", "pos": [5080, 16104, 50]}}
            for i in range(100)
        ]
        pipe.step({"k": "events", "t": 141.0, "ep": "ep_30", "ev": flood_shots}, llm)
        hb_pl = llm.build_hat_b_payload(pipe.wm, pipe.fsm)
        self.assertTrue(any(e["e"] == "civ_killed" for e in hb_pl["recent_local_events"]))

        # 5. class_names metadata merges from scan_meta + events without leaking into Hat A or recent_events
        hat_a_cn_before = json.dumps(pipe.build_hat_a_payload(llm), sort_keys=True)
        ev_cnt_before = len(pipe.wm.recent_events)
        pipe.step(
            {
                "k": "events",
                "t": 141.0,
                "ep": "ep_30",
                "ev": [
                    {
                        "t": 141.0,
                        "e": "class_names",
                        "d": {
                            "CUP_arifle_Mk17_STD_FG": "Mk 17 Standard (Grip)",
                            "CUP_I_Hilux_DSHKM_IND_G_F": "Hilux (DShKM)",
                        },
                    },
                ],
            },
            llm,
        )
        self.assertEqual(hat_a_cn_before, json.dumps(pipe.build_hat_a_payload(llm), sort_keys=True))
        self.assertEqual(len(pipe.wm.recent_events), ev_cnt_before)
        ui_cn = pipe.ui_snapshot(health={})
        self.assertEqual(ui_cn["class_names"]["CUP_arifle_Mk17_STD_FG"], "Mk 17 Standard (Grip)")
        self.assertEqual(ui_cn["class_names"]["CUP_I_Hilux_DSHKM_IND_G_F"], "Hilux (DShKM)")

    def test_31_defaults_hydration_and_sse_guard(self) -> None:
        """Verify scan_meta.defaults cleanly hydrates omitted slice_a/slice_b fields (including reversion to default), SSE skips ui_state when idle, and close timeout is 40s."""
        import inspect
        import queue
        import tempfile

        from recorder import OpRecorder
        from schemas import UiSnapshot
        from server import CuratorApp
        from world_model import WorldModel

        # 1. Recorder close timeout doubled to 40s while keeping ZSTD_LEVEL = 19
        sig = inspect.signature(OpRecorder.close)
        self.assertEqual(sig.parameters["wait_timeout_s"].default, 40.0)

        # 2. scan_meta.defaults hydration in WorldModel resets fields back to default when omitted on later sweeps
        wm = WorldModel(ModpackCatalog.load(), seed=1337)
        slice_a_defs = {"a": True, "u": False, "ca": False, "bv": 6, "bl": 0, "ow": 0, "fr": False, "lm": False, "pn": 0, "md": 0, "sp": 0, "vh": "", "vid": "", "vd": 0, "vf": 0, "spc": False, "tm": "MAIN"}
        slice_b_defs = {"uc": 0, "cap": 0, "b": "AWARE", "lk": False, "lt": "", "ut": "", "vc": "", "vk": "", "lrp": False, "srr": True, "vr": False, "nvg": False, "at": False, "vmob": True, "vgun": True, "ma": -1, "qt": False, "orig": "mission", "fcoef": -1, "k": []}
        wm.ingest_packet({
            "k": "scan_meta",
            "t": 100.0,
            "ep": "ep_31",
            "world": "Altis",
            "worldSize": 30720,
            "opName": "DefaultsTest",
            "base_pos": [4000, 14000],
            "defaults": {"slice_a": slice_a_defs, "slice_b": slice_b_defs},
        })
        wm.ingest_packet({
            "k": "scan_groups",
            "t": 100.0,
            "g": [{
                "gid": 1,
                "sd": "GUER",
                "fac": "IND_G_F",
                "n": 3,
                "eff": 2,
                "uc": 1,
                "p": [5000, 16000, 40],
                "dir": 90,
                "u": [[5000, 16000, 90, 0, "L", 1]],
                "b": "COMBAT",
                "lt": "taskAssault",
                "vc": "CUP_I_Hilux_unarmed_IND_G_F",
                "srr": False,
                "qt": True,
                "k": [["Ozan", 3.0, True, 99.0, 2.0, [4900, 16000, 40], 1.0, ""]],
            }],
        })
        g1 = wm.groups[1]
        self.assertEqual(g1.unconscious, 1)
        self.assertEqual(g1.behaviour, "COMBAT")
        self.assertEqual(g1.lambs_tactic, "taskAssault")
        self.assertFalse(g1.has_sr_radio)
        self.assertTrue(g1.scripted_qrf_active)
        self.assertEqual(len(g1.perceptions), 1)

        # Next sweep omits fields that reverted to default -> must reset, not keep stale state
        wm.ingest_packet({
            "k": "slice_b",
            "t": 115.0,
            "sw": 1,
            "fin": True,
            "g": [{
                "gid": 1,
                "sd": "GUER",
                "fac": "IND_G_F",
                "n": 3,
                "eff": 3,
                "p": [5010, 16005, 40],
                "dir": 95,
                "u": [[5010, 16005, 95, 0, "L", 1]],
            }],
        })
        self.assertEqual(g1.unconscious, 0)
        self.assertEqual(g1.behaviour, "AWARE")
        self.assertEqual(g1.lambs_tactic, "")
        self.assertTrue(g1.has_sr_radio)
        self.assertFalse(g1.scripted_qrf_active)
        self.assertEqual(g1.perceptions, [])

        # slice_a player defaults hydrate cleanly (on-foot vf=0, bv=6.0, a=True, tm=MAIN)
        wm.ingest_packet({
            "k": "slice_a",
            "t": 116.0,
            "p": [{"uid": "p1", "n": "Ozan", "grp": "Alpha", "p": [4900, 16000, 40], "dir": 180}],
            "spec": [],
            "fobs": [],
            "rps": [],
        })
        p1 = wm.players["p1"]
        self.assertTrue(p1.alive)
        self.assertEqual(p1.blood_volume, 6.0)
        self.assertEqual(p1.veh_fuel, 0.0)
        self.assertEqual(p1.team, "MAIN")

        # 3. CuratorApp.broadcast_state() skips ui_state() when no SSE clients are connected
        with tempfile.TemporaryDirectory() as td:
            app = CuratorApp(dry_mock=True, allow_unauthenticated=True)
            app.recorder = OpRecorder(out_dir=Path(td), enabled=False)
            ui_calls = 0
            orig_ui_state = app.ui_state

            def counted_ui_state() -> UiSnapshot:
                nonlocal ui_calls
                ui_calls += 1
                return orig_ui_state()

            app.ui_state = counted_ui_state  # type: ignore[method-assign]
            app.broadcast_state()
            self.assertEqual(ui_calls, 0)

            q: queue.Queue[str] = queue.Queue(maxsize=4)
            app.sse_clients.append(q)
            app.broadcast_state()
            self.assertEqual(ui_calls, 1)
            self.assertFalse(q.empty())

    def test_32_legacy_shot_upsampler(self) -> None:
        """Opt-in seeded legacy shot upsampler: deterministic, never expands lone suppressed shots, auto-skips modern recordings."""
        import tempfile

        from replay import LegacyShotUpsampler, recording_has_modern_shots

        def expand_once(seed: int) -> list[dict]:
            ups = LegacyShotUpsampler(seed)
            ups.observe({"k": "slice_b", "g": [{"gid": 5, "n": 6}]})
            ups.observe({"k": "slice_a", "p": [
                {"uid": "p1", "n": "A", "grp": "Squad 1", "p": [6000, 16000, 40]},
                {"uid": "p2", "n": "B", "grp": "Squad 1", "p": [6010, 16005, 40]},
                {"uid": "p3", "n": "C", "grp": "Squad 1", "p": [6020, 16010, 40]},
            ]})
            pkt = {"k": "events", "t": 100.0, "ev": [
                {"e": "shot", "t": 100.0, "d": {"player": False, "sup": False, "heavy": False, "gid": 5, "side": "GUER", "pos": [6300, 16200, 50]}},
                {"e": "shot", "t": 100.0, "d": {"player": True, "sup": True, "heavy": False, "uid": "p1", "name": "A", "pos": [6000, 16000, 40]}},
                {"e": "unit_killed", "t": 100.0, "d": {"gid": 5, "side": "GUER", "pos": [6300, 16200, 50]}},
            ]}
            return ups.expand(pkt)["ev"]

        ev_a = expand_once(42)
        self.assertEqual(ev_a, expand_once(42))
        self.assertGreater(len([e for e in ev_a if e["e"] == "shot" and not e["d"].get("player")]), 1)
        sup_synth = [e for e in ev_a if e["e"] == "shot" and e["d"].get("player")]
        self.assertTrue(all(e["d"].get("sup") and e["d"].get("uid") == "p1" for e in sup_synth))
        self.assertLessEqual(len(sup_synth), 2)
        self.assertEqual(sum(1 for e in ev_a if e["e"] == "unit_killed"), 1)

        with tempfile.TemporaryDirectory() as td:
            legacy = Path(td) / "legacy.jsonl"
            modern = Path(td) / "modern.jsonl"
            legacy.write_text(json.dumps({"rec": "raw_packet", "t": 1, "data": {"k": "events", "ev": [{"e": "shot", "t": 1, "d": {"player": False, "gid": 1, "pos": [1, 1, 1]}}]}}) + "\n", encoding="utf-8")
            modern.write_text(json.dumps({"rec": "raw_packet", "t": 1, "data": {"k": "events", "ev": [{"e": "shot", "t": 1, "d": {"player": False, "gid": 1, "u_id": 7, "pos": [1, 1, 1]}}]}}) + "\n", encoding="utf-8")
            self.assertFalse(recording_has_modern_shots(legacy))
            self.assertTrue(recording_has_modern_shots(modern))
            s_mod = run_replay(modern, no_llm=True, seed=1337, upsample_legacy_shots=True)
            self.assertEqual(s_mod["upsample_legacy_shots"]["status"], "skipped_modern_recording")
            s_off = run_replay(legacy, no_llm=True, seed=1337)
            self.assertEqual(s_off["upsample_legacy_shots"]["status"], "off")

    def _factory_scenario(self, mode: str, lkr_live: bool = False) -> tuple[CuratorPipeline, GeminiCuratorClient]:
        """BW2-like Kore-Negades factory: offset NAI task, compound core, two satellite roadblocks, pins, hidden mortar compound."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=3232, mode=mode)
        pipe.reset_for_epoch("ep_bf32", world="Altis", seed=3232)
        meta_pkt: dict = {
            "k": "scan_meta", "t": 100.0, "ep": "ep_bf32", "resync": False, "world": "Altis", "worldSize": 30720,
            "mission": "CO33_MCo_Base", "opName": "BF32", "has_mco_op": True, "base_pos": [20793, 7249],
            "lambs_radio_disabled": False, "lambs_share_range": 60, "lambs_radio_shout": 60,
            "meta": {"epoch": "ep_bf32", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
            "markers": [{"id": "mco_nai_obj_factory", "pos": [5993, 15983], "sh": "ELLIPSE", "sz": [550, 550]}],
            "tasks": [["obj_factory", "CREATED", "Destroy VBIED Workshop", "", [5993, 15983]]],
        }
        if lkr_live:
            meta_pkt["defaults"] = {"slice_b": {"lk": False, "lkr": "", "b": "AWARE", "srr": True, "k": []}}
        pipe.step(meta_pkt, llm)

        def grp(gid: int, n: int, pos: list[float], lk: bool = False, vc: str = "", fac: str = "IND_G_F", **kw: object) -> dict:
            row = {"gid": gid, "sd": "GUER", "fac": fac, "fcoef": 0.85, "n": n, "p": [pos[0], pos[1], 50], "lk": lk, "vc": vc, "srr": False, "lrp": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1}
            row.update(kw)
            return row

        groups = [
            grp(101, 5, [6213, 16229], lk=True, fac="IND_C_F"),
            grp(102, 7, [6125, 16258], lt="taskPatrol", wp=4, fac="IND_C_F"),
            grp(103, 4, [6225, 16267], lk=True, fac="IND_C_F"),
            grp(104, 1, [5618, 16131], vc="I_G_HMG_02_high_F"),
            grp(105, 4, [5612, 16140], lk=True),
            grp(106, 1, [6800, 16053], vc="I_G_HMG_02_high_F"),
            grp(107, 4, [6793, 16062], lk=True, at=True),
            grp(108, 4, [6837, 16050], lk=True),
            grp(109, 1, [5831, 16115], lk=True),
            grp(110, 2, [6310, 16548], lk=True),
            grp(111, 3, [7029, 16449], lk=True),
            grp(112, 1, [5414, 17918], vc="I_G_Mortar_01_F"),
            grp(113, 1, [5414, 17904], vc="I_G_Mortar_01_F"),
            grp(114, 4, [5388, 17905], lk=True),
            grp(115, 7, [5423, 17873], lt="taskPatrol", wp=4),
            {"gid": 120, "sd": "WEST", "fac": "BLU_F", "n": 4, "p": [6160, 16310, 50], "lk": True, "vc": "", "ldr": "B_Soldier_F"},
            {"gid": 121, "sd": "CIV", "fac": "CIV_F", "n": 1, "p": [6170, 16320, 50], "lk": False, "vc": "", "ldr": "C_man_1"},
        ]
        if lkr_live:
            live_lkr = {111: "sleeper", 109: "triggerman", 110: "spotter"}
            for g in groups:
                if g["gid"] in live_lkr:
                    g["lkr"] = live_lkr[g["gid"]]
                elif g["gid"] in (101, 103, 105, 107, 108, 114):
                    g["lkr"] = "pinned"
        pipe.step({"k": "scan_groups", "t": 101.0, "ep": "ep_bf32", "g": groups}, llm)
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_bf32", "resync": False}, llm)
        pipe.step({"k": "slice_a", "t": 150.0, "ep": "ep_bf32", "spec": [], "fobs": [], "rps": [], "p": [
            {"uid": f"p{i}", "n": f"P{i}", "p": [6050 + i * 10, 16420, 45], "a": True} for i in range(3)
        ]}, llm)
        return pipe, llm

    def _feed_battle(self, pipe: CuratorPipeline, llm: GeminiCuratorClient, t0: float, t1: float, pos: list[float]) -> list[dict]:
        reacts: list[dict] = []
        t = t0
        i = 0
        while t <= t1:
            ev = [
                {"e": "shot", "t": t, "d": {"player": True, "sup": False, "heavy": False, "uid": f"p{i % 3}", "name": f"P{i % 3}", "pos": [pos[0] - 40, pos[1] + 60, 45]}},
                {"e": "shot", "t": t, "d": {"player": False, "sup": False, "heavy": False, "gid": 101, "side": "GUER", "pos": [pos[0], pos[1], 45]}},
            ]
            res = pipe.step({"k": "events", "t": t, "ep": pipe.wm.epoch, "ev": ev}, llm)
            reacts.extend(res["local_reacts"])
            t += 4.0
            i += 1
        return reacts

    def test_33_battlefield_sensing_lock_reasons_and_objectives(self) -> None:
        """Raw-stream battles (AI shots before C2 throttle), sup/sustain guards, WEST/CIV isolation, objective anchoring & lock classes."""
        from battlefield import Battlefield

        pipe, llm = self._factory_scenario("SHADOW")
        wm = pipe.wm
        # Objective anchoring: offset NAI task anchors onto the defended compound, hidden mortar compound recognized
        obj = wm.objectives["obj_factory"]
        self.assertLess(math.hypot(obj.anchor[0] - 6188, obj.anchor[1] - 16251), 60.0)
        self.assertTrue(any(o.source == "hidden" and math.hypot(o.anchor[0] - 5410, o.anchor[1] - 17900) < 60.0 for o in wm.objectives.values()))
        # Legacy lock classes (no `lkr`): satellites releasable; core / triggerman / spotter / town pins stay put
        lc = {gid: wm.groups[gid].lock_class for gid in (101, 103, 105, 107, 108, 109, 110, 111, 114)}
        self.assertEqual(lc[101], "core")
        self.assertEqual(lc[103], "core")
        self.assertEqual(lc[105], "satellite")
        self.assertEqual(lc[107], "satellite")
        self.assertEqual(lc[108], "satellite")
        self.assertEqual(lc[109], "triggerman")
        self.assertEqual(lc[110], "spotter")
        self.assertEqual(lc[111], "pinned")
        self.assertEqual(lc[114], "core")
        self.assertFalse(wm.lkr_live)

        # Live `lkr` parsing (scan_meta defaults) wins over legacy heuristics
        pipe_live, _ = self._factory_scenario("SHADOW", lkr_live=True)
        self.assertTrue(pipe_live.wm.lkr_live)
        self.assertEqual(pipe_live.wm.groups[111].lock_class, "sleeper")
        self.assertEqual(pipe_live.wm.groups[109].lock_class, "triggerman")
        self.assertEqual(pipe_live.wm.groups[105].lock_class, "satellite")
        self.assertEqual(pipe_live.wm.groups[101].lock_class, "core")

        # AI-only gunfire opens a battle (raw stream, not the C2 player-only acoustic path); CIV shots are ignored
        bf = Battlefield(wm)
        bf.ingest([
            {"type": "shot", "t": 200.0, "data": {"player": False, "gid": 101, "side": "GUER", "pos": [6150, 16300, 45]}},
            {"type": "shot", "t": 200.5, "data": {"player": False, "gid": 120, "side": "WEST", "pos": [6160, 16310, 45]}},
            {"type": "shot", "t": 201.0, "data": {"player": False, "gid": 121, "side": "CIV", "pos": [9000, 9000, 45]}},
        ])
        self.assertEqual(len(bf.battles), 1)
        b0 = next(iter(bf.battles.values()))
        self.assertIn("w120", b0.attackers)
        self.assertIn(101, b0.defenders)
        # Short loud burst (< 28 s) is not sustained
        bf.ingest([{"type": "shot", "t": 200.0 + k * 2, "data": {"player": True, "uid": "p1", "pos": [6110, 16360, 45]}} for k in range(8)])
        self.assertFalse(b0.ever_sustained)
        bf.ingest([{"type": "shot", "t": 216.0 + k * 3, "data": {"player": True, "uid": "p1", "pos": [6110, 16360, 45]}} for k in range(6)])
        self.assertTrue(b0.ever_sustained)

        # Suppressed-only fire is audible to ~175 m only (quiet wipes stay silent for distant listeners)
        bf_sup = Battlefield(wm)
        bf_sup.los = lambda *a, **k: True  # type: ignore[method-assign]
        bf_sup.ingest([{"type": "shot", "t": 300.0 + k * 3, "data": {"player": True, "sup": True, "uid": "p1", "pos": [6600, 16200, 45]}} for k in range(20)])
        bf_sup.update(360.0)
        self.assertFalse(any(aw.level > 0 for gid, aw in bf_sup.awareness.items() if math.hypot(wm.groups[gid].pos[0] - 6600, wm.groups[gid].pos[1] - 16200) > 200.0))
        self.assertFalse(any(b.ever_sustained for b in bf_sup.battles.values()))

        # Radio-less groups hear a sustained battle; WEST friendly AI and CIV never get awareness
        pipe.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        self._feed_battle(pipe, llm, 200.0, 320.0, [6150, 16300])
        aw = pipe.battlefield.awareness
        self.assertGreaterEqual(aw[107].level, 2)
        self.assertGreaterEqual(aw[105].level, 2)
        self.assertNotIn(120, aw)
        self.assertNotIn(121, aw)
        self.assertFalse(any(it.kind == "battle" for it in pipe.c2.commander_inbox))

    def test_34_local_reactions_modes_guards_and_rollback(self) -> None:
        """Cells release satellites to cover a holding objective, statics stay on LOS, core braces, guards and rollback hold."""
        pipe, llm = self._factory_scenario("ASSISTANT")
        pipe.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        reacts = self._feed_battle(pipe, llm, 200.0, 320.0, [6150, 16300])
        by = {(r["group_id"], r["reaction"]): r for r in reacts}
        self.assertIn((107, "release_and_cover"), by)
        self.assertIn((108, "release_and_cover"), by)
        self.assertIn((105, "release_and_cover"), by)
        self.assertIn((106, "brace"), by)  # static with LOS to the objective stays on the gun
        self.assertIn((101, "brace"), by)
        self.assertIn((110, "brace"), by)
        self.assertIn((102, "march_to_guns"), by)
        self.assertFalse(any(r["group_id"] in (109, 111, 120, 121) for r in reacts))  # triggerman / legacy town pin / WEST / CIV
        self.assertTrue(all(r["executed"] for r in reacts))
        rel = by[(107, "release_and_cover")]
        anchor = pipe.wm.objectives["obj_factory"].anchor
        self.assertLess(abs(math.hypot(rel["pos"][0] - anchor[0], rel["pos"][1] - anchor[1]) - 130.0), 3.0)
        # One reaction per group per battle (no repeats on later evaluations)
        more = self._feed_battle(pipe, llm, 324.0, 360.0, [6150, 16300])
        self.assertFalse(any(r["group_id"] == 107 for r in more))

        # Rollback on SQF reject restores order bookkeeping and lets the scheduler retry after a backoff
        g107 = pipe.wm.groups[107]
        act = {k: rel[k] for k in ("kind", "group_id", "reaction", "pos", "dismount", "battle_id", "prev_reaction")}
        pipe.fsm.record_dispatched("lr_test", act, pipe.wm.mission_time)
        self.assertEqual(g107.last_order_kind, "local_react")
        pipe.fsm.rollback_dispatched("lr_test", picture=pipe.picture)
        self.assertEqual(g107.last_order_time, -999.0)
        self.assertNotEqual(pipe.reactions.done.get((107, rel["battle_id"])), "release_and_cover")
        self.assertGreater(pipe.reactions.backoff[107], pipe.wm.mission_time)

        # No-LOS static crew in a releasing cell dismounts and joins
        pipe2, llm2 = self._factory_scenario("ASSISTANT")
        pipe2.battlefield.los = lambda *a, **k: False  # type: ignore[method-assign]
        r2 = self._feed_battle(pipe2, llm2, 200.0, 320.0, [6150, 16300])
        st = [r for r in r2 if r["group_id"] == 106]
        self.assertTrue(st and st[0]["reaction"] == "release_and_cover" and st[0]["dismount"])

        # SHADOW: log-only (never executed); CRITICAL_CASUALTIES: no release / march (no-dogpile)
        pipe3, llm3 = self._factory_scenario("SHADOW")
        pipe3.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        r3 = self._feed_battle(pipe3, llm3, 200.0, 320.0, [6150, 16300])
        self.assertTrue(r3 and not any(r["executed"] for r in r3))
        pipe4, llm4 = self._factory_scenario("AUTO")
        pipe4.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        pipe4.step({"k": "slice_a", "t": 190.0, "ep": "ep_bf32", "spec": [], "fobs": [], "rps": [], "p": [
            {"uid": f"p{i}", "n": f"P{i}", "p": [6050 + i * 10, 16420, 45], "a": True, "u": i < 2} for i in range(3)
        ]}, llm4)
        self.assertEqual(pipe4.wm.ace_medical_summary()["band"], "CRITICAL_CASUALTIES")
        r4 = self._feed_battle(pipe4, llm4, 200.0, 320.0, [6150, 16300])
        self.assertFalse(any(r["reaction"] in ("release_and_cover", "march_to_guns") for r in r4))
        self.assertTrue(any(r["group_id"] == 107 and r["reaction"] == "brace" for r in r4))

        # Zeus-touched groups are skipped; braced locked groups relax once the battle goes quiet
        pipe5, llm5 = self._factory_scenario("AUTO")
        pipe5.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        pipe5.wm.zeus_touched_gids[108] = 150.0
        r5 = self._feed_battle(pipe5, llm5, 200.0, 320.0, [6150, 16300])
        self.assertFalse(any(r["group_id"] == 108 for r in r5))
        relax: list[dict] = []
        for k in range(12):
            res = pipe5.step({"k": "events", "t": 600.0 + k * 30.0, "ep": "ep_bf32", "ev": []}, llm5)
            relax.extend(r for r in res["local_reacts"] if r["reaction"] == "relax")
        self.assertTrue(any(r["group_id"] == 101 for r in relax))

    def test_35_hat_a_battle_reports_intel_and_site_trim(self) -> None:
        """Radio listeners deliver battle-level intel (valid intel_id for relays), digest tracks coarse battle state, sites are trimmed."""
        pipe, llm = self._factory_scenario("SHADOW")
        pipe.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        # Give the W roadblock static crew and the Kore SW team radios (SR) so HQ hears the battle
        for gid in (106, 107):
            pipe.wm.groups[gid].has_sr_radio = True
            pipe.wm.groups[gid].radio_tier = "SR"
        pipe.wm.groups[102].has_sr_radio = True
        pipe.wm.groups[102].radio_tier = "SR"
        pipe.picture.groups[102].radio = "SR"
        pipe.picture.groups[102].believed_orderable = True
        self._feed_battle(pipe, llm, 200.0, 400.0, [6150, 16300])
        for k in range(4):
            pipe.step({"k": "events", "t": 404.0 + k * 20.0, "ep": "ep_bf32", "ev": []}, llm)
        battles = [it for it in pipe.c2.commander_inbox if it.kind == "battle"]
        self.assertTrue(battles)
        self.assertEqual(pipe.c2.get_intel_by_id(battles[-1].intel_id), battles[-1])
        payload = pipe.build_hat_a_payload(llm)
        self.assertTrue(payload["battles"])
        bview = payload["battles"][0]
        self.assertIn(bview["intel_id"], [it.intel_id for it in battles])
        ok, rsn = pipe.fsm.validate_action("A", {"kind": "relay_radio_intel", "from_group": 107, "to_group": 106, "intel_id": bview["intel_id"]}, 1)
        self.assertTrue(ok, rsn)
        # Digest ignores ticking age_s but tracks coarse (battle_id, trend, defender_state)
        d1 = pipe.hat_a_digest(payload)
        aged = copy.deepcopy(payload)
        aged["battles"][0]["age_s"] += 50
        self.assertEqual(d1, pipe.hat_a_digest(aged))
        aged["battles"][0]["defender_state"] = "retreating"
        self.assertNotEqual(d1, pipe.hat_a_digest(aged))
        # Two-tier sites: orderable home site keeps full detail; quiet distant NO_RADIO sites are omitted or stubbed
        sites = {s["site_id"]: s for s in payload["sites"]}
        home = pipe.wm.groups[102].site_id
        self.assertIn("neighbors", sites[home])
        hidden_site = pipe.wm.groups[115].site_id
        self.assertTrue(hidden_site not in sites or "neighbors" not in sites[hidden_site])
        self.assertEqual(bview["faction"], battles[-1].faction)

    def test_36_review_remediation_guards(self) -> None:
        """Verify garrison/done-core locks, immediate task rebuilds, PAUSED/SHADOW->AUTO upgrades, quiet battle cues, digest stability, and sorted upsampler."""
        from c2_engine import CommanderIntelItem
        from replay import LegacyShotUpsampler

        # 1. Upsampler keeps event timestamps strictly monotonic
        ups = LegacyShotUpsampler(99)
        ups.observe({"k": "slice_b", "g": [{"gid": 5, "n": 6}]})
        ev_sorted = ups.expand({"k": "events", "t": 100.0, "ev": [
            {"e": "shot", "t": 99.0, "d": {"player": False, "gid": 5, "side": "GUER", "pos": [6300, 16200, 50]}},
            {"e": "shot", "t": 100.0, "d": {"player": False, "gid": 5, "side": "GUER", "pos": [6300, 16200, 50]}},
        ]})["ev"]
        ts_list = [float(e["t"]) for e in ev_sorted]
        self.assertEqual(ts_list, sorted(ts_list))

        # 2. Live `garrison` stays put; completed objective's core guards never re-parent to a 516 m neighbor objective
        pipe, llm = self._factory_scenario("SHADOW", lkr_live=True)
        pipe.step({
            "k": "scan_groups", "t": 101.5, "ep": "ep_bf32",
            "g": [
                {"gid": 130, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 4, "p": [6500, 16200, 50], "lk": True, "lkr": "garrison", "vc": "", "srr": False, "lrp": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 131, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 5, "p": [4235, 15012, 18], "lk": True, "lkr": "pinned", "vc": "", "srr": False, "lrp": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 132, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 5, "p": [4568, 15411, 266], "lk": True, "lkr": "pinned", "vc": "", "srr": False, "lrp": False, "vr": False, "ldr": "I_G_officer_F", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({"k": "events", "t": 103.0, "ep": "ep_bf32", "ev": [
            {"e": "task_state", "t": 103.0, "d": {"id": "obj_pp", "state": "ASSIGNED", "title": "Power Plant", "pos": [4195, 15055]}},
            {"e": "task_state", "t": 103.0, "d": {"id": "obj_magos", "state": "CREATED", "title": "Magos", "pos": [4565, 15415]}},
        ]}, llm)
        self.assertEqual(pipe.wm.groups[130].lock_class, "garrison")
        self.assertEqual(pipe.wm.groups[131].lock_class, "core")
        # Complete obj_pp via task_state event (without waiting for slice_b) -> G131 stays core, NOT satellite of obj_magos (516 m away)
        pipe.step({"k": "events", "t": 110.0, "ep": "ep_bf32", "ev": [
            {"e": "task_state", "t": 110.0, "d": {"id": "obj_pp", "state": "SUCCEEDED", "title": "Power Plant", "pos": [4195, 15055]}},
        ]}, llm)
        self.assertNotIn("obj_pp", pipe.wm.objectives)
        self.assertEqual(pipe.wm.groups[131].objective_role, "done_core")
        self.assertEqual(pipe.wm.groups[131].lock_class, "core")

        # 3. PAUSED skips reactions without burning them; SHADOW -> AUTO upgrades unexecuted reactions and skips orphan relax
        pipe_m, llm_m = self._factory_scenario("PAUSED")
        pipe_m.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        r_paused = self._feed_battle(pipe_m, llm_m, 200.0, 260.0, [6150, 16300])
        self.assertEqual(r_paused, [])
        pipe_m.fsm.mode = "SHADOW"
        r_shadow = self._feed_battle(pipe_m, llm_m, 264.0, 320.0, [6150, 16300])
        self.assertTrue(any(r["group_id"] == 107 and r["reaction"] == "release_and_cover" and not r["executed"] for r in r_shadow))
        pipe_m.fsm.mode = "AUTO"
        r_auto = self._feed_battle(pipe_m, llm_m, 324.0, 332.0, [6150, 16300])
        self.assertTrue(any(r["group_id"] == 107 and r["reaction"] == "release_and_cover" and r["executed"] for r in r_auto))

        # 4. Quiet battle & local_move reports stay passive (no jumpiness spike, no FSM alert reset, no standalone wake); digest ignores site detail/stub flip
        quiet_btl = CommanderIntelItem(
            intel_id="btl_q1", t=500.0, kind="battle", source_gid=102, source_site=pipe.wm.groups[102].site_id,
            faction="IND_C_F", tier="LOW", reported_pos=[6150, 16300], uncertainty_m=200.0,
            distorted_text="Quiet", ground_truth_text="Quiet", battle_id="bt_q", battle_trend="quiet", battle_state="holding", battle_intensity="light",
        )
        local_mv = CommanderIntelItem(
            intel_id="lmv_1", t=500.0, kind="local_move", source_gid=102, source_site=pipe.wm.groups[102].site_id,
            faction="IND_C_F", tier="LOW", reported_pos=[6150, 16300], uncertainty_m=50.0,
            distorted_text="Moving", ground_truth_text="Moving",
        )
        pipe.fsm.state = "LIVING_WORLD"
        pipe.fsm.last_hat_a_call = 400.0
        self.assertFalse(pipe.fsm.has_waking_intel([quiet_btl, local_mv]))
        self.assertFalse(pipe.fsm.should_wake_hat_a([quiet_btl, local_mv], has_urgent_note=False))
        self.assertEqual(pipe.fsm.update([quiet_btl, local_mv], [], pipe.picture), [])
        p_full = pipe.build_hat_a_payload(llm)
        p_stub = copy.deepcopy(p_full)
        for s in p_stub["sites"]:
            for k in ("terrain", "road", "landmarks", "high_ground", "assets", "neighbors", "cohesion", "report_age_s"):
                s.pop(k, None)
        self.assertEqual(pipe.hat_a_digest(p_full), pipe.hat_a_digest(p_stub))

    def test_37_live_audit_fixes(self) -> None:
        """Verify retreat stability, locked static/looter order, hidden HVT low-scale, mode/rollback guards, quiet delivery, and flare range."""
        # 1. No false retreating on casualty / reinforcement arrival / 2 km roamer; real mobile withdrawal DOES trigger retreating
        pipe, llm = self._factory_scenario("AUTO", lkr_live=True)
        pipe.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        self._feed_battle(pipe, llm, 200.0, 260.0, [6150, 16300])
        b = next(iter(pipe.battlefield.battles.values()))
        self.assertEqual(pipe.battlefield.defender_state(b, 260.0), "holding")
        # Kill core group 103 while 101 & 102 stay put -> must NOT fake retreating
        pipe.wm.groups[103].count = 0
        pipe.wm.groups[103].explicit_eff = 0
        pipe.battlefield.update(270.0)
        self.assertNotEqual(pipe.battlefield.defender_state(b, 270.0), "retreating")
        # Move surviving mobile core defender G102 260 m away over 40 s -> genuine retreating
        pipe.wm.groups[102].pos = [6440.0, 16440.0, 50.0]
        pipe.battlefield.update(305.0)
        self.assertEqual(pipe.battlefield.defender_state(b, 305.0), "retreating")

        # 2. Locked static mortar never reacts; locked static HMG respects LOS/dismount; locked IND_L_F looters never release; low-scale hidden HVT recognized
        pipe2, llm2 = self._factory_scenario("AUTO", lkr_live=True)
        pipe2.battlefield.los = lambda *a, **k: False  # type: ignore[method-assign]
        pipe2.step({
            "k": "scan_groups", "t": 101.5, "ep": "ep_bf32",
            "g": [
                {"gid": 140, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 1, "p": [6800, 16058, 50], "lk": True, "lkr": "pinned", "vc": "I_G_Mortar_01_F", "srr": False, "lrp": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 141, "sd": "GUER", "fac": "IND_G_F", "fcoef": 0.85, "n": 1, "p": [6798, 16055, 50], "lk": True, "lkr": "pinned", "vc": "I_G_HMG_02_high_F", "srr": False, "lrp": False, "vr": False, "ldr": "I_G_Soldier_F", "lt": "", "wp": 1},
                {"gid": 142, "sd": "GUER", "fac": "IND_L_F", "fcoef": 0.85, "n": 4, "p": [6810, 16060, 50], "lk": True, "lkr": "pinned", "vc": "", "srr": False, "lrp": False, "vr": False, "ldr": "I_L_Criminal_SG_F", "lt": "", "wp": 1},
                {"gid": 145, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 3, "p": [9726, 22280, 20], "lk": True, "lkr": "hvt", "vc": "", "srr": False, "lrp": False, "vr": False, "ldr": "I_C_Soldier_Para_2_F", "lt": "", "wp": 1},
                {"gid": 146, "sd": "GUER", "fac": "IND_C_F", "fcoef": 0.85, "n": 3, "p": [9708, 22270, 20], "lk": False, "lkr": "", "vc": "", "srr": False, "lrp": False, "vr": False, "ldr": "I_C_Soldier_Bandit_1_F", "lt": "taskPatrol", "wp": 4},
            ],
        }, llm2)
        pipe2.wm.rebuild_sites()
        self.assertTrue(any(o.source == "hidden" and math.hypot(o.anchor[0] - 9717, o.anchor[1] - 22275) < 60.0 for o in pipe2.wm.objectives.values()))
        r2 = self._feed_battle(pipe2, llm2, 200.0, 320.0, [6150, 16300])
        self.assertFalse(any(r["group_id"] == 140 for r in r2))
        r141 = [r for r in r2 if r["group_id"] == 141]
        self.assertTrue(r141 and r141[-1]["reaction"] == "release_and_cover" and r141[-1]["dismount"])
        r142 = [r for r in r2 if r["group_id"] == 142]
        self.assertTrue(r142 and all(r["reaction"] == "brace" for r in r142))

        # 3. AUTO brace -> SHADOW release_and_cover -> AUTO executes release_and_cover; rollback from upgrade restores braced; relax respects backoff
        pipe3, llm3 = self._factory_scenario("AUTO", lkr_live=True)
        pipe3.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        # Under CRITICAL_CASUALTIES, G107 braces in AUTO (no release yet)
        pipe3.step({"k": "slice_a", "t": 195.0, "ep": "ep_bf32", "spec": [], "fobs": [], "rps": [], "p": [
            {"uid": f"p{i}", "n": f"P{i}", "p": [6050 + i * 10, 16420, 45], "a": True, "u": i < 2} for i in range(3)
        ]}, llm3)
        pipe3.step({"k": "events", "t": 200.0, "ep": "ep_bf32", "ev": [
            {"e": "blast", "t": 200.0, "d": {"pos": [6150, 16300, 45], "cls": ""}},
        ]}, llm3)
        self.assertIn(107, pipe3.reactions.braced_exec)
        # Players stabilize while in SHADOW -> shadow upgrades G107 to release_and_cover without erasing executed brace
        pipe3.fsm.mode = "SHADOW"
        r_sh = list(pipe3.step({"k": "slice_a", "t": 205.0, "ep": "ep_bf32", "spec": [], "fobs": [], "rps": [], "p": [
            {"uid": f"p{i}", "n": f"P{i}", "p": [6050 + i * 10, 16420, 45], "a": True, "u": False} for i in range(3)
        ]}, llm3)["local_reacts"])
        r_sh.extend(self._feed_battle(pipe3, llm3, 210.0, 270.0, [6150, 16300]))
        self.assertTrue(any(r["group_id"] == 107 and r["reaction"] == "release_and_cover" and not r["executed"] for r in r_sh))
        self.assertIn(107, pipe3.reactions.braced_exec)  # shadow must not erase executed brace
        pipe3.fsm.mode = "AUTO"
        r_au = self._feed_battle(pipe3, llm3, 274.0, 282.0, [6150, 16300])
        rel107 = [r for r in r_au if r["group_id"] == 107 and r["reaction"] == "release_and_cover" and r["executed"]]
        self.assertTrue(rel107)
        # Rollback failed upgrade -> restores braced state
        pipe3.reactions.rollback({"gid": 107, "battle_id": rel107[0]["battle_id"], "reaction": "release_and_cover", "prev_reaction": "brace"})
        self.assertIn(107, pipe3.reactions.braced_exec)
        # Relax rollback sets backoff and prevents 5s spam
        pipe3.reactions.rollback({"gid": 107, "battle_id": rel107[0]["battle_id"], "reaction": "relax", "prev_reaction": "brace"})
        pipe3.wm.mission_time = 900.0
        pipe3.reactions.backoff[107] = 960.0
        pipe3.battlefield.eval_seq += 1
        r_bk = pipe3.reactions.collect(905.0, execute=True)
        self.assertFalse(any(r["group_id"] == 107 and r["reaction"] == "relax" for r in r_bk))

        # 4. Quiet battle report delivers after active fight stops (even <120s after last active report) and quiet battle does not mutate hat_a_digest
        pipe4, llm4 = self._factory_scenario("SHADOW", lkr_live=True)
        pipe4.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        pipe4.wm.groups[106].has_sr_radio = True
        pipe4.wm.groups[106].radio_tier = "SR"
        pipe4.wm.groups[102].has_sr_radio = True
        pipe4.wm.groups[102].radio_tier = "SR"
        pipe4.picture.groups[102].radio = "SR"
        pipe4.picture.groups[102].believed_orderable = True
        self._feed_battle(pipe4, llm4, 200.0, 260.0, [6150, 16300])
        for k in range(1, 25):
            pipe4.step({"k": "events", "t": 260.0 + k * 10.0, "ep": "ep_bf32", "ev": []}, llm4)
        quiet_reports = [it for it in pipe4.c2.commander_inbox if it.kind == "battle" and it.battle_trend == "quiet"]
        self.assertTrue(quiet_reports)
        p_with_q = pipe4.build_hat_a_payload(llm4)
        p_no_q = copy.deepcopy(p_with_q)
        p_no_q["battles"] = []
        self.assertEqual(pipe4.hat_a_digest(p_with_q), pipe4.hat_a_digest(p_no_q))

        # 5. Night flare visible beyond 3200 m (3600 m <= VIS_FLARE_M = 4000 m)
        pipe5, llm5 = self._factory_scenario("SHADOW", lkr_live=True)
        pipe5.wm.sun = 0.0
        pipe5.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        pipe5.step({"k": "events", "t": 200.0, "ep": "ep_bf32", "ev": [
            {"e": "shot", "t": 200.0, "d": {"player": True, "uid": "p1", "pos": [6150, 16300, 45]}},
            {"e": "ordnance", "t": 201.0, "d": {"k": "flare", "pos": [6150, 16300, 150]}},
        ]}, llm5)
        pipe5.wm.groups[115].pos = [6150.0, 19900.0, 50.0]  # 3600 m N of flare
        pipe5.battlefield.update(206.0)
        self.assertIn(115, pipe5.battlefield.awareness)
        self.assertEqual(pipe5.battlefield.awareness[115].saw, "flare")

    def test_38_skybreaker_regional_commander_fixes(self) -> None:
        """Verify overwatch lock, 800m site orbit, AA non-dismount, local march cap, CONCERNED->ALERTED stand_to, locked relay, and regional Hat A picture."""
        from typing import Any

        from c2_engine import CommanderIntelItem

        pipe = CuratorPipeline(self.catalog, seed=1337, mode="AUTO")
        llm = GeminiCuratorClient(dry_mock=True)
        # Two objectives (Telos @ 16072,16920 & Airbase @ 14326,16300), Terminal reserve @ 14600,16750 (520m from Airbase),
        # and Power Plant checkpoint @ 15410,16238 (951m from Telos — outside 800m orbit!)
        pipe.step({
            "k": "scan_meta", "t": 10.0, "ep": "ep_sb38", "world": "Altis", "worldSize": 30720,
            "mission": "mco_altis", "opName": "SKYBREAKER_TEST", "hasMcoOp": True,
            "basePos": [20776, 7214, 0], "sun": 1.0, "fog": 0.0, "shout": 60.0,
            "tasks": [
                ["MCO_T1", "ASSIGNED", "Telos", "", [16072, 16920]],
                ["MCO_T3", "CREATED", "Airbase", "", [14326, 16300]],
            ],
            "markers": [], "enemySides": ["EAST"],
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 11.0, "ep": "ep_sb38",
            "g": [
                # Telos core: garrison + ZU-23 + 1-man AA spotter (6m from ZU-23) + elevated watchtower + mobile squad
                {"gid": 1, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 4, "p": [16072, 16920, 15], "lk": True, "lkr": "garrison", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "", "wp": 1},
                {"gid": 2, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 1, "p": [16180, 16815, 15], "lk": False, "lkr": "", "vc": "CUP_O_ZU23_SLA", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier", "rnk": "PRIVATE", "lt": "", "wp": 1},
                {"gid": 3, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 1, "p": [16184, 16819, 15], "lk": True, "lkr": "pinned", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier", "rnk": "PRIVATE", "lt": "", "wp": 1},
                {"gid": 4, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 1, "p": [16108, 16829, 19], "lk": True, "lkr": "overwatch", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier", "rnk": "PRIVATE", "lt": "", "wp": 1},
                {"gid": 5, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 6, "p": [16068, 16950, 15], "lk": False, "lkr": "", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "taskGarrison", "wp": 2},
                # Power Plant checkpoint (~950m SW of Telos — must stay unanchored as a whole site)
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 1, "p": [15382, 16224, 10], "lk": False, "lkr": "", "vc": "CUP_O_DSHKM_SLA", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier", "rnk": "PRIVATE", "lt": "", "wp": 1},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 3, "p": [15405, 16231, 10], "lk": False, "lkr": "", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "taskPatrol", "wp": 4},
                {"gid": 12, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 2, "p": [15493, 16283, 45], "lk": True, "lkr": "overwatch", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "", "wp": 1},
                # Terminal reserve (~520m NE of Airbase — satellite of MCO_T3, Tower #2 is overwatch)
                {"gid": 20, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 2, "p": [14530, 16710, 35], "lk": True, "lkr": "overwatch", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "", "wp": 1},
                {"gid": 21, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 6, "p": [14595, 16777, 18], "lk": False, "lkr": "", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "taskGarrison", "wp": 2},
                {"gid": 22, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 3, "p": [14649, 16753, 18], "lk": False, "lkr": "", "vc": "CUP_O_BTR80A_SLA", "srr": True, "lrp": False, "vr": True, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "", "wp": 6},
                # Airbase core (HVT + sleeper + explicit triggerman + mobile patrol)
                {"gid": 30, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 3, "p": [14326, 16300, 30], "lk": True, "lkr": "hvt", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Officer", "rnk": "CAPTAIN", "lt": "", "wp": 1},
                {"gid": 31, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 5, "p": [14350, 16260, 18], "lk": False, "lkr": "", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "taskPatrol", "wp": 4},
                {"gid": 32, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 3, "p": [14340, 16310, 18], "lk": True, "lkr": "sleeper", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "", "wp": 1},
                # Lone ground 1-man pin away from objectives & static guns -> generic triggerman
                {"gid": 40, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 1, "p": [17500, 17500, 10], "lk": True, "lkr": "pinned", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier", "rnk": "PRIVATE", "lt": "", "wp": 1},
                # Satellite ZU-23 AA gun + ground satellite guard squad (500m from Telos) -> ground squad releases, AA gun must NOT dismount!
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 1, "p": [16072, 16420, 15], "lk": False, "lkr": "", "vc": "CUP_O_ZU23_SLA", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier", "rnk": "PRIVATE", "lt": "", "wp": 1},
                {"gid": 51, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 4, "p": [16080, 16425, 15], "lk": True, "lkr": "pinned", "vc": "", "srr": True, "lrp": False, "vr": False, "ldr": "CUP_O_SLA_Soldier_SL", "rnk": "SERGEANT", "lt": "", "wp": 1},
            ],
        }, llm)
        pipe.step({
            "k": "scan_assets", "t": 12.0, "ep": "ep_sb38",
            "a": [
                ["CUP_O_BRDM2_HQ_SLA", [16084, 16971], 0, 0, 0.0],
                ["CUP_O_ZU23_SLA", [16180, 16815], 1, 0, 0.0],
                ["CUP_O_Mi24_D_Dynamic_SLA", [14348, 16347], 0, 0, 0.0],
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 13.0, "ep": "ep_sb38"}, llm)
        pipe.battlefield.los = lambda *a, **k: False  # type: ignore[method-assign]

        # 1. Verify orbit, overwatch, AA spotter vs lone triggerman classification, and site roles/assets
        self.assertEqual(pipe.wm.groups[3].lock_class, "core")        # AA spotter inside Telos -> braces
        self.assertEqual(pipe.wm.groups[4].lock_class, "overwatch")   # Watchtower -> braces, never releases
        self.assertEqual(pipe.wm.groups[10].objective_id, "")         # Power Plant whole site > 800m -> unanchored
        self.assertEqual(pipe.wm.groups[11].objective_id, "")
        self.assertEqual(pipe.wm.groups[12].objective_id, "")
        self.assertEqual(pipe.wm.groups[12].lock_class, "overwatch")  # 61m Solar Tower
        self.assertEqual(pipe.wm.groups[20].objective_id, "MCO_T3")   # Terminal 520m from Airbase
        self.assertEqual(pipe.wm.groups[20].lock_class, "overwatch")  # Airport Tower #2 -> never climbs down
        self.assertEqual(pipe.wm.groups[40].lock_class, "triggerman") # Lone ground pin away from guns/obj
        self.assertEqual(pipe.wm.groups[51].lock_class, "satellite")  # Ground roadblock 500m S of Telos

        telos_bs = pipe.picture.sites[pipe.wm.groups[1].site_id]
        air_bs = pipe.picture.sites[pipe.wm.groups[30].site_id]
        term_bs = pipe.picture.sites[pipe.wm.groups[21].site_id]
        self.assertEqual(air_bs.site_role, "hq_airbase")
        self.assertEqual(telos_bs.site_role, "fortified_post")
        self.assertEqual(term_bs.site_role, "mobile_reserve")
        self.assertTrue(any("COMMAND_VEH" in a for a in telos_bs.assets))
        self.assertTrue(any("AA_GUN" in a for a in telos_bs.assets))

        # 2. Sustained assault + blast at Telos:
        #    - Watchtower G4 & AA spotter G3 brace
        #    - Power Plant G10/G11/G12 stay at Power Plant (G11 > 800m foot cap -> stand_to, G10/G12 brace, NO release/march!)
        #    - Satellite ground roadblock G51 releases, while ZU-23 G50 next to it NEVER dismounts!
        #    - Airbase G31 (~1.9km away) gets CONCERNED stand_to (stored as stand_to_aware) and upgrades cleanly to ALERTED!
        pipe.step({"k": "slice_a", "t": 195.0, "ep": "ep_sb38", "spec": [], "fobs": [], "rps": [], "p": [
            {"uid": f"p{i}", "n": f"P{i}", "p": [15980 + i * 5, 16860, 15], "a": True} for i in range(4)
        ]}, llm)
        all_lr: list[dict[str, Any]] = []
        for dt in range(0, 100, 5):
            t = 200.0 + dt
            evs: list[dict[str, Any]] = [
                {"e": "shot", "t": t, "d": {"player": True, "uid": "p0", "name": "P0", "pos": [15980, 16860, 15]}},
                {"e": "shot", "t": t, "d": {"player": True, "uid": "p1", "name": "P1", "pos": [15985, 16860, 15]}},
            ]
            if dt == 15:
                evs.append({"e": "blast", "t": t, "d": {"id": "b_telos", "cls": "CUP_O_BRDM2_HQ_SLA", "lc": 0, "pos": [16084, 16971, 15]}})
            res = pipe.step({"k": "events", "t": t, "ep": "ep_sb38", "ev": evs}, llm)
            all_lr.extend(res["local_reacts"])

        by_gid: dict[int, list[dict[str, Any]]] = {}
        for lr in all_lr:
            by_gid.setdefault(int(lr["group_id"]), []).append(lr)
        self.assertTrue(by_gid.get(3) and by_gid[3][0]["reaction"] == "brace")
        self.assertTrue(by_gid.get(4) and by_gid[4][0]["reaction"] == "brace")
        self.assertTrue(by_gid.get(51) and any(r["reaction"] == "release_and_cover" for r in by_gid[51]))
        self.assertTrue(by_gid.get(50) and all(r["reaction"] == "brace" and not r["dismount"] for r in by_gid[50]))
        self.assertTrue(by_gid.get(10) and all(r["reaction"] == "brace" for r in by_gid[10]))
        self.assertTrue(by_gid.get(11) and all(r["reaction"] == "stand_to" for r in by_gid[11]))
        self.assertTrue(by_gid.get(12) and all(r["reaction"] == "brace" for r in by_gid[12]))
        self.assertFalse(by_gid.get(40))
        self.assertTrue(by_gid.get(31) and by_gid[31][0]["reaction"] == "stand_to" and by_gid[31][0]["level"] == "CONCERNED")
        b_id = by_gid[31][0]["battle_id"]
        self.assertEqual(pipe.reactions.done_exec.get((31, b_id)), "stand_to_aware")
        # Rollback CONCERNED stand_to clears stand_to_aware
        pipe.reactions.rollback({"gid": 31, "battle_id": b_id, "reaction": "stand_to", "level": "CONCERNED", "prev_reaction": ""})
        self.assertNotIn((31, b_id), pipe.reactions.done_exec)

        # 3. relay_radio_intel allowed to LOCKED core/garrison/HVT/overwatch, blocked on sleeper & triggerman
        intel_item = next(it for it in pipe.c2.commander_inbox if it.kind != "local_move")
        ok_gar, rsn_gar = pipe.fsm.validate_action("A", {"kind": "relay_radio_intel", "from_group": 1, "to_group": 30, "intel_id": intel_item.intel_id}, 1)
        self.assertTrue(ok_gar, rsn_gar)
        ok_slp, rsn_slp = pipe.fsm.validate_action("A", {"kind": "relay_radio_intel", "from_group": 1, "to_group": 32, "intel_id": intel_item.intel_id}, 1)
        self.assertFalse(ok_slp)
        self.assertIn("sleeper", rsn_slp)
        ok_tm, rsn_tm = pipe.fsm.validate_action("A", {"kind": "relay_radio_intel", "from_group": 1, "to_group": 40, "intel_id": intel_item.intel_id}, 1)
        self.assertFalse(ok_tm)
        self.assertIn("triggerman", rsn_tm)

        # 4. Hat A payload: commander_brief, op_timeline, local_move cap <= 2, garrison_gids excludes sleeper
        for i in range(6):
            pipe.picture.apply_delivered_intel(CommanderIntelItem(
                intel_id=f"lmv_spam_{i}", t=310.0 + i, kind="local_move", source_gid=5,
                source_site=telos_bs.site_id, faction="CUP_O_SLA", tier="NORM",
                reported_pos=[15980, 16860], uncertainty_m=50.0, distorted_text="Moving", ground_truth_text="Moving",
            ))
        pay = pipe.build_hat_a_payload(llm)
        lmv_shown = [it for it in pay["fog_of_war_intel"] if it["kind"] == "local_move"]
        self.assertLessEqual(len(lmv_shown), 2)
        self.assertIn("commander_brief", pay)
        self.assertIn("Sahrani Liberation Army", pay["commander_brief"]["factions"][0])
        self.assertTrue(pay["op_timeline"])
        air_site_row = next(s for s in pay["sites"] if s["site_id"] == air_bs.site_id)
        self.assertIn(30, air_site_row.get("garrison_gids", []))
        self.assertNotIn(32, air_site_row.get("garrison_gids", []))

    def test_39_auto_mode_multi_op_edge_cases(self) -> None:
        """AUTO-mode multi-op hardening: Hat A overrides local_react, withdraw protection, UAV tier isolation, QRF timeline dedup, queue burst, GUER & epoch reset."""
        from typing import Any

        from gemini_client import HAT_A_SCHEMA
        from server import CuratorApp

        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=39, mode="AUTO")
        pipe.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]

        # 1. Mixed EAST (CUP_O_TK NORM) + hovering OPF_F HIGH UAV + GUER (IND_F NORM) op
        pipe.step({
            "k": "scan_meta", "t": 0.0, "ep": "ep_multi39", "world": "Altis", "worldSize": 30720,
            "enemy_sides": ["EAST", "GUER"], "base_pos": [20776, 7214], "sun": 0.05,
            "defaults": {"slice_b": {"lkr": "", "srr": True, "b": "AWARE", "lk": False}},
            "tasks": [["t_1", "ASSIGNED", "Clear Rodopoli", "Clear town", [18750, 16600]]],
            "markers": [], "meta": {"opStartTime": 0.0},
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 1.0, "ep": "ep_multi39",
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_TK", "fcoef": 1.0, "n": 4, "eff": 4, "p": [18750, 16600, 30], "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_TK", "fcoef": 1.0, "n": 4, "eff": 4, "p": [18780, 16620, 30], "srr": True, "lrp": True, "wp": 1},
                {"gid": 12, "sd": "EAST", "fac": "OPF_F", "fcoef": 1.15, "n": 2, "eff": 2, "p": [18760, 16610, 140], "vc": "O_UAV_01_F", "vk": "UAV_SENSOR", "lk": True, "lkr": "sleeper", "srr": True, "lrp": True},
                {"gid": 20, "sd": "GUER", "fac": "IND_F", "fcoef": 1.0, "n": 4, "eff": 4, "p": [10950, 13430, 20], "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 21, "sd": "GUER", "fac": "IND_F", "fcoef": 1.0, "n": 2, "eff": 2, "p": [10960, 13440, 20], "srr": True, "lk": True, "lkr": "garrison"},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 2.0, "ep": "ep_multi39", "resync": False}, llm)

        # Hovering HIGH-tier UAV_SENSOR must NOT inflate CUP_O_TK NORM site tier to HIGH
        rodo_site = pipe.wm.sites[pipe.wm.groups[10].site_id]
        self.assertEqual(rodo_site.tier, "NORM")
        self.assertEqual(pipe.picture.sites[rodo_site.site_id].tier, "NORM")

        # 2. Hat A supersedes uncoordinated local_react (no spurious group_cooldown), while repeat Hat A order IS cooled down
        pipe.wm.mission_time = 200.0
        pipe.fsm.record_dispatched("lr_10", {"kind": "local_react", "group_id": 10, "reaction": "march_to_guns", "pos": [18600, 16500], "battle_id": "bt_1", "level": "ALERTED"}, 200.0)
        self.assertEqual(pipe.wm.groups[10].last_order_kind, "local_react")
        ok_override, rsn_override = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 10, "order": "creep_flank", "pos": [18620, 16520], "radius": 100}, 1)
        self.assertTrue(ok_override, rsn_override)
        pipe.fsm.record_dispatched("act_10", {"kind": "task_maneuver_group", "group_id": 10, "order": "creep_flank", "pos": [18620, 16520]}, 205.0)
        ok_repeat, rsn_repeat = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 10, "order": "hunt_area", "pos": [18620, 16520], "radius": 100}, 1)
        self.assertFalse(ok_repeat)
        self.assertTrue(rsn_repeat.startswith("group_cooldown"))

        # 3. Squad ordered to tactical_withdraw by Hat A must NOT be marched back into combat by local_react for 600s
        pipe.fsm.record_dispatched("act_wd11", {"kind": "tactical_withdraw", "group_id": 11, "pos": [19100, 16800]}, 210.0)
        pipe.step({"k": "slice_a", "t": 400.0, "ep": "ep_multi39", "spec": [], "fobs": [], "rps": [], "p": [
            {"uid": f"p{i}", "n": f"P{i}", "p": [18550 + i * 5, 16500, 25], "a": True} for i in range(4)
        ]}, llm)
        lr_after_wd: list[dict[str, Any]] = []
        for dt in range(0, 60, 5):
            t = 410.0 + dt
            res = pipe.step({"k": "events", "t": t, "ep": "ep_multi39", "ev": [
                {"e": "shot", "t": t, "d": {"player": True, "uid": "p0", "name": "P0", "pos": [18550, 16500, 25]}},
                {"e": "shot", "t": t, "d": {"player": True, "uid": "p1", "name": "P1", "pos": [18555, 16500, 25]}},
            ]}, llm)
            lr_after_wd.extend(res["local_reacts"])
        self.assertFalse(any(r["group_id"] == 11 for r in lr_after_wd))

        # 4. Multi-group dynamic QRF wave consolidates into 1 op_timeline entry per sector
        pipe.step({
            "k": "slice_b", "t": 500.0, "ep": "ep_multi39", "sw": 1, "fin": True,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_TK", "n": 4, "eff": 4, "p": [18750, 16600, 30], "srr": True, "lrp": True},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_TK", "n": 4, "eff": 4, "p": [18780, 16620, 30], "srr": True, "lrp": True},
                {"gid": 20, "sd": "GUER", "fac": "IND_F", "n": 4, "eff": 4, "p": [10950, 13430, 20], "srr": True, "lrp": True},
                {"gid": 21, "sd": "GUER", "fac": "IND_F", "n": 2, "eff": 2, "p": [10960, 13440, 20], "srr": True, "lk": True, "lkr": "garrison"},
                {"gid": 90, "sd": "EAST", "fac": "CUP_O_TK", "n": 3, "eff": 3, "p": [14450, 17615, 20], "vc": "CUP_O_BTR80A_SLA", "vk": "ARMORED_LR", "qt": True, "srr": True, "lrp": True},
                {"gid": 91, "sd": "EAST", "fac": "CUP_O_TK", "n": 1, "eff": 1, "p": [14460, 17620, 20], "vc": "CUP_O_Ural_Open_SLA", "vk": "TRANSPORT", "qt": True, "srr": True, "lrp": True},
                {"gid": 92, "sd": "EAST", "fac": "CUP_O_TK", "n": 6, "eff": 6, "p": [14460, 17620, 20], "vc": "CUP_O_Ural_Open_SLA", "vk": "TRANSPORT", "qt": True, "srr": True, "lrp": True},
            ],
        }, llm)
        qrf_tl = [ev for ev in pipe.picture.op_timeline if ev["key"].startswith("qrf:")]
        self.assertEqual(len(qrf_tl), 1)

        # 5. GUER (IND_F) works cleanly in AUTO mode & HAT_A_SCHEMA documents pos for flares/mortars
        ok_guer, rsn_guer = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 20, "order": "patrol_shift", "pos": [10850, 13350], "radius": 100}, 1)
        self.assertTrue(ok_guer, rsn_guer)
        schema_any: dict[str, Any] = HAT_A_SCHEMA
        pos_desc = str(schema_any["properties"]["actions"]["items"]["properties"]["pos"].get("description", ""))
        self.assertIn("fire_signal_flare", pos_desc)
        self.assertIn("modulate_mortar", pos_desc)

        # 6. CuratorApp handles 100-command burst without overflow & surfaces SQF err:order_no_comms in AUTO recent_history
        app = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        app._llm_busy = True
        app.handle_ingest({"k": "scan_meta", "t": 0.0, "ep": "ep_app39", "world": "Altis", "worldSize": 30720, "base_pos": [0, 0], "meta": {"opStartTime": 0.0}})
        app.handle_ingest({"k": "scan_groups", "t": 1.0, "ep": "ep_app39", "g": [{"gid": 5, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [14000, 16000, 20], "srr": True, "lrp": True}]})
        app.handle_ingest({"k": "scan_done", "t": 2.0, "ep": "ep_app39", "resync": False})
        with app.lock:
            for i in range(100):
                app._enqueue_cmd_locked({"op": "action", "kind": "local_react", "action_id": f"burst_{i}", "group_id": 5, "reaction": "brace", "pos": [14000, 16000]})
            self.assertEqual(len(app.command_queue), 100)
        created = app.pipeline.materialize_proposals(
            "A",
            {"rationale": "Shift G5.", "actions": [{"kind": "task_maneuver_group", "group_id": 5, "order": "patrol_shift", "pos": [14100, 16050], "radius": 100}]},
            50, llm, snap_id=1, t_snap=10.0, fsm_st="ACTIVE_CONTACT", dist_intel=[], gt="",
        )
        with app.lock:
            created[0].action_id = app._dispatch_action_locked(created[0].action, 1, 10.0)
        app.handle_ingest({"k": "action_audit", "t": 12.0, "ep": "ep_app39", "action_id": created[0].action_id, "kind": "task_maneuver_group", "ok": False, "reason": "order_no_comms"})
        hist = app.pipeline.build_hat_a_payload(llm)["recent_history"]
        self.assertTrue(any(h["status"] == "REJECTED" and h.get("reason") == "order_no_comms" for h in hist))

        # 7. Epoch switch resets battlefield, reactions, picture, fsm & command_queue cleanly
        app.handle_ingest({"k": "scan_meta", "t": 5.0, "ep": "ep_app39_next", "world": "Altis", "worldSize": 30720, "base_pos": [0, 0], "meta": {"opStartTime": 5.0}})
        self.assertEqual(len(app.command_queue), 0)
        self.assertEqual(len(app.pipeline.battlefield.battles), 0)
        self.assertEqual(len(app.pipeline.picture.op_timeline), 0)
        self.assertEqual(app.fsm.state, "STAGING")

    def test_40_qrf_handoff_busy_wake_and_mortar_guards(self) -> None:
        """QRF dismount re-anchor & check-in graduation, queued Hat A wake under _llm_busy, mortar ammo_types & friendly danger-close."""
        import time

        from server import CuratorApp

        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=40, mode="AUTO")
        pipe.step({
            "k": "scan_meta", "t": 0.0, "ep": "ep_40", "world": "Altis", "worldSize": 30720,
            "enemy_sides": ["EAST"], "base_pos": [20776, 7214], "sun": 0.6,
            "defaults": {"slice_b": {"lkr": "", "srr": True, "b": "AWARE", "lk": False, "qt": False, "mt": []}},
            "tasks": [["t_1", "ASSIGNED", "Clear Rodopoli", "Clear town", [18750, 16600]]],
            "markers": [], "meta": {"opStartTime": 0.0},
        }, llm)
        pipe.step({
            "k": "scan_groups", "t": 1.0, "ep": "ep_40",
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 4, "eff": 4, "p": [18750, 16600, 30], "u": [[18750, 16600, 0, 0, "L", 1]], "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 1, "eff": 0, "cap": 1, "p": [18980, 16600, 30], "u": [[18980, 16600, 0, 2, "L", 2]], "lk": True, "lkr": "captive", "srr": False},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 2, "eff": 2, "p": [18000, 16000, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 8, "mt": ["he"], "srr": True, "lrp": True},
            ],
        }, llm)
        pipe.step({"k": "scan_done", "t": 2.0, "ep": "ep_40", "resync": False}, llm)

        # 1. Dynamic QRF spawns 4.4km away in truck -> checked in as SCRIPTED_QRF, not yet orderable
        pipe.step({
            "k": "slice_b", "t": 120.0, "ep": "ep_40", "sw": 1, "fin": True,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18750, 16600, 30], "u": [[18750, 16600, 0, 0, "L", 1]], "srr": True, "lrp": True},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "n": 1, "eff": 0, "cap": 1, "p": [18980, 16600, 30], "u": [[18980, 16600, 0, 2, "L", 2]], "lk": True, "lkr": "captive", "srr": False},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "n": 2, "eff": 2, "p": [18000, 16000, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 8, "mt": ["he"], "srr": True, "lrp": True},
                {"gid": 92, "sd": "EAST", "fac": "CUP_O_SLA", "n": 6, "eff": 6, "p": [14460, 17620, 20], "vc": "CUP_O_Ural_Open_SLA", "vk": "TRANSPORT", "qt": True, "srr": True, "lrp": True},
            ],
        }, llm)
        self.assertEqual(pipe.wm.groups[92].role, "SCRIPTED_QRF")
        self.assertTrue(pipe.picture.groups[92].is_locked_or_qrf)
        self.assertFalse(any(g["gid"] == 92 for g in pipe.build_hat_a_payload(llm)["available_groups"]))
        ok_pre, rsn_pre = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 92, "order": "hunt_area", "pos": [18650, 16550], "radius": 120}, 1)
        self.assertFalse(ok_pre)
        self.assertIn("SCRIPTED_QRF", rsn_pre)

        # Dismount at AO -> start_pos re-anchors to AO, picture unlocks G92, empty spawn site pruned, maneuver passes leash
        old_qrf_sid = pipe.picture.groups[92].site_id
        pipe.step({
            "k": "slice_b", "t": 240.0, "ep": "ep_40", "sw": 2, "fin": True,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18750, 16600, 30], "u": [[18750, 16600, 0, 0, "L", 1]], "srr": True, "lrp": True},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "n": 1, "eff": 0, "cap": 1, "p": [18980, 16600, 30], "u": [[18980, 16600, 0, 2, "L", 2]], "lk": True, "lkr": "captive", "srr": False},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "n": 2, "eff": 2, "p": [18000, 16000, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 8, "mt": ["he"], "srr": True, "lrp": True},
                {"gid": 92, "sd": "EAST", "fac": "CUP_O_SLA", "n": 6, "eff": 6, "p": [18760, 16610, 30], "vc": "", "vk": "", "qt": False, "srr": True, "lrp": True},
            ],
        }, llm)
        self.assertEqual(pipe.wm.groups[92].role, "MOBILE_RESERVE")
        self.assertEqual(pipe.wm.groups[92].start_pos[:2], [18760.0, 16610.0])
        self.assertFalse(pipe.picture.groups[92].is_locked_or_qrf)
        self.assertEqual(pipe.picture.groups[92].start_pos, [18760, 16610])
        self.assertEqual(pipe.picture.groups[92].veh_cls, "")
        self.assertNotIn(old_qrf_sid, pipe.picture.sites)
        pay = pipe.build_hat_a_payload(llm)
        self.assertTrue(any(g["gid"] == 92 for g in pay["available_groups"]))
        ok_post, rsn_post = pipe.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 92, "order": "hunt_area", "pos": [18650, 16550], "radius": 120}, 2)
        self.assertTrue(ok_post, rsn_post)

        # 2. Mortar ammo_types in Hat A payload + round-type validation + friendly OPFOR danger-close guard
        fs50 = next(f for f in pay["fire_support"] if f["gid"] == 50)
        self.assertEqual(fs50.get("ammo_types"), ["he"])
        ok_ill, rsn_ill = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "illum", "pos": [18500, 16500], "group_id": 50, "rounds": 2}, 2)
        self.assertFalse(ok_ill)
        self.assertEqual(rsn_ill, "mortar_no_ammo_type:illum")
        ok_dc, rsn_dc = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "suppress", "pos": [18720, 16600], "group_id": 50, "rounds": 2}, 2)
        self.assertFalse(ok_dc)
        self.assertTrue(rsn_dc.startswith("mortar_danger_close:"))
        # Clear of live OPFOR (only handcuffed captive G11 is within 80m) -> allowed
        ok_clr, rsn_clr = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "suppress", "pos": [18950, 16600], "group_id": 50, "rounds": 2}, 2)
        self.assertTrue(ok_clr, rsn_clr)
        # Smoke over friendly OPFOR IS allowed when mortar carries smoke rounds
        pipe.wm.groups[50].mortar_types = ["he", "smoke", "illum"]
        ok_smk, rsn_smk = pipe.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "smoke", "pos": [18720, 16600], "group_id": 50, "rounds": 2}, 2)
        self.assertTrue(ok_smk, rsn_smk)

        # 3. Parallel Hat A + Hat B turns (barrier proves true overlap) + same-hat busy wake queuing
        app = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        app.handle_ingest({"k": "scan_meta", "t": 0.0, "ep": "ep_app40", "world": "Altis", "worldSize": 30720, "base_pos": [0, 0], "meta": {"opStartTime": 0.0}})
        app.handle_ingest({
            "k": "scan_groups", "t": 1.0, "ep": "ep_app40",
            "g": [
                {"gid": 5, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [14000, 16000, 20], "srr": True, "lrp": True},
                {"gid": 6, "sd": "CIV", "fac": "CIV_F", "n": 3, "eff": 3, "p": [14100, 16050, 20]},
            ],
        })
        app.handle_ingest({"k": "scan_done", "t": 2.0, "ep": "ep_app40", "resync": False})
        app.fsm.state = "ACTIVE_CONTACT"
        app.wm.mission_time = 200.0

        # Barrier(2) only releases if Hat A and Hat B are genuinely inside llm.decide() at the same time
        barrier = threading.Barrier(2, timeout=2.0)
        orig_decide = app.llm.decide
        seen_hats: list[str] = []
        seen_lock = threading.Lock()

        def _parallel_decide(hat: str, payload: dict[str, object]) -> tuple[dict[str, object], int, dict[str, object]]:
            with seen_lock:
                seen_hats.append(hat)
                use_barrier = len(seen_hats) <= 2
            if use_barrier:
                barrier.wait()
            return orig_decide(hat, payload)

        app.llm.decide = _parallel_decide  # type: ignore[method-assign]
        # Single packet wakes BOTH Hat A (ACTIVE_CONTACT cadence) and Hat B (civ_killed) simultaneously
        app.handle_ingest({"k": "events", "t": 205.0, "ep": "ep_app40", "ev": [{"t": 205.0, "e": "civ_killed", "d": {"gid": 6, "pos": [14100, 16050, 20], "k_player": True}}]})
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (app._llm_busy or len(app.fsm.proposals) < 2):
            time.sleep(0.02)
        self.assertEqual(set(seen_hats), {"A", "B"})
        self.assertTrue(any(p.hat == "A" for p in app.fsm.proposals))
        self.assertTrue(any(p.hat == "B" for p in app.fsm.proposals))
        self.assertFalse(app._llm_busy)

        # Director Note wakes Hat A immediately even while Hat B is mid-call
        app.llm.decide = orig_decide  # type: ignore[method-assign]
        a_before = sum(1 for p in app.fsm.proposals if p.hat == "A")
        app._llm_busy_b = True
        app.add_director_note("Hold the northern ridge", "Zeus")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and (app._llm_busy_a or sum(1 for p in app.fsm.proposals if p.hat == "A") <= a_before):
            time.sleep(0.02)
        self.assertGreater(sum(1 for p in app.fsm.proposals if p.hat == "A"), a_before)
        self.assertFalse(app._pending_hat_a_wake)
        app._llm_busy_b = False

        # Same-hat busy queuing: Director Note while Hat A itself is busy drains right after Hat A completes
        a_before = sum(1 for p in app.fsm.proposals if p.hat == "A")
        app._llm_busy_a = True
        app.add_director_note("Shift south now", "Zeus")
        self.assertTrue(app._pending_hat_a_wake)
        self.assertTrue(app._pending_hat_a_urgent)
        app._run_llm_turn("A")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and (app._llm_busy_a or sum(1 for p in app.fsm.proposals if p.hat == "A") < a_before + 2):
            time.sleep(0.02)
        self.assertGreaterEqual(sum(1 for p in app.fsm.proposals if p.hat == "A"), a_before + 2)
        self.assertFalse(app._pending_hat_a_wake)

        # Concurrent LLM failure bumps errors=2 without double-stepping _consecutive_errors backoff
        err_llm = GeminiCuratorClient(api_key="test-key", dry_mock=False)
        err_llm.sdk_client = None

        def _boom(*_a: object, **_kw: object) -> tuple[str, dict[str, int]]:
            raise RuntimeError("429 rate limit")

        err_llm._rest_interactions = _boom  # type: ignore[method-assign]
        err_llm.decide("A", {})
        err_llm.decide("B", {})
        self.assertEqual(err_llm.errors, 2)
        self.assertEqual(err_llm._consecutive_errors, 1)

        # Epoch reset clears pending Hat A flags
        app._pending_hat_a_wake = True
        app._pending_hat_a_urgent = True
        app.handle_ingest({"k": "scan_meta", "t": 5.0, "ep": "ep_app40_next", "world": "Altis", "worldSize": 30720, "base_pos": [0, 0], "meta": {"opStartTime": 5.0}})
        self.assertFalse(app._pending_hat_a_wake)
        self.assertFalse(app._pending_hat_a_urgent)

    def test_41_full_op_lifecycle_integration(self) -> None:
        """Stateful end-to-end op lifecycle on CuratorApp with real threads, NDJSON command draining, audits, QRF handoff, stand-down, resync, and epoch rollover."""
        import time

        from server import CuratorApp

        app = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        app.pipeline.battlefield.los = lambda *a, **k: True  # type: ignore[method-assign]
        ep = "ep_lifecycle_41"
        drained_cmds: list[dict[str, object]] = []
        last_cseq = 0

        def ingest(pkt: dict[str, object]) -> list[dict[str, object]]:
            nonlocal last_cseq
            raw_ndjson = app.handle_ingest(pkt, ack_cseq=last_cseq)
            batch: list[dict[str, object]] = []
            for line in raw_ndjson.splitlines():
                if not line.strip():
                    continue
                cmd = json.loads(line)
                cseq = int(cmd.get("_cseq", 0))
                if cseq > 0:
                    self.assertGreater(cseq, last_cseq)
                    last_cseq = cseq
                batch.append(cmd)
                drained_cmds.append(cmd)
            return batch

        # Phase 1: Scan & staging (HQ core garrison, patrol, reserve, mortar, sleeper, civilians)
        ingest({
            "k": "scan_meta", "t": 0.0, "ep": ep, "world": "Altis", "worldSize": 30720,
            "opName": "Operation Lifecycle", "has_mco_op": True, "enemy_sides": ["EAST"], "base_pos": [20776, 7214], "sun": 0.65,
            "defaults": {"slice_b": {"lkr": "", "srr": True, "b": "AWARE", "lk": False, "qt": False, "mt": []}},
            "tasks": [["t_obj1", "ASSIGNED", "Clear Rodopoli", "Clear town", [18750, 16600]]],
            "markers": [{"id": "mco_nai_t_obj1", "p": [18750, 16600], "sz": [350, 350]}],
            "meta": {"opStartTime": 0.0, "runId": 1},
        })
        ingest({
            "k": "scan_groups", "t": 1.0, "ep": ep,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 4, "eff": 4, "p": [18750, 16600, 30], "u": [[18750, 16600, 0, 0, "L", 1]], "lk": True, "lkr": "garrison", "srr": True, "lrp": True},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 4, "eff": 4, "p": [18820, 16640, 30], "u": [[18820, 16640, 0, 0, "L", 2]], "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 12, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 5, "eff": 5, "p": [19150, 16850, 35], "u": [[19150, 16850, 0, 0, "L", 3]], "srr": True, "lrp": True, "wp": 1},
                {"gid": 13, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 3, "eff": 3, "p": [18770, 16610, 30], "lk": True, "lkr": "sleeper", "srr": False},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "fcoef": 1.0, "n": 2, "eff": 2, "p": [18050, 16100, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 12, "mt": ["he", "smoke"], "srr": True, "lrp": True},
                {"gid": 60, "sd": "CIV", "fac": "CIV_F", "n": 4, "eff": 4, "p": [18700, 16560, 30]},
            ],
        })
        ingest({"k": "scan_done", "t": 2.0, "ep": ep, "resync": False})
        self.assertEqual(app.fsm.state, "STAGING")
        self.assertEqual(app.picture.groups[50].mortar_types, ["he", "smoke"])

        # Phase 2: Players depart base -> LIVING_WORLD, zero combat orders yet
        ingest({"k": "slice_a", "t": 60.0, "ep": ep, "spec": [], "fobs": [], "rps": [], "p": [
            {"uid": "u1", "n": "P1", "p": [18450, 16450, 25], "a": True},
            {"uid": "u2", "n": "P2", "p": [18460, 16455, 25], "a": True},
        ]})
        self.assertEqual(app.fsm.state, "LIVING_WORLD")
        self.assertFalse(any(c.get("op") == "action" for c in drained_cmds))

        # Phase 3: Contact + sustained firefight + civ_killed -> local_react, Hat A + Hat B threads, audit round-trip
        for step_i in range(6):
            t_ev = 120.0 + step_i * 6.0
            ingest({"k": "events", "t": t_ev, "ep": ep, "ev": [
                {"t": t_ev, "e": "shot", "d": {"player": True, "uid": "u1", "name": "P1", "pos": [18550, 16500, 25]}},
                {"t": t_ev + 1.0, "e": "shot", "d": {"player": False, "gid": 10, "side": "EAST", "pos": [18750, 16600, 30]}},
            ]})
        ingest({
            "k": "slice_b", "t": 158.0, "ep": ep, "sw": 1, "fin": True,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18750, 16600, 30], "u": [[18750, 16600, 0, 0, "L", 1]], "b": "COMBAT", "lk": True, "lkr": "garrison", "srr": True, "lrp": True, "k": [["P1", 3.2, True, 157.0, 4.0, [18550, 16500, 25], 1.0]]},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18820, 16640, 30], "u": [[18820, 16640, 0, 0, "L", 2]], "b": "COMBAT", "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 12, "sd": "EAST", "fac": "CUP_O_SLA", "n": 5, "eff": 5, "p": [19150, 16850, 35], "u": [[19150, 16850, 0, 0, "L", 3]], "b": "AWARE", "srr": True, "lrp": True, "wp": 1},
                {"gid": 13, "sd": "EAST", "fac": "CUP_O_SLA", "n": 3, "eff": 3, "p": [18770, 16610, 30], "lk": True, "lkr": "sleeper", "srr": False},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "n": 2, "eff": 2, "p": [18050, 16100, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 12, "mt": ["he", "smoke"], "srr": True, "lrp": True},
                {"gid": 60, "sd": "CIV", "fac": "CIV_F", "n": 4, "eff": 4, "p": [18700, 16560, 30]},
            ],
        })
        ingest({"k": "events", "t": 195.0, "ep": ep, "ev": [{"t": 195.0, "e": "civ_killed", "d": {"gid": 60, "pos": [18700, 16560, 30], "k_player": True}}]})
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (app._llm_busy or not any(p.hat == "A" for p in app.fsm.proposals) or not any(p.hat == "B" for p in app.fsm.proposals)):
            time.sleep(0.02)
        ingest({"k": "slice_c", "t": 198.0, "ep": ep, "fps": 48, "ai": 22})
        self.assertEqual(app.fsm.state, "ACTIVE_CONTACT")
        self.assertTrue(any(c.get("kind") == "local_react" for c in drained_cmds))
        self.assertTrue(any(p.hat == "A" for p in app.fsm.proposals))
        self.assertTrue(any(p.hat == "B" for p in app.fsm.proposals))
        lr_cmd = next(c for c in drained_cmds if c.get("kind") == "local_react")
        ingest({"k": "action_audit", "t": 199.0, "ep": ep, "action_id": lr_cmd["action_id"], "kind": "local_react", "ok": True, "reason": "ok"})
        # Reject an executed proposal via action_audit and confirm rollback
        exec_pr = next((p for p in app.fsm.proposals if p.status == "executed" and p.action_id), None)
        if exec_pr is not None:
            ingest({"k": "action_audit", "t": 200.0, "ep": ep, "action_id": exec_pr.action_id, "kind": exec_pr.action.get("kind", ""), "ok": False, "reason": "order_no_comms"})
            self.assertEqual(exec_pr.status, "rejected")
            self.assertEqual(exec_pr.sqf_audit, "err:order_no_comms")

        # Phase 4: Scripted QRF spawns 4km out -> dismounts at AO -> re-anchored & orderable + Director Note while Hat B busy
        ingest({
            "k": "slice_b", "t": 220.0, "ep": ep, "sw": 2, "fin": True,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18750, 16600, 30], "u": [[18750, 16600, 0, 0, "L", 1]], "b": "COMBAT", "lk": True, "lkr": "garrison", "srr": True, "lrp": True},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18820, 16640, 30], "u": [[18820, 16640, 0, 0, "L", 2]], "b": "COMBAT", "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 12, "sd": "EAST", "fac": "CUP_O_SLA", "n": 5, "eff": 5, "p": [19150, 16850, 35], "u": [[19150, 16850, 0, 0, "L", 3]], "b": "AWARE", "srr": True, "lrp": True, "wp": 1},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "n": 2, "eff": 2, "p": [18050, 16100, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 12, "mt": ["he", "smoke"], "srr": True, "lrp": True},
                {"gid": 92, "sd": "EAST", "fac": "CUP_O_SLA", "n": 6, "eff": 6, "p": [14600, 17500, 20], "vc": "CUP_O_Ural_Open_SLA", "vk": "TRANSPORT", "qt": True, "srr": True, "lrp": True},
            ],
        })
        self.assertTrue(app.picture.groups[92].is_locked_or_qrf)
        ingest({
            "k": "slice_b", "t": 260.0, "ep": ep, "sw": 3, "fin": True,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18750, 16600, 30], "u": [[18750, 16600, 0, 0, "L", 1]], "b": "AWARE", "lk": True, "lkr": "garrison", "srr": True, "lrp": True},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18820, 16640, 30], "u": [[18820, 16640, 0, 0, "L", 2]], "b": "COMBAT", "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 12, "sd": "EAST", "fac": "CUP_O_SLA", "n": 5, "eff": 5, "p": [19150, 16850, 35], "u": [[19150, 16850, 0, 0, "L", 3]], "b": "AWARE", "srr": True, "lrp": True, "wp": 1},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "n": 2, "eff": 2, "p": [18050, 16100, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 12, "mt": ["he", "smoke"], "srr": True, "lrp": True},
                {"gid": 92, "sd": "EAST", "fac": "CUP_O_SLA", "n": 6, "eff": 6, "p": [18780, 16630, 30], "vc": "", "vk": "", "qt": False, "srr": True, "lrp": True},
            ],
        })
        self.assertFalse(app.picture.groups[92].is_locked_or_qrf)
        ok_qrf, rsn_qrf = app.fsm.validate_action("A", {"kind": "task_maneuver_group", "group_id": 92, "order": "cqb_clear", "pos": [18700, 16580], "radius": 100}, app.wm.snapshot_id)
        self.assertTrue(ok_qrf, rsn_qrf)

        a_before = sum(1 for p in app.fsm.proposals if p.hat == "A")
        app._llm_busy_b = True
        app.add_director_note("Counterattack from the east", "Zeus")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and (app._llm_busy_a or sum(1 for p in app.fsm.proposals if p.hat == "A") <= a_before):
            time.sleep(0.02)
        app._llm_busy_b = False
        self.assertGreater(sum(1 for p in app.fsm.proposals if p.hat == "A"), a_before)

        # Phase 5: Mortar guards (round types + friendly danger-close)
        self.assertEqual(app.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "illum", "pos": [18550, 16500], "group_id": 50, "rounds": 2}, app.wm.snapshot_id), (False, "mortar_no_ammo_type:illum"))
        self.assertTrue(app.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "suppress", "pos": [18740, 16600], "group_id": 50, "rounds": 2}, app.wm.snapshot_id)[1].startswith("mortar_danger_close:"))
        self.assertTrue(app.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "smoke", "pos": [18740, 16600], "group_id": 50, "rounds": 2}, app.wm.snapshot_id)[0])
        self.assertTrue(app.fsm.validate_action("A", {"kind": "modulate_mortar", "action": "suppress", "pos": [18550, 16500], "group_id": 50, "rounds": 2}, app.wm.snapshot_id)[0])

        # Phase 6: Quiet period -> REORGANIZE & stand_down_group command emitted over NDJSON wire
        app.wm.groups[11].in_combat_episode = True
        app.wm.groups[11].last_combat_activity = 260.0
        app.wm.groups[11].last_order_time = 200.0
        ingest({
            "k": "slice_b", "t": 900.0, "ep": ep, "sw": 4, "fin": True,
            "g": [
                {"gid": 10, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18750, 16600, 30], "b": "AWARE", "lk": True, "lkr": "garrison", "srr": True, "lrp": True},
                {"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18820, 16640, 30], "b": "COMBAT", "srr": True, "lrp": True, "wp": 4, "lt": "taskPatrol"},
                {"gid": 12, "sd": "EAST", "fac": "CUP_O_SLA", "n": 5, "eff": 5, "p": [19150, 16850, 35], "b": "AWARE", "srr": True, "lrp": True, "wp": 1},
                {"gid": 50, "sd": "EAST", "fac": "CUP_O_SLA", "n": 2, "eff": 2, "p": [18050, 16100, 30], "vc": "O_Mortar_01_F", "vk": "STATIC_MORTAR", "ma": 12, "mt": ["he", "smoke"], "srr": True, "lrp": True},
                {"gid": 92, "sd": "EAST", "fac": "CUP_O_SLA", "n": 6, "eff": 6, "p": [18780, 16630, 30], "b": "AWARE", "srr": True, "lrp": True},
            ],
        })
        self.assertIn(app.fsm.state, ("REORGANIZE", "LIVING_WORLD"))
        self.assertTrue(any(c.get("kind") == "stand_down_group" and c.get("group_id") == 11 for c in drained_cmds))

        # Phase 7: Mid-op resync + clean epoch rollover + UI snapshot JSON integrity
        ingest({"k": "scan_meta", "t": 910.0, "ep": ep, "resync": True, "world": "Altis", "worldSize": 30720, "enemy_sides": ["EAST"], "base_pos": [20776, 7214], "meta": {"opStartTime": 0.0}})
        ingest({"k": "scan_groups", "t": 911.0, "ep": ep, "g": [{"gid": 11, "sd": "EAST", "fac": "CUP_O_SLA", "n": 4, "eff": 4, "p": [18820, 16640, 30], "b": "AWARE", "srr": True, "lrp": True}]})
        ingest({"k": "scan_done", "t": 912.0, "ep": ep, "resync": True})
        self.assertFalse(app.fsm.awaiting_resync)
        self.assertTrue(json.dumps(app.ui_state()))
        self.assertEqual(app.llm.errors, 0)

        # Wait for any background mock turns before rolling epoch
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and app._llm_busy:
            time.sleep(0.02)
        ingest({"k": "scan_meta", "t": 5.0, "ep": "ep_lifecycle_41_next", "world": "Altis", "worldSize": 30720, "base_pos": [20776, 7214], "meta": {"opStartTime": 5.0}})
        self.assertEqual(app.fsm.state, "STAGING")
        self.assertEqual(len(app.pipeline.battlefield.battles), 0)
        self.assertEqual(len(app.pipeline.picture.op_timeline), 0)
        self.assertFalse(app._pending_hat_a_wake)

    def test_42_real_recording_smoke_replay(self) -> None:
        """Smoke-test real anonymized Arma 3 telemetry (.jsonl.zst) across replay determinism, dashboard frames, and live CuratorApp ingest."""
        import re
        import time

        import replay
        from server import CuratorApp, build_replay_frames

        fixture = SIDECAR_DIR.parent / "data" / "test_briarwood_slice.jsonl.zst"
        self.assertTrue(fixture.is_file(), f"Missing fixture: {fixture}")

        # 1. Privacy hygiene: zero Steam64 IDs in committed fixture
        raw_text = zstd.decompress(fixture.read_bytes()).decode("utf-8")
        self.assertIsNone(re.search(r"7656119\d{10}", raw_text))

        # 2. Deterministic offline replay with legacy shot upsampler
        r1 = replay.run_replay(fixture, no_llm=True, upsample_legacy_shots=True)
        r2 = replay.run_replay(fixture, no_llm=True, upsample_legacy_shots=True)
        self.assertEqual(r1["decision_digest"], r2["decision_digest"])
        self.assertGreaterEqual(r1["raw_packets"], 300)
        self.assertGreaterEqual(r1["sites_discovered"], 15)
        self.assertGreaterEqual(r1["intel_delivered"], 1)
        self.assertEqual(r1["final_fsm_state"], "ACTIVE_CONTACT")
        self.assertEqual(r1["upsample_legacy_shots"]["status"], "on")
        self.assertGreater(r1["upsample_legacy_shots"]["added"], 0)
        self.assertGreaterEqual(r1["battlefield"]["sustained"], 1)
        self.assertGreaterEqual(sum(r1["battlefield"]["local_reacts"].values()), 5)
        self.assertEqual(r1["llm_metrics"]["errors"], 0)

        # 3. Dashboard replay frame builder handles the .jsonl.zst fixture cleanly
        frames_res = build_replay_frames(fixture, self.catalog)
        self.assertEqual(frames_res.get("world"), "Altis")
        frames = frames_res.get("frames", [])
        self.assertGreaterEqual(len(frames), 20)
        ts = [float(fr["mission_time"]) for fr in frames]
        self.assertEqual(ts, sorted(ts))
        self.assertTrue(json.dumps(frames_res))

        # 4. Feed every real raw_packet through live CuratorApp in AUTO mode (no crashes, bounded queues, valid UI snapshot)
        app = CuratorApp(mode="AUTO", dry_mock=True, allow_unauthenticated=True)
        app.recorder.enabled = False
        app._llm_busy = True  # deterministic synchronous ingest smoke without racing threads
        raw_count = 0
        out_cmds = 0
        ack = 0
        for line in raw_text.splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("rec") != "raw_packet":
                continue
            raw_count += 1
            nd = app.handle_ingest(rec["data"], ack_cseq=ack)
            for cline in nd.splitlines():
                if not cline.strip():
                    continue
                cmd = json.loads(cline)
                ack = max(ack, int(cmd.get("_cseq", 0)))
                out_cmds += 1
        self.assertEqual(raw_count, r1["raw_packets"])
        self.assertGreater(out_cmds, 0)
        self.assertLessEqual(len(app.command_queue), 256)
        self.assertLessEqual(len(app._inflight_cmds), 256)
        self.assertTrue(json.dumps(app.ui_state()))
        app._llm_busy = False
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and app._llm_busy:
            time.sleep(0.01)

    def test_43_mission_role_reserve_and_c2_hub(self) -> None:
        """Verify explicit mission_role ('reserve' / 'c2_hub') tagging surfaces cleanly in site roles & Hat A."""
        llm = GeminiCuratorClient(dry_mock=True)
        pipe = CuratorPipeline(self.catalog, seed=43, mode="SHADOW")
        pipe.reset_for_epoch("ep_43", world="Altis", seed=43)

        pipe.step(
            {
                "k": "scan_meta",
                "t": 100.0,
                "ep": "ep_43",
                "resync": False,
                "world": "Altis",
                "worldSize": 30720,
                "mission": "CO33_MCo_Base",
                "opName": "Test43",
                "run_id": 43,
                "has_mco_op": True,
                "base_pos": [20793, 7249],
                "meta": {"epoch": "ep_43", "opStartTime": 100.0, "ambientSpawns": 0, "roster": {}},
                "markers": [],
                "tasks": [],
                "defaults": {"slice_b": {"mr": "", "lk": False, "lkr": "", "lrp": False, "srr": True, "vr": False}},
            },
            llm,
        )
        pipe.step(
            {
                "k": "scan_groups",
                "t": 101.0,
                "ep": "ep_43",
                "g": [
                    {
                        "gid": 1,
                        "sd": "EAST",
                        "fac": "CUP_O_SLA",
                        "fcoef": 1.0,
                        "n": 4,
                        "p": [14000, 16000, 20],
                        "dir": 0,
                        "b": "AWARE",
                        "lk": False,
                        "lrp": True,
                        "srr": True,
                        "mr": "reserve",
                        "ldr": "CUP_O_sla_Soldier_SL",
                        "wp": 1,
                    },
                    {
                        "gid": 2,
                        "sd": "EAST",
                        "fac": "CUP_O_SLA",
                        "fcoef": 1.0,
                        "n": 3,
                        "p": [16500, 17200, 25],
                        "dir": 0,
                        "b": "AWARE",
                        "lk": False,
                        "lrp": True,
                        "srr": True,
                        "mr": "c2_hub",
                        "ldr": "CUP_O_sla_Officer",
                        "wp": 1,
                    },
                ],
            },
            llm,
        )
        pipe.step({"k": "scan_done", "t": 102.0, "ep": "ep_43", "resync": False}, llm)

        self.assertEqual(pipe.wm.groups[1].mission_role, "reserve")
        self.assertEqual(pipe.wm.groups[2].mission_role, "c2_hub")
        res_sid = pipe.wm.groups[1].site_id
        hub_sid = pipe.wm.groups[2].site_id
        self.assertEqual(pipe.picture.sites[res_sid].site_role, "mobile_reserve")
        self.assertEqual(pipe.picture.sites[hub_sid].site_role, "command_hq")

        hat_a = pipe.build_hat_a_payload(llm)
        by_gid = {g["gid"]: g for g in hat_a["available_groups"]}
        self.assertEqual(by_gid[1].get("mission_role"), "reserve")
        self.assertEqual(by_gid[2].get("mission_role"), "c2_hub")


if __name__ == "__main__":
    unittest.main(verbosity=2)
