"""Shared TypedDict schemas and Literal types for MCo AI Curator cross-module payloads."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

HatKind = Literal["A", "B"]
CuratorMode = Literal["SHADOW", "ASSISTANT", "AUTO", "PAUSED", "REPLAY"]
FactionTier = Literal["LOW", "NORM", "HIGH", "SUPER"]
RadioTier = Literal["NONE", "SHOUT", "SR", "LR"]


class VehicleTrait(TypedDict, total=False):
    at: bool
    aa: bool
    ti: bool
    amphib: bool
    seats: int
    mortar_range: list[float]


class RoadRouteResult(TypedDict):
    road_m: int
    via: str
    bridge: bool


class PerceptionEntry(TypedDict, total=False):
    target: str
    knows: float
    known_by_grp: bool
    last_seen: float
    pos_error: float
    pos_asl: list[float]
    seen_age: float
    seen_at: float
    veh_cls: str


class AceMedicalSummary(TypedDict):
    band: str
    total: int
    alive: int
    unconscious: int
    cardiac_arrest: int
    bleeding: int
    limping: int
    spectators: int
    medic_down: bool


class EventLogEntry(TypedDict):
    t: float
    cat: str
    text: str
    pos: list[int] | None


class IntelLogEntry(TypedDict):
    id: str
    t: float
    kind: str
    src_gid: int
    pos: list[float]
    err_m: int
    report: str


class PendingRelaySummary(TypedDict):
    from_gid: int
    faction: str
    tier: str
    kind: str
    eta_s: int


class UiGroupSnapshot(TypedDict):
    gid: int
    side: str
    faction: str
    tier: str
    role: str
    radio: str
    count: int
    eff: int
    start: int
    pos: list[float]
    dir: int
    tdir: int | None
    units: list[list[Any]]
    tactic: str
    behaviour: str
    veh: str
    veh_cls: str
    veh_id: str
    site: str
    knows_max: float
    k_pos: list[int] | None


class UiSnapshot(TypedDict):
    world: str
    world_size: int
    op_name: str
    op_epoch: str
    base_pos: list[float]
    mission_time: float
    snapshot_id: int
    fsm_state: str
    mode: str
    zeus_yield: bool
    sun: float
    fog: float
    health: dict[str, Any]
    ace_summary: AceMedicalSummary
    supplies: dict[str, Any]
    players: list[dict[str, Any]]
    spectators: list[str]
    fobs: list[Any]
    rally_points: list[Any]
    tasks: list[dict[str, Any]]
    markers: list[Any]
    class_names: dict[str, str]
    ordnance: list[dict[str, Any]]
    recent_kills: list[dict[str, Any]]
    recent_shots: list[dict[str, Any]]
    recent_blasts: list[dict[str, Any]]
    recent_uncon: list[dict[str, Any]]
    groups: list[UiGroupSnapshot]
    sites: list[dict[str, Any]]
    commander_picture: dict[str, Any]
    comms_links: list[dict[str, Any]]
    fow_intel: list[dict[str, Any]]
    pending_relays: list[PendingRelaySummary]
    event_log: list[EventLogEntry]
    proposals: list[dict[str, Any]]
    bookmarks: list[dict[str, Any]]
    director_notes: list[dict[str, Any]]
    eval: dict[str, Any]
    recording_file: str


class R2Config(TypedDict):
    endpoint: str
    bucket: str
    access_key: str
    secret_key: str
    prefix: str
    min_bytes: int


class GeminiMetrics(TypedDict):
    model: str
    thinking: str
    hat_b_model: str
    hat_b_thinking: str
    calls: int
    errors: int
    last_error: str
    latency_p50_ms: int
    latency_p95_ms: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    thought_tokens: int
    est_cost_usd: float
    configured: bool
    mock_mode: bool
    backoff_s: int


class HealthSummary(TypedDict):
    arma_connected: bool
    status_badge: str
    ext: dict[str, Any]
    fps: float
    ai: int
    llm_busy: bool
    llm: GeminiMetrics


class ReplayFrameBundle(TypedDict):
    name: str
    world: str
    world_size: int
    frames: list[UiSnapshot]


class PipelineStepResult(TypedDict):
    signals: list[dict[str, Any]]
    new_intel: list[Any]
    transitions: list[str]
    stand_downs: list[dict[str, Any]]
    local_reacts: list[dict[str, Any]]
    wake_a: bool
    wake_b: bool
