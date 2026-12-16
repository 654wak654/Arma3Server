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
import http.client
import json
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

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
            pipe = CuratorPipeline(self.catalog, seed=777, mode="SHADOW")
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

            payload = pipe.build_hat_a_payload(llm)
            # Strip snapshot_id (which increments per slice_a/b packet); check ALL tactical content bytes!
            payload.pop("snapshot_id", None)
            return json.dumps(payload, sort_keys=True, separators=(",", ":")), pipe.fsm.state

        base_bytes, base_state = run_scenario(perturb=False)
        pert_bytes, pert_state = run_scenario(perturb=True)
        self.assertEqual(base_state, pert_state)
        self.assertEqual(base_bytes, pert_bytes, "Fog-of-War leaked unperceived ground truth into Hat A prompt!")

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

        # Verify split-hat routing, omit-to-hydrogen default, and per-hat official pricing
        sh = GeminiCuratorClient(model="gemini-4-neon", thinking_level="high", hat_b_model="", dry_mock=True)
        self.assertEqual(sh.model_for_hat("A"), ("gemini-4-neon", "high"))
        self.assertEqual(sh.model_for_hat("B"), ("gemini-4-hydrogen", "high"))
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

        # Advance time +105s -> still within 120s Assistant approval window (Neon high headroom)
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
        self.assertEqual(app.fsm.proposals[-1].model, "gemini-4-hydrogen [mock]")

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
        ui_srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, role="ui"))
        ui_port = ui_srv.server_address[1]
        threading.Thread(target=ui_srv.serve_forever, daemon=True).start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", ui_port, timeout=3)
            conn.request("GET", "/api/atlas?world=Tanoa")
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 404)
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
        """Verify slice_a grp/dir/vid parsing and immediate gzipped R2 upload on recording close."""
        import gzip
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

        uploaded: list[tuple[str, bytes]] = []

        def fake_put(**kwargs: object) -> None:
            uploaded.append((str(kwargs["key"]), bytes(kwargs["body"])))  # type: ignore[arg-type]

        with tempfile.TemporaryDirectory() as td:
            cfg = {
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
                # Rotating to Op_Two closes Op_One and immediately uploads Op_One.jsonl.gz!
                p2 = rec.start_new("Altis", "Op_Two", epoch="ep2", seed=2)
                assert p2 is not None
                # Leave Op_Two tiny (< 256 bytes) -> should NOT upload stub!
                rec.close(wait_upload=True)

            self.assertEqual(len(uploaded), 1)
            self.assertTrue(uploaded[0][0].startswith("curator-recordings/"))
            self.assertTrue(uploaded[0][0].endswith("_altis_Op_One.jsonl.gz"))
            self.assertIn("Op_One", gzip.decompress(uploaded[0][1]).decode("utf-8"))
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

        # Auto zoom targets ~0.6-1.0 m/px across standard Arma 3 terrains
        self.assertEqual(capture_tiles.auto_max_zoom(8192), 5)    # Stratis
        self.assertEqual(capture_tiles.auto_max_zoom(12800), 6)   # Malden / Livonia / Takistan
        self.assertEqual(capture_tiles.auto_max_zoom(15360), 6)   # Tanoa / Chernarus
        self.assertEqual(capture_tiles.auto_max_zoom(30720), 7)   # Altis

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
