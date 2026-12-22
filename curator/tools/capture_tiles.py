#!/usr/bin/env python3
"""Capture native multi-scale Arma 3 in-game map tiles via mco_dev_bridge and upload to R2.

Opens a fullscreen borderless RscMapControl inside the running Arma 3 client
(works in both Mission/Zeus preview and Eden Editor; temporarily hides map
markers and always restores them on exit), calibrates exact meters-per-pixel
at every zoom tier, captures zero-HUD serpentine blocks, slices exact 256x256
WebP tiles via ffmpeg, downsamples low zoom levels, and optionally uploads
the tile pyramid + meta.json (+ machine atlas) to Cloudflare R2.

Dependencies: Python 3.14+ stdlib (or backports.zstd on <3.14 via .venv) + ffmpeg.
Normally invoked automatically by extract_atlas.py, or standalone:
  ../.venv/bin/python -B capture_tiles.py --upload
  ../.venv/bin/python -B capture_tiles.py --tiles-dir /tmp/mco-tiles/tanoa --resume --upload
"""

from __future__ import annotations

import argparse
import array
import base64
import concurrent.futures
import contextlib
import datetime as dt
import hashlib
import hmac
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

TOOLS_DIR = Path(__file__).resolve().parent
CURATOR_DIR = TOOLS_DIR.parent
REPO_ROOT = CURATOR_DIR.parent

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
TILE_SIZE = 256


def load_dotenv(path: Path) -> None:
    """Populate os.environ from a simple KEY=VALUE .env file without overriding existing vars."""
    if not path.is_file():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


def load_workspace_dotenvs() -> None:
    """Load R2/bridge env defaults from Arma3Server/.env and sibling taf/debrief/.env if present."""
    candidates = [
        REPO_ROOT / ".env",
        CURATOR_DIR / ".env",
        REPO_ROOT.parent / "taf" / "debrief" / ".env",
        REPO_ROOT.parent / "taf" / ".env",
    ]
    for p in candidates:
        load_dotenv(p)


def auto_max_zoom(world_size: int) -> int:
    """Pick the highest slippy zoom level that delivers ~0.35-0.5 m/px on any terrain size.

    Examples: Stratis (8192m) -> z=6 (0.50m/px), Malden/Livonia/Takistan (12800m) -> z=7
    (0.39m/px), Tanoa/Chernarus (15360m) -> z=7 (0.47m/px), Altis (30720m) -> z=8 (0.47m/px).
    """
    ws = max(TILE_SIZE, int(world_size))
    return max(5, min(8, math.ceil(math.log2(ws / float(TILE_SIZE))) + 1))


def r2_credentials_from_env() -> dict[str, str] | None:
    endpoint = os.environ.get("S3_ENDPOINT", "").strip()
    bucket = os.environ.get("S3_BUCKET", "mts2").strip()
    ak = os.environ.get("S3_ACCESS_KEY", "").strip()
    sk = os.environ.get("S3_SECRET_KEY", "").strip()
    if not (endpoint and bucket and ak and sk):
        return None
    return {
        "endpoint": endpoint,
        "bucket": bucket,
        "access_key": ak,
        "secret_key": sk,
    }


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


