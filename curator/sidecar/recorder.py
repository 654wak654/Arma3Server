"""Mission-time-stamped .jsonl recorder capturing raw inputs, derived state, prompts, and ratings."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


CURATOR_ROOT = Path(__file__).resolve().parent.parent
RECORDINGS_DIR = CURATOR_ROOT / "recordings"


class OpRecorder:
    def __init__(self, out_dir: Path | None = None, enabled: bool = True) -> None:
        self.out_dir = out_dir or RECORDINGS_DIR
        self.enabled = enabled
        self.path: Path | None = None
        self.epoch: str = ""
        self.seed: int = 0
        self._fp = None

    def start_new(self, world: str, op_name: str = "", epoch: str = "", seed: int = 0) -> Path | None:
        self.close()
        self.epoch = epoch
        self.seed = seed
        if not self.enabled:
            return None
        self.out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        safe_op = "".join(c if c.isalnum() or c in "-_" else "_" for c in (op_name or "op"))[:32]
        self.path = self.out_dir / f"{stamp}_{world.lower()}_{safe_op}.jsonl"
        self._fp = open(self.path, "a", encoding="utf-8", buffering=1)
        self.write(
            "session_header",
            0.0,
            {"world": world, "op_name": op_name, "epoch": epoch, "seed": seed},
        )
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

    def close(self) -> None:
        if self._fp is not None:
            try:
                self._fp.close()
            finally:
                self._fp = None
