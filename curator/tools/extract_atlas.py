#!/usr/bin/env python3
"""Pre-bake Arma 3 Island Atlas (maps/<world>.json.zst), MCo Modpack Catalog
(data/modpack.json), and native multi-scale in-game map tiles (R2 map-tiles/<world>/)
from a live Arma 3 session via mco_dev_bridge.

Usage (Python 3.14+ stdlib, or Arma3Server/curator/.venv/bin/python on <3.14):
    # Full onboarding for the currently loaded Arma 3 terrain (atlas + modpack + tiles -> R2):
    ../.venv/bin/python -B extract_atlas.py

    # Atlas + modpack only (skip tile capture):
    ../.venv/bin/python -B extract_atlas.py --skip-tiles

    # Tiles only (reuses existing maps/<world>.json.zst as ocean mask):
    ../.venv/bin/python -B extract_atlas.py --tiles-only
"""

from __future__ import annotations

import argparse
import array
import base64
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from capture_tiles import (  # noqa: E402
    BridgeClient,
    ElevationMask,
    auto_max_zoom,
    capture_world_tiles,
    load_workspace_dotenvs,
    r2_credentials_from_env,
    upload_atlas_to_r2,
    upload_tiles_to_r2,
)

ROOT_DIR = TOOLS_DIR.parent
MAPS_DIR = ROOT_DIR / "maps"
DATA_DIR = ROOT_DIR / "data"
TILES_DIR = ROOT_DIR / "tiles"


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
    print(f"[1/8] Extracting elevation grid ({nx}x{ny} @ {step}m)...", flush=True)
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
    print("[2/8] Extracting named locations...", flush=True)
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


def _build_land_tiles(world_size: int, nx: int, ny: int, step: int, elev: list[int], tile: int = 1000) -> tuple[list[tuple[int, int]], int]:
    n_tiles = math.ceil(world_size / tile)
    land_tiles: list[tuple[int, int]] = []
    for ty in range(n_tiles):
        for tx in range(n_tiles):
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
    return land_tiles, n_tiles * n_tiles


def extract_roads(bridge: BridgeClient, world_size: int, nx: int, ny: int, step: int, elev: list[int]) -> tuple[list[list[Any]], list[list[Any]], list[tuple[int, int]]]:
    print("[3/8] Extracting road graph (tiled nearRoads 720m over land tiles)...", flush=True)
    land_tiles, total_tiles = _build_land_tiles(world_size, nx, ny, step, elev)
    print(f"    scanning {len(land_tiles)} land tiles (skipped {total_tiles - len(land_tiles)} sea tiles)...", flush=True)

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
            polylines.append([rtype, 1 if has_bridge else 0, [[round(px), round(py)] for px, py in simp]])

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
    return polylines, bridge_clusters, land_tiles