class R2Client:
    """Minimal zero-dependency Cloudflare R2 / S3 SigV4 client (GET + PUT)."""

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "auto",
    ) -> None:
        parsed = urllib.parse.urlsplit(endpoint.rstrip("/"))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid S3_ENDPOINT: {endpoint!r}")
        self.scheme = parsed.scheme
        self.host = parsed.netloc
        self.base_path = parsed.path.rstrip("/")
        self.bucket = bucket.strip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region

    def _request(
        self,
        method: str,
        key: str,
        body: bytes = b"",
        extra_headers: dict[str, str] | None = None,
        timeout_s: float = 30.0,
    ) -> bytes:
        now = dt.datetime.now(dt.UTC)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")

        raw_path = f"{self.base_path}/{self.bucket}/{key.lstrip('/')}"
        canonical_uri = urllib.parse.quote(raw_path, safe="/-_.~")
        payload_hash = hashlib.sha256(body).hexdigest()

        headers = {
            "host": self.host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if extra_headers:
            for hk, hv in extra_headers.items():
                if hv:
                    headers[hk.lower()] = hv.strip()
        sorted_keys = sorted(headers.keys())
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted_keys)
        signed_headers = ";".join(sorted_keys)

        canonical_request = "\n".join(
            [method, canonical_uri, "", canonical_headers, signed_headers, payload_hash]
        )
        credential_scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                credential_scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        k_date = _hmac_sha256(("AWS4" + self.secret_key).encode("utf-8"), date_stamp)
        k_region = _hmac_sha256(k_date, self.region)
        k_service = _hmac_sha256(k_region, "s3")
        signing_key = _hmac_sha256(k_service, "aws4_request")
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

        req_headers = {k: v for k, v in headers.items() if k != "host"}
        req_headers["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        req_headers["User-Agent"] = "MCo-TileCapture/1.0"
        if body:
            req_headers["Content-Length"] = str(len(body))

        url = f"{self.scheme}://{self.host}{canonical_uri}"
        req = urllib.request.Request(
            url,
            data=body if method in ("PUT", "POST") else None,
            headers=req_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"R2 {method} {raw_path} failed: HTTP {exc.code}: {err_body[:200]}") from None

    def get_object(self, key: str, timeout_s: float = 20.0) -> bytes:
        return self._request("GET", key, timeout_s=timeout_s)

    def put_object(
        self,
        key: str,
        body: bytes,
        *,
        content_type: str = "application/octet-stream",
        cache_control: str = "",
        timeout_s: float = 30.0,
    ) -> None:
        hdrs = {"content-type": content_type}
        if cache_control:
            hdrs["cache-control"] = cache_control
        self._request("PUT", key, body=body, extra_headers=hdrs, timeout_s=timeout_s)


class BridgeClient:
    """HTTP client for mco_dev_bridge (SQF execution + window screenshots)."""

    def __init__(self, host: str, port: int, token: str = "", client_prefix: str = "mco-atlas") -> None:
        self.base_url = f"http://{host}:{port}"
        self.token = token
        self.client_id = f"{client_prefix}-{os.getpid()}"

    def _req(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        timeout: float = 45.0,
        hold: bool = False,
    ) -> tuple[int, dict[str, str], bytes]:
        headers = {
            "X-Bridge-Client": self.client_id,
            "X-Bridge-Wait-Ms": "30000",
        }
        if hold:
            headers["X-Bridge-Hold"] = "1"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            headers["Content-Type"] = "text/plain; charset=utf-8"
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with _NO_PROXY.open(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()

    def health(self) -> dict[str, Any]:
        code, _, data = self._req("GET", "/health", timeout=5.0)
        if code != 200:
            raise RuntimeError(f"Bridge health HTTP {code}: {data.decode('utf-8', 'replace')}")
        return json.loads(data.decode("utf-8"))

    def exec_sqf(self, sqf: str, timeout_ms: int = 30000, hold: bool = False) -> str:
        qs = urllib.parse.urlencode({"mode": "call", "timeout": str(timeout_ms)})
        code, hdrs, data = self._req(
            "POST",
            f"/exec?{qs}",
            body=sqf.encode("utf-8"),
            timeout=(timeout_ms / 1000.0) + 15.0,
            hold=hold,
        )
        text = data.decode("utf-8", "replace")
        status = hdrs.get("x-bridge-status", "ok" if code == 200 else "error")
        if code != 200 or status != "ok":
            raise RuntimeError(f"SQF error (HTTP {code}, status={status}): {text[:500]}")
        raw = text.strip()
        if raw.startswith('"') and raw.endswith('"'):
            raw = raw[1:-1].replace('""', '"')
        return raw

    def exec_json(self, sqf: str, timeout_ms: int = 30000, hold: bool = False) -> Any:
        return json.loads(self.exec_sqf(sqf, timeout_ms=timeout_ms, hold=hold))

    def capture_window(self, hold: bool = True, fmt: str = "png") -> bytes:
        path = "/screenshot/window?format=png" if fmt == "png" else "/screenshot/window"
        code, hdrs, data = self._req("GET", path, timeout=30.0, hold=hold)
        if code != 200:
            raise RuntimeError(f"Window capture HTTP {code}: {data.decode('utf-8', 'replace')[:300]}")
        if fmt == "png":
            ctype = hdrs.get("content-type", "").lower()
            if "image/png" not in ctype or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError(
                    f"Window capture returned {ctype or 'unknown'} instead of lossless PNG; "
                    "rebuild taf/dev-bridge/build_windows.bat and restart Arma 3"
                )
        return data


class ElevationMask:
    """Fast land/coast spatial test backed by an elevation grid or maps/<world>.json.zst."""

    def __init__(self, world_size: int, nx: int, ny: int, step: int, elev: list[int] | array.array[int]) -> None:
        self.world_size = int(world_size)
        self.nx = int(nx)
        self.ny = int(ny)
        self.step = int(step)
        self.elev = elev

    @classmethod
    def from_atlas(cls, atlas_path: Path) -> ElevationMask:
        raw = json.loads(zstd.decompress(atlas_path.read_bytes()).decode("utf-8"))
        g = raw["grid"]
        arr = array.array("h")
        arr.frombytes(base64.b64decode(g["elev_i16_b64"]))
        if sys.byteorder != "little":
            arr.byteswap()
        return cls(int(raw["worldSize"]), int(g["nx"]), int(g["ny"]), int(g["step"]), arr)

    def has_land_or_coast(self, wx0: float, wy0: float, wx1: float, wy1: float, pad: float, depth_m: int = -15) -> bool:
        ix0 = max(0, int((wx0 - pad) // self.step))
        ix1 = min(self.nx - 1, int((wx1 + pad) // self.step))
        iy0 = max(0, int((wy0 - pad) // self.step))
        iy1 = min(self.ny - 1, int((wy1 + pad) // self.step))
        nx = self.nx
        elev = self.elev
        for iy in range(iy0, iy1 + 1):
            row = iy * nx
            for ix in range(ix0, ix1 + 1):
                if elev[row + ix] > depth_m:
                    return True
        return False

    def deep_sea_point(self) -> tuple[float, float] | None:
        """Return a deep-water world point (wx, wy) for sampling native Arma ocean RGB, or None if landlocked."""
        best: tuple[int, float, float] | None = None
        for iy in range(2, self.ny - 2, 4):
            row = iy * self.nx
            for ix in range(2, self.nx - 2, 4):
                h = self.elev[row + ix]
                if h <= -35 and (best is None or h < best[0]):
                    best = (h, ix * self.step, iy * self.step)
        return (best[1], best[2]) if best else None


def find_atlas(world: str, override: Path | None = None) -> Path | None:
    if override and override.is_file():
        return override
    wl = world.lower()
    candidates = [
        CURATOR_DIR / "maps" / f"{wl}.json.zst",
        REPO_ROOT.parent / "taf" / "debrief" / "maps" / f"{wl}.json.zst",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def _require_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required for WebP tile slicing/downsampling but was not found on PATH.")


def slice_block_ffmpeg(
    raw_png: bytes,
    *,
    cx0: int,
    cy0: int,
    cw: int,
    ch: int,
    tw: int,
    th: int,
    keep_tiles: list[tuple[int, int, int, int, Path]],
    webp_quality: int,
) -> int:
    """Crop a captured lossless PNG block and slice kept 256x256 tiles into WebP in one ffmpeg pass."""
    if not keep_tiles:
        return 0
    out_w = tw * TILE_SIZE
    out_h = th * TILE_SIZE
    for _, _, _, _, out_p in keep_tiles:
        out_p.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tf.write(raw_png)
        tmp_png = Path(tf.name)

    try:
        base_f = f"[0:v]crop={cw}:{ch}:{cx0}:{cy0}"
        if cw != out_w or ch != out_h:
            base_f += f",scale={out_w}:{out_h}:flags=lanczos"
        n_out = len(keep_tiles)
        if n_out == 1:
            dx, dy, _, _, out_p = keep_tiles[0]
            vf = f"{base_f},crop={TILE_SIZE}:{TILE_SIZE}:{dx * TILE_SIZE}:{dy * TILE_SIZE}[t0]"
            cmd = [
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp_png),
                "-filter_complex", vf,
                "-map", "[t0]", "-frames:v", "1",
                "-c:v", "libwebp", "-quality", str(webp_quality), "-compression_level", "4",
                str(out_p),
            ]
        else:
            split_tags = "".join(f"[s{i}]" for i in range(n_out))
            parts = [f"{base_f},split={n_out}{split_tags}"]
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp_png)]
            map_args: list[str] = []
            for i, (dx, dy, _, _, out_p) in enumerate(keep_tiles):
                parts.append(f"[s{i}]crop={TILE_SIZE}:{TILE_SIZE}:{dx * TILE_SIZE}:{dy * TILE_SIZE}[t{i}]")
                map_args.extend([
                    "-map", f"[t{i}]", "-frames:v", "1",
                    "-c:v", "libwebp", "-quality", str(webp_quality), "-compression_level", "4",
                    str(out_p),
                ])
            cmd.extend(["-filter_complex", ";".join(parts)])
            cmd.extend(map_args)
        subprocess.run(cmd, check=True)
        return n_out
    finally:
        tmp_png.unlink(missing_ok=True)


def build_low_zoom_tiles(layer_dir: Path, base_zoom: int, webp_quality: int) -> int:
    """Recursively downsample base_zoom (e.g. z=2) to z=base_zoom-1 .. 0 via ffmpeg."""
    built = 0
    for z in range(base_zoom - 1, -1, -1):
        n = 1 << z
        src_z = z + 1
        for ty in range(n):
            for tx in range(n):
                children = [
                    layer_dir / str(src_z) / str(tx * 2 + dx) / f"{ty * 2 + dy}.webp"
                    for dy in range(2)
                    for dx in range(2)
                ]
                if not all(c.is_file() for c in children):
                    continue
                out_p = layer_dir / str(z) / str(tx) / f"{ty}.webp"
                out_p.parent.mkdir(parents=True, exist_ok=True)
                cmd = [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-i", str(children[0]), "-i", str(children[1]),
                    "-i", str(children[2]), "-i", str(children[3]),
                    "-filter_complex",
                    "[0:v][1:v]hstack=inputs=2[top];"
                    "[2:v][3:v]hstack=inputs=2[bot];"
                    "[top][bot]vstack=inputs=2,scale=256:256:flags=lanczos[out]",
                    "-map", "[out]", "-frames:v", "1",
                    "-c:v", "libwebp", "-quality", str(webp_quality), "-compression_level", "4",
                    str(out_p),
                ]
                subprocess.run(cmd, check=True)
                built += 1
    return built


def sample_ocean_color(layer_dir: Path, base_zoom: int, world_size: int, mask: ElevationMask | None) -> str:
    """Sample exact native Arma deep-ocean hex color from a captured base_zoom tile."""
    pt = mask.deep_sea_point() if mask else (world_size * 0.04, world_size * 0.96)
    if pt is None:
        return "#94a8c3"
    n = 1 << base_zoom
    tile_m = world_size / n
    tx = max(0, min(n - 1, int(pt[0] // tile_m)))
    ty = max(0, min(n - 1, int((world_size - pt[1]) // tile_m)))
    px = max(4, min(TILE_SIZE - 5, int(((pt[0] - tx * tile_m) / tile_m) * TILE_SIZE)))
    py = max(4, min(TILE_SIZE - 5, int((((world_size - pt[1]) - ty * tile_m) / tile_m) * TILE_SIZE)))
    tile_p = layer_dir / str(base_zoom) / str(tx) / f"{ty}.webp"
    if not tile_p.is_file():
        return "#94a8c3"
    proc = subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-i", str(tile_p),
            "-vf", f"crop=7:7:{px - 3}:{py - 3},scale=1:1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        capture_output=True,
        check=True,
    )
    if len(proc.stdout) >= 3:
        r, g, b = proc.stdout[0], proc.stdout[1], proc.stdout[2]
        return f"#{r:02x}{g:02x}{b:02x}"
    return "#94a8c3"


def merge_meta(existing: dict[str, Any], new_meta: dict[str, Any], world: str, layer: str) -> dict[str, Any]:
    layers = list(existing.get("layers", []))
    if layer not in layers:
        layers.append(layer)
    layer_exts = dict(existing.get("layerExts", {}))
    layer_exts[layer] = new_meta["ext"]
    return {
        "world": world,
        "worldSize": int(new_meta["worldSize"]),
        "worldSpan": float(new_meta["worldSpan"]),
        "tileSize": int(new_meta["tileSize"]),
        "maxZoom": max(int(existing.get("maxZoom", 0)), int(new_meta["maxZoom"])),
        "layers": layers,
        "ext": str(new_meta["ext"]),
        "layerExts": layer_exts,
        "yOrigin": "top",
        "oceanColor": str(new_meta.get("oceanColor", "#94a8c3")),
        "nativeGridZooms": new_meta.get("nativeGridZooms", {}),
    }


def upload_atlas_to_r2(
    atlas_zst_bytes: bytes,
    *,
    world: str,
    maps_prefix: str = "curator-maps",
    creds: dict[str, str] | None = None,
) -> None:
    cfg = creds or r2_credentials_from_env()
    if not cfg:
        raise RuntimeError("Missing S3_ENDPOINT / S3_BUCKET / S3_ACCESS_KEY / S3_SECRET_KEY in env or .env")
    r2 = R2Client(cfg["endpoint"], cfg["bucket"], cfg["access_key"], cfg["secret_key"])
    key = f"{maps_prefix.strip('/')}/{world.lower()}.json.zst"
    r2.put_object(
        key,
        atlas_zst_bytes,
        content_type="application/zstd",
        cache_control="public, max-age=3600",
        timeout_s=45.0,
    )
    print(f"Uploaded machine atlas to R2 {cfg['bucket']}/{key} ({len(atlas_zst_bytes) / 1024:.1f} KB)", flush=True)


def upload_tiles_to_r2(
    out_dir: Path,
    *,
    world: str,
    layer: str,
    meta_new: dict[str, Any],
    prefix: str = "map-tiles",
    workers: int = 24,
    creds: dict[str, str] | None = None,
) -> None:
    cfg = creds or r2_credentials_from_env()
    if not cfg:
        raise RuntimeError("Missing S3_ENDPOINT / S3_BUCKET / S3_ACCESS_KEY / S3_SECRET_KEY in env or .env")

    r2 = R2Client(cfg["endpoint"], cfg["bucket"], cfg["access_key"], cfg["secret_key"])
    pref = prefix.strip("/")
    meta_key = f"{pref}/{world}/meta.json"
    existing_r2: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        existing_r2 = json.loads(r2.get_object(meta_key, timeout_s=15.0).decode("utf-8"))

    layer_dir = out_dir / layer
    files: list[tuple[str, Path]] = []
    for z_dir in sorted(layer_dir.iterdir(), key=lambda p: int(p.name) if p.name.isdigit() else 99):
        if not z_dir.is_dir() or not z_dir.name.isdigit():
            continue
        for x_dir in sorted(z_dir.iterdir(), key=lambda p: int(p.name) if p.name.isdigit() else 9999):
            if not x_dir.is_dir() or not x_dir.name.isdigit():
                continue
            for f in sorted(x_dir.iterdir()):
                if f.is_file() and f.suffix.lower() == ".webp":
                    key = f"{pref}/{world}/{layer}/{z_dir.name}/{x_dir.name}/{f.name}"
                    files.append((key, f))

    total_mb = sum(p.stat().st_size for _, p in files) / 1048576.0
    print(f"Uploading {len(files)} WebP tiles ({total_mb:.1f} MB) to R2 {cfg['bucket']}/{pref}/{world}/{layer}/ ...", flush=True)

    t0 = time.time()
    done = 0

    def _put_one(item: tuple[str, Path]) -> None:
        key, fp = item
        raw = fp.read_bytes()
        for attempt in range(3):
            try:
                r2.put_object(
                    key,
                    raw,
                    content_type="image/webp",
                    cache_control="public, max-age=604800, immutable",
                    timeout_s=30.0,
                )
                return
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(0.5 * (attempt + 1))

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = [pool.submit(_put_one, it) for it in files]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()
            done += 1
            if done % 400 == 0 or done == len(files):
                rate = done / max(0.1, time.time() - t0)
                print(f"  uploaded {done}/{len(files)} tiles ({rate:.0f} tiles/s, {time.time() - t0:.1f}s)", flush=True)

    merged_r2 = merge_meta(existing_r2, meta_new, world, layer)
    r2.put_object(
        meta_key,
        json.dumps(merged_r2, separators=(",", ":")).encode("utf-8"),
        content_type="application/json",
        cache_control="public, max-age=300",
    )
    print(f"Uploaded {meta_key} -> maxZoom={merged_r2['maxZoom']} layers={merged_r2['layers']} in {time.time() - t0:.1f}s", flush=True)


def capture_world_tiles(
    bridge: BridgeClient,
    out_dir: Path,
    *,
    layer: str = "topo",
    min_zoom: int = 2,
    max_zoom: int = 0,
    mask: ElevationMask | None = None,
    all_tiles: bool = False,
    quality: int = 84,
    settle: float = 0.11,
    resume: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Capture a complete native multi-scale slippy tile pyramid from the live Arma 3 client."""
    _require_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)
    layer_dir = out_dir / layer
    layer_dir.mkdir(parents=True, exist_ok=True)

    init = bridge.exec_json(
        """
        private _old = uiNamespace getVariable ["MCO_TILE_DISP", displayNull];
        if (!isNull _old) then { _old closeDisplay 2; };
        private _parent = findDisplay 46;
        if (isNull _parent) then { _parent = findDisplay 313; };
        if (isNull _parent) exitWith { toJSON ["ERR_NO_DISPLAY"] };
        private _saved = allMapMarkers apply { [_x, markerAlpha _x] };
        uiNamespace setVariable ["MCO_TILE_SAVED_MK", _saved];
        { _x setMarkerAlphaLocal 0; } forEach allMapMarkers;
        private _d = _parent createDisplay "RscDisplayEmpty";
        private _m = _d ctrlCreate ["RscMapControl", 9910];
        _m ctrlSetPosition [safeZoneX, safeZoneY, safeZoneW, safeZoneH];
        _m ctrlCommit 0;
        uiNamespace setVariable ["MCO_TILE_DISP", _d];
        uiNamespace setVariable ["MCO_TILE_CTRL", _m];
        private _gridCfg = configFile >> "CfgWorlds" >> worldName >> "Grid";
        private _grids = ("true" configClasses _gridCfg) apply {
            [getNumber (_x >> "zoomMax"), abs (getNumber (_x >> "stepX"))]
        };
        toJSON [worldName, worldSize, getResolution select 0, getResolution select 1, safeZoneX, safeZoneY, safeZoneW, safeZoneH, _grids]
        """,
        hold=True,
    )
    if init and init[0] == "ERR_NO_DISPLAY":
        raise RuntimeError("No active Mission (46) or Eden Editor (313) display found in Arma 3. Load the terrain first.")

    world_raw, world_size, rw, rh, szx, szy, szw, szh, grid_cfg = init
    world = str(world_raw).strip().lower()
    world_size = int(world_size)
    rw, rh = int(rw), int(rh)
    grid_tiers = sorted(((float(zm), round(st)) for zm, st in grid_cfg if st > 0), key=lambda t: t[0])

    resolved_max_zoom = max_zoom if max_zoom > 0 else auto_max_zoom(world_size)
    resolved_min_zoom = min(min_zoom, resolved_max_zoom)

    if mask is None and not all_tiles:
        atlas_p = find_atlas(world)
        if atlas_p:
            mask = ElevationMask.from_atlas(atlas_p)
            print(f"Loaded land mask from {atlas_p} ({mask.nx}x{mask.ny} @ {mask.step}m)", flush=True)
        else:
            print("NOTE: No atlas found for ocean skipping; capturing full terrain grid.", flush=True)
    elif all_tiles:
        mask = None

    margin_x = max(180, int(rw * 0.10))
    margin_y = max(150, int(rh * 0.14))
    max_bx = max(1, (rw - 2 * margin_x) // TILE_SIZE)
    max_by = max(1, (rh - 2 * margin_y) // TILE_SIZE)
    warn_x = max(24, int(rw * 0.02))
    warn_top = max(20, int(rh * 0.024))
    warn_bot = max(110, int(rh * 0.128))

    print(
        f"Tile capture: world={world_raw} ({world_size}m), res={rw}x{rh}, "
        f"block={max_bx}x{max_by} ({max_bx * TILE_SIZE}x{max_by * TILE_SIZE}px), "
        f"z={resolved_min_zoom}..{resolved_max_zoom} ({world_size / (TILE_SIZE * (1 << resolved_max_zoom)):.3f} m/px)",
        flush=True,
    )

    native_grid_zooms: dict[str, int] = {}
    lowest_native_z = resolved_max_zoom
    t_start = time.time()
    total_blocks_done = 0
    total_tiles_written = 0

    try:
        # Calibrate exact meters/pixel ratio once at scale=0.05
        bridge.exec_sqf(
            f"""
            private _m = uiNamespace getVariable "MCO_TILE_CTRL";
            _m ctrlMapAnimAdd [0, 0.05, [{world_size * 0.5:.1f}, {world_size * 0.5:.1f}]];
            ctrlMapAnimCommit _m;
            "probe"
            """,
            hold=True,
        )
        time.sleep(0.08)
        bnds = bridge.exec_json(
            """
            private _m = uiNamespace getVariable "MCO_TILE_CTRL";
            private _tl = _m ctrlMapScreenToWorld [safeZoneX, safeZoneY];
            private _br = _m ctrlMapScreenToWorld [safeZoneX + safeZoneW, safeZoneY + safeZoneH];
            toJSON [_tl, _br, ctrlMapScale _m]
            """,
            hold=True,
        )
        mpp_per_scale = ((bnds[1][0] - bnds[0][0]) / rw) / float(bnds[2])

        encode_pool = concurrent.futures.ThreadPoolExecutor(max_workers=6)
        pending_futs: list[concurrent.futures.Future[int]] = []

        def drain_futs(limit: int = 12) -> None:
            nonlocal total_tiles_written
            while len(pending_futs) > limit:
                total_tiles_written += pending_futs.pop(0).result()

        try:
            for z in range(resolved_min_zoom, resolved_max_zoom + 1):
                n = 1 << z
                tile_m = world_size / n
                target_mpp = tile_m / TILE_SIZE
                exact_scale = target_mpp / mpp_per_scale
                if exact_scale > 0.999:
                    print(f"[z={z}] scale={exact_scale:.4f} exceeds RscMapControl scaleMax=1.0; will downsample from higher zoom.", flush=True)
                    continue
                if exact_scale < 0.0012:
                    print(f"[z={z}] scale={exact_scale:.5f} below RscMapControl scaleMin; stopping zoom ascent.", flush=True)
                    resolved_max_zoom = max(lowest_native_z, z - 1)
                    break
                lowest_native_z = min(lowest_native_z, z)

                matched_grid = 0
                for zm, gstep in grid_tiers:
                    if exact_scale <= zm:
                        matched_grid = gstep
                        break
                if matched_grid == 0 and grid_tiers:
                    matched_grid = grid_tiers[-1][1]
                if matched_grid > 0:
                    native_grid_zooms[str(z)] = matched_grid

                bx = min(n, max_bx, 4 if z == 2 else max_bx)
                by = min(n, max_by, 2 if z == 2 else max_by)

                plan: list[tuple[int, int, int, int, list[tuple[int, int, int, int, Path]]]] = []
                row_idx = 0
                for ty0 in range(0, n, by):
                    th = min(by, n - ty0)
                    wy1 = world_size - ty0 * tile_m
                    wy0 = world_size - (ty0 + th) * tile_m
                    tx_starts = list(range(0, n, bx))
                    if row_idx % 2 == 1:
                        tx_starts.reverse()
                    row_idx += 1
                    for tx0 in tx_starts:
                        tw = min(bx, n - tx0)
                        wx0 = tx0 * tile_m
                        wx1 = (tx0 + tw) * tile_m
                        if mask and z >= 4 and not mask.has_land_or_coast(wx0, wy0, wx1, wy1, pad=max(450.0, tile_m)):
                            continue
                        keep: list[tuple[int, int, int, int, Path]] = []
                        for dy in range(th):
                            for dx in range(tw):
                                tx = tx0 + dx
                                ty = ty0 + dy
                                twx0, twx1 = tx * tile_m, (tx + 1) * tile_m
                                twy1, twy0 = world_size - ty * tile_m, world_size - (ty + 1) * tile_m
                                if mask and z >= 4 and not mask.has_land_or_coast(twx0, twy0, twx1, twy1, pad=max(250.0, tile_m * 0.5)):
                                    continue
                                out_p = layer_dir / str(z) / str(tx) / f"{ty}.webp"
                                if resume and out_p.is_file() and out_p.stat().st_size > 100:
                                    continue
                                keep.append((dx, dy, tx, ty, out_p))
                        if keep:
                            plan.append((tx0, ty0, tw, th, keep))

                tz0 = time.time()
                print(
                    f"[z={z}] {n}x{n} ({target_mpp:.4f} m/px, scale={exact_scale:.6f}, grid={native_grid_zooms.get(str(z), 0)}m): "
                    f"capturing {len(plan)} blocks ({sum(len(p[4]) for p in plan)} tiles)...",
                    flush=True,
                )

                prev_cx, prev_cy = -1e9, -1e9
                for idx, (tx0, ty0, tw, th, keep) in enumerate(plan, start=1):
                    wx0 = tx0 * tile_m
                    wx1 = (tx0 + tw) * tile_m
                    wy1 = world_size - ty0 * tile_m
                    wy0 = world_size - (ty0 + th) * tile_m
                    cx = (wx0 + wx1) * 0.5
                    cy = (wy0 + wy1) * 0.5

                    bridge.exec_sqf(
                        f"""
                        private _m = uiNamespace getVariable "MCO_TILE_CTRL";
                        _m ctrlMapAnimAdd [0, {exact_scale:.8f}, [{cx:.3f}, {cy:.3f}]];
                        ctrlMapAnimCommit _m;
                        "ok"
                        """,
                        hold=True,
                    )
                    jump_m = math.hypot(cx - prev_cx, cy - prev_cy)
                    wait_s = max(settle, 0.22) if (idx == 1 or jump_m > max(3200.0, tile_m * bx * 1.6)) else settle
                    time.sleep(wait_s)
                    prev_cx, prev_cy = cx, cy

                    pts = bridge.exec_json(
                        f"""
                        private _m = uiNamespace getVariable "MCO_TILE_CTRL";
                        private _p0 = _m ctrlMapWorldToScreen [{wx0:.4f}, {wy1:.4f}];
                        private _p1 = _m ctrlMapWorldToScreen [{wx1:.4f}, {wy0:.4f}];
                        toJSON [_p0, _p1]
                        """,
                        hold=True,
                    )
                    px0 = ((pts[0][0] - szx) / szw) * rw
                    py0 = ((pts[0][1] - szy) / szh) * rh
                    px1 = ((pts[1][0] - szx) / szw) * rw
                    py1 = ((pts[1][1] - szy) / szh) * rh

                    cx0 = round(px0)
                    cy0 = round(py0)
                    cw = round(px1 - px0)
                    ch = round(py1 - py0)
                    if cx0 < warn_x or cy0 < warn_top or (cx0 + cw) > (rw - warn_x) or (cy0 + ch) > (rh - warn_bot):
                        print(f"  WARN z={z} block ({tx0},{ty0}) crop=({cx0},{cy0},{cw}x{ch}) close to UI edge!", flush=True)

                    raw_png = bridge.capture_window(hold=True, fmt="png")
                    fut = encode_pool.submit(
                        slice_block_ffmpeg,
                        raw_png,
                        cx0=cx0,
                        cy0=cy0,
                        cw=cw,
                        ch=ch,
                        tw=tw,
                        th=th,
                        keep_tiles=keep,
                        webp_quality=quality,
                    )
                    pending_futs.append(fut)
                    drain_futs(12)
                    total_blocks_done += 1

                    if idx % 25 == 0 or idx == len(plan):
                        el = time.time() - tz0
                        eta = (el / idx) * (len(plan) - idx)
                        print(f"  [z={z}] {idx}/{len(plan)} blocks ({el:.1f}s, ETA {eta:.0f}s)", flush=True)

            drain_futs(0)
        finally:
            encode_pool.shutdown(wait=True)
    finally:
        try:
            bridge.exec_sqf(
                """
                private _old = uiNamespace getVariable ["MCO_TILE_DISP", displayNull];
                if (!isNull _old) then { _old closeDisplay 2; };
                { _x params ["_mk", "_al"]; _mk setMarkerAlphaLocal _al; } forEach (uiNamespace getVariable ["MCO_TILE_SAVED_MK", []]);
                uiNamespace setVariable ["MCO_TILE_DISP", nil];
                uiNamespace setVariable ["MCO_TILE_CTRL", nil];
                uiNamespace setVariable ["MCO_TILE_SAVED_MK", nil];
                "restored"
                """,
                hold=False,
            )
            print("Restored Arma 3 display and map markers.", flush=True)
        except Exception as exc:
            print(f"WARNING: cleanup SQF failed: {exc}", file=sys.stderr)

    low_built = build_low_zoom_tiles(layer_dir, lowest_native_z, quality)
    total_tiles_written += low_built
    ocean_hex = sample_ocean_color(layer_dir, lowest_native_z, world_size, mask)
    for z in range(lowest_native_z):
        native_grid_zooms[str(z)] = native_grid_zooms.get(str(lowest_native_z), 10000)

    meta_new = {
        "world": world,
        "worldSize": world_size,
        "worldSpan": float(world_size),
        "tileSize": TILE_SIZE,
        "maxZoom": resolved_max_zoom,
        "ext": "webp",
        "yOrigin": "top",
        "oceanColor": ocean_hex,
        "nativeGridZooms": native_grid_zooms,
    }
    meta_file = out_dir / "meta.json"
    existing_local: dict[str, Any] = {}
    if meta_file.is_file():
        existing_local = json.loads(meta_file.read_text(encoding="utf-8"))
    merged_local = merge_meta(existing_local, meta_new, world, layer)
    meta_file.write_text(json.dumps(merged_local, indent=2) + "\n", encoding="utf-8")

    print(
        f"Tile capture complete: {total_blocks_done} blocks -> {total_tiles_written} WebP tiles "
        f"(maxZoom={resolved_max_zoom}, oceanColor={ocean_hex}) in {time.time() - t_start:.1f}s -> {out_dir}",
        flush=True,
    )
    return world, meta_new


def main() -> int:
    load_workspace_dotenvs()

    ap = argparse.ArgumentParser(description="Capture native multi-scale Arma 3 in-game map tiles via mco_dev_bridge")
    ap.add_argument("--host", default=os.environ.get("MCO_BRIDGE_HOST", "100.95.37.32"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MCO_BRIDGE_PORT", "18765")))
    ap.add_argument("--token", default=os.environ.get("MCO_BRIDGE_TOKEN", ""))
    ap.add_argument("--layer", choices=["topo"], default="topo")
    ap.add_argument("--min-zoom", type=int, default=2, help="Lowest zoom level captured natively (z=0..min-1 downsampled)")
    ap.add_argument("--max-zoom", type=int, default=0, help="Highest zoom level captured natively (0=auto ~0.35-0.5 m/px)")
    ap.add_argument("--tiles-dir", type=Path, default=None, help="Local staging directory (default: /tmp/mco-tiles/<world>)")
    ap.add_argument("--atlas", type=Path, default=None, help="Optional atlas .json.zst for ocean skipping")
    ap.add_argument("--all-tiles", action="store_true", help="Capture all tiles including open deep ocean")
    ap.add_argument("--quality", type=int, default=84, help="WebP quality (default 84)")
    ap.add_argument("--settle", type=float, default=0.11, help="Seconds to wait after map pan before capture")
    ap.add_argument("--resume", action="store_true", help="Skip blocks whose output WebP tiles already exist")
    ap.add_argument("--upload", action="store_true", help="Upload captured tiles + meta.json to Cloudflare R2")
    ap.add_argument("--upload-only", action="store_true", help="Skip capture and upload already-staged --tiles-dir")
    ap.add_argument("--keep-tiles", action="store_true", help="Keep auto-created temp staging dir after R2 upload")
    ap.add_argument("--prefix", default=os.environ.get("DEBRIEF_R2_TILES_PREFIX", "map-tiles"))
    ap.add_argument("--workers", type=int, default=24, help="Parallel R2 upload threads")
    ap.add_argument("--world", default="", help="World name (only needed with --upload-only)")
    args = ap.parse_args()

    if args.upload_only:
        out_dir = args.tiles_dir or (Path(tempfile.gettempdir()) / "mco-tiles" / args.world.strip().lower())
        meta_p = out_dir / "meta.json"
        if not meta_p.is_file():
            raise RuntimeError(f"--upload-only requires existing {meta_p}")
        meta_new = json.loads(meta_p.read_text(encoding="utf-8"))
        world = (args.world or meta_new.get("world") or "").strip().lower()
        if not world:
            raise RuntimeError("Could not determine world name for --upload-only (pass --world)")
        upload_tiles_to_r2(out_dir, world=world, layer=args.layer, meta_new=meta_new, prefix=args.prefix, workers=args.workers)
        return 0

    bridge = BridgeClient(args.host, args.port, args.token, client_prefix="mco-tile-cap")
    health = bridge.health()
    if not health.get("ok") or not health.get("sqf_alive"):
        raise RuntimeError(f"Arma 3 dev bridge not ready: {health}")

    world_meta = bridge.exec_json('toJSON [worldName, worldSize]')
    world = str(world_meta[0]).strip().lower()

    auto_staged = args.tiles_dir is None
    if args.tiles_dir is not None:
        out_dir = args.tiles_dir
    elif args.upload:
        out_dir = Path(tempfile.gettempdir()) / "mco-tiles" / world
    else:
        out_dir = CURATOR_DIR / "tiles" / world

    mask = ElevationMask.from_atlas(args.atlas) if (args.atlas and args.atlas.is_file() and not args.all_tiles) else None
    world, meta_new = capture_world_tiles(
        bridge,
        out_dir,
        layer=args.layer,
        min_zoom=args.min_zoom,
        max_zoom=args.max_zoom,
        mask=mask,
        all_tiles=args.all_tiles,
        quality=args.quality,
        settle=args.settle,
        resume=args.resume,
    )

    if args.upload:
        upload_tiles_to_r2(out_dir, world=world, layer=args.layer, meta_new=meta_new, prefix=args.prefix, workers=args.workers)
        if auto_staged and not args.keep_tiles:
            shutil.rmtree(out_dir, ignore_errors=True)
            print(f"Cleaned up temporary tile staging dir: {out_dir}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
