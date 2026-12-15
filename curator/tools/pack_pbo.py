#!/usr/bin/env python3
"""Minimal pure-Python Arma 3 PBO packer for server-only addons (-serverMod).

Usage:
    python3 pack_pbo.py <source_dir> <output.pbo>
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys
from pathlib import Path


def pack_pbo(src_dir: Path, out_pbo: Path) -> None:
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Source directory not found: {src_dir}")

    prefix = src_dir.name
    prefix_file = src_dir / "$PBOPREFIX$"
    if prefix_file.is_file():
        prefix = prefix_file.read_text(encoding="utf-8").strip().strip("\\/")

    files: list[tuple[str, bytes]] = []
    for root, dirs, filenames in os.walk(src_dir):
        dirs.sort()
        filenames.sort()
        for fn in filenames:
            if fn == "$PBOPREFIX$" or fn == "addon.toml" or fn.endswith(".bak"):
                continue
            full = Path(root) / fn
            rel = full.relative_to(src_dir).as_posix().replace("/", "\\")
            files.append((rel, full.read_bytes()))

    files.sort(key=lambda item: item[0].lower())

    buf = bytearray()
    # 1. Product / Vers header entry (mime = 0x56657273 "sreV")
    buf.extend(b"\x00")
    buf.extend(struct.pack("<IIIII", 0x56657273, 0, 0, 0, 0))
    # Extended header properties: key\0value\0 ... \0
    buf.extend(b"prefix\x00" + prefix.encode("utf-8") + b"\x00")
    buf.extend(b"\x00")

    # 2. File table entries
    for rel, data in files:
        buf.extend(rel.encode("utf-8") + b"\x00")
        buf.extend(struct.pack("<IIIII", 0, len(data), 0, 0, len(data)))

    # 3. End-of-header null entry
    buf.extend(b"\x00")
    buf.extend(struct.pack("<IIIII", 0, 0, 0, 0, 0))

    # 4. File payloads
    for _, data in files:
        buf.extend(data)

    # 5. Trailing SHA-1 checksum (0x00 + 20-byte digest)
    digest = hashlib.sha1(buf).digest()
    buf.extend(b"\x00")
    buf.extend(digest)

    out_pbo.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_pbo.with_suffix(out_pbo.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(buf)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, out_pbo)
    if hasattr(os, "sync"):
        os.sync()
    print(f"Packed {out_pbo} ({len(files)} files, {len(buf):,} bytes, prefix={prefix})")


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: pack_pbo.py <source_dir> <output.pbo>", file=sys.stderr)
        return 2
    pack_pbo(Path(sys.argv[1]), Path(sys.argv[2]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
