#!/usr/bin/env python3
"""Pre-bake static Arma 3 Island Atlas (maps/<world>.json.gz) and MCo Modpack
Catalog (data/modpack.json) from a live Arma 3 session via mco_dev_bridge.

Usage:
    python3 extract_atlas.py [--host 100.95.37.32] [--port 18765] [--skip-modpack]
"""

from __future__ import annotations

import argparse
import array
import base64
import gzip
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
MAPS_DIR = ROOT_DIR / "maps"
DATA_DIR = ROOT_DIR / "data"

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class BridgeClient:
    def __init__(self, host: str, port: int, token: str = "") -> None:
        self.base_url = f"http://{host}:{port}"
        self.token = token

    def _req(self, method: str, path: str, body: bytes | None = None, timeout: float = 45.0) -> tuple[int, dict[str, str], bytes]:
        headers = {"X-Bridge-Client": "mco-extract-atlas"}
        if self.token:
            headers["X-Bridge-Token"] = self.token
        if body is not None:
            headers["Content-Type"] = "text/plain; charset=utf-8"
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with _NO_PROXY.open(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()

    def health(self) -> dict[str, Any]:
        code, _, data = self._req("GET", "/health", timeout=5.0)
        if code != 200:
            raise RuntimeError(f"Bridge health HTTP {code}: {data.decode('utf-8', 'replace')}")
        return json.loads(data.decode("utf-8"))

    def exec_json(self, sqf: str, timeout_ms: int = 30000) -> Any:
        qs = urllib.parse.urlencode({"mode": "call", "timeout": str(timeout_ms)})
        code, hdrs, data = self._req("POST", f"/exec?{qs}", body=sqf.encode("utf-8"), timeout=(timeout_ms / 1000.0) + 15.0)
        text = data.decode("utf-8", "replace")
        status = hdrs.get("x-bridge-status", "ok" if code == 200 else "error")
        if code != 200 or status != "ok":
            raise RuntimeError(f"SQF error (HTTP {code}, status={status}): {text[:500]}")
        # Arma returns SQF string literal for toJSON ("\"...\"") — unwrap once if quoted
        raw = text.strip()
        if raw.startswith('"') and raw.endswith('"'):
            raw = raw[1:-1].replace('""', '"')
        return json.loads(raw)


def rdp_simplify(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    if len(pts) <= 2:
        return pts
    ax, ay = pts[0]
    bx, by = pts[-1]
    dx, dy = bx - ax, by - ay
    denom = math.hypot(dx, dy)
    max_d = -1.0
    max_i = 0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        if denom == 0.0:
            d = math.hypot(px - ax, py - ay)
        else:
            d = abs(dy * px - dx * py + bx * ay - by * ax) / denom
        if d > max_d:
            max_d = d
            max_i = i
    if max_d > eps:
        left = rdp_simplify(pts[: max_i + 1], eps)
        right = rdp_simplify(pts[max_i:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def extract_heightmap(bridge: BridgeClient, world_size: int, step: int) -> tuple[int, int, list[int]]:
    nx = (world_size // step) + 1
    ny = (world_size // step) + 1
    print(f"[1/5] Extracting elevation grid ({nx}x{ny} @ {step}m)...", flush=True)
    elev: list[int] = [0] * (nx * ny)
    rows_per_batch = 16
    t0 = time.time()
    for y0 in range(0, ny, rows_per_batch):
        y1 = min(ny - 1, y0 + rows_per_batch - 1)
        sqf = f"""
        private _out = [];
        for "_iy" from {y0} to {y1} do {{
            private _y = _iy * {step};
            for "_ix" from 0 to {nx - 1} do {{
                private _h = round (getTerrainHeightASL [_ix * {step}, _y]);
                _out pushBack ((_h max -300) min 3000);
            }};
        }};
        toJSON _out
        """
        batch = bridge.exec_json(sqf, timeout_ms=25000)
        start = y0 * nx
        elev[start : start + len(batch)] = batch
        if (y0 // rows_per_batch) % 8 == 0 or y1 == ny - 1:
            print(f"    rows {y0}..{y1}/{ny - 1} ({time.time() - t0:.1f}s)", flush=True)
    return nx, ny, elev


def extract_locations(bridge: BridgeClient, world_size: int) -> list[list[Any]]:
    print("[2/5] Extracting named locations...", flush=True)
    mid = world_size / 2.0
    rad = math.ceil(world_size * 0.75)
    sqf = f"""
    private _types = [
        "NameCityCapital", "NameCity", "NameVillage", "NameLocal",
        "Hill", "Mount", "Airport", "Strategic", "NameMarine"
    ];
    private _locs = nearestLocations [[{mid}, {mid}, 0], _types, {rad}];
    private _out = [];
    {{
        private _nm = text _x;
        private _tp = type _x;
        private _p = locationPosition _x;
        private _sz = size _x;
        private _r = round ((_sz select 0) max (_sz select 1));
        if (_nm != "" || {{ _tp in ["Airport", "Hill"] }}) then {{
            _out pushBack [
                _nm,
                _tp,
                round (_p select 0),
                round (_p select 1),
                round (getTerrainHeightASL [_p select 0, _p select 1]),
                _r
            ];
        }};
    }} forEach _locs;
    toJSON _out
    """
    locs = bridge.exec_json(sqf, timeout_ms=25000)
    print(f"    found {len(locs)} locations", flush=True)
    return locs


def extract_roads(bridge: BridgeClient, world_size: int, nx: int, ny: int, step: int, elev: list[int]) -> tuple[list[list[Any]], list[list[Any]]]:
    print("[3/5] Extracting road graph (tiled nearRoads 720m over land tiles)...", flush=True)
    tile = 1000
    n_tiles = math.ceil(world_size / tile)
    land_tiles: list[tuple[int, int]] = []
    for ty in range(n_tiles):
        for tx in range(n_tiles):
            # Check if any sample inside/around this 1 km tile is above -2 m
            has_land = False
            x_start = max(0, (tx * tile - 100) // step)
            x_end = min(nx - 1, ((tx + 1) * tile + 100) // step)
            y_start = max(0, (ty * tile - 100) // step)
            y_end = min(ny - 1, ((ty + 1) * tile + 100) // step)
            for iy in range(y_start, y_end + 1, 2):
                row_off = iy * nx
                for ix in range(x_start, x_end + 1, 2):
                    if elev[row_off + ix] > -2:
                        has_land = True
                        break
                if has_land:
                    break
            if has_land:
                land_tiles.append((tx * tile + tile // 2, ty * tile + tile // 2))

    print(f"    scanning {len(land_tiles)} land tiles (skipped {n_tiles * n_tiles - len(land_tiles)} sea tiles)...", flush=True)

    # node_id -> (x, y, type_int, is_bridge, neighbors_list)
    type_map = {"MAIN ROAD": 0, "ROAD": 1, "TRACK": 2, "TRAIL": 3}
    nodes: dict[str, tuple[float, float, int, bool, list[str]]] = {}
    t0 = time.time()
    tiles_per_batch = 10
    for b in range(0, len(land_tiles), tiles_per_batch):
        chunk = land_tiles[b : b + tiles_per_batch]
        centers_sqf = "[" + ",".join(f"[{cx},{cy},0]" for cx, cy in chunk) + "]"
        sqf = f"""
        private _seen = createHashMap;
        private _out = [];
        {{
            private _rds = _x nearRoads 720;
            {{
                private _id = str _x;
                if !(_id in _seen) then {{
                    _seen set [_id, true];
                    private _info = getRoadInfo _x;
                    private _mt = _info select 0;
                    private _ped = _info select 2;
                    if (!_ped) then {{
                        private _p = getPosATL _x;
                        private _br = _info select 8;
                        private _con = (roadsConnectedTo [_x, true]) apply {{ str _x }};
                        _out pushBack [_id, round (_p select 0), round (_p select 1), _mt, _br, _con];
                    }};
                }};
            }} forEach _rds;
        }} forEach {centers_sqf};
        toJSON _out
        """
        rows = bridge.exec_json(sqf, timeout_ms=45000)
        for rid, rx, ry, mt, br, con in rows:
            if rid not in nodes:
                nodes[rid] = (float(rx), float(ry), type_map.get(mt, 2), bool(br), list(con))
        if (b // tiles_per_batch) % 10 == 0 or b + tiles_per_batch >= len(land_tiles):
            print(f"    tiles {min(b + tiles_per_batch, len(land_tiles))}/{len(land_tiles)} -> {len(nodes)} segments ({time.time() - t0:.1f}s)", flush=True)

    # Build undirected adjacency restricted to known nodes
    adj: dict[str, set[str]] = {k: set() for k in nodes}
    bridges: list[list[Any]] = []
    for rid, (rx, ry, rtype, is_br, con) in nodes.items():
        if is_br:
            bridges.append([int(rx), int(ry), rtype])
        for nb in con:
            if nb in adj and nb != rid:
                adj[rid].add(nb)
                adj[nb].add(rid)

    # Trace maximal chains between junctions (degree != 2) or road-type changes
    visited_edges: set[tuple[str, str]] = set()
    polylines: list[list[Any]] = []

    def edge_key(a: str, b: str) -> tuple[str, str]:
        return (a, b) if a < b else (b, a)

    def trace_from(start: str, nxt: str) -> None:
        ek = edge_key(start, nxt)
        if ek in visited_edges:
            return
        visited_edges.add(ek)
        chain = [start, nxt]
        rtype = nodes[nxt][2]
        has_bridge = nodes[start][3] or nodes[nxt][3]
        prev, cur = start, nxt
        while len(adj[cur]) == 2 and cur != start:
            cands = [n for n in adj[cur] if n != prev]
            if not cands:
                break
            cand = cands[0]
            if nodes[cand][2] != rtype:
                break
            ek2 = edge_key(cur, cand)
            if ek2 in visited_edges:
                break
            visited_edges.add(ek2)
            chain.append(cand)
            if nodes[cand][3]:
                has_bridge = True
            prev, cur = cur, cand

        pts = [(nodes[k][0], nodes[k][1]) for k in chain]
        eps = 12.0 if rtype <= 1 else 20.0
        simp = rdp_simplify(pts, eps)
        if len(simp) >= 2:
            polylines.append([rtype, 1 if has_bridge else 0, [[int(round(px)), int(round(py))] for px, py in simp]])

    # First trace from all junctions / endpoints (degree != 2)
    for rid, nbs in adj.items():
        if len(nbs) != 2:
            for nb in sorted(nbs):
                trace_from(rid, nb)

    # Then catch any pure closed loops (all degree 2)
    for rid, nbs in adj.items():
        for nb in sorted(nbs):
            if edge_key(rid, nb) not in visited_edges:
                trace_from(rid, nb)

    # Cluster nearby bridge segments into distinct bridge landmarks
    bridge_clusters: list[list[Any]] = []
    for bx, by, bt in bridges:
        merged = False
        for bc in bridge_clusters:
            if math.hypot(bc[0] - bx, bc[1] - by) < 80:
                merged = True
                break
        if not merged:
            bridge_clusters.append([bx, by, bt])

    print(f"    simplified {len(nodes)} segments -> {len(polylines)} polylines, {len(bridge_clusters)} bridges", flush=True)
    return polylines, bridge_clusters


def extract_landcover(bridge: BridgeClient, world_size: int, nx: int, ny: int, step: int, elev: list[int]) -> tuple[int, int, int, bytes, bytes]:
    lc_step = 300
    lc_nx = (world_size // lc_step) + 1
    lc_ny = (world_size // lc_step) + 1
    trees = bytearray(lc_nx * lc_ny)
    houses = bytearray(lc_nx * lc_ny)

    land_cells: list[tuple[int, int, int, int]] = []
    for iy in range(lc_ny):
        wy = iy * lc_step
        gy = min(ny - 1, wy // step)
        for ix in range(lc_nx):
            wx = ix * lc_step
            gx = min(nx - 1, wx // step)
            if elev[gy * nx + gx] > 0:
                land_cells.append((ix, iy, wx, wy))

    print(f"[4/5] Extracting land-cover grid ({lc_nx}x{lc_ny} @ {lc_step}m, {len(land_cells)} land cells)...", flush=True)
    t0 = time.time()
    batch_size = 80
    for b in range(0, len(land_cells), batch_size):
        chunk = land_cells[b : b + batch_size]
        pts_sqf = "[" + ",".join(f"[{wx},{wy},0]" for _, _, wx, wy in chunk) + "]"
        sqf = f"""
        private _out = [];
        {{
            private _t = count (nearestTerrainObjects [_x, ["TREE", "SMALL TREE"], 110, false, true]);
            private _h = count (nearestTerrainObjects [_x, ["HOUSE", "BUILDING", "CHURCH", "CHAPEL", "FUELSTATION", "HOSPITAL", "FORTRESS", "BUNKER"], 150, false, true]);
            _out pushBack [(_t min 255), (_h min 255)];
        }} forEach {pts_sqf};
        toJSON _out
        """
        rows = bridge.exec_json(sqf, timeout_ms=45000)
        for (ix, iy, _, _), (tc, hc) in zip(chunk, rows):
            idx = iy * lc_nx + ix
            trees[idx] = int(tc)
            houses[idx] = int(hc)
        if (b // batch_size) % 10 == 0 or b + batch_size >= len(land_cells):
            print(f"    cells {min(b + batch_size, len(land_cells))}/{len(land_cells)} ({time.time() - t0:.1f}s)", flush=True)

    return lc_step, lc_nx, lc_ny, bytes(trees), bytes(houses)


def extract_modpack(bridge: BridgeClient) -> dict[str, Any]:
    print("[5/5] Extracting static MCo modpack catalog (factions, vehicles, radios)...", flush=True)
    sqf = """
    private _factions = createHashMap;
    private _coefNs = missionNamespace getVariable ["mco_factionCoefNamespace", objNull];
    private _sideNames = ["EAST", "WEST", "INDEP", "CIV"];
    {
        private _fc = configName _x;
        private _sdNum = getNumber (_x >> "side");
        private _sd = _sideNames param [_sdNum, "OTHER"];
        private _coef = if (!isNull _coefNs) then { _coefNs getVariable [_fc, 1.0] } else { 1.0 };
        private _tier = if (_coef <= 0.9) then { "LOW" } else {
            if (_coef <= 1.05) then { "NORM" } else {
                if (_coef <= 1.2) then { "HIGH" } else { "SUPER" }
            }
        };
        _factions set [_fc, createHashMapFromArray [
            ["name", getText (_x >> "displayName")],
            ["side", _sd],
            ["coef", _coef],
            ["tier", _tier]
        ]];
    } forEach ("true" configClasses (configFile >> "CfgFactionClasses"));

    private _lrPacks = [];
    private _vehCats = createHashMap;
    {
        private _cn = configName _x;
        if (getNumber (_x >> "isBackpack") == 1) then {
            if (getNumber (_x >> "tf_hasLRradio") == 1 || { "b_radiobag_01_" in (toLowerANSI _cn) }) then {
                _lrPacks pushBack _cn;
            };
        } else {
            if (getNumber (_x >> "scope") == 2) then {
                private _cat = "";
                if (_cn isKindOf "StaticMortar") then { _cat = "STATIC_MORTAR"; }
                else { if (_cn isKindOf "StaticAAWeapon") then { _cat = "STATIC_AA"; }
                else { if (_cn isKindOf "StaticWeapon") then { _cat = "STATIC_MG"; }
                else { if (_cn isKindOf "Air") then { _cat = if (getNumber (_x >> "isUav") == 1) then { "UAV_SENSOR" } else { "AIR_SENSOR" }; }
                else { if (_cn isKindOf "Tank" || { _cn isKindOf "Wheeled_APC_F" }) then { _cat = "ARMORED_LR"; }
                else { if (_cn isKindOf "Car") then {
                    private _sd = getNumber (_x >> "side");
                    private _hasTurret = count ("getNumber (_x >> 'isPersonTurret') == 0 && { count ((getArray (_x >> 'weapons')) select { !(toLowerANSI _x in ['carhorn', 'truckhorn', 'truckhorn2', 'truckhorn3', 'sportcarhorn', 'minigunhorn', 'fakehorn']) }) > 0 }" configClasses (_x >> "Turrets")) > 0;
                    if (_sd == 3 && {!_hasTurret}) then { _cat = "UNARMED_CIV"; }
                    else { if (_hasTurret) then { _cat = "ARMED_TECH"; }
                    else { _cat = "TRANSPORT"; }; };
                }; }; }; }; }; };
                if (_cat != "") then { _vehCats set [_cn, _cat]; };
            };
        };
    } forEach ("true" configClasses (configFile >> "CfgVehicles"));

    toJSON (createHashMapFromArray [
        ["extracted_world", worldName],
        ["factions", _factions],
        ["lr_backpacks", _lrPacks],
        ["vehicles", _vehCats]
    ])
    """
    catalog = bridge.exec_json(sqf, timeout_ms=45000)
    print(
        f"    factions={len(catalog['factions'])}, lr_backpacks={len(catalog['lr_backpacks'])}, vehicles={len(catalog['vehicles'])}",
        flush=True,
    )
    return catalog


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    if hasattr(os, "sync"):
        os.sync()


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract static Arma 3 Island Atlas & MCo Modpack Catalog")
    ap.add_argument("--host", default=os.environ.get("MCO_BRIDGE_HOST", "100.95.37.32"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MCO_BRIDGE_PORT", "18765")))
    ap.add_argument("--token", default=os.environ.get("MCO_BRIDGE_TOKEN", ""))
    ap.add_argument("--step", type=int, default=0, help="Elevation grid step in meters (0=auto: 50m for >16km, 25m otherwise)")
    ap.add_argument("--skip-modpack", action="store_true")
    args = ap.parse_args()

    bridge = BridgeClient(args.host, args.port, args.token)
    health = bridge.health()
    if not health.get("ok") or not health.get("sqf_alive"):
        print(f"ERROR: Arma 3 dev bridge not ready: {health}", file=sys.stderr)
        return 1

    meta = bridge.exec_json('toJSON (createHashMapFromArray [["world", worldName], ["worldSize", worldSize]])')
    world = str(meta["world"])
    world_size = int(meta["worldSize"])
    step = args.step if args.step > 0 else (50 if world_size > 16384 else 25)
    print(f"Connected to Arma 3 ({health.get('mode')}) — world={world}, worldSize={world_size}m, elev_step={step}m", flush=True)

    nx, ny, elev = extract_heightmap(bridge, world_size, step)
    locs = extract_locations(bridge, world_size)
    roads, bridges = extract_roads(bridge, world_size, nx, ny, step, elev)
    lc_step, lc_nx, lc_ny, trees_bytes, houses_bytes = extract_landcover(bridge, world_size, nx, ny, step, elev)

    elev_arr = array.array("h", elev)
    if sys.byteorder != "little":
        elev_arr.byteswap()

    atlas = {
        "schema": 1,
        "world": world,
        "worldSize": world_size,
        "grid": {
            "step": step,
            "nx": nx,
            "ny": ny,
            "elev_i16_b64": base64.b64encode(elev_arr.tobytes()).decode("ascii"),
        },
        "locations": locs,
        "roads": roads,
        "bridges": bridges,
        "landcover": {
            "step": lc_step,
            "nx": lc_nx,
            "ny": lc_ny,
            "trees_u8_b64": base64.b64encode(trees_bytes).decode("ascii"),
            "houses_u8_b64": base64.b64encode(houses_bytes).decode("ascii"),
        },
    }

    map_path = MAPS_DIR / f"{world.lower()}.json.gz"
    gz_bytes = gzip.compress(json.dumps(atlas, separators=(",", ":")).encode("utf-8"), compresslevel=9)
    atomic_write_bytes(map_path, gz_bytes)
    print(f"Saved Island Atlas: {map_path} ({len(gz_bytes):,} bytes gzipped)", flush=True)

    if not args.skip_modpack:
        catalog = extract_modpack(bridge)
        modpack_path = DATA_DIR / "modpack.json"
        atomic_write_bytes(modpack_path, json.dumps(catalog, separators=(",", ":")).encode("utf-8"))
        print(f"Saved Modpack Catalog: {modpack_path} ({modpack_path.stat().st_size:,} bytes)", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
