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
import base64
import collections
import contextlib
import gzip
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import signal
import sys
import threading
import time
import traceback
import urllib.request
from collections.abc import Mapping
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

from atlas import IslandAtlas, ModpackCatalog
from fsm import ProposalRecord
from gemini_client import GeminiCuratorClient, estimate_usage_cost
from pipeline import CuratorPipeline
from recorder import RECORDINGS_DIR, OpRecorder
from schemas import HealthSummary, ReplayFrameBundle, UiSnapshot


def build_replay_frames(fp: Path, catalog: ModpackCatalog, max_frames: int = 500) -> ReplayFrameBundle:
    """Reconstruct map-ready UI keyframes from a recorded .jsonl stream."""
    pipe = CuratorPipeline(catalog, seed=1337, mode="REPLAY")
    llm = GeminiCuratorClient(dry_mock=True)
    frames: list[UiSnapshot] = []
    recorded_seed: int | None = None
    world = "Altis"
    op_name = fp.name.removesuffix(".zst").removesuffix(".jsonl")
    last_periodic_t = -999.0
    rep_lats: list[int] = []
    rep_cost = 0.0
    rep_calls = 0
    rep_in = 0
    rep_cached = 0
    rep_out = 0
    rep_thought = 0
    seen_turns: set[tuple[Any, str, int]] = set()

    def snapshot() -> UiSnapshot:
        s_lats = sorted(rep_lats)
        p50 = s_lats[len(s_lats) // 2] if s_lats else 0
        p95 = s_lats[min(len(s_lats) - 1, int(len(s_lats) * 0.95))] if s_lats else 0
        return pipe.ui_snapshot(
            health={
                "arma_connected": False,
                "status_badge": "REPLAY",
                "fps": pipe.wm.fps,
                "ai": pipe.wm.total_ai,
                "llm_busy": False,
                "llm": {
                    "calls": rep_calls,
                    "latency_p50_ms": p50,
                    "latency_p95_ms": p95,
                    "input_tokens": rep_in,
                    "cached_tokens": rep_cached,
                    "output_tokens": rep_out,
                    "thought_tokens": rep_thought,
                    "est_cost_usd": round(rep_cost, 4),
                },
            },
            mode_override="REPLAY",
            op_name_fallback=op_name,
            recording_file=fp.name,
        )

    with (
        zstd.open(fp, "rt", encoding="utf-8")
        if fp.suffix == ".zst"
        else fp.open("rt", encoding="utf-8")
    ) as f:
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
                world = str(data.get("world", world))
                op_name = str(data.get("op_name", op_name))
                hdr_seed = data.get("seed")
                if isinstance(hdr_seed, int) and hdr_seed > 0:
                    recorded_seed = hdr_seed
                pipe.reset_for_epoch(epoch=str(data.get("epoch", "")), world=world, seed=recorded_seed)
            elif rtype == "session_update":
                if data.get("world"):
                    world = str(data["world"])
                    pipe.wm.world = world
                    if pipe.wm.atlas is None or pipe.wm.atlas.world.lower() != world.lower():
                        pipe.wm.atlas = IslandAtlas.load(world)
                if data.get("op_name"):
                    op_name = str(data["op_name"])
                    pipe.wm.op_name = op_name
            elif rtype == "raw_packet":
                kind = data.get("k", "")
                if kind == "action_audit":
                    continue
                pipe.sync_epoch_for_packet(data, seed=recorded_seed)
                res = pipe.step(data, llm, llm_busy=True, allow_stand_downs=True)
                important = (
                    kind == "scan_done"
                    or bool(res["transitions"])
                    or bool(res["new_intel"])
                    or bool(res["stand_downs"])
                    or bool(res["local_reacts"])
                )
                periodic = (kind in ("slice_a", "slice_b", "slice_m")) and ((pipe.wm.mission_time - last_periodic_t) >= 20.0)
                if important or periodic:
                    if periodic:
                        last_periodic_t = pipe.wm.mission_time
                    frames.append(snapshot())
            elif rtype == "proposal":
                pr_raw = data.get("proposal", data)
                if isinstance(pr_raw, dict) and pr_raw.get("proposal_id"):
                    fields = {k: pr_raw[k] for k in ProposalRecord.__dataclass_fields__ if k in pr_raw}
                    pr_rec = ProposalRecord(**fields)
                    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                    turn_key = (entry.get("t"), pr_rec.hat, int(pr_rec.latency_ms or 0))
                    is_first_in_turn = (not bool(usage.get("shared_turn"))) and (turn_key not in seen_turns)
                    if is_first_in_turn:
                        seen_turns.add(turn_key)
                        rep_calls += 1
                        lat_v = int(pr_rec.latency_ms or 0)
                        if lat_v > 0:
                            rep_lats.append(lat_v)
                        u_in = int(usage.get("input", 0) or pr_rec.input_tokens or 0)
                        u_cached = int(usage.get("cached", 0) or pr_rec.cached_tokens or 0)
                        u_out = int(usage.get("output", 0) or pr_rec.output_tokens or 0)
                        u_thought = int(usage.get("thought", 0) or pr_rec.thought_tokens or 0)
                        u_eff = {"input": u_in, "cached": u_cached, "output": u_out, "thought": u_thought}
                        u_cost = pr_rec.est_cost_usd or (
                            round(estimate_usage_cost(str(pr_rec.model), u_eff), 6) if (u_in > 0 or u_out > 0 or u_thought > 0) else 0.0
                        )
                        if pr_rec.input_tokens == 0 and u_in > 0:
                            pr_rec.input_tokens = u_in
                            pr_rec.cached_tokens = u_cached
                            pr_rec.output_tokens = u_out
                            pr_rec.thought_tokens = u_thought
                            pr_rec.est_cost_usd = u_cost
                        rep_in += u_in
                        rep_cached += u_cached
                        rep_out += u_out
                        rep_thought += u_thought
                        rep_cost += u_cost
                    pipe.fsm.proposals.append(pr_rec)
                    if len(pipe.fsm.proposals) > 120:
                        pipe.fsm.proposals.pop(0)
                    frames.append(snapshot())
            elif rtype == "proposal_rating":
                pid = str(data.get("proposal_id", ""))
                for pr in pipe.fsm.proposals:
                    if pr.proposal_id == pid:
                        pr.rating = int(data.get("rating", 0))
                        break
            elif rtype == "proposal_decision":
                pid = str(data.get("proposal_id", ""))
                for pr in pipe.fsm.proposals:
                    if pr.proposal_id == pid:
                        if data.get("status"):
                            pr.status = str(data["status"])
                        else:
                            pr.status = "approved" if data.get("approved") else "rejected"
                        if data.get("action_id"):
                            pr.action_id = str(data["action_id"])
                        if data.get("by"):
                            pr.decided_by = str(data["by"])
                        if data.get("reason"):
                            pr.guardrail_ok = False
                            pr.guardrail_reason = str(data["reason"])
                        break
                frames.append(snapshot())
            elif rtype == "action_audit":
                aid = str(data.get("action_id", ""))
                ok_f = bool(data.get("ok", False))
                rsn = str(data.get("reason", ""))
                for pr in pipe.fsm.proposals:
                    if aid and pr.action_id == aid:
                        pr.sqf_audit = f"{'ok' if ok_f else 'err'}:{rsn}"
                        pr.status = "executed" if ok_f else "rejected"
                        break
                pipe.log_event("AUDIT", f"SQF {'OK' if ok_f else 'REJ'} {data.get('kind', '')} ({rsn})", t=entry.get("t"))
                frames.append(snapshot())
            elif rtype == "bookmark":
                pipe.fsm.bookmarks.append(data)
                frames.append(snapshot())
            elif rtype == "director_note":
                pipe.fsm.director_notes.append(data)
                pipe.log_event("ZEUS", f"Note ({data.get('author', 'zeus')}): {data.get('text', '')}", t=entry.get("t"))
                frames.append(snapshot())

    if len(frames) > max_frames:
        # Thin evenly while keeping first, last, and any frame where proposals changed
        kept = [frames[0]]
        last_p = len(frames[0]["proposals"])
        stride = max(2, len(frames) // max_frames)
        for idx in range(1, len(frames) - 1):
            cur_p = len(frames[idx]["proposals"])
            if cur_p != last_p or (idx % stride == 0):
                kept.append(frames[idx])
                last_p = cur_p
        kept.append(frames[-1])
        frames = kept

    return {
        "name": fp.name,
        "world": pipe.wm.world,
        "world_size": pipe.wm.world_size,
        "frames": frames,
    }


STATIC_DIR = Path(__file__).resolve().parent / "static"
TILES_DIR = Path(__file__).resolve().parent.parent / "tiles"
SAFE_WORLD_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
TILE_PATH_RE = re.compile(r"^/api/tiles/([a-z0-9_-]{1,64})/(topo|sat|dark|topodark)/(\d{1,2})/(\d{1,4})/(\d{1,4})\.(webp|png|jpg)$")
ASSET_TAG_RE = re.compile(r'((?:href|src)="/)([^"/?]+\.(?:css|js))(")')
_ASSET_HASH_CACHE: dict[str, tuple[int, int, str]] = {}
_COMPRESSIBLE_CTYPES = frozenset(
    {
        "application/json",
        "application/javascript",
        "text/html",
        "text/css",
        "image/svg+xml",
    }
)


def _pick_http_encoding(accept_encoding: str) -> str:
    accepted: set[str] = set()
    for part in accept_encoding.lower().split(","):
        tok = part.strip()
        if not tok:
            continue
        enc, *params = (s.strip() for s in tok.split(";"))
        q_zero = False
        for param in params:
            if param.startswith("q="):
                with contextlib.suppress(ValueError):
                    q_zero = float(param[2:].strip()) <= 0.0
        if not q_zero and enc in ("zstd", "gzip"):
            accepted.add(enc)
    if "zstd" in accepted:
        return "zstd"
    if "gzip" in accepted:
        return "gzip"
    return ""


def _asset_version(static_dir: Path, name: str) -> str:
    fp = static_dir / name
    if not fp.is_file():
        return ""
    st = fp.stat()
    cached = _ASSET_HASH_CACHE.get(name)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    digest = hashlib.sha256(fp.read_bytes()).hexdigest()[:10]
    _ASSET_HASH_CACHE[name] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _render_index_html(static_dir: Path) -> bytes:
    html = (static_dir / "index.html").read_text(encoding="utf-8")

    def _add_ver(m: re.Match[str]) -> str:
        ver = _asset_version(static_dir, m.group(2))
        return f"{m.group(1)}{m.group(2)}?v={ver}{m.group(3)}" if ver else m.group(0)

    rendered = ASSET_TAG_RE.sub(_add_ver, html)
    imports: dict[str, str] = {}
    for js_file in sorted(static_dir.glob("*.js")):
        if js_file.name == "app.js":
            continue
        ver = _asset_version(static_dir, js_file.name)
        if ver:
            imports[f"/{js_file.name}"] = f"/{js_file.name}?v={ver}"
    if imports and "</head>" in rendered:
        imap = json.dumps({"imports": imports}, separators=(",", ":"))
        rendered = rendered.replace("</head>", f'  <script type="importmap">{imap}</script>\n</head>', 1)
    return rendered.encode("utf-8")


class CuratorApp:
    def __init__(
        self,
        model: str = "gemini-helium",
        thinking: str = "high",
        hat_b_model: str | None = None,
        hat_b_thinking: str | None = None,
        mode: str = "SHADOW",
        token: str = "",
        dry_mock: bool = False,
        allow_unauthenticated: bool = False,
    ) -> None:
        self.lock = threading.RLock()
        self.token = token
        self.allow_unauthenticated = allow_unauthenticated
        self.cf_access_aud = os.environ.get("CF_ACCESS_AUD", "").strip()
        self.cf_access_team = os.environ.get("CF_ACCESS_TEAM", "").strip()
        self.catalog = ModpackCatalog.load()
        self.pipeline = CuratorPipeline(self.catalog, mode=mode)
        self.wm = self.pipeline.wm
        self.c2 = self.pipeline.c2
        self.picture = self.pipeline.picture
        self.fsm = self.pipeline.fsm
        self.event_log = self.pipeline.event_log
        self.llm = GeminiCuratorClient(
            model=model,
            thinking_level=thinking,
            hat_b_model=hat_b_model,
            hat_b_thinking_level=hat_b_thinking,
            dry_mock=dry_mock,
        )
        if not self.llm.is_ready:
            self.fsm.mode = "SHADOW"
        self.recorder = OpRecorder(enabled=True)

        self.arma_connected = False
        self.last_arma_wall = 0.0
        self.ext_stats: dict[str, Any] = {"ext": "", "sent": 0, "dropped": 0}
        self.command_queue: collections.deque[dict[str, Any]] = collections.deque(maxlen=256)
        self._inflight_cmds: collections.deque[tuple[int, float, dict[str, Any]]] = collections.deque(maxlen=256)
        self._cmd_seq: int = 0
        self._last_ext_seq: int = 0
        self.sse_clients: list[queue.Queue[str]] = []
        self._llm_busy_a = False
        self._llm_busy_b = False
        self._pending_hat_a_wake = False
        self._pending_hat_a_urgent = False
        self._resync_pending = False
        self._last_resync_sent_wall = 0.0
        self._epoch_first_pkt_wall = 0.0
        self._action_seq: int = 0
        self._last_health_key: str = ""
        self._last_health_push: float = 0.0

        # Human-map raster tiles proxy cache (separate lock: zero contention with AI ingest/FSM)
        self._tile_lock = threading.Lock()
        self._tile_meta_cache: dict[str, tuple[float, bytes | None]] = {}
        self._tile_cache: collections.OrderedDict[str, bytes | None] = collections.OrderedDict()
        self._tile_cache_max = 512
        self._tile_meta_url = os.environ.get("MCO_META_URL", "https://mts2.mcore.xyz").strip().rstrip("/")
        self._tile_prefix = os.environ.get("CURATOR_TILES_PREFIX", "map-tiles").strip("/")
        self._maps_prefix = os.environ.get("CURATOR_MAPS_PREFIX", "curator-maps").strip("/")
        self._modpack_bytes: bytes = json.dumps({"vehicles": self.catalog.vehicles}, separators=(",", ":")).encode("utf-8")

    @property
    def _llm_busy(self) -> bool:
        return self._llm_busy_a or self._llm_busy_b

    @_llm_busy.setter
    def _llm_busy(self, value: bool) -> None:
        self._llm_busy_a = bool(value)
        self._llm_busy_b = bool(value)

    def fetch_atlas(self, world: str) -> IslandAtlas | None:
        w = world.strip()
        if not w:
            return None
        with self._tile_lock:
            atlas = IslandAtlas.load(w, meta_url=self._tile_meta_url, maps_prefix=self._maps_prefix)
        if atlas is not None:
            with self.lock:
                if self.wm.atlas is None and self.wm.world.lower() == atlas.world.lower():
                    self.wm.atlas = atlas
        return atlas

    def _tile_cache_put(self, key: str, val: bytes | None) -> None:
        with self._tile_lock:
            self._tile_cache[key] = val
            self._tile_cache.move_to_end(key)
            while len(self._tile_cache) > self._tile_cache_max:
                self._tile_cache.popitem(last=False)

    def fetch_tile_meta(self, world: str) -> bytes | None:
        w = world.strip().lower()
        if not SAFE_WORLD_RE.match(w):
            return None
        now = time.monotonic()
        with self._tile_lock:
            cached = self._tile_meta_cache.get(w)
            if cached is not None:
                ts, val = cached
                if now - ts < (600.0 if val is not None else 120.0):
                    return val
        local_p = TILES_DIR / w / "meta.json"
        if local_p.is_file():
            raw = local_p.read_bytes()
            with self._tile_lock:
                self._tile_meta_cache[w] = (now, raw)
            return raw
        raw: bytes | None = None
        if self._tile_meta_url and self._tile_prefix:
            try:
                req = urllib.request.Request(
                    f"{self._tile_meta_url}/{self._tile_prefix}/{w}/meta.json",
                    headers={"User-Agent": "MCo-Curator/1.0"},
                )
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    raw = resp.read()
            except Exception:
                raw = None
        with self._tile_lock:
            self._tile_meta_cache[w] = (now, raw)
        return raw

    def fetch_tile_bytes(self, world: str, layer: str, z: int, x: int, y: int, ext: str) -> bytes | None:
        rel = f"{world}/{layer}/{z}/{x}/{y}.{ext}"
        with self._tile_lock:
            if rel in self._tile_cache:
                self._tile_cache.move_to_end(rel)
                return self._tile_cache[rel]
        local_p = TILES_DIR / world / layer / str(z) / str(x) / f"{y}.{ext}"
        if local_p.is_file():
            data = local_p.read_bytes()
            self._tile_cache_put(rel, data)
            return data
        data: bytes | None = None
        if self._tile_meta_url and self._tile_prefix:
            try:
                req = urllib.request.Request(
                    f"{self._tile_meta_url}/{self._tile_prefix}/{rel}",
                    headers={"User-Agent": "MCo-Curator/1.0"},
                )
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    data = resp.read()
            except Exception:
                data = None
        self._tile_cache_put(rel, data)
        return data

    def _enqueue_cmd_locked(self, cmd: dict[str, Any]) -> None:
        if self.wm.epoch and cmd.get("op") != "resync" and "ep" not in cmd:
            cmd["ep"] = self.wm.epoch
        if len(self.command_queue) >= (self.command_queue.maxlen or 256):
            sys.stderr.write("[MCO CURATOR] WARNING: command_queue overflow, dropping oldest cmd\n")
        self.command_queue.append(cmd)

    def _ack_cmds_locked(self, ack_cseq: int) -> None:
        if ack_cseq <= 0:
            return
        if ack_cseq > self._cmd_seq:
            self._cmd_seq = ack_cseq
        while self._inflight_cmds and self._inflight_cmds[0][0] <= ack_cseq:
            self._inflight_cmds.popleft()

    def log_event(self, cat: str, text: str, pos: list[Any] | None = None, t: float | None = None) -> None:
        self.pipeline.log_event(cat, text, pos, t)

    def broadcast_sse(self, event_name: str, data: Mapping[str, Any]) -> None:
        with self.lock:
            if not self.sse_clients:
                return
            clients = list(self.sse_clients)
        msg = f"event: {event_name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                with contextlib.suppress(queue.Empty):
                    q.get_nowait()
                with contextlib.suppress(queue.Full):
                    q.put_nowait(msg)

    def broadcast_state(self) -> None:
        with self.lock:
            if not self.sse_clients:
                return
            snap = self.ui_state()
        self.broadcast_sse("state", snap)

    def drain_commands_ndjson(self, ack_cseq: int | None = None) -> str:
        lines: list[str] = []
        total_bytes = 0
        now_w = time.time()
        with self.lock:
            if ack_cseq is not None:
                self._ack_cmds_locked(ack_cseq)
            if self._resync_pending:
                has_resync = any(c.get("op") == "resync" for c in self.command_queue) or any(c.get("op") == "resync" for _, _, c in self._inflight_cmds)
                if not has_resync and (now_w - self._last_resync_sent_wall) >= 45.0:
                    self._last_resync_sent_wall = now_w
                    self._enqueue_cmd_locked({"op": "resync"})
            while self.c2.pending_los_commands:
                self._enqueue_cmd_locked(self.c2.pending_los_commands.pop(0))
            while self.command_queue:
                cmd = self.command_queue.popleft()
                if "_cseq" not in cmd:
                    self._cmd_seq += 1
                    cmd["_cseq"] = self._cmd_seq
                if self.wm.epoch and cmd.get("op") != "resync" and "ep" not in cmd:
                    cmd["ep"] = self.wm.epoch
                enc_chk = json.dumps(cmd, separators=(",", ":")).encode("utf-8")
                if len(enc_chk) > 7600:
                    sys.stderr.write(f"[MCO CURATOR] WARNING: oversized command ({len(enc_chk)} B) dropped: op={cmd.get('op')} kind={cmd.get('kind')}\n")
                    self.fsm.rollback_dispatched(str(cmd.get("action_id", "")), picture=self.picture)
                    continue
                if len(self._inflight_cmds) >= (self._inflight_cmds.maxlen or 256):
                    sys.stderr.write("[MCO CURATOR] WARNING: _inflight_cmds overflow, dropping oldest unacked cmd\n")
                self._inflight_cmds.append((int(cmd["_cseq"]), now_w, cmd))
            # Drop very old unacked commands (>60s wall time) if extension vanished
            while self._inflight_cmds and (now_w - self._inflight_cmds[0][1]) > 60.0:
                self._inflight_cmds.popleft()

            for _cseq, _, cmd in list(self._inflight_cmds):
                if len(lines) >= 16:
                    break
                enc = json.dumps(cmd, separators=(",", ":"))
                if total_bytes + len(enc) + 1 > 64 * 1024 and lines:
                    break
                lines.append(enc)
                total_bytes += len(enc) + 1

            # Legacy / direct callers without X-Curator-Ack drain immediately once
            if ack_cseq is None:
                for _ in range(len(lines)):
                    if self._inflight_cmds:
                        self._inflight_cmds.popleft()
        return "\n".join(lines) + ("\n" if lines else "")

    def handle_heartbeat(self, body: dict[str, Any], ack_cseq: int | None = None) -> str:
        push_health = False
        health_payload: HealthSummary | None = None
        with self.lock:
            now_w = time.time()
            was_disc = not self.arma_connected
            self.arma_connected = True
            self.last_arma_wall = now_w
            self.ext_stats = body
            if ack_cseq is not None:
                self._ack_cmds_locked(ack_cseq)
            if was_disc and not self.wm.scan_completed:
                self._resync_pending = True
            elif not self.wm.scan_completed and self._epoch_first_pkt_wall > 0.0 and (now_w - self._epoch_first_pkt_wall) > 45.0:
                self._resync_pending = True
                self._epoch_first_pkt_wall = now_w
            if self.sse_clients:
                health_payload = self.health_summary()
                hkey = json.dumps(health_payload, sort_keys=True, separators=(",", ":"))
                if hkey != self._last_health_key or (now_w - self._last_health_push) >= 15.0:
                    self._last_health_key = hkey
                    self._last_health_push = now_w
                    push_health = True
        if push_health and health_payload is not None:
            self.broadcast_sse("health", health_payload)
        return self.drain_commands_ndjson(ack_cseq=ack_cseq)

    def handle_ingest(
        self,
        pkt: dict[str, Any],
        ext_seq: int | None = None,
        ack_cseq: int | None = None,
    ) -> str:
        wake_a = False
        wake_b = False
        with self.lock:
            self.arma_connected = True
            self.last_arma_wall = time.time()
            if ack_cseq is not None:
                self._ack_cmds_locked(ack_cseq)

            kind = pkt.get("k", "")
            # Detect Arma server restart (extension seq restarts at 1)
            if ext_seq is not None and ext_seq == 1 and self._last_ext_seq > 1:
                self._last_ext_seq = 0
                self._inflight_cmds.clear()

            if ext_seq is not None and ext_seq > 0:
                if self._last_ext_seq > 0 and ext_seq <= self._last_ext_seq:
                    # Idempotent retry of already-ingested packet: skip re-processing, return unacked commands
                    return self.drain_commands_ndjson(ack_cseq=ack_cseq)
                if self._last_ext_seq > 0 and ext_seq > self._last_ext_seq + 1:
                    missed = ext_seq - self._last_ext_seq - 1
                    self.recorder.write(
                        "discontinuity",
                        self.wm.mission_time,
                        {"reason": "telemetry_gap", "expected_seq": self._last_ext_seq + 1, "got_seq": ext_seq, "missed": missed},
                    )
                    self.log_event("GAP", f"Telemetry gap detected: missed {missed} packet(s) (seq {self._last_ext_seq + 1}..{ext_seq - 1})")
                    if not self.wm.scan_completed:
                        self._resync_pending = True
                self._last_ext_seq = ext_seq

            reset_done, same_resync, r_world, r_op = self.pipeline.sync_epoch_for_packet(
                pkt,
                force_reset=(kind == "scan_meta" and (self.recorder.path is None or self.recorder.epoch == "")),
                fallback_epoch=f"op_{int(time.time())}",
            )
            if reset_done:
                self.command_queue = collections.deque((c for c in self.command_queue if c.get("op") == "resync"), maxlen=256)
                self._inflight_cmds = collections.deque((item for item in self._inflight_cmds if item[2].get("op") == "resync"), maxlen=256)
                self._action_seq = 0
                self._pending_hat_a_wake = False
                self._pending_hat_a_urgent = False
                self._epoch_first_pkt_wall = time.time()
                if kind != "scan_meta":
                    self._resync_pending = True
                self.recorder.start_new(r_world, r_op, epoch=self.wm.epoch, seed=self.pipeline.seed, mode=self.fsm.mode)
            elif same_resync:
                self.recorder.write("discontinuity", float(pkt.get("t", 0)), {"reason": "resync_scan"})
                self.recorder.write("session_update", float(pkt.get("t", 0)), {"world": r_world, "op_name": r_op})
                self.recorder.rename_if_placeholder(r_world, r_op)

            self.recorder.write("raw_packet", float(pkt.get("t", self.wm.mission_time)), pkt)
            if kind == "action_audit":
                self.recorder.write("action_audit", float(pkt.get("t", self.wm.mission_time)), pkt)
                aid = str(pkt.get("action_id", ""))
                ok_flag = bool(pkt.get("ok", False))
                rsn = str(pkt.get("reason", ""))
                akind = str(pkt.get("kind", ""))
                if aid:
                    if ok_flag:
                        self.fsm.ack_action_ok(aid)
                    else:
                        self.fsm.rollback_dispatched(aid, picture=self.picture, unreachable=(rsn == "order_no_comms"))
                self.log_event("AUDIT", f"SQF {'OK' if ok_flag else 'REJ'} {akind} ({rsn})", t=pkt.get("t"))
                for pr in self.fsm.proposals:
                    if pr.action_id == aid and aid:
                        pr.sqf_audit = f"{'ok' if ok_flag else 'err'}:{rsn}"
                        if ok_flag:
                            pr.status = "executed"
                        elif pr.status in ("approved", "executed"):
                            pr.status = "rejected"
                        break
                self.broadcast_state()
                return self.drain_commands_ndjson(ack_cseq=ack_cseq)

            res = self.pipeline.step(
                pkt,
                self.llm,
                llm_busy_a=self._llm_busy_a,
                llm_busy_b=self._llm_busy_b,
                allow_stand_downs=True,
            )
            if kind == "scan_meta" and self.wm.atlas is None and self._tile_meta_url:
                threading.Thread(target=self.fetch_atlas, args=(self.wm.world,), daemon=True).start()
            if kind == "scan_done":
                self._resync_pending = False
            elif not self.wm.scan_completed and self._epoch_first_pkt_wall > 0.0 and (time.time() - self._epoch_first_pkt_wall) > 45.0:
                self._resync_pending = True
                self._epoch_first_pkt_wall = time.time()
            for expired_aid in self.fsm.sweep_stale_actions(self.wm.mission_time, picture=self.picture):
                self.log_event("AUDIT", f"SQF audit timed out ({expired_aid}) — rolled back")
                for pr in self.fsm.proposals:
                    if pr.action_id == expired_aid:
                        pr.sqf_audit = "err:audit_lost"
                        if pr.status in ("approved", "executed"):
                            pr.status = "rejected"
                        break

            for tr in res["transitions"]:
                self.recorder.write("fsm_transition", self.wm.mission_time, {"transition": tr, "state": self.fsm.state})
            for it in res["new_intel"]:
                self.recorder.write("c2_intel", it.t, asdict(it))
            for sd in res["stand_downs"]:
                self.recorder.write("stand_down", self.wm.mission_time, sd)
                if sd.get("executed"):
                    aid = f"sd_{sd['group_id']}_{int(self.wm.mission_time)}"
                    sd_cmd = {k: v for k, v in sd.items() if k != "executed"}
                    self._enqueue_cmd_locked({
                        "op": "action",
                        "ep": self.wm.epoch,
                        "action_id": aid,
                        "snapshot_id": self.wm.snapshot_id,
                        "t": self.wm.mission_time,
                        **sd_cmd,
                    })
            for lr in res["local_reacts"]:
                self.recorder.write("local_react", self.wm.mission_time, lr)
                if lr.get("executed"):
                    self._dispatch_local_react_locked(lr)

            wake_a = bool(res["wake_a"])
            wake_b = bool(res["wake_b"])
            if (
                self._llm_busy_a
                and self.fsm.has_waking_intel(res["new_intel"])
                and self.picture.has_orderable_assets()
                and self.fsm.state not in ("STAGING", "CONCLUDED")
            ):
                self._pending_hat_a_wake = True
            if wake_a:
                self._llm_busy_a = True
                self._pending_hat_a_wake = False
                self._pending_hat_a_urgent = False
                self.fsm.last_hat_a_call = self.wm.mission_time
            if wake_b:
                self._llm_busy_b = True
                self.fsm.last_hat_b_call = self.wm.mission_time

            should_push_state = (
                kind in ("scan_done", "slice_a", "slice_m", "slice_c", "events")
                or (kind == "slice_b" and bool(pkt.get("fin", False)))
                or bool(res["transitions"])
                or bool(res["new_intel"])
                or bool(res["stand_downs"])
                or bool(res["local_reacts"])
                or wake_a
                or wake_b
            )

        if should_push_state:
            self.broadcast_state()

        if wake_a:
            threading.Thread(target=self._run_llm_turn, args=("A",), daemon=True).start()
        if wake_b:
            threading.Thread(target=self._run_llm_turn, args=("B",), daemon=True).start()

        return self.drain_commands_ndjson(ack_cseq=ack_cseq)

    def _run_llm_turn(self, hat: str) -> None:
        try:
            with self.lock:
                turn_epoch = self.wm.epoch
                snap_id = self.wm.snapshot_id
                t_snap = self.wm.mission_time
                fsm_st = self.fsm.state
                if hat == "A":
                    payload = self.pipeline.build_hat_a_payload(self.llm)
                    self.pipeline.last_hat_a_digest = self.pipeline.hat_a_digest(payload)
                    self.pipeline.last_hat_a_digest_t = t_snap
                    dist_intel = [it.distorted_text for it in self.c2.commander_inbox[-4:]]
                    gt = f"ACE={self.wm.ace_medical_summary()['band']}, EnemyLoss={self.wm.enemy_loss_ratio():.0%}, BelievedLoss={self.picture.believed_loss_ratio():.0%}, State={fsm_st}"
                else:
                    payload = self.llm.build_hat_b_payload(self.wm, self.fsm)
                    dist_intel = []
                    gt = f"Isolation={self.wm.isolation_seconds/60:.1f}m, MinEnemyDist={int(self.wm.min_dist_to_enemy_ai())}m"

            parsed, latency_ms, usage = self.llm.decide(hat, payload)

            with self.lock:
                if turn_epoch and self.wm.epoch and turn_epoch != self.wm.epoch:
                    return
                if "error" in usage:
                    self.log_event("ERROR", f"Gemini Hat {hat} error (backoff {usage.get('backoff_s', 0)}s): {usage['error']}")
                    self.recorder.write("llm_error", t_snap, {"hat": hat, "error": usage["error"], "latency_ms": latency_ms})
                    return

                cur_mode = self.fsm.mode
                if cur_mode == "PAUSED":
                    return
                created = self.pipeline.materialize_proposals(
                    hat,
                    parsed,
                    latency_ms,
                    self.llm,
                    snap_id=snap_id,
                    t_snap=t_snap,
                    fsm_st=fsm_st,
                    dist_intel=dist_intel,
                    gt=gt,
                    usage=usage,
                )
                for idx, pr in enumerate(created):
                    if pr.status == "executed":
                        pr.action_id = self._dispatch_action_locked(pr.action, snap_id, t_snap)
                        self._enqueue_zeus_notice_locked("AUTO", pr)
                    elif pr.status == "pending":
                        self._enqueue_zeus_notice_locked("PENDING", pr)
                    rec_usage = usage if idx == 0 else {"input": 0, "cached": 0, "output": 0, "thought": 0, "shared_turn": True}
                    self.recorder.write(
                        "proposal",
                        t_snap,
                        {"proposal": asdict(pr), "prompt": payload, "response": parsed, "usage": rec_usage},
                    )
        finally:
            next_hat = ""
            with self.lock:
                ready = (
                    not self.fsm.awaiting_resync
                    and self.fsm.mode != "PAUSED"
                    and not (self.fsm.mode == "AUTO" and self.fsm.is_zeus_yielding())
                    and self.llm.is_ready
                    and not self.llm.in_backoff()
                )
                if hat == "A":
                    self._llm_busy_a = False
                    if self._pending_hat_a_wake:
                        urgent = self._pending_hat_a_urgent
                        self._pending_hat_a_wake = False
                        self._pending_hat_a_urgent = False
                        if (
                            self.fsm.mode != "PAUSED"
                            and self.llm.is_ready
                            and not self.llm.in_backoff()
                            and self.fsm.state not in ("STAGING", "CONCLUDED")
                            and (
                                urgent
                                or (
                                    ready
                                    and self.picture.has_orderable_assets()
                                    and (self.wm.mission_time - self.fsm.last_hat_a_call) >= 12.0
                                )
                            )
                        ):
                            self._llm_busy_a = True
                            self.fsm.last_hat_a_call = self.wm.mission_time
                            next_hat = "A"
                else:
                    self._llm_busy_b = False
                    if ready and self.fsm.should_wake_hat_b([], has_urgent_note=False):
                        self._llm_busy_b = True
                        self.fsm.last_hat_b_call = self.wm.mission_time
                        next_hat = "B"
        self.broadcast_state()
        if next_hat:
            threading.Thread(target=self._run_llm_turn, args=(next_hat,), daemon=True).start()

    def _enqueue_zeus_notice_locked(self, tag: str, pr: Any) -> None:
        act = pr.action if isinstance(pr.action, dict) else {}
        kind = str(act.get("kind") or "noop")
        if kind == "noop":
            return
        gid = act.get("group_id")
        target = f" G{gid}" if isinstance(gid, int) and gid >= 0 else ""
        detail = act.get("order") or act.get("mode") or act.get("mood") or act.get("action") or act.get("spawn_kind") or ""
        suffix = f" ({detail})" if detail else ""
        hint = " — approve on curator.mcore.xyz" if tag == "PENDING" else ""
        msg = f"[AI CURATOR {tag}] Hat {pr.hat}: {kind}{target}{suffix}{hint}"
        self._enqueue_cmd_locked({"op": "zeus_notice", "msg": msg})

    def _dispatch_local_react_locked(self, lr: dict[str, Any]) -> str:
        self._action_seq += 1
        aid = f"lr_{lr['group_id']}_{int(self.wm.mission_time)}_{self._action_seq}"
        act = {k: lr[k] for k in ("kind", "group_id", "reaction", "pos", "dismount", "level", "battle_id", "prev_reaction") if k in lr}
        self._enqueue_cmd_locked({
            "op": "action",
            "ep": self.wm.epoch,
            "action_id": aid,
            "snapshot_id": self.wm.snapshot_id,
            "t": self.wm.mission_time,
            **{k: act[k] for k in ("kind", "group_id", "reaction", "pos", "dismount", "level") if k in act},
        })
        self.fsm.record_dispatched(aid, act, self.wm.mission_time, max_age=65.0)
        return aid

    def _dispatch_action_locked(self, act: dict[str, Any], snap_id: int, cmd_time: float, max_age: int | None = None) -> str:
        self._action_seq += 1
        aid = f"act_{int(self.wm.mission_time)}_{self._action_seq}"
        cmd = {"op": "action", "ep": self.wm.epoch, "action_id": aid, "snapshot_id": snap_id, "t": cmd_time, **act}
        if max_age is not None:
            cmd["max_age"] = max_age
        if act.get("kind") == "relay_radio_intel":
            fg = self.wm.groups.get(int(act.get("from_group", -1)))
            if fg is not None:
                cmd["tier"] = fg.tier
        self._enqueue_cmd_locked(cmd)
        pic_snap = None
        if act.get("kind") in ("dispatch_investigate", "task_maneuver_group", "tactical_withdraw"):
            ogid = act.get("group_id")
            if isinstance(ogid, int) and ogid >= 0:
                pic_snap = self.picture.record_order_sent(ogid, str(act.get("kind")), act.get("pos"), self.wm.mission_time)
        used_ambient = act.get("kind") == "spawn_ambient_world" and act.get("spawn_kind") != "civ_vehicle"
        if used_ambient:
            self.wm.ambient_spawns_used += 1
        self.fsm.record_dispatched(
            aid,
            act,
            self.wm.mission_time,
            pic_snap=pic_snap,
            used_ambient=used_ambient,
            max_age=float(max_age if max_age is not None else 65.0),
        )
        return aid

    def add_director_note(self, text: str, author: str) -> None:
        with self.lock:
            note = {"t": round(self.wm.mission_time, 1), "author": author, "text": text}
            self.fsm.director_notes.append(note)
            self.recorder.write("director_note", self.wm.mission_time, note)
            self.log_event("ZEUS", f"Note ({author}): {text}")
            can_wake = (
                (self.fsm.mode != "PAUSED")
                and self.llm.is_ready
                and (not self.llm.in_backoff())
                and (self.fsm.state not in ("STAGING", "CONCLUDED"))
            )
            should_wake = can_wake and (not self._llm_busy_a)
            if should_wake:
                self._llm_busy_a = True
                self._pending_hat_a_wake = False
                self._pending_hat_a_urgent = False
                self.fsm.last_hat_a_call = self.wm.mission_time
            elif can_wake:
                self._pending_hat_a_wake = True
                self._pending_hat_a_urgent = True
        self.broadcast_state()
        if should_wake:
            threading.Thread(target=self._run_llm_turn, args=("A",), daemon=True).start()

    def decide_proposal(self, prop_id: str, approve: bool, author: str) -> tuple[bool, str]:
        with self.lock:
            if approve and self.fsm.mode == "PAUSED":
                return False, "paused"
            for pr in self.fsm.proposals:
                if pr.proposal_id == prop_id and pr.status == "pending":
                    pr.decided_by = author
                    if not approve:
                        pr.status = "rejected"
                        self.recorder.write("proposal_decision", self.wm.mission_time, {"proposal_id": prop_id, "approved": False, "status": pr.status, "by": author})
                        self.broadcast_state()
                        return True, "rejected"

                    age_s = self.wm.mission_time - pr.t
                    if age_s < -5.0 or age_s > 120.0:
                        pr.status = "rejected"
                        pr.guardrail_ok = False
                        pr.guardrail_reason = f"expired_card:{int(max(0.0, age_s))}s"
                        self.recorder.write("proposal_decision", self.wm.mission_time, {"proposal_id": prop_id, "approved": False, "status": pr.status, "reason": pr.guardrail_reason, "by": author})
                        self.broadcast_state()
                        return False, pr.guardrail_reason

                    ok, reason = self.fsm.validate_action(pr.hat, pr.action, pr.snapshot_id)
                    if not ok:
                        pr.status = "rejected"
                        pr.guardrail_ok = False
                        pr.guardrail_reason = reason
                        if reason == "order_no_comms":
                            ogid = pr.action.get("group_id")
                            if isinstance(ogid, int) and ogid >= 0:
                                self.picture.record_order_unreachable(ogid, self.wm.mission_time)
                        self.recorder.write("proposal_decision", self.wm.mission_time, {"proposal_id": prop_id, "approved": False, "status": pr.status, "reason": reason, "by": author})
                        self.broadcast_state()
                        return False, reason

                    pr.status = "approved"
                    pr.action_id = self._dispatch_action_locked(pr.action, pr.snapshot_id, pr.t, max_age=125)
                    self.recorder.write("proposal_decision", self.wm.mission_time, {"proposal_id": prop_id, "approved": True, "status": pr.status, "action_id": pr.action_id, "by": author})
                    self.broadcast_state()
                    return True, "approved"
        return False, "not_found"

    def rate_proposal(self, prop_id: str, rating: int, author: str) -> bool:
        with self.lock:
            for pr in self.fsm.proposals:
                if pr.proposal_id == prop_id:
                    pr.rating = max(-1, min(1, int(rating)))
                    self.recorder.write("proposal_rating", self.wm.mission_time, {"proposal_id": prop_id, "rating": pr.rating, "by": author})
                    self.broadcast_state()
                    return True
        return False

    def add_bookmark(self, label: str, author: str) -> dict[str, Any]:
        with self.lock:
            bm = {"t": round(self.wm.mission_time, 1), "label": label or "Bookmark", "author": author, "state": self.fsm.state}
            self.fsm.bookmarks.append(bm)
            self.recorder.write("bookmark", self.wm.mission_time, bm)
        self.broadcast_state()
        return bm

    def health_summary(self) -> HealthSummary:
        with self.lock:
            stale = (time.time() - self.last_arma_wall) > 12.0 if self.last_arma_wall > 0 else True
            arma_ok = self.arma_connected and not stale
            if not self.llm.is_ready:
                badge = "UNCONFIGURED"
            elif self.llm.last_error:
                badge = "GEMINI_ERROR"
            elif arma_ok:
                badge = "CONNECTED"
            else:
                badge = "DISCONNECTED"
            return {
                "arma_connected": arma_ok,
                "status_badge": badge,
                "ext": self.ext_stats,
                "fps": self.wm.fps,
                "ai": self.wm.total_ai,
                "llm_busy": self._llm_busy,
                "llm": self.llm.metrics(),
            }

    def ui_state(self) -> UiSnapshot:
        with self.lock:
            return self.pipeline.ui_snapshot(
                health=dict(self.health_summary()),
                recording_file=self.recorder.path.name if self.recorder.path else "",
            )


def _decode_jwt_payload(token: str) -> dict[str, Any] | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        pad = "=" * (-len(parts[1]) % 4)
        raw = base64.urlsafe_b64decode(parts[1] + pad)
        obj = json.loads(raw.decode("utf-8"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def make_handler(app: CuratorApp, role: str = "ui") -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep stdout crisp; log only errors
            if args and str(args[1]).startswith(("4", "5")):
                sys.stderr.write(f"[HTTP:{role}] {self.address_string()} - {format % args}\n")

        def _has_cf_headers(self) -> bool:
            return any(k.lower().startswith("cf-") for k in self.headers)

        def _verify_cf_access(self) -> tuple[bool, dict[str, Any] | None]:
            jwt_hdr = self.headers.get("Cf-Access-Jwt-Assertion", "").strip()
            claims = _decode_jwt_payload(jwt_hdr) if jwt_hdr else None
            if app.cf_access_aud:
                if not claims:
                    return False, None
                aud = claims.get("aud")
                aud_ok = (aud == app.cf_access_aud) or (isinstance(aud, list) and app.cf_access_aud in aud)
                exp = float(claims.get("exp", 0) or 0)
                if not aud_ok or exp <= time.time():
                    return False, None
                if app.cf_access_team:
                    expected_iss = f"https://{app.cf_access_team}.cloudflareaccess.com"
                    if str(claims.get("iss", "")).rstrip("/") != expected_iss:
                        return False, None
            return True, claims

        def _zeus_author(self, claims: dict[str, Any] | None = None) -> str:
            if claims and claims.get("email"):
                return str(claims["email"])
            if self.headers.get("Cf-Access-Jwt-Assertion"):
                return self.headers.get("Cf-Access-Authenticated-User-Email", "cf-zeus")
            return "local-zeus"

        def _check_ext_token(self) -> bool:
            if app.allow_unauthenticated:
                return True
            if not app.token:
                return False
            got = self.headers.get("X-Curator-Token", "")
            return hmac.compare_digest(got, app.token)

        def _check_csrf(self) -> tuple[bool, int, str]:
            ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return False, 415, "content_type_must_be_json"
            sfs = self.headers.get("Sec-Fetch-Site", "").strip().lower()
            if sfs and sfs not in ("same-origin", "none"):
                return False, 403, "cross_site_blocked"
            origin = self.headers.get("Origin", "").strip()
            host = self.headers.get("Host", "").strip().lower()
            if origin and host and urlparse(origin).netloc.lower() != host:
                return False, 403, "origin_mismatch"
            return True, 200, "ok"

        def _read_json(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length", "0") or "0")
            if n <= 0:
                return {}
            if n > 4 * 1024 * 1024:
                raise ValueError("payload_too_large")
            raw = self.rfile.read(n)
            return json.loads(raw.decode("utf-8"))

        def _send_bytes(self, code: int, ctype: str, data: bytes, cache_control: str = "no-cache") -> None:
            enc = ""
            if (
                role == "ui"
                and code == 200
                and len(data) > 2048
                and ctype.split(";", 1)[0].strip().lower() in _COMPRESSIBLE_CTYPES
            ):
                enc = _pick_http_encoding(self.headers.get("Accept-Encoding", ""))
                if enc == "zstd":
                    data = zstd.compress(data, level=3)
                elif enc == "gzip":
                    data = gzip.compress(data, compresslevel=5)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache_control)
            if enc:
                self.send_header("Content-Encoding", enc)
                self.send_header("Vary", "Accept-Encoding")
            if code >= 400:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, code: int, obj: Any) -> None:
            self._send_bytes(code, "application/json; charset=utf-8", json.dumps(obj, separators=(",", ":")).encode("utf-8"))

        def do_GET(self) -> None:
            if role == "ingest":
                self._send_json(404, {"error": "not_found"})
                return
            cf_ok, _ = self._verify_cf_access()
            if not cf_ok:
                self._send_json(403, {"error": "cf_access_required"})
                return
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(200, app.health_summary())
                return

            if path == "/api/state":
                self._send_json(200, app.ui_state())
                return

            if path == "/api/modpack":
                self._send_bytes(
                    200,
                    "application/json; charset=utf-8",
                    app._modpack_bytes,
                    cache_control="public, max-age=3600",
                )
                return

            if path == "/api/trails":
                with app.lock:
                    trail_payload = {
                        "op_epoch": app.wm.epoch,
                        "trails": {uid: list(pts) for uid, pts in app.wm.player_trails.items()},
                    }
                self._send_json(200, trail_payload)
                return

            if path == "/api/atlas":
                qs = parse_qs(parsed.query)
                req_world = (qs.get("world") or [""])[0].strip()
                with app.lock:
                    target_world = req_world or app.wm.world or "Altis"
                    atlas = (
                        app.wm.atlas
                        if (app.wm.atlas is not None and app.wm.atlas.world.lower() == target_world.lower())
                        else None
                    )
                    wsz = app.wm.world_size
                if atlas is None:
                    atlas = app.fetch_atlas(target_world)
                if atlas is None:
                    self._send_json(404, {"error": "atlas_not_found", "world": target_world, "world_size": wsz})
                else:
                    self._send_json(200, atlas.ui_payload())
                return

            if path == "/api/tiles/meta":
                qs = parse_qs(parsed.query)
                req_world = (qs.get("world") or ["altis"])[0].strip().lower()
                raw_meta = app.fetch_tile_meta(req_world)
                if raw_meta is None:
                    self._send_json(404, {"error": f"tiles_not_found:{req_world}"})
                else:
                    self._send_bytes(200, "application/json; charset=utf-8", raw_meta, cache_control="public, max-age=300")
                return

            tile_m = TILE_PATH_RE.match(path.lower())
            if tile_m:
                tw, tlayer, tz, tx, ty, text = tile_m.groups()
                zi, xi, yi = int(tz), int(tx), int(ty)
                if zi > 9 or xi >= (1 << zi) or yi >= (1 << zi):
                    self._send_json(400, {"error": "tile_out_of_range"})
                    return
                tdata = app.fetch_tile_bytes(tw, tlayer, zi, xi, yi, text)
                if tdata is None:
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.end_headers()
                    return
                mime = {"webp": "image/webp", "png": "image/png", "jpg": "image/jpeg"}[text]
                self._send_bytes(200, mime, tdata, cache_control="public, max-age=604800, immutable")
                return

            if path == "/api/recordings":
                recs = []
                if RECORDINGS_DIR.is_dir():
                    cands = list(RECORDINGS_DIR.glob("*.jsonl")) + list(RECORDINGS_DIR.glob("*.jsonl.zst"))
                    for p in sorted(cands, key=lambda x: x.name, reverse=True)[:30]:
                        recs.append({"name": p.name, "bytes": p.stat().st_size})
                self._send_json(200, {"recordings": recs})
                return

            if path.startswith("/api/recordings/"):
                fname = Path(path.split("/api/recordings/", 1)[1]).name
                fp = RECORDINGS_DIR / fname
                if not fp.is_file():
                    self._send_json(404, {"error": "not_found"})
                    return
                if "raw=1" in (parsed.query or ""):
                    frames = []
                    with (
                        zstd.open(fp, "rt", encoding="utf-8")
                        if fp.suffix == ".zst"
                        else fp.open("rt", encoding="utf-8")
                    ) as f:
                        for raw_line in f:
                            line = raw_line.strip()
                            if line:
                                try:
                                    frames.append(json.loads(line))
                                except ValueError:
                                    continue
                    self._send_json(200, {"name": fname, "events": frames})
                    return
                self._send_json(200, build_replay_frames(fp, app.catalog))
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
                            send_chunk("event: ping\ndata: {}\n\n")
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
            if rel == "index.html":
                self._send_bytes(200, "text/html; charset=utf-8", _render_index_html(STATIC_DIR), cache_control="no-store")
                return
            qs = parse_qs(parsed.query)
            v_param = (qs.get("v", [""])[0] or "").strip()
            is_hashed = bool(v_param) and v_param == _asset_version(STATIC_DIR, rel)
            cc = "public, max-age=31536000, immutable" if is_hashed else "no-store"
            self._send_bytes(200, ext_map.get(target.suffix, "application/octet-stream"), target.read_bytes(), cache_control=cc)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if role == "ingest":
                if path not in ("/api/ingest", "/api/heartbeat"):
                    self._send_json(404, {"error": "not_found"})
                    return
                if self._has_cf_headers():
                    self._send_bytes(403, "text/plain", b"Forbidden")
                    return
                if not self._check_ext_token():
                    self._send_bytes(401, "text/plain", b"Unauthorized")
                    return
                try:
                    body = self._read_json()
                except Exception as exc:
                    self._send_json(400, {"error": f"bad_json: {exc}"})
                    return
                seq_hdr = self.headers.get("X-Curator-Seq", "").strip()
                ack_hdr = self.headers.get("X-Curator-Ack", "").strip()
                ext_seq = int(seq_hdr) if seq_hdr.isdigit() else None
                ack_cseq = int(ack_hdr) if ack_hdr.isdigit() else None
                try:
                    ndjson = (
                        app.handle_heartbeat(body, ack_cseq=ack_cseq)
                        if path == "/api/heartbeat"
                        else app.handle_ingest(body, ext_seq=ext_seq, ack_cseq=ack_cseq)
                    )
                except Exception as exc:
                    sys.stderr.write(f"[MCO CURATOR] Ingest error on {path}: {exc}\n")
                    traceback.print_exc(file=sys.stderr)
                    self._send_json(500, {"error": "ingest_internal_error"})
                    return
                self._send_bytes(200, "application/x-ndjson", ndjson.encode("utf-8"))
                return

            if path in ("/api/ingest", "/api/heartbeat"):
                self._send_json(404, {"error": "not_found"})
                return

            cf_ok, claims = self._verify_cf_access()
            if not cf_ok:
                self._send_json(403, {"error": "cf_access_required"})
                return
            csrf_ok, csrf_code, csrf_reason = self._check_csrf()
            if not csrf_ok:
                self._send_json(csrf_code, {"error": csrf_reason})
                return

            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json(400, {"error": f"bad_json: {exc}"})
                return

            author = self._zeus_author(claims)

            if path == "/api/mode":
                mode = str(body.get("mode", "")).upper()
                if mode not in ("SHADOW", "ASSISTANT", "AUTO", "PAUSED"):
                    self._send_json(400, {"error": "invalid_mode"})
                    return
                if not app.llm.is_ready and mode in ("ASSISTANT", "AUTO"):
                    self._send_json(400, {"error": "llm_unconfigured"})
                    return
                with app.lock:
                    app.fsm.mode = mode
                    app.recorder.write("mode_change", app.wm.mission_time, {"mode": mode, "by": author})
                app.broadcast_state()
                self._send_json(200, {"ok": True, "mode": mode})
                return

            if path == "/api/model":
                model = str(body.get("model", app.llm.model))
                thinking = str(body.get("thinking", app.llm.thinking_level))
                with app.lock:
                    app.llm.model = model
                    app.llm.thinking_level = thinking
                    if "hat_b_model" in body:
                        app.llm.hat_b_model = str(body.get("hat_b_model") or "").strip() or "gemini-helium"
                    if "hat_b_thinking" in body:
                        app.llm.hat_b_thinking_level = str(body.get("hat_b_thinking") or "").strip() or "medium"
                    res = {
                        "ok": True,
                        "model": app.llm.model,
                        "thinking": app.llm.thinking_level,
                        "hat_b_model": app.llm.hat_b_model,
                        "hat_b_thinking": app.llm.hat_b_thinking_level,
                    }
                app.broadcast_state()
                self._send_json(200, res)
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
                    app._enqueue_cmd_locked({"op": "resync"})
                self._send_json(200, {"ok": True})
                return

            if path.startswith("/api/proposal/") and path.endswith("/decide"):
                pid = path.split("/")[3]
                ok, reason = app.decide_proposal(pid, bool(body.get("approve", False)), author)
                code = 200 if ok else (404 if reason == "not_found" else 409)
                self._send_json(code, {"ok": ok, "reason": reason})
                return

            if path.startswith("/api/proposal/") and path.endswith("/rate"):
                pid = path.split("/")[3]
                ok = app.rate_proposal(pid, int(body.get("rating", 0)), author)
                self._send_json(200 if ok else 404, {"ok": ok})
                return

            self._send_json(404, {"error": "unknown_endpoint"})

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description="MCo AI Curator Sidecar & Web Dashboard")
    ap.add_argument("--host", default=os.environ.get("CURATOR_BIND", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("CURATOR_PORT", "18770")))
    ap.add_argument("--ingest-host", default=os.environ.get("CURATOR_INGEST_BIND", "127.0.0.1"))
    ap.add_argument("--ingest-port", type=int, default=int(os.environ.get("CURATOR_INGEST_PORT", "18771")))
    ap.add_argument("--model", default=os.environ.get("CURATOR_MODEL", "gemini-helium"))
    ap.add_argument("--thinking", default=os.environ.get("CURATOR_THINKING", "high"))
    ap.add_argument("--hat-b-model", default=os.environ.get("CURATOR_HAT_B_MODEL", "gemini-helium"))
    ap.add_argument("--hat-b-thinking", default=os.environ.get("CURATOR_HAT_B_THINKING", "medium"))
    ap.add_argument("--mode", default=os.environ.get("CURATOR_MODE", "SHADOW"))
    ap.add_argument("--token", default=os.environ.get("MCO_CURATOR_TOKEN", ""))
    ap.add_argument("--dry-mock", action="store_true", help="Run deterministic mock brain instead of calling Gemini API")
    ap.add_argument("--allow-unauthenticated", action="store_true", help="Allow local ingest without X-Curator-Token (dev only)")
    args = ap.parse_args()

    token = args.token
    allow_unauth = args.allow_unauthenticated or args.dry_mock
    if not token and not allow_unauth:
        token = secrets.token_hex(24)
        print("[MCO CURATOR] WARNING: MCO_CURATOR_TOKEN was empty; generated ephemeral runtime token. Set MCO_CURATOR_TOKEN so Arma can authenticate.", flush=True)

    app = CuratorApp(
        model=args.model,
        thinking=args.thinking,
        hat_b_model=args.hat_b_model,
        hat_b_thinking=args.hat_b_thinking,
        mode=args.mode.upper(),
        token=token,
        dry_mock=args.dry_mock,
        allow_unauthenticated=allow_unauth,
    )
    ui_srv = ThreadingHTTPServer((args.host, args.port), make_handler(app, role="ui"))
    ingest_srv = ThreadingHTTPServer((args.ingest_host, args.ingest_port), make_handler(app, role="ingest"))
    ingest_thread = threading.Thread(target=ingest_srv.serve_forever, daemon=True)
    ingest_thread.start()
    print(
        f"[MCO CURATOR] UI on http://{args.host}:{args.port} | Ingest on http://{args.ingest_host}:{args.ingest_port} "
        f"(mode={app.fsm.mode}, model=A:{app.llm.model}/{app.llm.thinking_level}, B:{app.llm.hat_b_model}/{app.llm.hat_b_thinking_level})",
        flush=True,
    )
    def _on_sigterm(_signum: int, _frame: Any) -> None:
        print("\n[MCO CURATOR] Received SIGTERM, shutting down...", flush=True)
        threading.Thread(target=ui_srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        ui_srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[MCO CURATOR] Shutting down...", flush=True)
    finally:
        ingest_srv.shutdown()
        ingest_srv.server_close()
        app.recorder.close(wait_upload=True)
        ui_srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
