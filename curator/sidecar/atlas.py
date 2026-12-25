"""Pre-baked Island Atlas (maps/<world>.json.zst) & Modpack Catalog (data/modpack.json) loader."""

from __future__ import annotations

import array
import base64
import heapq
import json
import math
import re
import sys
import time
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

from schemas import RoadRouteResult, VehicleTrait

CURATOR_ROOT = Path(__file__).resolve().parent.parent
MAPS_DIR = CURATOR_ROOT / "maps"
DATA_DIR = CURATOR_ROOT / "data"

CARDINALS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
ROAD_TYPE_NAMES = {0: "highway", 1: "paved", 2: "track", 3: "trail"}
SAFE_WORLD_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def bearing_str(dx: float, dy: float) -> str:
    deg = (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0
    return CARDINALS[int((deg + 22.5) // 45.0) % 8]


class ModpackCatalog:
    def __init__(self, data: dict[str, Any]) -> None:
        self.factions: dict[str, dict[str, Any]] = data.get("factions", {})
        self.lr_backpacks: set[str] = {b.lower() for b in data.get("lr_backpacks", [])}
        self.vehicles: dict[str, str] = data.get("vehicles", {})
        self.vehicle_traits: dict[str, VehicleTrait] = data.get("vehicle_traits", {})

    @classmethod
    def load(cls, path: Path | None = None) -> ModpackCatalog:
        p = path or (DATA_DIR / "modpack.json")
        if not p.is_file():
            return cls({})
        return cls(json.loads(p.read_text(encoding="utf-8")))

    def faction_tier(self, fac: str, live_coef: float | None = None) -> tuple[str, float]:
        info = self.factions.get(fac)
        if live_coef is not None and float(live_coef) >= 0.0:
            coef = float(live_coef)
        elif info:
            coef = float(info["coef"])
        else:
            coef = 1.0
        if coef < 0.95:
            return "LOW", coef
        if coef <= 1.05:
            return "NORM", coef
        if coef <= 1.2:
            return "HIGH", coef
        return "SUPER", coef

    def vehicle_category(self, cls_name: str) -> str:
        if not cls_name:
            return ""
        return self.vehicles.get(cls_name, "")

    def vehicle_trait(self, cls_name: str) -> VehicleTrait:
        if not cls_name:
            return {}
        return self.vehicle_traits.get(cls_name, {})

    def vehicle_trait_tags(self, cls_name: str) -> list[str]:
        tr = self.vehicle_trait(cls_name)
        if not tr:
            return []
        tags: list[str] = []
        if tr.get("at"):
            tags.append("AT")
        if tr.get("aa"):
            tags.append("AA")
        if tr.get("ti"):
            tags.append("TI")
        if tr.get("amphib"):
            tags.append("amphib")
        seats = int(tr.get("seats", 0) or 0)
        if seats >= 2:
            tags.append(f"seats:{seats}")
        return tags


class IslandAtlas:
    _cache: ClassVar[dict[str, IslandAtlas]] = {}
    _miss_cache: ClassVar[dict[str, float]] = {}

    def __init__(self, raw: dict[str, Any]) -> None:
        self.world: str = raw.get("world", "Unknown")
        self.world_size: int = int(raw.get("worldSize", 30720))
        grid = raw.get("grid", {})
        self.step: int = int(grid.get("step", 50))
        self.nx: int = int(grid.get("nx", 0))
        self.ny: int = int(grid.get("ny", 0))

        self.elev = array.array("h")
        if grid.get("elev_i16_b64"):
            raw_bytes = base64.b64decode(grid["elev_i16_b64"])
            self.elev.frombytes(raw_bytes)
            if sys.byteorder != "little":
                self.elev.byteswap()
        self.forest: bytes = base64.b64decode(grid["forest_u8_b64"]) if grid.get("forest_u8_b64") else b""

        self.locations: list[list[Any]] = raw.get("locations", [])
        self.roads: list[list[Any]] = raw.get("roads", [])
        self.bridges: list[list[Any]] = raw.get("bridges", [])
        self.landmarks: list[list[Any]] = raw.get("landmarks", [])
        self.buildings: dict[str, Any] | None = raw.get("buildings")

        lc = raw.get("landcover", {})
        self.lc_step: int = int(lc.get("step", 300))
        self.lc_nx: int = int(lc.get("nx", 0))
        self.lc_ny: int = int(lc.get("ny", 0))
        self.trees = base64.b64decode(lc["trees_u8_b64"]) if lc.get("trees_u8_b64") else b""
        self.houses = base64.b64decode(lc["houses_u8_b64"]) if lc.get("houses_u8_b64") else b""

        self._raw_for_ui: dict[str, Any] | None = None
        self._road_nodes: list[tuple[float, float, int]] = []
        self._road_adj: list[list[tuple[int, float, int, bool]]] = []
        self._road_grid: dict[tuple[int, int], list[int]] = {}
        self._road_indexed: bool = False
        self._route_cache: dict[tuple[int, int], tuple[float, int, bool] | None] = {}

    @classmethod
    def load(cls, world_name: str, *, meta_url: str = "", maps_prefix: str = "curator-maps") -> IslandAtlas | None:
        key = world_name.strip().lower()
        if not SAFE_WORLD_RE.match(key):
            return None
        cached = cls._cache.get(key)
        if cached is not None:
            return cached
        raw_bytes: bytes | None = None
        p = MAPS_DIR / f"{key}.json.zst"
        if p.is_file():
            raw_bytes = p.read_bytes()
        elif meta_url and maps_prefix:
            miss_at = cls._miss_cache.get(key)
            if miss_at is not None and (time.monotonic() - miss_at) < 120.0:
                return None
            url = f"{meta_url.rstrip('/')}/{maps_prefix.strip('/')}/{key}.json.zst"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "MCo-Curator/1.0"})
                with urllib.request.urlopen(req, timeout=15.0) as resp:
                    cand = resp.read()
                if cand[:4] == ZSTD_MAGIC:
                    raw_bytes = cand
            except Exception:
                raw_bytes = None
            if raw_bytes is None:
                cls._miss_cache[key] = time.monotonic()
                return None
        if raw_bytes is None:
            return None
        raw = json.loads(zstd.decompress(raw_bytes).decode("utf-8"))
        inst = cls(raw)
        cls._cache[key] = inst
        cls._miss_cache.pop(key, None)
        return inst

    def elevation_at(self, x: float, y: float) -> float:
        if self.nx == 0 or self.ny == 0 or not self.elev:
            return 0.0
        fx = max(0.0, min(float(self.nx - 1), x / self.step))
        fy = max(0.0, min(float(self.ny - 1), y / self.step))
        x0 = int(fx)
        y0 = int(fy)
        x1 = min(self.nx - 1, x0 + 1)
        y1 = min(self.ny - 1, y0 + 1)
        tx = fx - x0
        ty = fy - y0
        h00 = self.elev[y0 * self.nx + x0]
        h10 = self.elev[y0 * self.nx + x1]
        h01 = self.elev[y1 * self.nx + x0]
        h11 = self.elev[y1 * self.nx + x1]
        return (
            h00 * (1 - tx) * (1 - ty)
            + h10 * tx * (1 - ty)
            + h01 * (1 - tx) * ty
            + h11 * tx * ty
        )

    def slope_deg_at(self, x: float, y: float) -> float:
        """Compute local terrain slope angle in degrees via central difference on the heightmap."""
        if self.nx < 3 or self.ny < 3 or not self.elev:
            return 0.0
        ix = max(1, min(self.nx - 2, round(x / self.step)))
        iy = max(1, min(self.ny - 2, round(y / self.step)))
        dz_dx = (self.elev[iy * self.nx + (ix + 1)] - self.elev[iy * self.nx + (ix - 1)]) / (2.0 * self.step)
        dz_dy = (self.elev[(iy + 1) * self.nx + ix] - self.elev[(iy - 1) * self.nx + ix]) / (2.0 * self.step)
        return round(math.degrees(math.atan(math.hypot(dz_dx, dz_dy))), 1)

    def max_slope_along(self, pos_a: Sequence[float], pos_b: Sequence[float]) -> float:
        """Maximum terrain slope (degrees) sampled along the straight segment from pos_a to pos_b."""
        if not self.elev:
            return 0.0
        ax, ay = float(pos_a[0]), float(pos_a[1])
        bx, by = float(pos_b[0]), float(pos_b[1])
        dist = math.hypot(bx - ax, by - ay)
        if dist < 25.0:
            return self.slope_deg_at(ax, ay)
        steps = max(2, min(80, int(dist / max(40.0, float(self.step)))))
        peak = 0.0
        for i in range(steps + 1):
            frac = i / steps
            s = self.slope_deg_at(ax + (bx - ax) * frac, ay + (by - ay) * frac)
            if s > peak:
                peak = s
        return peak

    def nearest_high_ground(self, x: float, y: float, max_dist: float = 600.0, min_gain_m: float = 20.0) -> dict[str, Any] | None:
        """Find dominant nearby high-ground crest (150..max_dist m, >= +min_gain_m ASL)."""
        if self.nx < 3 or self.ny < 3 or not self.elev:
            return None
        base_z = self.elevation_at(x, y)
        r_cells = max(2, math.ceil(max_dist / self.step))
        cx = round(x / self.step)
        cy = round(y / self.step)
        best_score = -1e9
        best_hit: tuple[float, float, float, float] | None = None
        for iy in range(max(1, cy - r_cells), min(self.ny - 1, cy + r_cells + 1)):
            wy = iy * self.step
            row = iy * self.nx
            for ix in range(max(1, cx - r_cells), min(self.nx - 1, cx + r_cells + 1)):
                wx = ix * self.step
                d = math.hypot(wx - x, wy - y)
                if d < 150.0 or d > max_dist:
                    continue
                z = float(self.elev[row + ix])
                gain = z - base_z
                if gain < min_gain_m:
                    continue
                # Favor higher gain, gently preferring closer manageable crests
                score = gain - (d * 0.015)
                if score > best_score:
                    best_score = score
                    best_hit = (wx, wy, d, gain)
        if best_hit is None:
            return None
        hx, hy, hd, hgain = best_hit
        return {
            "pos": [round(hx), round(hy)],
            "dist_m": round(hd),
            "brg": bearing_str(hx - x, hy - y),
            "d_elev_m": round(hgain),
        }

    def nearby_landmarks(self, x: float, y: float, max_dist: float = 500.0, limit: int = 3) -> list[str]:
        """Return compact descriptions of nearby pre-baked tactical landmarks (towers, bunkers, radars, etc.)."""
        if not self.landmarks:
            return []
        hits: list[tuple[float, str, float, float]] = []
        for lm in self.landmarks:
            tag, lx, ly = str(lm[0]), float(lm[1]), float(lm[2])
            d = math.hypot(lx - x, ly - y)
            if d <= max_dist:
                hits.append((d, tag, lx, ly))
        hits.sort(key=lambda item: item[0])
        out: list[str] = []
        for d, tag, lx, ly in hits[:limit]:
            if d < 60.0:
                out.append(tag)
            else:
                brg = bearing_str(lx - x, ly - y)
                out.append(f"{tag} {int(round(d / 20.0) * 20)}m {brg}")
        return out

    def terrain_los_fallback(self, pos_a: Sequence[float], pos_b: Sequence[float]) -> bool:
        """Offline replay fallback: terrain raymarch against pre-baked heightmap."""
        if not self.elev:
            return True
        ax, ay = float(pos_a[0]), float(pos_a[1])
        az = float(pos_a[2]) if len(pos_a) > 2 else self.elevation_at(ax, ay) + 1.8
        bx, by = float(pos_b[0]), float(pos_b[1])
        bz = float(pos_b[2]) if len(pos_b) > 2 else self.elevation_at(bx, by) + 1.8
        dist = math.hypot(bx - ax, by - ay)
        if dist < 40.0:
            return True
        steps = max(4, min(200, int(dist / max(25.0, self.step * 0.75))))
        for i in range(1, steps):
            frac = i / steps
            px = ax + (bx - ax) * frac
            py = ay + (by - ay) * frac
            ray_z = az + (bz - az) * frac
            if self.elevation_at(px, py) > ray_z + 1.5:
                return False
        return True

    def forest_fraction_along(self, pos_a: Sequence[float], pos_b: Sequence[float], min_trees: int = 10) -> float:
        """Fraction of 50 m forest-raster samples along a segment holding >= min_trees (0.0 when no raster)."""
        if len(self.forest) != self.nx * self.ny or self.nx == 0:
            return 0.0
        ax, ay = float(pos_a[0]), float(pos_a[1])
        bx, by = float(pos_b[0]), float(pos_b[1])
        steps = max(2, min(24, int(math.hypot(bx - ax, by - ay) / 100.0)))
        hits = 0
        for i in range(steps + 1):
            frac = i / steps
            ix = max(0, min(self.nx - 1, int((ax + (bx - ax) * frac) / self.step)))
            iy = max(0, min(self.ny - 1, int((ay + (by - ay) * frac) / self.step)))
            if self.forest[iy * self.nx + ix] >= min_trees:
                hits += 1
        return hits / (steps + 1)

    def nearest_location(self, x: float, y: float) -> tuple[str, float, str]:
        best_name = f"Grid {int(x // 100):03d}{int(y // 100):03d}"
        best_d = 1e9
        best_dir = ""
        for loc in self.locations:
            name, ltype, lx, ly = loc[0], loc[1], loc[2], loc[3]
            if not name or ltype == "NameMarine":
                continue
            d = math.hypot(x - lx, y - ly)
            if d < best_d:
                best_d = d
                best_name = name
                best_dir = bearing_str(x - lx, y - ly)
        return best_name, best_d, best_dir

    def describe_pos(self, x: float, y: float) -> str:
        name, d, brg = self.nearest_location(x, y)
        if d < 180:
            return name
        if d < 1500:
            return f"{int(round(d / 50.0) * 50)}m {brg} of {name}"
        return f"{d / 1000.0:.1f}km {brg} of {name}"

    def landcover_summary(self, x: float, y: float) -> str:
        if self.lc_nx == 0 or not self.trees:
            return "unknown"
        ix = max(0, min(self.lc_nx - 1, round(x / self.lc_step)))
        iy = max(0, min(self.lc_ny - 1, round(y / self.lc_step)))
        idx = iy * self.lc_nx + ix
        t_cnt = self.trees[idx]
        h_cnt = self.houses[idx]
        elev = self.elevation_at(x, y)
        if elev <= 0:
            return "coast/water"
        parts = []
        if h_cnt >= 18:
            parts.append(f"urban ({h_cnt} bldgs)")
        elif h_cnt >= 5:
            parts.append(f"hamlet ({h_cnt} bldgs)")
        if t_cnt >= 55:
            parts.append("dense forest")
        elif t_cnt >= 18:
            parts.append("wooded")
        if not parts:
            parts.append("open terrain")
        parts.append(f"{round(elev)}m ASL")
        return ", ".join(parts)

    def _ensure_road_index(self) -> None:
        if self._road_indexed:
            return
        if not self.roads:
            self._road_indexed = True
            return
        key_to_id: dict[tuple[int, int], int] = {}
        nodes: list[tuple[float, float, int]] = []
        adj: list[list[tuple[int, float, int, bool]]] = []
        grid: dict[tuple[int, int], list[int]] = {}

        def get_node(px: float, py: float, rtype: int) -> int:
            q = (round(px / 25.0), round(py / 25.0))
            nid = key_to_id.get(q)
            if nid is not None:
                nx, ny, nt = nodes[nid]
                if rtype < nt:
                    nodes[nid] = (nx, ny, rtype)
                return nid
            nid = len(nodes)
            key_to_id[q] = nid
            nodes.append((px, py, rtype))
            adj.append([])
            cell = (int(px // 500), int(py // 500))
            grid.setdefault(cell, []).append(nid)
            return nid

        for rd in self.roads:
            rtype = int(rd[0])
            is_br = bool(rd[1])
            pts = rd[2]
            if len(pts) < 2:
                continue
            prev_id = get_node(float(pts[0][0]), float(pts[0][1]), rtype)
            for i in range(1, len(pts)):
                cur_id = get_node(float(pts[i][0]), float(pts[i][1]), rtype)
                if cur_id == prev_id:
                    continue
                ax, ay, _ = nodes[prev_id]
                bx, by, _ = nodes[cur_id]
                seg_d = math.hypot(bx - ax, by - ay)
                adj[prev_id].append((cur_id, seg_d, rtype, is_br))
                adj[cur_id].append((prev_id, seg_d, rtype, is_br))
                prev_id = cur_id

        self._road_nodes = nodes
        self._road_adj = adj
        self._road_grid = grid
        self._road_indexed = True

    def nearest_road(self, x: float, y: float, max_dist: float = 400.0) -> tuple[float, int, list[int], int] | None:
        """Return (dist_m, road_type_int, [rx, ry], node_id) of closest road vertex within max_dist."""
        self._ensure_road_index()
        if not self._road_nodes:
            return None
        cx, cy = int(x // 500), int(y // 500)
        span = max(1, math.ceil(max_dist / 500.0))
        best_d = max_dist
        best_nid = -1
        for dx in range(-span, span + 1):
            for dy in range(-span, span + 1):
                for nid in self._road_grid.get((cx + dx, cy + dy), ()):
                    nx, ny, _ = self._road_nodes[nid]
                    d = math.hypot(nx - x, ny - y)
                    if d < best_d:
                        best_d = d
                        best_nid = nid
        if best_nid < 0:
            return None
        nx, ny, nt = self._road_nodes[best_nid]
        return (round(best_d, 1), nt, [round(nx), round(ny)], best_nid)

    def road_summary(self, x: float, y: float, max_dist: float = 350.0) -> str:
        hit = self.nearest_road(x, y, max_dist=max_dist)
        if hit is None:
            return "off-road"
        d, rt, _, _ = hit
        rname = ROAD_TYPE_NAMES.get(rt, "track")
        if d <= 40.0:
            return f"on {rname}"
        return f"{int(round(d / 10.0) * 10)}m to {rname}"

    def road_route(self, pos_a: Sequence[float], pos_b: Sequence[float], max_dist: float = 5500.0) -> RoadRouteResult | None:
        """Bounded Dijkstra between nearest road nodes of pos_a and pos_b."""
        ha = self.nearest_road(float(pos_a[0]), float(pos_a[1]), max_dist=350.0)
        hb = self.nearest_road(float(pos_b[0]), float(pos_b[1]), max_dist=350.0)
        if ha is None or hb is None:
            return None
        na, nb = ha[3], hb[3]
        if na == nb:
            return {"road_m": round(ha[0] + hb[0]), "via": ROAD_TYPE_NAMES.get(min(ha[1], hb[1]), "track"), "bridge": False}
        ck = (na, nb) if na < nb else (nb, na)
        if ck in self._route_cache:
            cached = self._route_cache[ck]
            if cached is None:
                return None
            return {"road_m": round(cached[0] + ha[0] + hb[0]), "via": ROAD_TYPE_NAMES.get(cached[1], "track"), "bridge": cached[2]}

        best: dict[int, float] = {na: 0.0}
        pq: list[tuple[float, int, int, bool]] = [(0.0, na, 0, False)]
        found: tuple[float, int, bool] | None = None
        while pq:
            dist, u, worst_rt, crossed_br = heapq.heappop(pq)
            if dist > max_dist:
                break
            if dist > best.get(u, 1e18):
                continue
            if u == nb:
                found = (dist, worst_rt, crossed_br)
                break
            for v, seg_d, seg_rt, seg_br in self._road_adj[u]:
                nd = dist + seg_d
                if nd <= max_dist and nd < best.get(v, 1e18):
                    best[v] = nd
                    heapq.heappush(pq, (nd, v, max(worst_rt, seg_rt), crossed_br or seg_br))

        if len(self._route_cache) > 2048:
            self._route_cache.clear()
        self._route_cache[ck] = found
        if found is None:
            return None
        return {"road_m": round(found[0] + ha[0] + hb[0]), "via": ROAD_TYPE_NAMES.get(found[1], "track"), "bridge": found[2]}

    def corridor_candidates(self, x: float, y: float, min_dist: float = 800.0, max_dist: float = 1800.0, limit: int = 3) -> list[dict[str, Any]]:
        """Find non-homing A->B road corridors near a coarse sector for ambient world spawns."""
        self._ensure_road_index()
        if not self._road_nodes:
            return []
        cx, cy = int(x // 500), int(y // 500)
        span = max(2, math.ceil(max_dist / 500.0))
        ring_nodes: list[tuple[float, int, int]] = []
        for dx in range(-span, span + 1):
            for dy in range(-span, span + 1):
                for nid in self._road_grid.get((cx + dx, cy + dy), ()):
                    nx, ny, nt = self._road_nodes[nid]
                    if nt > 2 or self.elevation_at(nx, ny) <= 1.0:
                        continue
                    d = math.hypot(nx - x, ny - y)
                    if min_dist <= d <= max_dist:
                        ring_nodes.append((math.atan2(ny - y, nx - x), nt, nid))
        if len(ring_nodes) < 2:
            return []
        # Pick up to 12 well-spaced road points around the sector ring, preferring paved/highway roads
        ring_nodes.sort(key=lambda r: (r[1], r[0]))
        picked: list[int] = []
        for _, _, nid in ring_nodes:
            nx, ny, _ = self._road_nodes[nid]
            if all(math.hypot(nx - self._road_nodes[p][0], ny - self._road_nodes[p][1]) >= 450.0 for p in picked):
                picked.append(nid)
                if len(picked) >= 12:
                    break
        out: list[dict[str, Any]] = []
        used: set[int] = set()
        for i in range(len(picked)):
            if picked[i] in used:
                continue
            ax, ay, _art = self._road_nodes[picked[i]]
            for j in range(i + 1, len(picked)):
                if picked[j] in used:
                    continue
                bx, by, _ = self._road_nodes[picked[j]]
                span_d = math.hypot(bx - ax, by - ay)
                if not (700.0 <= span_d <= 2600.0):
                    continue
                # Ensure chord passes at least 350m away from sector center (non-homing)
                t_proj = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / (span_d * span_d)))
                closest_d = math.hypot(ax + t_proj * (bx - ax) - x, ay + t_proj * (by - ay) - y)
                if closest_d < 350.0:
                    continue
                rt = self.road_route([ax, ay], [bx, by], max_dist=3500.0)
                if rt is not None:
                    used.add(picked[i])
                    used.add(picked[j])
                    out.append({
                        "from_pos": [round(ax), round(ay)],
                        "to_pos": [round(bx), round(by)],
                        "via": rt["via"],
                        "road_m": rt["road_m"],
                    })
                    break
            if len(out) >= limit:
                break
        return out

    def ui_payload(self) -> dict[str, Any]:
        """Return compact browser-ready payload (downsampled 150m grid for instant Canvas draw)."""
        if self._raw_for_ui is not None:
            return self._raw_for_ui
        stride = max(1, round(150 / self.step))
        ds_nx = (self.nx + stride - 1) // stride
        ds_ny = (self.ny + stride - 1) // stride
        ds_elev = array.array("h")
        has_forest = len(self.forest) == (self.nx * self.ny) and self.nx > 0 and self.ny > 0
        ds_forest = bytearray()
        for iy in range(0, self.ny, stride):
            row = iy * self.nx
            for ix in range(0, self.nx, stride):
                idx = row + ix
                ds_elev.append(self.elev[idx])
                if has_forest:
                    ds_forest.append(self.forest[idx])
        if sys.byteorder != "little":
            ds_elev.byteswap()
        grid_ui: dict[str, Any] = {
            "step": self.step * stride,
            "nx": ds_nx,
            "ny": ds_ny,
            "elev_i16_b64": base64.b64encode(ds_elev.tobytes()).decode("ascii"),
        }
        if has_forest:
            grid_ui["forest_u8_b64"] = base64.b64encode(bytes(ds_forest)).decode("ascii")
        payload: dict[str, Any] = {
            "world": self.world,
            "worldSize": self.world_size,
            "grid": grid_ui,
            "locations": self.locations,
            "roads": self.roads,
            "bridges": self.bridges,
            "landmarks": self.landmarks,
        }
        if self.buildings:
            payload["buildings"] = self.buildings
        self._raw_for_ui = payload
        return self._raw_for_ui
