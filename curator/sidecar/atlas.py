"""Pre-baked Island Atlas (maps/<world>.json.gz) & Modpack Catalog (data/modpack.json) loader."""

from __future__ import annotations

import array
import base64
import gzip
import json
import math
import sys
from pathlib import Path
from typing import Any


CURATOR_ROOT = Path(__file__).resolve().parent.parent
MAPS_DIR = CURATOR_ROOT / "maps"
DATA_DIR = CURATOR_ROOT / "data"

CARDINALS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def bearing_str(dx: float, dy: float) -> str:
    deg = (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0
    return CARDINALS[int((deg + 22.5) // 45.0) % 8]


class ModpackCatalog:
    def __init__(self, data: dict[str, Any]) -> None:
        self.factions: dict[str, dict[str, Any]] = data.get("factions", {})
        self.lr_backpacks: set[str] = {b.lower() for b in data.get("lr_backpacks", [])}
        self.vehicles: dict[str, str] = data.get("vehicles", {})

    @classmethod
    def load(cls, path: Path | None = None) -> "ModpackCatalog":
        p = path or (DATA_DIR / "modpack.json")
        if not p.is_file():
            return cls({})
        return cls(json.loads(p.read_text(encoding="utf-8")))

    def faction_tier(self, fac: str, live_coef: float | None = None) -> tuple[str, float]:
        info = self.factions.get(fac)
        coef = float(info["coef"]) if info else (float(live_coef) if live_coef is not None else 1.0)
        if coef <= 0.9:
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


class IslandAtlas:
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

        self.locations: list[list[Any]] = raw.get("locations", [])
        self.roads: list[list[Any]] = raw.get("roads", [])
        self.bridges: list[list[Any]] = raw.get("bridges", [])

        lc = raw.get("landcover", {})
        self.lc_step: int = int(lc.get("step", 300))
        self.lc_nx: int = int(lc.get("nx", 0))
        self.lc_ny: int = int(lc.get("ny", 0))
        self.trees = base64.b64decode(lc["trees_u8_b64"]) if lc.get("trees_u8_b64") else b""
        self.houses = base64.b64decode(lc["houses_u8_b64"]) if lc.get("houses_u8_b64") else b""

        self._raw_for_ui: dict[str, Any] | None = None

    @classmethod
    def load(cls, world_name: str) -> "IslandAtlas | None":
        p = MAPS_DIR / f"{world_name.lower()}.json.gz"
        if not p.is_file():
            return None
        raw = json.loads(gzip.decompress(p.read_bytes()).decode("utf-8"))
        return cls(raw)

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

    def terrain_los_fallback(self, pos_a: list[float], pos_b: list[float]) -> bool:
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
        ix = max(0, min(self.lc_nx - 1, int(round(x / self.lc_step))))
        iy = max(0, min(self.lc_ny - 1, int(round(y / self.lc_step))))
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
        parts.append(f"{int(round(elev))}m ASL")
        return ", ".join(parts)

    def ui_payload(self) -> dict[str, Any]:
        """Return compact browser-ready payload (downsampled 150m grid for instant Canvas draw)."""
        if self._raw_for_ui is not None:
            return self._raw_for_ui
        stride = max(1, int(round(150 / self.step)))
        ds_nx = (self.nx + stride - 1) // stride
        ds_ny = (self.ny + stride - 1) // stride
        ds_elev = array.array("h")
        for iy in range(0, self.ny, stride):
            row = iy * self.nx
            for ix in range(0, self.nx, stride):
                ds_elev.append(self.elev[row + ix])
        if sys.byteorder != "little":
            ds_elev.byteswap()
        self._raw_for_ui = {
            "world": self.world,
            "worldSize": self.world_size,
            "grid": {
                "step": self.step * stride,
                "nx": ds_nx,
                "ny": ds_ny,
                "elev_i16_b64": base64.b64encode(ds_elev.tobytes()).decode("ascii"),
            },
            "locations": self.locations,
            "roads": self.roads,
            "bridges": self.bridges,
        }
        return self._raw_for_ui
