"""Mission-time-stamped .jsonl recorder capturing raw inputs, derived state, prompts, and ratings.

When R2 credentials (S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY, S3_SECRET_KEY) are
present in the environment, each completed recording (>= CURATOR_R2_MIN_BYTES)
is zstd-compressed (level 19) and uploaded asynchronously to <prefix>/<filename>.jsonl.zst
as soon as the recording closes (on op rotation or server shutdown).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

from schemas import R2Config

CURATOR_ROOT = Path(__file__).resolve().parent.parent
RECORDINGS_DIR = CURATOR_ROOT / "recordings"
DEFAULT_R2_PREFIX = "curator-recordings"
DEFAULT_R2_MIN_BYTES = 8192
ZSTD_LEVEL = 19


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sigv4_put(
    *,
    endpoint: str,
    bucket: str,
    access_key: str,
    secret_key: str,
    key: str,
    body: bytes,
    content_type: str = "application/zstd",
    region: str = "auto",
    timeout_s: float = 30.0,
) -> None:
    parsed = urllib.parse.urlsplit(endpoint.rstrip("/"))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid S3_ENDPOINT: {endpoint!r}")

    now = dt.datetime.now(dt.UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    base_path = parsed.path.rstrip("/")
    raw_path = f"{base_path}/{bucket.strip('/')}/{key.lstrip('/')}"
    canonical_uri = urllib.parse.quote(raw_path, safe="/-_.~")
    payload_hash = hashlib.sha256(body).hexdigest()

    headers = {
        "content-type": content_type,
        "host": parsed.netloc,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    sorted_keys = sorted(headers.keys())
    canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)
    canonical_request = "\n".join(
        ["PUT", canonical_uri, "", canonical_headers, signed_headers, payload_hash]
    )
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, "s3")
    signing_key = _hmac_sha256(k_service, "aws4_request")
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    req_headers = {k: v for k, v in headers.items() if k != "host"}
    req_headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    req_headers["Content-Length"] = str(len(body))
    req_headers["User-Agent"] = "MCo-CuratorRecorder/1.0"

    url = f"{parsed.scheme}://{parsed.netloc}{canonical_uri}"
    req = urllib.request.Request(url, data=body, headers=req_headers, method="PUT")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        resp.read()


def r2_config_from_env() -> R2Config | None:
    endpoint = os.environ.get("S3_ENDPOINT", "").strip()
    bucket = os.environ.get("S3_BUCKET", "").strip()
    access_key = os.environ.get("S3_ACCESS_KEY", "").strip()
    secret_key = os.environ.get("S3_SECRET_KEY", "").strip()
    if not (endpoint and bucket and access_key and secret_key):
        return None
    prefix = os.environ.get("CURATOR_R2_PREFIX", DEFAULT_R2_PREFIX).strip().strip("/")
    min_bytes = int(os.environ.get("CURATOR_R2_MIN_BYTES", str(DEFAULT_R2_MIN_BYTES)))
    return {
        "endpoint": endpoint,
        "bucket": bucket,
        "access_key": access_key,
        "secret_key": secret_key,
        "prefix": prefix or DEFAULT_R2_PREFIX,
        "min_bytes": max(0, min_bytes),
    }


def upload_recording_to_r2(path: Path, cfg: R2Config, *, retries: int = 2) -> bool:
    """Compress a finished .jsonl recording with zstd/19 and upload to R2; writes .uploaded sidecar marker on success."""
    marker = Path(str(path) + ".uploaded")
    if marker.exists() or not path.is_file():
        return False
    size = path.stat().st_size
    if size < int(cfg.get("min_bytes", DEFAULT_R2_MIN_BYTES)):
        return False

    zst_bytes = zstd.compress(path.read_bytes(), level=ZSTD_LEVEL)
    key = f"{cfg['prefix'].strip('/')}/{path.name}.zst"
    last_err: Exception | None = None
    for attempt in range(max(1, retries)):
        try:
            _sigv4_put(
                endpoint=cfg["endpoint"],
                bucket=cfg["bucket"],
                access_key=cfg["access_key"],
                secret_key=cfg["secret_key"],
                key=key,
                body=zst_bytes,
                content_type="application/zstd",
            )
            marker.write_text(f"{key}\n", encoding="utf-8")
            print(
                f"[MCO CURATOR] Uploaded {key} ({len(zst_bytes) / 1024:.1f} KB zst from {size / 1024:.1f} KB)",
                flush=True,
            )
            return True
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(3.0)
    print(f"[MCO CURATOR] Failed to upload recording {path.name} to R2: {last_err}", file=sys.stderr, flush=True)
    return False


class OpRecorder:
    def __init__(
        self,
        out_dir: Path | None = None,
        enabled: bool = True,
        r2_cfg: R2Config | None = None,
        auto_upload: bool | None = None,
    ) -> None:
        self.out_dir = out_dir or RECORDINGS_DIR
        self.enabled = enabled
        self.path: Path | None = None
        self.epoch: str = ""
        self.seed: int = 0
        self._stamp: str = ""
        self._is_placeholder_name: bool = False
        self._fp = None
        self._r2_cfg = r2_cfg if r2_cfg is not None else r2_config_from_env()
        self.auto_upload = (self._r2_cfg is not None) if auto_upload is None else (auto_upload and self._r2_cfg is not None)
        self._upload_threads: list[threading.Thread] = []

    def start_new(self, world: str, op_name: str = "", epoch: str = "", seed: int = 0, mode: str = "") -> Path | None:
        self.close(wait_upload=False)
        self.epoch = epoch
        self.seed = seed
        if not self.enabled:
            return None
        self.out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        self._stamp = stamp
        self._is_placeholder_name = (not op_name) or (op_name.strip().lower() in ("op", "session")) or (world.strip().lower() in ("", "unknown"))
        safe_op = "".join(c if c.isalnum() or c in "-_" else "_" for c in (op_name or "op"))[:32]
        base_stem = f"{stamp}_{world.lower()}_{safe_op}"
        cand = self.out_dir / f"{base_stem}.jsonl"
        suffix = 1
        while True:
            if (cand.parent / f"{cand.name}.zst").exists() or Path(str(cand) + ".uploaded").exists():
                suffix += 1
                cand = self.out_dir / f"{base_stem}_{suffix}.jsonl"
                continue
            try:
                self._fp = cand.open("x", encoding="utf-8", buffering=1)
                self.path = cand
                break
            except FileExistsError:
                suffix += 1
                cand = self.out_dir / f"{base_stem}_{suffix}.jsonl"
        hdr: dict[str, Any] = {"world": world, "op_name": op_name, "epoch": epoch, "seed": seed}
        if mode:
            hdr["mode"] = mode
        self.write("session_header", 0.0, hdr)
        return self.path

    def rename_if_placeholder(self, world: str, op_name: str) -> Path | None:
        if (
            not self.enabled
            or self._fp is None
            or self.path is None
            or not self._is_placeholder_name
            or not op_name
            or op_name.strip().lower() in ("op", "session")
        ):
            return self.path
        safe_world = (world or "unknown").lower()
        safe_op = "".join(c if c.isalnum() or c in "-_" else "_" for c in op_name)[:32]
        base_stem = f"{self._stamp or time.strftime('%Y%m%d_%H%M%S', time.gmtime())}_{safe_world}_{safe_op}"
        cand = self.out_dir / f"{base_stem}.jsonl"
        suffix = 1
        while cand == self.path or cand.exists() or (cand.parent / f"{cand.name}.zst").exists() or Path(str(cand) + ".uploaded").exists():
            if cand == self.path:
                self._is_placeholder_name = False
                return self.path
            suffix += 1
            cand = self.out_dir / f"{base_stem}_{suffix}.jsonl"
        old_path = self.path
        self._fp.flush()
        self._fp.close()
        try:
            old_path.rename(cand)
            self.path = cand
            self._is_placeholder_name = False
        except OSError:
            pass
        self._fp = self.path.open("a", encoding="utf-8", buffering=1)
        return self.path

    def write(self, rec_type: str, mission_time: float, payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        if self._fp is None:
            self.start_new("unknown", "session", epoch=self.epoch, seed=self.seed)
        assert self._fp is not None
        line = json.dumps(
            {
                "rec": rec_type,
                "t": round(float(mission_time), 3),
                "wall": round(time.time(), 3),
                "ep": self.epoch,
                "data": payload,
            },
            separators=(",", ":"),
        )
        self._fp.write(line + "\n")

    def _schedule_upload(self, finished_path: Path) -> None:
        if not (self.auto_upload and self._r2_cfg):
            return
        self._upload_threads = [t for t in self._upload_threads if t.is_alive()]
        cfg = dict(self._r2_cfg)
        t = threading.Thread(
            target=upload_recording_to_r2,
            args=(finished_path, cfg),
            daemon=True,
            name=f"r2-upload-{finished_path.name[:24]}",
        )
        self._upload_threads.append(t)
        t.start()

    def close(self, wait_upload: bool = False, wait_timeout_s: float = 40.0) -> None:
        finished: Path | None = None
        if self._fp is not None:
            finished = self.path
            try:
                self._fp.close()
            finally:
                self._fp = None
                self.path = None
                self._is_placeholder_name = False
        if finished is not None:
            self._schedule_upload(finished)
        if wait_upload:
            deadline = time.monotonic() + wait_timeout_s
            for t in list(self._upload_threads):
                rem = max(0.0, deadline - time.monotonic())
                if rem > 0:
                    t.join(timeout=rem)
            self._upload_threads = [t for t in self._upload_threads if t.is_alive()]