def extract_landmarks(bridge: BridgeClient, land_tiles: list[tuple[int, int]]) -> list[list[Any]]:
    print(f"[4/8] Extracting tactical landmarks (towers, radars, bunkers, helipads, ports over {len(land_tiles)} land tiles)...", flush=True)
    raw_marks: list[tuple[str, int, int, int]] = []
    seen_ids: set[str] = set()
    t0 = time.time()
    tiles_per_batch = 15
    for b in range(0, len(land_tiles), tiles_per_batch):
        chunk = land_tiles[b : b + tiles_per_batch]
        centers_sqf = "[" + ",".join(f"[{cx},{cy},0]" for cx, cy in chunk) + "]"
        sqf = f"""
        private _seen = createHashMap;
        private _out = [];
        private _add = {{
            params ["_obj", "_tag"];
            private _k = str _obj;
            if (_k in _seen) exitWith {{}};
            _seen set [_k, true];
            private _p = getPosASL _obj;
            _out pushBack [_k, _tag, round (_p select 0), round (_p select 1), round (_p select 2)];
        }};
        private _specTypes = [
            ["BUNKER", "bunker"],
            ["FORTRESS", "fortress"],
            ["TRANSMITTER", "radio_tower"],
            ["FUELSTATION", "fuel"],
            ["HOSPITAL", "hospital"],
            ["LIGHTHOUSE", "lighthouse"],
            ["WATERTOWER", "watertower"],
            ["QUAY", "port"]
        ];
        {{
            private _c = _x;
            {{
                _x params ["_tType", "_tag"];
                {{ [_x, _tag] call _add; }} forEach (nearestTerrainObjects [_c, [_tType], 720, false, true]);
            }} forEach _specTypes;
            {{
                private _cl = toLowerANSI (typeOf _x);
                if (_cl != "") then {{
                    private _tag = "";
                    if ("cargo_tower" in _cl || {{ "cargo_patrol" in _cl }} || {{ "watchtower" in _cl }} || {{ "airport_tower" in _cl }}) then {{
                        _tag = "watchtower";
                    }} else {{
                        if ("radar" in _cl) then {{
                            _tag = "radar";
                        }} else {{
                            if ("ttower" in _cl || {{ "communication" in _cl }}) then {{
                                _tag = "radio_tower";
                            }} else {{
                                if ("helipad" in _cl) then {{
                                    _tag = "helipad";
                                }} else {{
                                    if ("barracks" in _cl || {{ "miloffices" in _cl }} || {{ "cargo_hq" in _cl }}) then {{
                                        _tag = "barracks";
                                    }} else {{
                                        if ("spp_tower" in _cl || {{ "dp_mainfactory" in _cl }}) then {{
                                            _tag = "industrial";
                                        }};
                                    }};
                                }};
                            }};
                        }};
                    }};
                    if (_tag != "") then {{ [_x, _tag] call _add; }};
                }};
            }} forEach (nearestTerrainObjects [_c, ["BUILDING", "HOUSE"], 720, false, true]);
        }} forEach {centers_sqf};
        toJSON _out
        """
        rows = bridge.exec_json(sqf, timeout_ms=45000)
        for oid, tag, lx, ly, lz in rows:
            if oid not in seen_ids:
                seen_ids.add(oid)
                raw_marks.append((str(tag), int(lx), int(ly), int(lz)))
        if (b // tiles_per_batch) % 10 == 0 or b + tiles_per_batch >= len(land_tiles):
            print(f"    tiles {min(b + tiles_per_batch, len(land_tiles))}/{len(land_tiles)} -> {len(raw_marks)} raw landmarks ({time.time() - t0:.1f}s)", flush=True)

    # Cluster nearby identical landmark types within 140m to keep atlas compact
    clustered: list[list[Any]] = []
    for tag, lx, ly, lz in raw_marks:
        merged = False
        for c in clustered:
            if c[0] == tag and math.hypot(c[1] - lx, c[2] - ly) < 140.0:
                merged = True
                break
        if not merged:
            clustered.append([tag, lx, ly, lz])
    print(f"    clustered {len(raw_marks)} -> {len(clustered)} tactical landmarks", flush=True)
    return clustered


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

    print(f"[5/8] Extracting land-cover grid ({lc_nx}x{lc_ny} @ {lc_step}m, {len(land_cells)} land cells)...", flush=True)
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
        for (ix, iy, _, _), (tc, hc) in zip(chunk, rows, strict=False):
            idx = iy * lc_nx + ix
            trees[idx] = int(tc)
            houses[idx] = int(hc)
        if (b // batch_size) % 10 == 0 or b + batch_size >= len(land_cells):
            print(f"    cells {min(b + batch_size, len(land_cells))}/{len(land_cells)} ({time.time() - t0:.1f}s)", flush=True)

    return lc_step, lc_nx, lc_ny, bytes(trees), bytes(houses)


ICONIC_STRUCT_TOKENS: tuple[str, ...] = (
    "wreck",
    "ship",
    "crane",
    "dome",
    "castle",
    "stadium",
    "lighthouse",
    "radar",
    "spp_",
    "dp_",
    "factory",
    "hangar",
    "pier",
    "quay",
    "jetty",
    "dam",
    "reservoir",
    "silo",
    "hospital",
    "church",
    "airport",
    "bunker",
    "fortress",
    "heliport",
    "temple",
    "mine",
    "quarry",
    "amphitheater",
    "gh_",
    "hotel",
    "research",
    "miloffices",
    "barracks",
    "cargo_tower",
    "cargo_hq",
    "solar",
    "smokestack",
    "substation",
    "transformer",
    "tank_big",
    "tanks",
)

SKIP_STRUCT_TOKENS: tuple[str, ...] = (
    "wall_",
    "fence",
    "wire",
    "lamp",
    "pole",
    "sign_",
    "bench_",
    "garbage",
    "junk",
    "runway_edgelight",
    "runway_papi",
    "runway_beton",
    "runway_main",
    "sidewalk",
    "curb",
    "railing",
    "hedge",
    "grave_",
    "tomb",
)


def extract_buildings(
    bridge: BridgeClient,
    world_size: int,
    land_tiles: list[tuple[int, int]],
) -> tuple[int, bytes, dict[str, Any]]:
    print(f"[6/8] Extracting rotated building footprints + unique set-pieces over {len(land_tiles)} land tiles...", flush=True)
    seen: dict[str, tuple[int, int, int, int, int, int]] = {}
    raw_structs: dict[str, tuple[str, int, int, int, int, int, int, int]] = {}
    t0 = time.time()
    tiles_per_batch = 8
    for b in range(0, len(land_tiles), tiles_per_batch):
        chunk = land_tiles[b : b + tiles_per_batch]
        centers_sqf = "[" + ",".join(f"[{cx},{cy},0]" for cx, cy in chunk) + "]"
        sqf = f"""
        private _seen = createHashMap;
        private _seenEx = createHashMap;
        private _out = [];
        private _outEx = [];
        private _types = ["HOUSE", "BUILDING", "CHURCH", "CHAPEL", "FUELSTATION", "HOSPITAL", "FORTRESS", "BUNKER", "RUIN", "QUAY"];
        private _exTypes = ["SHIPWRECK", "LIGHTHOUSE", "WATERTOWER", "VIEW-TOWER", "TRANSMITTER", "STACK", "POWERSOLAR", "POWERWIND"];
        {{
            private _objs = nearestTerrainObjects [_x, _types, 720, false, true];
            {{
                private _id = str _x;
                if !(_id in _seen) then {{
                    _seen set [_id, true];
                    private _bb = boundingBoxReal _x;
                    _bb params ["_b0", "_b1"];
                    private _w = round (((_b1 select 0) - (_b0 select 0)) max 0);
                    private _l = round (((_b1 select 1) - (_b0 select 1)) max 0);
                    if (_w >= 3 || {{ _l >= 3 }}) then {{
                        private _p = getPosATL _x;
                        private _pz = round ((getPosASL _x) select 2);
                        private _px = (round (_p select 0)) max 0 min 65535;
                        private _py = (round (_p select 1)) max 0 min 65535;
                        private _d360 = (((round (getDir _x)) mod 360) + 360) mod 360;
                        private _d = _d360 mod 180;
                        private _rawCls = typeOf _x;
                        private _cl = toLowerANSI _rawCls;
                        private _kd = 0;
                        if ("bunker" in _cl || {{ "barracks" in _cl }} || {{ "cargo_hq" in _cl }} || {{ "cargo_house" in _cl }} || {{ "cargo_patrol" in _cl }} || {{ "cargo_tower" in _cl }} || {{ "miloffices" in _cl }} || {{ "radar" in _cl }} || {{ "fortress" in _cl }}) then {{
                            _kd = 1;
                        }} else {{
                            if ("factory" in _cl || {{ "warehouse" in _cl }} || {{ "shed_big" in _cl }} || {{ "spp_" in _cl }} || {{ "dp_" in _cl }} || {{ "fuel" in _cl }} || {{ "hangar" in _cl }} || {{ "silo" in _cl }}) then {{
                                _kd = 2;
                            }} else {{
                                if ("church" in _cl || {{ "chapel" in _cl }} || {{ "hospital" in _cl }} || {{ "lighthouse" in _cl }} || {{ "airport_tower" in _cl }} || {{ "watertower" in _cl }}) then {{
                                    _kd = 3;
                                }} else {{
                                    if ("ruin" in _cl || {{ "pier" in _cl }} || {{ "quay" in _cl }} || {{ "jetty" in _cl }}) then {{
                                        _kd = 4;
                                    }};
                                }};
                            }};
                        }};
                        private _bp = if (_rawCls != "") then {{ count (_x buildingPos -1) }} else {{ 0 }};
                        _out pushBack [_id, _px, _py, (_w max 2 min 250), (_l max 2 min 250), _d, _kd, _rawCls, _pz, _d360, _bp];
                    }};
                }};
            }} forEach _objs;
            private _exObjs = nearestTerrainObjects [_x, _exTypes, 720, false, true];
            {{
                private _id = str _x;
                if (!(_id in _seen) && {{ !(_id in _seenEx) }}) then {{
                    _seenEx set [_id, true];
                    private _rawCls = typeOf _x;
                    if (_rawCls != "") then {{
                        private _bb = boundingBoxReal _x;
                        _bb params ["_b0", "_b1"];
                        private _w = round (((_b1 select 0) - (_b0 select 0)) max 0);
                        private _l = round (((_b1 select 1) - (_b0 select 1)) max 0);
                        if (_w >= 3 || {{ _l >= 3 }}) then {{
                            private _p = getPosASL _x;
                            private _px = (round (_p select 0)) max 0 min 65535;
                            private _py = (round (_p select 1)) max 0 min 65535;
                            private _pz = round (_p select 2);
                            private _d360 = (((round (getDir _x)) mod 360) + 360) mod 360;
                            private _bp = count (_x buildingPos -1);
                            _outEx pushBack [_id, _rawCls, _px, _py, _pz, (_w max 2 min 250), (_l max 2 min 250), _d360, _bp];
                        }};
                    }};
                }};
            }} forEach _exObjs;
        }} forEach {centers_sqf};
        toJSON [_out, _outEx]
        """
        rows, ex_rows = bridge.exec_json(sqf, timeout_ms=45000)
        for oid, bx, by, bw, bl, bd, bkind, raw_cls, bz, d360, bpos in rows:
            if oid not in seen:
                seen[oid] = (int(bx), int(by), int(bw), int(bl), int(bd), int(bkind))
            if raw_cls and oid not in raw_structs:
                raw_structs[oid] = (str(raw_cls), int(bx), int(by), int(bz), int(bw), int(bl), int(d360), int(bpos))
        for oid, raw_cls, bx, by, bz, bw, bl, d360, bpos in ex_rows:
            if raw_cls and oid not in raw_structs:
                raw_structs[oid] = (str(raw_cls), int(bx), int(by), int(bz), int(bw), int(bl), int(d360), int(bpos))
        if (b // tiles_per_batch) % 10 == 0 or b + tiles_per_batch >= len(land_tiles):
            print(f"    tiles {min(b + tiles_per_batch, len(land_tiles))}/{len(land_tiles)} -> {len(seen)} buildings ({time.time() - t0:.1f}s)", flush=True)

    # Catch offshore shipwrecks beyond land tile radii in one island-wide query
    mid = world_size / 2.0
    rad = math.ceil(world_size * 0.75)
    wreck_sqf = f"""
    private _out = [];
    {{
        private _rawCls = typeOf _x;
        if (_rawCls != "") then {{
            private _bb = boundingBoxReal _x;
            _bb params ["_b0", "_b1"];
            private _w = round (((_b1 select 0) - (_b0 select 0)) max 0);
            private _l = round (((_b1 select 1) - (_b0 select 1)) max 0);
            private _p = getPosASL _x;
            private _d360 = (((round (getDir _x)) mod 360) + 360) mod 360;
            _out pushBack [str _x, _rawCls, (round (_p select 0)) max 0 min 65535, (round (_p select 1)) max 0 min 65535, round (_p select 2), (_w max 2 min 250), (_l max 2 min 250), _d360, count (_x buildingPos -1)];
        }};
    }} forEach (nearestTerrainObjects [[{mid}, {mid}, 0], ["SHIPWRECK"], {rad}, false, true]);
    toJSON _out
    """
    for oid, raw_cls, bx, by, bz, bw, bl, d360, bpos in bridge.exec_json(wreck_sqf, timeout_ms=25000):
        if raw_cls and oid not in raw_structs:
            raw_structs[oid] = (str(raw_cls), int(bx), int(by), int(bz), int(bw), int(bl), int(d360), int(bpos))

    ordered = sorted(seen.values(), key=lambda r: (r[1] >> 8, r[0] >> 8, r[0], r[1]))
    buf = bytearray(len(ordered) * 8)
    for i, (bx, by, bw, bl, bd, bkind) in enumerate(ordered):
        struct.pack_into("<HHBBBB", buf, i * 8, bx, by, bw, bl, bd, bkind)

    # Build compact unique_structures table (rare classes < 25 instances or iconic set-pieces)
    cls_counts: dict[str, int] = {}
    for row in raw_structs.values():
        cls_counts[row[0]] = cls_counts.get(row[0], 0) + 1

    kept_classes: set[str] = set()
    for cls_name, cnt in cls_counts.items():
        cl = cls_name.lower()
        if any(tok in cl for tok in SKIP_STRUCT_TOKENS):
            continue
        if cnt < 25 or any(tok in cl for tok in ICONIC_STRUCT_TOKENS):
            kept_classes.add(cls_name)

    kept_rows = [
        r
        for r in raw_structs.values()
        if r[0] in kept_classes
        and (max(r[4], r[5]) >= 4 or r[7] >= 2 or any(tok in r[0].lower() for tok in ("wreck", "lighthouse", "radar", "crane", "bunker", "tower")))
    ]
    used_classes = sorted({r[0] for r in kept_rows})
    disp_names: dict[str, str] = {}
    if used_classes:
        cls_list_sqf = json.dumps(used_classes)
        dn_sqf = f"""
        private _out = [];
        {{
            _out pushBack [_x, getText (configFile >> "CfgVehicles" >> _x >> "displayName")];
        }} forEach {cls_list_sqf};
        toJSON _out
        """
        for cn, dn in bridge.exec_json(dn_sqf, timeout_ms=25000):
            disp_names[str(cn)] = str(dn or "")

    cls_index = {cn: idx for idx, cn in enumerate(used_classes)}
    unique_classes = [[cn, disp_names.get(cn, ""), cls_counts.get(cn, 0)] for cn in used_classes]
    unique_items = sorted(
        [[cls_index[r[0]], r[1], r[2], r[3], r[4], r[5], r[6], r[7]] for r in kept_rows],
        key=lambda item: (item[0], item[1], item[2]),
    )
    unique_structures: dict[str, Any] = {"classes": unique_classes, "items": unique_items}
    print(
        f"    packed {len(ordered)} buildings ({len(buf):,} bytes raw), "
        f"{len(unique_items)} unique set-piece structures across {len(unique_classes)} classes",
        flush=True,
    )
    return len(ordered), bytes(buf), unique_structures


def extract_forest_grid(
    bridge: BridgeClient,
    nx: int,
    ny: int,
    step: int,
    land_tiles: list[tuple[int, int]],
) -> bytes:
    print(f"[7/8] Extracting {step}m forest density raster ({nx}x{ny}) over {len(land_tiles)} land tiles...", flush=True)
    grid = bytearray(nx * ny)
    t0 = time.time()
    tiles_per_batch = 6
    for b in range(0, len(land_tiles), tiles_per_batch):
        chunk = land_tiles[b : b + tiles_per_batch]
        centers_sqf = "[" + ",".join(f"[{cx},{cy}]" for cx, cy in chunk) + "]"
        sqf = f"""
        private _bins = createHashMap;
        {{
            _x params ["_cx", "_cy"];
            private _x0 = _cx - 500;
            private _x1 = _cx + 500;
            private _y0 = _cy - 500;
            private _y1 = _cy + 500;
            private _trees = nearestTerrainObjects [[_cx, _cy, 0], ["TREE", "SMALL TREE", "FOREST"], 710, false, true];
            {{
                private _p = getPosATL _x;
                private _px = _p select 0;
                private _py = _p select 1;
                if (_px >= _x0 && {{ _px < _x1 }} && {{ _py >= _y0 }} && {{ _py < _y1 }}) then {{
                    private _ix = (floor (_px / {step})) max 0 min {nx - 1};
                    private _iy = (floor (_py / {step})) max 0 min {ny - 1};
                    private _k = _iy * {nx} + _ix;
                    _bins set [_k, (_bins getOrDefault [_k, 0]) + 1];
                }};
            }} forEach _trees;
        }} forEach {centers_sqf};
        private _out = [];
        {{ _out pushBack [_x, (_y min 255)]; }} forEach _bins;
        toJSON _out
        """
        rows = bridge.exec_json(sqf, timeout_ms=45000)
        for cell_idx, cnt in rows:
            idx = int(cell_idx)
            if 0 <= idx < len(grid):
                grid[idx] = min(255, grid[idx] + int(cnt))
        if (b // tiles_per_batch) % 10 == 0 or b + tiles_per_batch >= len(land_tiles):
            print(f"    tiles {min(b + tiles_per_batch, len(land_tiles))}/{len(land_tiles)} ({time.time() - t0:.1f}s)", flush=True)
    nonzero = sum(1 for v in grid if v > 0)
    print(f"    forest raster populated: {nonzero:,} wooded {step}m cells", flush=True)
    return bytes(grid)


def extract_modpack(bridge: BridgeClient) -> dict[str, Any]:
    print("[8/8] Extracting static MCo modpack catalog (factions, vehicles, traits, radios)...", flush=True)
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

    private _horns = ["carhorn", "truckhorn", "truckhorn2", "truckhorn3", "sportcarhorn", "minigunhorn", "fakehorn", "bikecarhorn"];
    private _lrPacks = [];
    private _vehCats = createHashMap;
    private _vehTraits = createHashMap;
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
                if (_cat != "") then {
                    _vehCats set [_cn, _cat];

                    private _tr = createHashMap;
                    private _hasAt = false;
                    private _hasAa = (_cat == "STATIC_AA") || { "zu23" in (toLowerANSI _cn) } || { "shilka" in (toLowerANSI _cn) } || { "tigris" in (toLowerANSI _cn) } || { "cheetah" in (toLowerANSI _cn) } || { "tunguska" in (toLowerANSI _cn) };
                    private _hasTi = false;
                    private _allWpns = [];
                    private _allMags = [];
                    if !(_cat in ["UNARMED_CIV", "TRANSPORT"]) then {
                        private _turrets = ("getNumber (_x >> 'isPersonTurret') == 0" configClasses (_x >> "Turrets"));
                        _allWpns = (getArray (_x >> "weapons")) select { !(toLowerANSI _x in _horns) };
                        _allMags = getArray (_x >> "magazines");
                        {
                            private _tCfg = _x;
                            _allWpns append ((getArray (_tCfg >> "weapons")) select { !(toLowerANSI _x in _horns) });
                            _allMags append (getArray (_tCfg >> "magazines"));
                            private _vm = (getArray (_tCfg >> "visionMode")) + (getArray (_tCfg >> "OpticsIn" >> "Wide" >> "visionMode")) + (getArray (_tCfg >> "OpticsIn" >> "Narrow" >> "visionMode")) + (getArray (_tCfg >> "ViewOptics" >> "visionMode"));
                            if ((_vm findIf { toLowerANSI _x == "ti" }) >= 0) then { _hasTi = true; };
                        } forEach _turrets;

                        if (_cat != "STATIC_MORTAR") then {
                            {
                                private _wCfg = configFile >> "CfgWeapons" >> _x;
                                if (isClass _wCfg) then {
                                    private _wl = toLowerANSI _x;
                                    if ("zu23" in _wl || { "2a38" in _wl } || { "igla" in _wl } || { "stinger" in _wl } || { "titan_aa" in _wl } || { "aa_" in _wl }) then { _hasAa = true; };
                                    if (_x isKindOf ["MissileLauncher", configFile >> "CfgWeapons"] || { _x isKindOf ["RocketPods", configFile >> "CfgWeapons"] } || { "atgm" in _wl } || { "tow" in _wl } || { "spg9" in _wl } || { "metis" in _wl } || { "kornet" in _wl } || { "konkurs" in _wl } || { "cannon" in _wl }) then {
                                        if !("smoke" in _wl || { "flare" in _wl } || { "cm" in _wl }) then { _hasAt = true; };
                                    };
                                };
                            } forEach _allWpns;

                            {
                                private _mCfg = configFile >> "CfgMagazines" >> _x;
                                private _aName = getText (_mCfg >> "ammo");
                                private _aCfg = configFile >> "CfgAmmo" >> _aName;
                                if (isClass _aCfg) then {
                                    private _airLock = getNumber (_aCfg >> "airLock");
                                    private _hit = getNumber (_aCfg >> "hit");
                                    if (_airLock >= 2) then { _hasAa = true; };
                                    if (_hit >= 150 && { _airLock < 2 } && { !(_aName isKindOf "SmokeShell") }) then { _hasAt = true; };
                                };
                            } forEach _allMags;
                        };
                    };

                    if (_hasAt) then { _tr set ["at", true]; };
                    if (_hasAa) then { _tr set ["aa", true]; };
                    if (_hasTi) then { _tr set ["ti", true]; };
                    private _seats = getNumber (_x >> "transportSoldier");
                    if (_seats >= 2) then { _tr set ["seats", _seats]; };
                    if (getNumber (_x >> "canFloat") == 1) then { _tr set ["amphib", true]; };

                    if (_cat == "STATIC_MORTAR") then {
                        private _v0 = 0;
                        {
                            private _is = getNumber (configFile >> "CfgMagazines" >> _x >> "initSpeed");
                            if (_is > _v0) then { _v0 = _is; };
                        } forEach _allMags;
                        private _minC = 99;
                        private _maxC = 0;
                        {
                            private _wCfg = configFile >> "CfgWeapons" >> _x;
                            {
                                private _ch = getNumber (_wCfg >> _x >> "artilleryCharge");
                                if (_ch > 0) then {
                                    if (_ch < _minC) then { _minC = _ch; };
                                    if (_ch > _maxC) then { _maxC = _ch; };
                                };
                            } forEach (getArray (_wCfg >> "modes"));
                        } forEach _allWpns;
                        if (_v0 > 0 && { _maxC > 0 }) then {
                            if (_minC > _maxC) then { _minC = _maxC; };
                            private _minR = round (((_v0 * _minC) ^ 2) * 0.17 / 9.81);
                            private _maxR = round (((_v0 * _maxC) ^ 2) / 9.81);
                            _tr set ["mortar_range", [_minR max 50, _maxR max 500]];
                        };
                    };

                    if (count _tr > 0) then { _vehTraits set [_cn, _tr]; };
                };
            };
        };
    } forEach ("true" configClasses (configFile >> "CfgVehicles"));

    toJSON (createHashMapFromArray [
        ["extracted_world", worldName],
        ["factions", _factions],
        ["lr_backpacks", _lrPacks],
        ["vehicles", _vehCats],
        ["vehicle_traits", _vehTraits]
    ])
    """
    catalog = bridge.exec_json(sqf, timeout_ms=60000)
    print(
        f"    factions={len(catalog['factions'])}, lr_backpacks={len(catalog['lr_backpacks'])}, vehicles={len(catalog['vehicles'])}, vehicle_traits={len(catalog.get('vehicle_traits', {}))}",
        flush=True,
    )
    return catalog


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
    if hasattr(os, "sync"):
        os.sync()


def main() -> int:
    load_workspace_dotenvs()

    ap = argparse.ArgumentParser(description="Extract Arma 3 Island Atlas, Modpack Catalog, and native in-game map tiles")
    ap.add_argument("--host", default=os.environ.get("MCO_BRIDGE_HOST", "100.95.37.32"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MCO_BRIDGE_PORT", "18765")))
    ap.add_argument("--token", default=os.environ.get("MCO_BRIDGE_TOKEN", ""))
    ap.add_argument("--step", type=int, default=0, help="Elevation grid step in meters (0=auto: 50m for >16km, 25m otherwise)")
    ap.add_argument("--skip-modpack", action="store_true", help="Skip extracting data/modpack.json")
    ap.add_argument("--skip-tiles", action="store_true", help="Skip capturing/uploading native in-game map tiles")
    ap.add_argument("--tiles-only", action="store_true", help="Only capture/upload native map tiles (skip atlas & modpack)")
    ap.add_argument("--tiles-min-zoom", type=int, default=2, help="Lowest zoom level captured natively (default 2)")
    ap.add_argument("--tiles-max-zoom", type=int, default=0, help="Highest zoom level captured natively (0=auto ~0.35-0.5 m/px)")
    ap.add_argument("--tiles-dir", type=Path, default=None, help="Explicit local directory to stage/keep captured tiles")
    ap.add_argument("--tiles-quality", type=int, default=84, help="WebP quality for map tiles (default 84)")
    ap.add_argument("--tiles-settle", type=float, default=0.11, help="Seconds to wait after each map pan (default 0.11)")
    ap.add_argument("--all-tiles", action="store_true", help="Capture open deep-ocean tiles too (do not skip via elevation mask)")
    ap.add_argument("--resume", action="store_true", help="Resume an interrupted tile capture in --tiles-dir / temp staging dir")
    ap.add_argument("--no-upload", action="store_true", help="Keep captured tiles locally instead of uploading to Cloudflare R2")
    ap.add_argument("--upload-only", action="store_true", help="Skip Arma capture and upload already-staged tiles (+ atlas) to R2")
    ap.add_argument("--keep-tiles", action="store_true", help="Keep temporary tile staging dir after R2 upload succeeds")
    ap.add_argument("--tiles-prefix", default=os.environ.get("DEBRIEF_R2_TILES_PREFIX", "map-tiles"))
    ap.add_argument("--maps-prefix", default=os.environ.get("DEBRIEF_R2_MAPS_PREFIX", "curator-maps"))
    ap.add_argument("--upload-workers", type=int, default=24, help="Parallel R2 upload threads (default 24)")
    ap.add_argument("--world", default="", help="World name (only needed with --upload-only if --tiles-dir is omitted)")
    args = ap.parse_args()

    r2_creds = None if args.no_upload else r2_credentials_from_env()

    if args.upload_only:
        if not r2_creds:
            print("ERROR: --upload-only requires S3_ENDPOINT / S3_BUCKET / S3_ACCESS_KEY / S3_SECRET_KEY in env or .env", file=sys.stderr)
            return 1
        out_dir = args.tiles_dir or (Path(tempfile.gettempdir()) / "mco-tiles" / args.world.strip().lower())
        meta_p = out_dir / "meta.json"
        if not meta_p.is_file():
            print(f"ERROR: --upload-only requires existing {meta_p}", file=sys.stderr)
            return 1
        meta_new = json.loads(meta_p.read_text(encoding="utf-8"))
        wl = (args.world or meta_new.get("world") or "").strip().lower()
        if not wl:
            print("ERROR: Could not determine world name (pass --world)", file=sys.stderr)
            return 1
        map_path = MAPS_DIR / f"{wl}.json.zst"
        if map_path.is_file():
            upload_atlas_to_r2(map_path.read_bytes(), world=wl, maps_prefix=args.maps_prefix, creds=r2_creds)
        upload_tiles_to_r2(
            out_dir,
            world=wl,
            layer="topo",
            meta_new=meta_new,
            prefix=args.tiles_prefix,
            workers=args.upload_workers,
            creds=r2_creds,
        )
        return 0

    bridge = BridgeClient(args.host, args.port, args.token, client_prefix="mco-extract-atlas")
    health = bridge.health()
    if not health.get("ok") or not health.get("sqf_alive"):
        print(f"ERROR: Arma 3 dev bridge not ready: {health}", file=sys.stderr)
        return 1

    meta = bridge.exec_json('toJSON (createHashMapFromArray [["world", worldName], ["worldSize", worldSize]])')
    world = str(meta["world"])
    world_lower = world.strip().lower()
    world_size = int(meta["worldSize"])
    step = args.step if args.step > 0 else (50 if world_size > 16384 else 25)
    target_z = args.tiles_max_zoom if args.tiles_max_zoom > 0 else auto_max_zoom(world_size)
    r2_status = f"enabled (bucket={r2_creds['bucket']})" if r2_creds else "local-only (no S3_* env or --no-upload)"
    print(
        f"Connected to Arma 3 ({health.get('mode')}) — world={world}, worldSize={world_size}m, "
        f"elev_step={step}m, tiles_max_z={target_z}, r2={r2_status}",
        flush=True,
    )

    debrief_dir = ROOT_DIR.parent.parent / "taf" / "debrief"
    elev_mask: ElevationMask | None = None

    if not args.tiles_only:
        nx, ny, elev = extract_heightmap(bridge, world_size, step)
        locs = extract_locations(bridge, world_size)
        roads, bridges, land_tiles = extract_roads(bridge, world_size, nx, ny, step, elev)
        landmarks = extract_landmarks(bridge, land_tiles)
        lc_step, lc_nx, lc_ny, trees_bytes, houses_bytes = extract_landcover(bridge, world_size, nx, ny, step, elev)
        bldg_count, bldg_bytes, unique_structures = extract_buildings(bridge, world_size, land_tiles)
        forest_bytes = extract_forest_grid(bridge, nx, ny, step, land_tiles)

        elev_arr = array.array("h", elev)
        if sys.byteorder != "little":
            elev_arr.byteswap()

        atlas = {
            "schema": 3,
            "world": world,
            "worldSize": world_size,
            "grid": {
                "step": step,
                "nx": nx,
                "ny": ny,
                "elev_i16_b64": base64.b64encode(elev_arr.tobytes()).decode("ascii"),
                "forest_u8_b64": base64.b64encode(forest_bytes).decode("ascii"),
            },
            "locations": locs,
            "roads": roads,
            "bridges": bridges,
            "landmarks": landmarks,
            "buildings": {
                "count": bldg_count,
                "stride": 8,
                "format": "HHBBBB",
                "data_b64": base64.b64encode(bldg_bytes).decode("ascii"),
            },
            "unique_structures": unique_structures,
            "landcover": {
                "step": lc_step,
                "nx": lc_nx,
                "ny": lc_ny,
                "trees_u8_b64": base64.b64encode(trees_bytes).decode("ascii"),
                "houses_u8_b64": base64.b64encode(houses_bytes).decode("ascii"),
            },
        }

        map_path = MAPS_DIR / f"{world_lower}.json.zst"
        zst_bytes = zstd.compress(json.dumps(atlas, separators=(",", ":")).encode("utf-8"), level=19)
        atomic_write_bytes(map_path, zst_bytes)
        print(f"Saved Island Atlas: {map_path} ({len(zst_bytes):,} bytes zstd)", flush=True)

        if debrief_dir.is_dir():
            deb_map = debrief_dir / "maps" / f"{world_lower}.json.zst"
            atomic_write_bytes(deb_map, zst_bytes)
            print(f"Synced Island Atlas to Debrief Studio: {deb_map}", flush=True)

        if r2_creds:
            upload_atlas_to_r2(zst_bytes, world=world_lower, maps_prefix=args.maps_prefix, creds=r2_creds)

        if not args.all_tiles:
            elev_mask = ElevationMask(world_size, nx, ny, step, elev)

        if not args.skip_modpack:
            modpack_path = DATA_DIR / "modpack.json"
            if health.get("mode") == "eden" and modpack_path.is_file():
                print(
                    "[8/8] Skipping modpack.json refresh in Eden Editor (mco_factionCoefNamespace only loads in Mission preview).",
                    flush=True,
                )
            else:
                catalog = extract_modpack(bridge)
                modpack_bytes = json.dumps(catalog, separators=(",", ":")).encode("utf-8")
                atomic_write_bytes(modpack_path, modpack_bytes)
                print(f"Saved Modpack Catalog: {modpack_path} ({modpack_path.stat().st_size:,} bytes)", flush=True)
                if debrief_dir.is_dir():
                    deb_mp = debrief_dir / "data" / "modpack.json"
                    atomic_write_bytes(deb_mp, modpack_bytes)
                    print(f"Synced Modpack Catalog to Debrief Studio: {deb_mp}", flush=True)

    if not args.skip_tiles:
        print("[Tiles] Capturing native multi-scale in-game map tiles...", flush=True)
        auto_staged = args.tiles_dir is None
        if args.tiles_dir is not None:
            out_dir = args.tiles_dir
        elif r2_creds:
            out_dir = Path(tempfile.gettempdir()) / "mco-tiles" / world_lower
        else:
            out_dir = TILES_DIR / world_lower

        wl, meta_new = capture_world_tiles(
            bridge,
            out_dir,
            layer="topo",
            min_zoom=args.tiles_min_zoom,
            max_zoom=args.tiles_max_zoom,
            mask=elev_mask,
            all_tiles=args.all_tiles,
            quality=args.tiles_quality,
            settle=args.tiles_settle,
            resume=args.resume,
        )

        if r2_creds:
            upload_tiles_to_r2(
                out_dir,
                world=wl,
                layer="topo",
                meta_new=meta_new,
                prefix=args.tiles_prefix,
                workers=args.upload_workers,
                creds=r2_creds,
            )
            if auto_staged and not args.keep_tiles:
                shutil.rmtree(out_dir, ignore_errors=True)
                print(f"Cleaned up temporary tile staging dir: {out_dir}", flush=True)
        else:
            print(
                f"Tiles saved locally at {out_dir}. To upload later once S3_* credentials are set:\n"
                f"  python3 {Path(__file__).name} --upload-only --tiles-dir {out_dir}",
                flush=True,
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
