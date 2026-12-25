import * as G from "./tactical_gfx.js";
import type {
  AtlasElevData,
  CameraState,
  MapStyle,
  ModpackCatalogData,
  MountedPlayerEntry,
  MountedVehicleGroup,
  OrdnanceEvent,
  PosLike,
  RawMapMarker,
  RulerState,
  SquadUnitTuple,
  TileMeta,
  Vec2,
} from "./tactical_gfx.js";

type LayerMode = "BOTH" | "TRUTH" | "FOW";
type TrailSetting = "0" | "300" | "900" | "full";
type SidebarTab = "FEED" | "EVENTS";
type TrailSample = [t: number, x: number, y: number, vh: number, tm: string, alive: number];

interface FlyAnimation {
  sx: number;
  sy: number;
  ss: number;
  tx: number;
  ty: number;
  ts: number;
  t0: number;
  dur: number;
}

interface PointerTrack {
  x: number;
  y: number;
  type: string;
}

interface PinchState {
  dist0: number;
  scale0: number;
  anchorWx: number;
  anchorWy: number;
}

interface AtlasGrid {
  nx: number;
  ny: number;
  step: number;
  elev_i16_b64: string;
}

interface AtlasData extends AtlasElevData {
  world?: string;
  worldSize: number;
  grid: AtlasGrid;
  locations?: [name: string, ltype: string, lx: number, ly: number, elev: number][];
  _elev?: Int16Array | null;
}

interface ProposalAction {
  kind: string;
  group_id?: number;
  from_group?: number;
  to_group?: number;
  pos?: PosLike;
  from_pos?: PosLike;
  to_pos?: PosLike;
  center_pos?: PosLike;
  avoid_pos?: PosLike;
  radius?: number;
  [key: string]: unknown;
}

interface ProposalItem {
  proposal_id: string;
  hat: string;
  t: number;
  snapshot_id: number;
  latency_ms: number;
  rationale?: string;
  action?: ProposalAction;
  guardrail_ok: boolean;
  guardrail_reason: string;
  status: string;
  sqf_audit?: string;
  zeus_match?: string;
  distorted_intel?: string[];
  ground_truth_summary?: string;
  rating: number;
  input_tokens?: number;
  cached_tokens?: number;
  output_tokens?: number;
  thought_tokens?: number;
  est_cost_usd?: number;
}

interface PlayerSnapshot {
  uid?: string;
  name: string;
  pos: PosLike;
  alive: boolean;
  unconscious: boolean;
  cardiac_arrest: boolean;
  blood_volume: number;
  bleeding?: number;
  limping: boolean;
  medic_class: number;
  suppression?: number;
  vehicle?: string;
  veh_id?: string;
  veh_dmg?: number;
  veh_fuel?: number;
  team?: string;
  direction?: number;
  turret_dir?: number | null;
  spectator?: boolean;
}

interface GroupSnapshot {
  gid: number;
  side: string;
  role: string;
  radio: string;
  count: number;
  eff: number;
  pos: PosLike;
  dir?: number;
  tdir?: number | null;
  units?: SquadUnitTuple[];
  tactic?: string;
  behaviour?: string;
  veh?: string;
  veh_cls?: string;
  veh_id?: string;
  k_pos?: PosLike | null;
}

interface CommsLink {
  a: number;
  b: number;
  alive: boolean;
  mode: string;
}

interface FowIntelItem {
  t?: number;
  kind: string;
  reported_pos?: PosLike;
  uncertainty_m: number;
}

interface CommanderPictureUi {
  sites?: { pos: PosLike; checkin: string }[];
  groups?: { gid: number; pos: PosLike; status: string; eff: number; orderable: boolean; radio: string }[];
}

interface TaskItem {
  id: string;
  state: string;
  title?: string;
  pos?: PosLike;
}

interface KillItem {
  t?: number;
  pos?: PosLike;
  k_pos?: PosLike;
  wep?: string;
  name?: string;
  side?: string;
  civ?: boolean;
  player?: boolean;
  k_side?: string;
  k_player?: boolean;
}

interface ShotItem {
  t: number;
  pos?: PosLike;
  sup?: boolean;
  heavy?: boolean;
}

interface BlastItem {
  t: number;
  pos?: PosLike;
  cls?: string;
}

interface UnconItem {
  t: number;
  pos?: PosLike;
  name?: string;
}

interface TrailsResponse {
  op_epoch?: string;
  trails?: Record<string, TrailSample[]>;
}

interface PendingRelayItem {
  from_gid: number;
  kind: string;
  eta_s: number;
}

interface EventLogItem {
  t: number;
  cat?: string;
  text?: string;
  pos?: PosLike | null;
}

interface LlmMetrics {
  model?: string;
  thinking?: string;
  calls?: number;
  latency_p50_ms?: number;
  input_tokens?: number;
  cached_tokens?: number;
  output_tokens?: number;
  thought_tokens?: number;
  est_cost_usd?: number;
}

interface HealthState {
  status_badge?: string;
  fps?: number;
  ai?: number;
  llm?: LlmMetrics;
}

interface AceSummary {
  band?: string;
}

interface EvalSummary {
  total_proposals?: number;
  agreement_rate?: number;
}

interface CuratorState {
  world?: string;
  world_size?: number;
  op_epoch?: string;
  base_pos?: PosLike;
  mission_time?: number;
  fsm_state?: string;
  mode?: string;
  zeus_yield?: boolean;
  health?: HealthState;
  ace_summary?: AceSummary;
  eval?: EvalSummary;
  players?: PlayerSnapshot[];
  spectators?: string[];
  fobs?: [number, number, string?][];
  rally_points?: [unknown, number, number, ...unknown[]][];
  tasks?: TaskItem[];
  markers?: RawMapMarker[];
  class_names?: Record<string, string>;
  ordnance?: OrdnanceEvent[];
  recent_kills?: KillItem[];
  recent_shots?: ShotItem[];
  recent_blasts?: BlastItem[];
  recent_uncon?: UnconItem[];
  groups?: GroupSnapshot[];
  commander_picture?: CommanderPictureUi;
  comms_links?: CommsLink[];
  fow_intel?: FowIntelItem[];
  pending_relays?: PendingRelayItem[];
  event_log?: EventLogItem[];
  proposals?: ProposalItem[];
}

interface RecordingsListResponse {
  recordings?: { name: string; bytes: number }[];
}

interface ReplayResponse {
  world?: string;
  frames?: CuratorState[];
}

declare global {
  interface Window {
    webkitAudioContext?: typeof AudioContext;
  }
}

function byId<T extends HTMLElement = HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`Missing element #${id}`);
  return el as T;
}

const canvas = byId<HTMLCanvasElement>("mapCanvas");
const ctxOrNull = canvas.getContext("2d");
if (!ctxOrNull) throw new Error("2D canvas context unavailable");
const ctx: CanvasRenderingContext2D = ctxOrNull;

let atlas: AtlasData | null = null;
let modpack: ModpackCatalogData = {};
let loadedWorld = "";
let tileMeta: TileMeta | null = null;
let mapStyle: MapStyle = "topo";
const tileMgr = G.createTileManager(() => draw(), { maxEntries: 512 });
let state: CuratorState | null = null;
let layerMode: LayerMode = "BOTH";
let trailSetting: TrailSetting = "300";
let sidebarTab: SidebarTab = "FEED";
let hoveredProposalId: string | null = null;
let followUid: string | null = null;
const baseTitle = document.title;

// Live & replay movement trails + animation clock anchor
const liveTrails = new Map<string, TrailSample[]>();
const replayTrails = new Map<string, TrailSample[]>();
let activeTrailEpoch = "";
let lastLiveMissionT = -1;
let lastStateWallMs = performance.now();

// Assistant alerts (opt-in audio chime + background browser Notification)
let alertsEnabled = false;
let audioCtx: AudioContext | null = null;
const seenPendingIds = new Set<string>();
let pendingInitialized = false;

// Camera state in world meters + smooth fly-to
const MAX_CAM_SCALE = 6.0;
const cam: CameraState = { x: 15360, y: 15360, scale: 0.03 };
let flyAnim: FlyAnimation | null = null;
let dragging = false;
let dragStart = { x: 0, y: 0, cx: 0, cy: 0 };
let rulerMode = false;
let ruler: RulerState | null = null;
let rafId: number | null = null;

// Replay mode
let replayMode = false;
let replayFrames: CuratorState[] = [];
let replayTimer: ReturnType<typeof setTimeout> | null = null;
let replayPlaying = false;

const ROLE_COLORS: Record<string, string> = {
  MOBILE_RESERVE: "#ef4444",
  SCREEN_PATROL: "#f97316",
  LOCKED: "#94a3b8",
  FIRE_SUPPORT: "#eab308",
  SCRIPTED_QRF: "#ec4899",
  CIVILIAN: "#c084fc",
  FRIENDLY: "#3b82f6",
};

function actionTargetPos(act: ProposalAction | undefined, includeFrom = false): PosLike | null {
  if (!act) return null;
  return act.to_pos || act.pos || act.center_pos || act.avoid_pos || (includeFrom ? act.from_pos : null) || null;
}

function flyTo(wx: number, wy: number, targetScale: number | null = null, dur = 420): void {
  const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const ts = targetScale != null ? Math.max(0.01, Math.min(MAX_CAM_SCALE, targetScale)) : Math.max(cam.scale, 0.14);
  if (prefersReduced || dur <= 0) {
    flyAnim = null;
    cam.x = wx;
    cam.y = wy;
    cam.scale = ts;
    draw();
    return;
  }
  flyAnim = {
    sx: cam.x,
    sy: cam.y,
    ss: cam.scale,
    tx: wx,
    ty: wy,
    ts,
    t0: performance.now(),
    dur,
  };
  ensureAnimLoop();
}

function panTo(pt: PosLike): void {
  if (followUid) {
    followUid = null;
    syncFollowPill();
  }
  flyTo(pt[0] ?? cam.x, pt[1] ?? cam.y, Math.max(cam.scale, 0.14));
}

function currentMissionTime(): number {
  if (!state) return 0;
  const baseT = Number(state.mission_time || 0);
  if (replayMode) return baseT;
  const drift = Math.min(4.5, Math.max(0, (performance.now() - lastStateWallMs) / 1000));
  return baseT + drift;
}

function hasActiveFx(): boolean {
  if (!state) return false;
  const nowMT = currentMissionTime();
  const showTruth = layerMode === "BOTH" || layerMode === "TRUTH";
  const showFow = layerMode === "BOTH" || layerMode === "FOW";
  if (showTruth) {
    for (const p of state.players || []) {
      if (p.alive && (p.suppression || 0) >= 0.35) return true;
    }
    for (const sh of state.recent_shots || []) {
      const age = nowMT - Number(sh.t || 0);
      if (age >= -0.5 && age <= 4.2) return true;
    }
    for (const bl of state.recent_blasts || []) {
      const age = nowMT - Number(bl.t || 0);
      if (age >= -0.5 && age <= 18.5) return true;
    }
    for (const uc of state.recent_uncon || []) {
      const age = nowMT - Number(uc.t || 0);
      if (age >= -0.5 && age <= 24.5) return true;
    }
    for (const ord of state.ordnance || []) {
      const age = nowMT - Number(ord.t || 0);
      if (age >= -0.5 && age <= 70.5) return true;
    }
    for (const kl of state.recent_kills || []) {
      const age = nowMT - Number(kl.t || 0);
      if (age >= -0.5 && age <= 22.5) return true;
    }
  }
  if (showFow) {
    for (const it of state.fow_intel || []) {
      if (it.t != null) {
        const age = nowMT - Number(it.t);
        if (age >= -0.5 && age <= 12.5) return true;
      }
    }
  }
  return false;
}

function ensureAnimLoop(): void {
  if (rafId !== null || document.hidden) return;
  if (!flyAnim && !hasActiveFx()) return;
  rafId = requestAnimationFrame(tickAnim);
}

function tickAnim(ts: number): void {
  rafId = null;
  if (document.hidden) return;
  let dirty = false;
  if (flyAnim) {
    const frac = Math.min(1, (ts - flyAnim.t0) / flyAnim.dur);
    const ease = 1 - Math.pow(1 - frac, 3);
    cam.x = flyAnim.sx + (flyAnim.tx - flyAnim.sx) * ease;
    cam.y = flyAnim.sy + (flyAnim.ty - flyAnim.sy) * ease;
    cam.scale = flyAnim.ss + (flyAnim.ts - flyAnim.ss) * ease;
    if (frac >= 1) flyAnim = null;
    dirty = true;
  }
  const activeFx = hasActiveFx();
  if (dirty || activeFx) {
    draw();
  }
  if (flyAnim || activeFx) {
    rafId = requestAnimationFrame(tickAnim);
  }
}

function appendTrailSample(map: Map<string, TrailSample[]>, uid: string, pt: TrailSample): void {
  if (!uid || (pt[1] === 0 && pt[2] === 0)) return;
  let arr = map.get(uid);
  if (!arr) {
    arr = [];
    map.set(uid, arr);
  }
  const prev = arr.length > 0 ? arr[arr.length - 1] : null;
  if (prev) {
    if (pt[0] < prev[0]) return;
    const moved = Math.hypot(pt[1] - prev[1], pt[2] - prev[2]);
    if (moved < 8 && prev[3] === pt[3] && prev[4] === pt[4] && prev[5] === pt[5]) return;
  }
  arr.push(pt);
  if (arr.length > 2400) arr.shift();
}

async function fetchServerTrails(): Promise<void> {
  if (replayMode) return;
  try {
    const resp = await fetch("/api/trails", { cache: "no-store" });
    if (!resp.ok) return;
    const data = (await resp.json()) as TrailsResponse;
    if (replayMode) return;
    const ep = data.op_epoch || "";
    if (activeTrailEpoch && ep && ep !== activeTrailEpoch) return;
    if (ep) activeTrailEpoch = ep;
    const incoming = data.trails || {};
    for (const [uid, pts] of Object.entries(incoming)) {
      if (!Array.isArray(pts) || pts.length === 0) continue;
      const existing = liveTrails.get(uid) || [];
      const merged = new Map<string, TrailSample[]>();
      for (const s of pts) appendTrailSample(merged, uid, s);
      for (const s of existing) appendTrailSample(merged, uid, s);
      const out = merged.get(uid);
      if (out) liveTrails.set(uid, out);
    }
    draw();
  } catch { /* trail seed optional */ }
}

function syncTrailsFromLiveState(st: CuratorState): void {
  const ep = st.op_epoch || "";
  const mt = Number(st.mission_time || 0);
  const epochChanged = Boolean(ep && activeTrailEpoch && ep !== activeTrailEpoch);
  const timeReset = lastLiveMissionT >= 0 && mt + 30 < lastLiveMissionT;
  if (epochChanged || timeReset) {
    liveTrails.clear();
    followUid = null;
    syncFollowPill();
    activeTrailEpoch = ep;
    void fetchServerTrails();
  } else if (ep && !activeTrailEpoch) {
    activeTrailEpoch = ep;
  }
  lastLiveMissionT = mt;
  const specSet = new Set(st.spectators || []);
  for (const p of st.players || []) {
    if (p.spectator || specSet.has(p.name)) continue;
    const uid = p.uid || p.name;
    if (!uid || !p.pos || p.pos.length < 2) continue;
    appendTrailSample(liveTrails, uid, [
      Math.round(mt * 10) / 10,
      Math.round(p.pos[0] ?? 0),
      Math.round(p.pos[1] ?? 0),
      p.vehicle ? 1 : 0,
      p.team || "MAIN",
      p.alive ? 1 : 0,
    ]);
  }
}

function rebuildReplayTrails(frames: CuratorState[]): void {
  replayTrails.clear();
  for (const fr of frames) {
    const mt = Number(fr.mission_time || 0);
    const specSet = new Set(fr.spectators || []);
    for (const p of fr.players || []) {
      if (p.spectator || specSet.has(p.name)) continue;
      const uid = p.uid || p.name;
      if (!uid || !p.pos || p.pos.length < 2) continue;
      appendTrailSample(replayTrails, uid, [
        Math.round(mt * 10) / 10,
        Math.round(p.pos[0] ?? 0),
        Math.round(p.pos[1] ?? 0),
        p.vehicle ? 1 : 0,
        p.team || "MAIN",
        p.alive ? 1 : 0,
      ]);
    }
  }
}

function syncFollowPill(): void {
  const pill = byId("followPill");
  const followed = followUid && state
    ? (state.players || []).find((p) => (p.uid || p.name) === followUid)
    : undefined;
  if (followed) {
    byId("followLabel").textContent = `Following: ${followed.name}`;
    pill.classList.remove("hidden");
  } else {
    pill.classList.add("hidden");
  }
  document.querySelectorAll<HTMLElement>("#aceStrip .ace-chip[data-uid]").forEach((el) => {
    el.classList.toggle("following", el.dataset.uid === followUid);
  });
}

function syncFollowCamera(): void {
  if (!followUid || !state || flyAnim) return;
  const fp = (state.players || []).find((p) => (p.uid || p.name) === followUid);
  if (!fp || !fp.pos || fp.pos.length < 2) return;
  const px = fp.pos[0] ?? 0;
  const py = fp.pos[1] ?? 0;
  if (px === 0 && py === 0) return;
  cam.x = px;
  cam.y = py;
}

function worldSize(): number {
  if (atlas && atlas.worldSize) return atlas.worldSize;
  if (state && state.world_size) return state.world_size;
  return 30720;
}

function playAlertChime(): void {
  if (!alertsEnabled) return;
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    if (!audioCtx) audioCtx = new AC();
    if (audioCtx.state === "suspended") void audioCtx.resume();
    const t0 = audioCtx.currentTime;
    for (const [offset, freq] of [[0, 880], [0.11, 1175]] as const) {
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, t0 + offset);
      gain.gain.setValueAtTime(0.001, t0 + offset);
      gain.gain.exponentialRampToValueAtTime(0.09, t0 + offset + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, t0 + offset + 0.12);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(t0 + offset);
      osc.stop(t0 + offset + 0.13);
    }
  } catch { /* audio blocked or unavailable */ }
}

function notifyPendingProposals(st: CuratorState | null): void {
  if (replayMode || !st) {
    document.title = baseTitle;
    return;
  }
  const pending = (st.proposals || []).filter((p) => p.status === "pending" && p.guardrail_ok);
  document.title = pending.length > 0 ? `(${pending.length}) ${baseTitle}` : baseTitle;
  if (!pendingInitialized) {
    pending.forEach((p) => seenPendingIds.add(p.proposal_id));
    pendingInitialized = true;
    return;
  }
  const fresh = pending.filter((p) => !seenPendingIds.has(p.proposal_id));
  if (fresh.length === 0) return;
  fresh.forEach((p) => seenPendingIds.add(p.proposal_id));
  playAlertChime();
  if (alertsEnabled && document.hidden && "Notification" in window && Notification.permission === "granted") {
    const p = fresh[fresh.length - 1];
    if (p) {
      const act = p.action;
      new Notification(`MCo AI Curator — Pending Hat ${p.hat}`, {
        body: `${act?.kind || "action"}: ${(p.rationale || "").slice(0, 120)}`,
        tag: p.proposal_id,
      });
    }
  }
}

function syncMapStyleOptions(): void {
  const sel = document.getElementById("mapStyleSel") as HTMLSelectElement | null;
  if (!sel) return;
  const layers = new Set((tileMeta && Array.isArray(tileMeta.layers)) ? tileMeta.layers : []);
  const hasTopo = layers.has("topo");
  const hasSat = layers.has("sat");
  for (const opt of sel.options) {
    if (opt.value === "topodark" || opt.value === "topo") {
      opt.hidden = !hasTopo;
      opt.disabled = !hasTopo;
    } else if (opt.value === "sat") {
      opt.hidden = !hasSat;
      opt.disabled = !hasSat;
    }
  }
  if ((mapStyle === "topo" || mapStyle === "topodark") && !hasTopo && hasSat) mapStyle = "sat";
  if (mapStyle === "sat" && !hasSat && hasTopo) mapStyle = "topo";
  sel.classList.toggle("hidden", !hasTopo && !hasSat);
  sel.value = mapStyle;
  updateTopGridInset();
}

async function loadAtlasForWorld(worldName: string): Promise<void> {
  const target = (worldName || "Altis").trim();
  if (!target || target.toLowerCase() === loadedWorld.toLowerCase()) return;
  loadedWorld = target;
  tileMeta = null;
  tileMgr.clear();
  const [atlasRes, tilesRes] = await Promise.allSettled([
    fetch(`/api/atlas?world=${encodeURIComponent(target)}`),
    fetch(`/api/tiles/meta?world=${encodeURIComponent(target)}`),
  ]);
  if (atlasRes.status === "fulfilled" && atlasRes.value.ok) {
    atlas = (await atlasRes.value.json()) as AtlasData;
    atlas._elev = decodeElevation(atlas);
  } else {
    atlas = null;
  }
  if (tilesRes.status === "fulfilled" && tilesRes.value.ok) {
    tileMeta = (await tilesRes.value.json()) as TileMeta;
    tileMgr.setMeta(tileMeta);
  }
  syncMapStyleOptions();
  fitFullMap();
}

function fmtTime(sec: number | undefined): string {
  const s = Math.max(0, Math.floor(sec || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `T+${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function worldToScreen(wx: number, wy: number): Vec2 {
  const cx = canvas.width / 2;
  const cy = canvas.height / 2;
  return [cx + (wx - cam.x) * cam.scale, cy - (wy - cam.y) * cam.scale];
}

function screenToWorld(sx: number, sy: number): Vec2 {
  const cx = canvas.width / 2;
  const cy = canvas.height / 2;
  return [cam.x + (sx - cx) / cam.scale, cam.y - (sy - cy) / cam.scale];
}

function decodeBase64Bytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const buf = new ArrayBuffer(bin.length);
  const u8 = new Uint8Array(buf);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  return u8;
}

function decodeElevation(at: AtlasData): Int16Array {
  const u8 = decodeBase64Bytes(at.grid.elev_i16_b64);
  return new Int16Array(u8.buffer);
}

function elevAt(wx: number, wy: number): number {
  if (!atlas || !atlas._elev) return 0;
  const g = atlas.grid;
  const ix = Math.max(0, Math.min(g.nx - 1, Math.round(wx / g.step)));
  const iy = Math.max(0, Math.min(g.ny - 1, Math.round(wy / g.step)));
  return atlas._elev[iy * g.nx + ix] ?? 0;
}

let cachedTopInset = 54;

function updateTopGridInset(): void {
  const bar = document.getElementById("mapToolbar");
  if (!bar) {
    cachedTopInset = 54;
    return;
  }
  cachedTopInset = Math.max(24, Math.ceil(bar.offsetTop + bar.offsetHeight + 12));
}

function resize(): void {
  const parent = canvas.parentElement;
  if (!parent) return;
  const r = parent.getBoundingClientRect();
  canvas.width = Math.max(300, Math.floor(r.width));
  canvas.height = Math.max(200, Math.floor(r.height));
  updateTopGridInset();
  draw();
}

function topGridInset(): number {
  return cachedTopInset;
}

function fitFullMap(): void {
  flyAnim = null;
  const ws = worldSize();
  cam.x = ws / 2;
  cam.y = ws / 2;
  cam.scale = Math.min(canvas.width, canvas.height) / (ws * 1.05);
  draw();
}

function fitAo(): void {
  flyAnim = null;
  if (!state) {
    fitFullMap();
    return;
  }
  const ws = worldSize();
  const base = state.base_pos;
  const hasBase = Boolean(base && base.length >= 2 && ((base[0] ?? 0) !== 0 || (base[1] ?? 0) !== 0));
  const isValidPos = (x: number, y: number): boolean =>
    Number.isFinite(x) && Number.isFinite(y) && (x > 1 || y > 1) && x >= 0 && y >= 0 && x <= ws && y <= ws;
  const isNearBase = (x: number, y: number): boolean =>
    Boolean(hasBase && base && Math.hypot(x - (base[0] ?? 0), y - (base[1] ?? 0)) < 1500);

  const taskPts: Vec2[] = [];
  for (const tk of state.tasks || []) {
    if (tk.pos && tk.pos.length >= 2) {
      const tx = tk.pos[0] ?? 0;
      const ty = tk.pos[1] ?? 0;
      if (isValidPos(tx, ty) && !isNearBase(tx, ty)) taskPts.push([tx, ty]);
    }
  }
  const enemyPts: Vec2[] = [];
  for (const g of state.groups || []) {
    if (g.side === "WEST" || g.side === "CIV") continue;
    const gx = g.pos[0] ?? 0;
    const gy = g.pos[1] ?? 0;
    if (isValidPos(gx, gy) && !isNearBase(gx, gy)) enemyPts.push([gx, gy]);
  }

  let pts: Vec2[] = [];
  if (taskPts.length > 0 || enemyPts.length > 0) {
    const weighted: Vec2[] = [];
    for (const pt of taskPts) weighted.push(pt, pt, pt);
    for (const pt of enemyPts) weighted.push(pt);
    const sx = weighted.map((p) => p[0]).sort((a, b) => a - b);
    const sy = weighted.map((p) => p[1]).sort((a, b) => a - b);
    const medX = sx[Math.floor(sx.length / 2)] ?? 0;
    const medY = sy[Math.floor(sy.length / 2)] ?? 0;

    const eDists = enemyPts.map((p) => Math.hypot(p[0] - medX, p[1] - medY)).sort((a, b) => a - b);
    const p75 = eDists.length > 0 ? (eDists[Math.floor((eDists.length - 1) * 0.75)] ?? 0) : 0;
    const maxEnemyDist = Math.max(6500, p75 * 2.5);
    const corePts = [
      ...taskPts,
      ...enemyPts.filter((p) => Math.hypot(p[0] - medX, p[1] - medY) <= maxEnemyDist),
    ];
    pts = corePts.length > 0 ? corePts : enemyPts;

    let cMinX = Infinity;
    let cMaxX = -Infinity;
    let cMinY = Infinity;
    let cMaxY = -Infinity;
    for (const pt of pts) {
      if (pt[0] < cMinX) cMinX = pt[0];
      if (pt[0] > cMaxX) cMaxX = pt[0];
      if (pt[1] < cMinY) cMinY = pt[1];
      if (pt[1] > cMaxY) cMaxY = pt[1];
    }
    const pMargin = 2500;
    for (const p of state.players || []) {
      const px = p.pos[0] ?? 0;
      const py = p.pos[1] ?? 0;
      if (!p.alive || !isValidPos(px, py) || isNearBase(px, py)) continue;
      if (px >= cMinX - pMargin && px <= cMaxX + pMargin && py >= cMinY - pMargin && py <= cMaxY + pMargin) {
        pts.push([px, py]);
      }
    }
  } else {
    const nonBase: Vec2[] = [];
    const allValid: Vec2[] = [];
    for (const p of state.players || []) {
      const px = p.pos[0] ?? 0;
      const py = p.pos[1] ?? 0;
      if (!p.alive || !isValidPos(px, py)) continue;
      allValid.push([px, py]);
      if (!isNearBase(px, py)) nonBase.push([px, py]);
    }
    pts = nonBase.length > 0 ? nonBase : allValid;
  }

  if (pts.length === 0) {
    fitFullMap();
    return;
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const pt of pts) {
    if (pt[0] < minX) minX = pt[0];
    if (pt[0] > maxX) maxX = pt[0];
    if (pt[1] < minY) minY = pt[1];
    if (pt[1] > maxY) maxY = pt[1];
  }
  const dx = maxX - minX;
  const dy = maxY - minY;
  const pad = Math.max(700, Math.max(dx, dy) * 0.14);
  const spanX = Math.max(1800, dx + pad * 2);
  const spanY = Math.max(1800, dy + pad * 2);
  const availW = Math.max(200, canvas.width - 48);
  const availH = Math.max(160, canvas.height - topGridInset() - 52);
  cam.x = (minX + maxX) / 2;
  cam.y = (minY + maxY) / 2;
  cam.scale = Math.min(availW / spanX, availH / spanY);
  draw();
}

function draw(): void {
  ctx.fillStyle = "#080f18";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  // 1. Base Map: Native In-Game Raster Tiles
  const tileState = tileMgr.drawBase(ctx, canvas, cam, worldToScreen, screenToWorld, mapStyle, loadedWorld, worldSize());
  const usingTiles = tileState.drawn;
  const isLightMap = usingTiles && mapStyle === "topo";

  // Named locations (lightly overlaid on Satellite or untiled maps; Topo already has native labels)
  if (atlas && (!usingTiles || mapStyle === "sat")) {
    ctx.font = "11px 'IBM Plex Sans', sans-serif";
    ctx.textAlign = "center";
    for (const loc of atlas.locations || []) {
      const [name, ltype, lx, ly, elev] = loc;
      if (!name || ltype === "NameMarine") continue;
      const major = ltype === "NameCityCapital" || ltype === "NameCity" || ltype === "Airport";
      if (!major && cam.scale < 0.055) continue;
      const [sx, sy] = worldToScreen(lx, ly);
      if (sx < -40 || sx > canvas.width + 40 || sy < -20 || sy > canvas.height + 20) continue;
      ctx.fillStyle = major ? "rgba(215, 228, 242, 0.72)" : "rgba(145, 165, 185, 0.55)";
      ctx.fillText(ltype === "Hill" ? `${name} (${elev}m)` : name, sx, sy);
    }
  }

  // Live MGRS Grid Margin Coordinates (and grid lines when not using baked-grid topo tiles)
  const hasNativeGrid = usingTiles && mapStyle !== "sat" && tileState.gridStep != null;
  G.drawGridOverlay(ctx, canvas, worldToScreen, screenToWorld, worldSize(), cam.scale, {
    drawLines: !hasNativeGrid,
    lightMap: isLightMap,
    gridStep: tileState.gridStep,
    topInset: topGridInset(),
    bottomInset: 44,
  });

  if (!state) {
    G.drawScaleBar(ctx, canvas, cam.scale);
    return;
  }

  const showTruth = layerMode === "BOTH" || layerMode === "TRUTH";
  const showFow = layerMode === "BOTH" || layerMode === "FOW";
  const nowMT = currentMissionTime();

  // Full-fidelity Arma Map Markers & Tasks
  for (const m of state.markers || []) {
    G.drawMapMarker(ctx, m, worldToScreen, cam.scale);
  }

  for (const tk of state.tasks || []) {
    if (!tk.pos || tk.pos.length < 2) continue;
    const [sx, sy] = worldToScreen(tk.pos[0] ?? 0, tk.pos[1] ?? 0);
    ctx.save();
    ctx.strokeStyle = tk.state === "SUCCEEDED" ? "#22c55e" : tk.state === "FAILED" ? "#ef4444" : "#f59e0b";
    ctx.fillStyle = tk.state === "SUCCEEDED"
      ? "rgba(34, 197, 94, 0.18)"
      : tk.state === "FAILED"
        ? "rgba(239, 68, 68, 0.18)"
        : "rgba(245, 158, 11, 0.16)";
    ctx.lineWidth = 2;
    ctx.fillRect(sx - 7, sy - 7, 14, 14);
    ctx.strokeRect(sx - 7, sy - 7, 14, 14);
    ctx.font = "600 11px 'IBM Plex Sans', sans-serif";
    ctx.textAlign = "center";
    ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
    ctx.lineWidth = 3.2;
    ctx.lineJoin = "round";
    ctx.strokeText(tk.title || tk.id, sx, sy - 11);
    ctx.fillStyle = tk.state === "SUCCEEDED" ? "#86efac" : tk.state === "FAILED" ? "#fca5a5" : "#fde68a";
    ctx.fillText(tk.title || tk.id, sx, sy - 11);
    ctx.restore();
  }

  const gMap = (showFow || hoveredProposalId) ? new Map<number, GroupSnapshot>((state.groups || []).map((g) => [g.gid, g])) : null;

  // Comms Links (in FOW or BOTH)
  if (showFow && gMap) {
    ctx.save();
    ctx.setLineDash([4, 4]);
    for (const lk of state.comms_links || []) {
      const ga = gMap.get(lk.a);
      const gb = gMap.get(lk.b);
      if (!ga || !gb) continue;
      const [ax, ay] = worldToScreen(ga.pos[0] ?? 0, ga.pos[1] ?? 0);
      const [bx, by] = worldToScreen(gb.pos[0] ?? 0, gb.pos[1] ?? 0);
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      if (!lk.alive) ctx.strokeStyle = "rgba(239, 68, 68, 0.5)";
      else if (lk.mode === "LR") ctx.strokeStyle = "rgba(56, 189, 248, 0.35)";
      else if (lk.mode.startsWith("SR")) ctx.strokeStyle = "rgba(245, 158, 11, 0.35)";
      else ctx.strokeStyle = "rgba(148, 163, 184, 0.25)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }
    ctx.restore();

    // FOW Intel uncertainty circles + fresh arrival pulse ring
    for (const it of state.fow_intel || []) {
      if (!it.reported_pos || it.kind === "local_move") continue;
      const age = it.t != null ? Math.max(0, nowMT - Number(it.t)) : 60;
      if (it.t != null && age > 420) continue;
      const alpha = it.t != null ? Math.max(0.18, 1 - age / 420) : 1;
      const [sx, sy] = worldToScreen(it.reported_pos[0] ?? 0, it.reported_pos[1] ?? 0);
      const radPx = Math.max(10, (it.uncertainty_m || 120) * cam.scale);
      ctx.save();
      ctx.beginPath();
      ctx.arc(sx, sy, radPx, 0, Math.PI * 2);
      ctx.fillStyle = it.kind === "missed_checkin"
        ? `rgba(239, 68, 68, ${(0.18 * alpha).toFixed(3)})`
        : `rgba(250, 204, 21, ${(0.16 * alpha).toFixed(3)})`;
      ctx.fill();
      ctx.strokeStyle = it.kind === "missed_checkin"
        ? `rgba(239, 68, 68, ${(0.85 * alpha).toFixed(3)})`
        : `rgba(250, 204, 21, ${(0.85 * alpha).toFixed(3)})`;
      ctx.lineWidth = age < 15 ? 2.4 : 1.3;
      ctx.setLineDash([5, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
      if (it.t != null && age < 12) {
        ctx.beginPath();
        ctx.arc(sx, sy, radPx + (age / 12) * 32, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(168, 85, 247, ${((1 - age / 12) * 0.9).toFixed(3)})`;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      ctx.font = "600 10px 'IBM Plex Mono', monospace";
      ctx.textAlign = "center";
      ctx.strokeStyle = `rgba(8, 13, 20, ${(Math.max(0.55, alpha) * 0.92).toFixed(3)})`;
      ctx.lineWidth = 3;
      const fLbl = it.kind === "missed_checkin"
        ? "SILENT?"
        : it.kind === "battle"
          ? `BATTLE ±${Math.round(it.uncertainty_m)}m`
          : `INTEL ±${Math.round(it.uncertainty_m)}m`;
      ctx.strokeText(fLbl, sx, sy - radPx - 4);
      ctx.fillStyle = `rgba(254, 240, 138, ${Math.max(0.55, alpha).toFixed(3)})`;
      ctx.fillText(fLbl, sx, sy - radPx - 4);
      ctx.restore();
    }

    // Enemy Commander's Fog-of-War mental map (when viewing FOW-only, show believed positions/strengths)
    if (!showTruth && state.commander_picture) {
      for (const bs of state.commander_picture.sites || []) {
        if (bs.checkin === "MISSED") {
          const [sx, sy] = worldToScreen(bs.pos[0] ?? 0, bs.pos[1] ?? 0);
          ctx.save();
          ctx.setLineDash([3, 3]);
          ctx.strokeStyle = "#ef4444";
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.arc(sx, sy, 14, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
      }
      for (const bg of state.commander_picture.groups || []) {
        const [sx, sy] = worldToScreen(bg.pos[0] ?? 0, bg.pos[1] ?? 0);
        const isDark = bg.status === "NO_RESPONSE" || bg.eff <= 0;
        ctx.save();
        ctx.fillStyle = isDark ? "rgba(148, 163, 184, 0.35)" : "rgba(239, 68, 68, 0.78)";
        ctx.strokeStyle = isDark ? "#ef4444" : (bg.orderable ? "#38bdf8" : "#94a3b8");
        ctx.lineWidth = 1.4;
        if (isDark) ctx.setLineDash([2, 2]);
        ctx.beginPath();
        ctx.arc(sx, sy, 5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        if (cam.scale > 0.04) {
          ctx.fillStyle = isDark ? "#94a3b8" : "#e2e8f0";
          ctx.font = "10px 'IBM Plex Mono', monospace";
          const tag = isDark ? `G${bg.gid}(DARK?)` : `G${bg.gid}(~${bg.eff}) ${bg.radio}`;
          ctx.fillText(tag, sx, sy - 8);
        }
        ctx.restore();
      }
    }

    // Recent proposal maneuver arrows
    for (const pr of (state.proposals || []).slice(-6)) {
      const act = pr.action;
      if (!act || act.kind === "noop") continue;
      const gid = act.group_id ?? act.from_group;
      const tgt = actionTargetPos(act);
      const srcG = gid != null ? gMap.get(gid) : undefined;
      if (srcG && tgt && tgt.length >= 2) {
        const [ax, ay] = worldToScreen(srcG.pos[0] ?? 0, srcG.pos[1] ?? 0);
        const [bx, by] = worldToScreen(tgt[0] ?? 0, tgt[1] ?? 0);
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(bx, by);
        ctx.strokeStyle = pr.guardrail_ok ? "#38bdf8" : "#ef4444";
        ctx.lineWidth = 1.6;
        ctx.stroke();
      }
    }
  }

  // Hover/focus proposal map preview overlay (always visible over any layer)
  if (hoveredProposalId && state.proposals && gMap) {
    const hpr = state.proposals.find((p) => p.proposal_id === hoveredProposalId);
    if (hpr && hpr.action && hpr.action.kind !== "noop") {
      const act = hpr.action;
      const gid = act.group_id ?? act.from_group;
      const srcG = gid != null ? gMap.get(gid) : undefined;
      const dstG = act.to_group != null ? gMap.get(act.to_group) : undefined;
      const fromPt = act.from_pos || (srcG ? srcG.pos : null);
      const tgtPt = actionTargetPos(act);
      const col = hpr.guardrail_ok ? "#facc15" : "#ef4444";
      ctx.save();
      if (fromPt && fromPt.length >= 2) {
        const [fx, fy] = worldToScreen(fromPt[0] ?? 0, fromPt[1] ?? 0);
        ctx.strokeStyle = col;
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.arc(fx, fy, 11, 0, Math.PI * 2);
        ctx.stroke();
      }
      if (dstG && fromPt && fromPt.length >= 2) {
        const [fx, fy] = worldToScreen(fromPt[0] ?? 0, fromPt[1] ?? 0);
        const [dx, dy] = worldToScreen(dstG.pos[0] ?? 0, dstG.pos[1] ?? 0);
        ctx.strokeStyle = "#a855f7";
        ctx.lineWidth = 2.2;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(fx, fy);
        ctx.lineTo(dx, dy);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.arc(dx, dy, 11, 0, Math.PI * 2);
        ctx.stroke();
      }
      if (tgtPt && tgtPt.length >= 2) {
        const [tx, ty] = worldToScreen(tgtPt[0] ?? 0, tgtPt[1] ?? 0);
        const radM = Number(act.radius) || 150;
        const radPx = Math.max(10, radM * cam.scale);
        ctx.fillStyle = hpr.guardrail_ok ? "rgba(250, 204, 21, 0.14)" : "rgba(239, 68, 68, 0.14)";
        ctx.strokeStyle = col;
        ctx.lineWidth = 2;
        ctx.setLineDash([6, 4]);
        ctx.beginPath();
        ctx.arc(tx, ty, radPx, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        if (fromPt && fromPt.length >= 2) {
          const [fx, fy] = worldToScreen(fromPt[0] ?? 0, fromPt[1] ?? 0);
          ctx.beginPath();
          ctx.moveTo(fx, fy);
          ctx.lineTo(tx, ty);
          ctx.stroke();
        }
        ctx.setLineDash([]);
        ctx.fillStyle = col;
        ctx.font = "600 11px 'IBM Plex Mono', monospace";
        ctx.textAlign = "center";
        ctx.fillText(act.kind, tx, ty - radPx - 6);
      }
      ctx.restore();
    }
  }

  // Ground Truth Entities
  if (showTruth) {
    // Player Movement Trails
    if (trailSetting !== "0") {
      const trailMap = replayMode ? replayTrails : liveTrails;
      const winS = trailSetting === "full" ? 1e9 : Number(trailSetting);
      const minT = nowMT - winS;
      const playerByUid = new Map<string, PlayerSnapshot>();
      for (const p of state.players || []) playerByUid.set(p.uid || p.name, p);
      ctx.save();
      ctx.lineWidth = 1.8 + (isLightMap ? 0.5 : 0);
      for (const [uid, samps] of trailMap.entries()) {
        if (samps.length === 0) continue;
        const isFoll = followUid === uid;
        let prev: TrailSample | null = null;
        for (const s of samps) {
          if (s[0] > nowMT) break;
          if (s[0] < minT) { prev = s; continue; }
          if (prev && prev[0] >= minT - 25) {
            const jump = Math.hypot(s[1] - prev[1], s[2] - prev[2]);
            const dt = s[0] - prev[0];
            const respawn = (prev[5] === 0 && s[5] === 1) || (jump > 1200 && dt < 30 && prev[3] === 0 && s[3] === 0);
            if (!respawn && dt < 120) {
              const [ax, ay] = worldToScreen(prev[1], prev[2]);
              const [bx, by] = worldToScreen(s[1], s[2]);
              const fade = trailSetting === "full"
                ? (isLightMap ? 0.78 : 0.55)
                : Math.max(isLightMap ? 0.28 : 0.14, 1 - (nowMT - s[0]) / winS);
              const tRgb = G.teamStyle(s[4]).trail;
              ctx.strokeStyle = s[3]
                ? `rgba(${isLightMap ? "2, 132, 199" : "56, 189, 248"}, ${(isFoll ? 0.96 : 0.84) * fade})`
                : `rgba(${tRgb}, ${(isFoll ? 0.96 : isLightMap ? 0.88 : 0.68) * fade})`;
              ctx.setLineDash(s[3] ? [5, 4] : []);
              ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
            }
          }
          prev = s;
        }
        const curP = playerByUid.get(uid);
        if (curP && !curP.spectator && prev && prev[0] <= nowMT && nowMT - prev[0] < 45) {
          const cx = curP.pos[0] ?? 0;
          const cy = curP.pos[1] ?? 0;
          if ((cx !== 0 || cy !== 0) && Math.hypot(cx - prev[1], cy - prev[2]) < 1200) {
            const [ax, ay] = worldToScreen(prev[1], prev[2]);
            const [bx, by] = worldToScreen(cx, cy);
            const tRgb = G.teamStyle(curP.team || prev[4]).trail;
            const inVeh = Boolean(curP.vehicle);
            ctx.strokeStyle = inVeh
              ? (isLightMap ? "rgba(2, 132, 199, 0.92)" : "rgba(56, 189, 248, 0.85)")
              : `rgba(${tRgb}, ${isLightMap ? 0.92 : 0.82})`;
            ctx.setLineDash(inVeh ? [5, 4] : []);
            ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
          }
        }
      }
      ctx.setLineDash([]);
      ctx.restore();
    }

    // FOBs & Rally Points
    for (const f of state.fobs || []) {
      const [sx, sy] = worldToScreen(f[0] ?? 0, f[1] ?? 0);
      ctx.fillStyle = "#38bdf8";
      ctx.fillRect(sx - 5, sy - 5, 10, 10);
      if (f[2]) {
        ctx.font = "600 10px 'IBM Plex Mono', monospace";
        ctx.textAlign = "center";
        ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
        ctx.lineWidth = 3;
        ctx.strokeText(String(f[2]), sx, sy - 8);
        ctx.fillStyle = "#7dd3fc";
        ctx.fillText(String(f[2]), sx, sy - 8);
      }
    }
    for (const rp of state.rally_points || []) {
      const [sx, sy] = worldToScreen(rp[1] ?? 0, rp[2] ?? 0);
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(sx, sy, 6, 0, Math.PI * 2);
      ctx.stroke();
    }

    // Pre-group mounted players so shared friendly AI vehicles don't draw duplicate overlapping silhouettes
    const normPlayers: MountedPlayerEntry[] = (state.players || []).map((p) => ({
      uid: p.uid || p.name,
      name: p.name,
      isMedic: (p.medic_class || 0) > 0,
      x: p.pos[0] ?? 0,
      y: p.pos[1] ?? 0,
      dir: p.direction,
      tdir: p.turret_dir,
      a: p.alive,
      u: p.unconscious,
      ca: p.cardiac_arrest,
      bl: p.bleeding || 0,
      sp: p.suppression || 0,
      vh: p.vehicle || "",
      vid: p.veh_id || "",
      vd: p.veh_dmg || 0,
      vf: p.veh_fuel ?? 1,
      tm: p.team || "MAIN",
    }));
    const { dismounted, vehicles } = G.groupMountedPlayers(normPlayers);
    const playerVehById = new Map<string, MountedVehicleGroup>();
    for (const vg of vehicles) {
      if (vg.vehId) playerVehById.set(vg.vehId, vg);
    }

    // AI Groups: OPFOR, Friendly BLUFOR AI & Civilian (Smart LOD: vehicle silhouettes, NATO icons, zoomed soldiers + tethers)
    const showEnemyUnits = cam.scale >= 0.14;
    for (const g of state.groups || []) {
      const wx = g.pos[0] ?? 0;
      const wy = g.pos[1] ?? 0;
      const [sx, sy] = worldToScreen(wx, wy);
      const isCiv = g.side === "CIV";
      const isFriendly = g.side === "WEST";
      const vCls = g.veh_cls || g.veh || "";
      const vKind = (!isCiv && vCls) ? G.classifyVehicle(vCls, modpack) : "";
      const split = vKind ? G.splitMountedSquadUnits(g.units, wx, wy, g.dir, vKind) : null;
      let skipVehicleDraw = false;
      if (isFriendly && g.veh_id) {
        const sharedVeh = playerVehById.get(g.veh_id);
        if (sharedVeh) {
          const mountedCnt = split ? split.mounted.length : (g.count || g.eff || 0);
          sharedVeh.aiCrew = (sharedVeh.aiCrew || 0) + mountedCnt;
          if (sharedVeh.tdir == null && g.tdir != null) sharedVeh.tdir = g.tdir;
          if (!split || split.dismounted.length === 0) continue;
          skipVehicleDraw = true;
        }
      }
      const col = isFriendly ? "#3b82f6" : (ROLE_COLORS[g.role] || "#ef4444");
      const inCombat = g.behaviour === "COMBAT" || g.tactic === "COMBAT";

      // Sighting line when enemy group actively has engine knowsAbout contact
      if (showFow && g.k_pos && g.k_pos.length >= 2 && !isCiv && !isFriendly) {
        const [kx, ky] = worldToScreen(g.k_pos[0] ?? 0, g.k_pos[1] ?? 0);
        ctx.save();
        ctx.strokeStyle = "rgba(250, 204, 21, 0.55)";
        ctx.lineWidth = 1.2;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(kx, ky); ctx.stroke();
        ctx.restore();
      }

      const drawGroupLabel = (txt: string, lx: number, ly: number): void => {
        if (isCiv || cam.scale <= 0.04) return;
        ctx.font = "600 10px 'IBM Plex Mono', monospace";
        ctx.textAlign = "center";
        ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
        ctx.lineWidth = 3;
        ctx.strokeText(txt, lx, ly - 9);
        ctx.fillStyle = isFriendly ? "#bfdbfe" : "#f1f5f9";
        ctx.fillText(txt, lx, ly - 9);
      };

      const isSplit = Boolean(split && split.mounted.length > 0 && split.dismounted.length > 0);
      if (vKind && isSplit && split) {
        const [vsx, vsy] = worldToScreen(split.vehX, split.vehY);
        const disLdr = split.dismounted.find((u) => u[4] === "L" || u[4] === "LV");
        let disWx = 0;
        let disWy = 0;
        if (disLdr) {
          disWx = disLdr[0];
          disWy = disLdr[1];
        } else {
          for (const du of split.dismounted) {
            disWx += du[0];
            disWy += du[1];
          }
          disWx /= split.dismounted.length;
          disWy /= split.dismounted.length;
        }
        const [dsx, dsy] = worldToScreen(disWx, disWy);
        const sepPx = Math.hypot(dsx - vsx, dsy - vsy);
        const vTag = ` ${G.shortVehicleLabel(vCls, vKind, state.class_names)}`;
        const radioTag = isFriendly ? "" : ` ${g.radio}`;

        if (showEnemyUnits) {
          const [disLblX, disLblY] = G.drawSquadUnits(ctx, split.dismounted, dsx, dsy, col, g.side, worldToScreen, cam.scale, {
            presenterMode: false,
            isLightMap,
            tetherTo: !skipVehicleDraw && sepPx > 8 ? [vsx, vsy] : null,
          });
          if (!skipVehicleDraw) {
            G.drawVehicleIcon(
              ctx,
              vKind,
              vsx,
              vsy,
              split.vehDir ?? g.dir ?? 0,
              8.2,
              isFriendly ? "#2563eb" : col,
              inCombat ? "#fde047" : (isFriendly ? "#38bdf8" : "#0b111b"),
              g.tdir,
              { isLightMap },
            );
            if (sepPx >= 26) {
              drawGroupLabel(`G${g.gid}(${split.mounted.length})${vTag}`, vsx, vsy);
              drawGroupLabel(`G${g.gid}(${split.dismounted.length})${radioTag}`, disLblX, disLblY);
            } else {
              drawGroupLabel(`G${g.gid}(${g.eff})${radioTag}${vTag}`, vsx, vsy);
            }
          } else {
            drawGroupLabel(`G${g.gid}(${split.dismounted.length})${radioTag}`, disLblX, disLblY);
          }
        } else {
          if (!skipVehicleDraw && sepPx > 10) {
            ctx.save();
            ctx.setLineDash([4, 3]);
            ctx.strokeStyle = isLightMap ? "rgba(15, 23, 34, 0.55)" : "rgba(248, 250, 252, 0.35)";
            ctx.lineWidth = 1.4;
            ctx.beginPath();
            ctx.moveTo(vsx, vsy);
            ctx.lineTo(dsx, dsy);
            ctx.stroke();
            ctx.restore();
          }
          if (skipVehicleDraw || sepPx > 10) {
            const disDir = disLdr?.[2] ?? split.dismounted[0]?.[2] ?? g.dir;
            if (isFriendly) G.drawFriendlyBox(ctx, dsx, dsy, 5.8, col, inCombat, disDir, isLightMap);
            else G.drawEnemyDiamond(ctx, dsx, dsy, 5.8, col, inCombat, disDir, isLightMap);
          }
          if (!skipVehicleDraw) {
            G.drawVehicleIcon(
              ctx,
              vKind,
              vsx,
              vsy,
              split.vehDir ?? g.dir ?? 0,
              8.2,
              isFriendly ? "#2563eb" : col,
              inCombat ? "#fde047" : (isFriendly ? "#38bdf8" : "#0b111b"),
              g.tdir,
              { isLightMap },
            );
            if (sepPx >= 26) {
              drawGroupLabel(`G${g.gid}(${split.mounted.length})${vTag}`, vsx, vsy);
              drawGroupLabel(`G${g.gid}(${split.dismounted.length})${radioTag}`, dsx, dsy);
            } else {
              drawGroupLabel(`G${g.gid}(${g.eff})${radioTag}${vTag}`, vsx, vsy);
            }
          } else {
            drawGroupLabel(`G${g.gid}(${split.dismounted.length})${radioTag}`, dsx, dsy);
          }
        }
      } else {
        let lblX = sx;
        let lblY = sy;
        if (vKind) {
          const [vsx, vsy] = split ? worldToScreen(split.vehX, split.vehY) : [sx, sy];
          lblX = vsx;
          lblY = vsy;
          G.drawVehicleIcon(
            ctx,
            vKind,
            vsx,
            vsy,
            split?.vehDir ?? g.dir ?? 0,
            8.2,
            isFriendly ? "#2563eb" : col,
            inCombat ? "#fde047" : (isFriendly ? "#38bdf8" : "#0b111b"),
            g.tdir,
            { isLightMap },
          );
        } else if (!isCiv && showEnemyUnits && Array.isArray(g.units) && g.units.length > 0) {
          [lblX, lblY] = G.drawSquadUnits(ctx, g.units, sx, sy, col, g.side, worldToScreen, cam.scale, {
            presenterMode: false,
            isLightMap,
          });
        } else if (isCiv && vCls) {
          const civKind = G.classifyVehicle(vCls, modpack) || "VEH";
          G.drawVehicleIcon(ctx, civKind, sx, sy, g.dir ?? 0, 5.8, "#9333ea", "#e9d5ff", null, {
            isLightMap,
            showHullWedge: false,
          });
        } else if (isCiv) {
          ctx.fillStyle = col;
          ctx.beginPath();
          ctx.arc(sx, sy, 3.5, 0, Math.PI * 2);
          ctx.fill();
        } else if (isFriendly) {
          G.drawFriendlyBox(ctx, sx, sy, 5.8, col, inCombat, g.dir, isLightMap);
        } else {
          G.drawEnemyDiamond(ctx, sx, sy, 5.8, col, inCombat, g.dir, isLightMap);
        }

        const vTag = vKind ? ` ${G.shortVehicleLabel(vCls, vKind, state.class_names)}` : "";
        const gLbl = isFriendly ? `G${g.gid}(${g.eff})${vTag}` : `G${g.gid}(${g.eff}) ${g.radio}${vTag}`;
        drawGroupLabel(gLbl, lblX, lblY);
      }
    }

    // Recent special ordnance FX (smokes, flares, rockets, grenades, mortars)
    for (const ord of state.ordnance || []) {
      G.drawOrdnanceFx(ctx, ord, Math.max(0, nowMT - Number(ord.t || 0)), worldToScreen, cam.scale);
    }

    // Animated gunfire pulses
    for (const sh of state.recent_shots || []) {
      if (!sh.pos || sh.pos.length < 2) continue;
      const age = nowMT - Number(sh.t || 0);
      if (age < 0 || age > 4.0) continue;
      const frac = age / 4.0;
      const [sx, sy] = worldToScreen(sh.pos[0] ?? 0, sh.pos[1] ?? 0);
      const maxR = sh.heavy ? 28 : sh.sup ? 11 : 18;
      ctx.save();
      ctx.beginPath();
      ctx.arc(sx, sy, 3 + frac * maxR, 0, Math.PI * 2);
      if (sh.sup) {
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = `rgba(56, 189, 248, ${((1 - frac) * 0.65).toFixed(3)})`;
      } else if (sh.heavy) {
        ctx.strokeStyle = `rgba(249, 115, 22, ${((1 - frac) * 0.95).toFixed(3)})`;
        ctx.lineWidth = 2.4;
      } else {
        ctx.strokeStyle = `rgba(250, 204, 21, ${((1 - frac) * 0.85).toFixed(3)})`;
        ctx.lineWidth = 1.6;
      }
      ctx.stroke();
      ctx.restore();
    }

    // Blast shockwaves
    for (const bl of state.recent_blasts || []) {
      if (!bl.pos || bl.pos.length < 2) continue;
      const age = nowMT - Number(bl.t || 0);
      if (age < 0 || age > 18.0) continue;
      const frac = age / 18.0;
      const [sx, sy] = worldToScreen(bl.pos[0] ?? 0, bl.pos[1] ?? 0);
      ctx.save();
      ctx.beginPath();
      ctx.arc(sx, sy, 8 + frac * 38, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(249, 115, 22, ${((1 - frac) * 0.95).toFixed(3)})`;
      ctx.fillStyle = `rgba(249, 115, 22, ${((1 - frac) * 0.2).toFixed(3)})`;
      ctx.lineWidth = 2.6;
      ctx.fill();
      ctx.stroke();
      const bLbl = `BLAST ${G.formatClassName(bl.cls, state.class_names)}`.trim();
      ctx.font = "bold 11px 'IBM Plex Mono', monospace";
      ctx.textAlign = "center";
      ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
      ctx.lineWidth = 3.2;
      ctx.strokeText(bLbl, sx, sy - 14);
      ctx.fillStyle = "#fdba74";
      ctx.fillText(bLbl, sx, sy - 14);
      ctx.restore();
    }

    // ACE unconscious pulses
    for (const uc of state.recent_uncon || []) {
      if (!uc.pos || uc.pos.length < 2) continue;
      const age = nowMT - Number(uc.t || 0);
      if (age < 0 || age > 24.0) continue;
      const frac = Math.min(1, age / 24.0);
      const [sx, sy] = worldToScreen(uc.pos[0] ?? 0, uc.pos[1] ?? 0);
      ctx.save();
      ctx.strokeStyle = `rgba(249, 115, 22, ${(1 - frac * 0.7).toFixed(3)})`;
      ctx.lineWidth = 2.4;
      ctx.beginPath();
      ctx.arc(sx, sy, 9 + (age < 4 ? age * 5 : 0), 0, Math.PI * 2);
      ctx.stroke();
      const uLbl = `+ ${uc.name || "Player"}`;
      ctx.font = "bold 11px 'IBM Plex Sans', sans-serif";
      ctx.textAlign = "center";
      ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
      ctx.lineWidth = 3.2;
      ctx.strokeText(uLbl, sx, sy - 13);
      ctx.fillStyle = "#fed7aa";
      ctx.fillText(uLbl, sx, sy - 13);
      ctx.restore();
    }

    // Recent kill-lines with weapon/range badges and category colors
    for (const kl of state.recent_kills || []) {
      const age = Math.max(0, nowMT - Number(kl.t || 0));
      if (age > 70 || !kl.pos || kl.pos.length < 2) continue;
      const fresh = age < 8;
      const alpha = fresh ? 1 : Math.max(0.22, 1 - age / 70);
      const [vx, vy] = worldToScreen(kl.pos[0] ?? 0, kl.pos[1] ?? 0);
      const isFf = Boolean(kl.player && kl.k_player && kl.k_side === "WEST");
      const isBluKia = Boolean(kl.player && !isFf);
      const isBluAiKia = Boolean(!kl.player && !kl.civ && kl.side === "WEST");
      const isCivKia = Boolean(kl.civ || kl.side === "CIV");
      ctx.save();
      if (kl.k_pos && kl.k_pos.length >= 2 && age < 22) {
        const [kx, ky] = worldToScreen(kl.k_pos[0] ?? 0, kl.k_pos[1] ?? 0);
        ctx.strokeStyle = isFf
          ? `rgba(250, 204, 21, ${alpha.toFixed(3)})`
          : `rgba(248, 113, 113, ${(alpha * 0.9).toFixed(3)})`;
        ctx.lineWidth = fresh ? 2.4 : 1.5;
        ctx.setLineDash(fresh ? [] : [5, 4]);
        ctx.beginPath(); ctx.moveTo(kx, ky); ctx.lineTo(vx, vy); ctx.stroke();
        ctx.setLineDash([]);
        if (fresh) {
          const distM = Math.round(Math.hypot((kl.pos[0] ?? 0) - (kl.k_pos[0] ?? 0), (kl.pos[1] ?? 0) - (kl.k_pos[1] ?? 0)));
          const wepTok = kl.wep ? G.formatWeaponName(kl.wep, state.class_names, true) : "";
          const kTxt = `${wepTok}${Number.isFinite(distM) && distM > 0 ? ` ${distM}m` : ""}`.trim();
          if (kTxt) {
            const mx = (kx + vx) / 2;
            const my = (ky + vy) / 2 - 6;
            ctx.font = "600 10px 'IBM Plex Mono', monospace";
            ctx.textAlign = "center";
            ctx.strokeStyle = "rgba(8, 13, 20, 0.9)";
            ctx.lineWidth = 3;
            ctx.strokeText(kTxt, mx, my);
            ctx.fillStyle = "#fde68a";
            ctx.fillText(kTxt, mx, my);
          }
        }
      }
      const sz = fresh ? 7 : 4.5;
      ctx.strokeStyle = (isBluKia || isFf)
        ? `rgba(239, 68, 68, ${alpha.toFixed(3)})`
        : isBluAiKia
          ? `rgba(96, 165, 250, ${(alpha * 0.9).toFixed(3)})`
          : isCivKia
            ? `rgba(192, 132, 252, ${alpha.toFixed(3)})`
            : `rgba(248, 113, 113, ${(alpha * 0.85).toFixed(3)})`;
      ctx.lineWidth = fresh ? 2.6 : 1.7;
      ctx.beginPath();
      ctx.moveTo(vx - sz, vy - sz); ctx.lineTo(vx + sz, vy + sz);
      ctx.moveTo(vx + sz, vy - sz); ctx.lineTo(vx - sz, vy + sz);
      ctx.stroke();
      if (fresh && (isBluKia || isFf || isCivKia)) {
        const vicName = kl.name || (isCivKia ? "Civilian" : "Player");
        ctx.font = "bold 11px 'IBM Plex Sans', sans-serif";
        ctx.textAlign = "center";
        ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
        ctx.lineWidth = 3.2;
        ctx.strokeText(`KIA ${vicName}`, vx, vy - 11);
        ctx.fillStyle = "#fecaca";
        ctx.fillText(`KIA ${vicName}`, vx, vy - 11);
      }
      ctx.restore();
    }

    // WEST Players (Mounted Crew Collapse + Vehicle Silhouettes + Fireteams + Facing Wedges + Suppression)
    const animNow = performance.now();

    for (const vg of vehicles) {
      const [sx, sy] = worldToScreen(vg.x, vg.y);
      const vKind = G.classifyVehicle(vg.vehCls, modpack);
      const isFoll = vg.crew.some((c) => c.uid === followUid);
      const anyKia = vg.crew.some((c) => !c.a || c.ca);
      const anyUncon = vg.crew.some((c) => c.u);
      const anyBleed = vg.crew.some((c) => c.bl > 0.01);
      const haloCol = anyKia ? "#ef4444" : anyUncon ? "#f97316" : anyBleed ? "#facc15" : "#38bdf8";
      const vSize = 9.8;

      ctx.save();
      G.drawVehicleIcon(ctx, vKind, sx, sy, vg.dir || 0, vSize, "#2563eb", haloCol, vg.tdir, { isLightMap });
      if (isFoll) {
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.5;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.arc(sx, sy, vSize + 7, 0, Math.PI * 2); ctx.stroke();
        ctx.setLineDash([]);
      }
      const aiTxt = vg.aiCrew ? `+${vg.aiCrew} AI` : "";
      const lbl = `${G.shortVehicleLabel(vg.vehCls, vKind, state.class_names)} [${vg.crew.length}${aiTxt}]`;
      ctx.font = "700 11px 'IBM Plex Sans', sans-serif";
      const tw = ctx.measureText(lbl).width;
      const by = sy - vSize - 22;
      ctx.fillStyle = "rgba(8, 13, 20, 0.85)";
      ctx.fillRect(sx - tw / 2 - 5, by, tw + 10, 16);
      ctx.strokeStyle = haloCol;
      ctx.lineWidth = 1;
      ctx.strokeRect(sx - tw / 2 - 5, by, tw + 10, 16);
      ctx.fillStyle = "#e0f2fe";
      ctx.textAlign = "center";
      ctx.fillText(lbl, sx, by + 12);

      if (cam.scale > 0.14 || isFoll) {
        const names = vg.crew.slice(0, 4).map((c) => c.name.split(" ")[0]).join(", ") + (vg.crew.length > 4 ? ` +${vg.crew.length - 4}` : "");
        ctx.font = "10px 'IBM Plex Sans', sans-serif";
        const ntw = ctx.measureText(names).width;
        ctx.fillStyle = "rgba(8, 13, 20, 0.78)";
        ctx.fillRect(sx - ntw / 2 - 4, sy + vSize + 4, ntw + 8, 14);
        ctx.fillStyle = "#bae6fd";
        ctx.fillText(names, sx, sy + vSize + 14);
      }
      ctx.restore();
    }

    for (const s of dismounted) {
      const [sx, sy] = worldToScreen(s.x, s.y);
      const isFoll = followUid === s.uid;
      const rad = 5.2;
      const tSt = G.teamStyle(s.tm);
      ctx.save();
      if (s.dir != null && s.a && !s.u) {
        const wRgb = isLightMap ? tSt.trailLight : tSt.trail;
        G.drawFacingWedge(ctx, sx, sy, s.dir, 22, `rgba(${wRgb}, ${isLightMap ? 0.30 : 0.26})`);
      }
      if (s.a && s.sp >= 0.35) {
        G.drawSuppressionHalo(ctx, sx, sy, rad, s.sp, animNow);
      }
      ctx.fillStyle = "#3b82f6";
      ctx.beginPath(); ctx.arc(sx, sy, rad, 0, Math.PI * 2); ctx.fill();
      ctx.lineWidth = isFoll ? 3 : 2.2;
      if (!s.a || s.ca) ctx.strokeStyle = "#ef4444";
      else if (s.u) ctx.strokeStyle = "#f97316";
      else if (s.bl > 0.01) ctx.strokeStyle = "#facc15";
      else ctx.strokeStyle = "#22c55e";
      ctx.beginPath(); ctx.arc(sx, sy, rad + 3.0, 0, Math.PI * 2); ctx.stroke();
      if (s.dir != null && s.a && !s.u) {
        G.drawHeadingPip(ctx, sx, sy, s.dir, rad + 3.0, 3.4, tSt.pip);
      }

      if (isFoll) {
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.5;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.arc(sx, sy, rad + 8, 0, Math.PI * 2); ctx.stroke();
        ctx.setLineDash([]);
      }

      const lbl = `${s.isMedic ? "[+] " : ""}${s.name}`;
      ctx.font = "600 11px 'IBM Plex Sans', sans-serif";
      const tw = ctx.measureText(lbl).width;
      const hasPip = Boolean(tSt.label);
      const pw = tw + (hasPip ? 16 : 8);
      const bx = sx - pw / 2;
      const by = sy - rad - 22;
      ctx.fillStyle = "rgba(8, 13, 20, 0.82)";
      ctx.fillRect(bx, by, pw, 15);
      if (hasPip) {
        ctx.fillStyle = tSt.pip;
        ctx.fillRect(bx + 3, by + 3, 5, 9);
      }
      ctx.fillStyle = !s.a ? "#fca5a5" : s.u ? "#fdba74" : "#dbeafe";
      ctx.textAlign = "left";
      ctx.fillText(lbl, bx + (hasPip ? 11 : 4), by + 11.5);
      ctx.restore();
    }
  }

  if (ruler) G.drawRulerAndLosProfile(ctx, canvas, ruler, worldToScreen, atlas);
  G.drawScaleBar(ctx, canvas, cam.scale);
}

function makeThumbSvg(up: boolean): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", "12");
  svg.setAttribute("height", "12");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", up ? "M3 10l5-5 5 5" : "M3 6l5 5 5-5");
  svg.appendChild(path);
  return svg;
}

function renderHealth(): void {
  if (!state) return;
  const h = state.health || {};
  const badge = h.status_badge || "DISCONNECTED";
  const hp = byId("healthPill");
  if (badge === "CONNECTED") {
    hp.classList.add("hidden");
  } else {
    hp.classList.remove("hidden");
    hp.className = "pill " + (badge === "GEMINI_ERROR" ? "warn" : "bad");
    hp.textContent = badge === "GEMINI_ERROR" ? "API error" : badge === "UNCONFIGURED" ? "No API key" : "Disconnected";
  }

  const llm = h.llm || {};
  const mVal = `${llm.model || "gemini-helium"}|${llm.thinking || "high"}`;
  const sel = byId<HTMLSelectElement>("modelSel");
  if ([...sel.options].some((o) => o.value === mVal)) sel.value = mVal;

  // Telemetry Footer
  const fmtTok = (n: number): string => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`);
  const tokIn = llm.input_tokens ?? 0;
  const tokOut = (llm.output_tokens ?? 0) + (llm.thought_tokens ?? 0);
  const tokPart = tokIn > 0 || tokOut > 0 ? ` · ${fmtTok(tokIn)}/${fmtTok(tokOut)} tok` : "";
  const costPart = llm.calls ? ` · ${llm.calls} calls (${llm.latency_p50_ms ?? 0}ms)${tokPart} · $${(llm.est_cost_usd ?? 0).toFixed(4)}` : "";
  byId("telemetryBar").textContent =
    `FPS ${(h.fps ?? 0).toFixed(1)} · AI ${h.ai ?? 0}${costPart}`;
}

function renderUI(): void {
  if (!state) return;
  if (state.world && state.world.toLowerCase() !== loadedWorld.toLowerCase()) {
    void loadAtlasForWorld(state.world);
  }
  if (!replayMode) {
    syncTrailsFromLiveState(state);
  }
  syncFollowCamera();
  notifyPendingProposals(state);
  const fsmLabel = String(state.fsm_state || "STAGING").toLowerCase().replace(/_/g, " ");
  byId("statusLine").textContent =
    `${state.world || "Altis"} · ${fmtTime(state.mission_time)} · ${fsmLabel.charAt(0).toUpperCase() + fsmLabel.slice(1)}`;
  byId("yieldPill").classList.toggle("hidden", !state.zeus_yield);

  document.querySelectorAll<HTMLElement>("[data-mode]").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === state?.mode);
  });

  renderHealth();

  const ev = state.eval || {};
  const totalP = ev.total_proposals || 0;
  byId("evalSummary").textContent = totalP > 0
    ? `${totalP} proposals · ${Math.round((ev.agreement_rate || 0) * 100)}% agree`
    : "0 proposals";

  // ACE Strip (click any player chip to follow/unfollow on map)
  const strip = byId("aceStrip");
  strip.textContent = "";
  const ace = state.ace_summary || {};
  if (ace.band === "CRITICAL_CASUALTIES" || ace.band === "STRAINED") {
    const sumChip = document.createElement("span");
    sumChip.className = "ace-chip " + (ace.band === "CRITICAL_CASUALTIES" ? "crit" : "bleed");
    sumChip.textContent = ace.band === "CRITICAL_CASUALTIES" ? "Squad critical" : "Squad strained";
    strip.appendChild(sumChip);
  }

  for (const p of state.players || []) {
    const uid = p.uid || p.name;
    const chip = document.createElement("button");
    chip.type = "button";
    let cls = "ok";
    let st = "";
    if (!p.alive) { cls = "spec"; st = "KIA"; }
    else if (p.cardiac_arrest) { cls = "crit"; st = "Cardiac"; }
    else if (p.unconscious) { cls = "crit"; st = "Uncon"; }
    else if ((p.bleeding ?? 0) > 0.01) { cls = "bleed"; st = `Bleed ${p.blood_volume.toFixed(1)}L`; }
    else if (p.limping) { cls = "bleed"; st = "Limp"; }
    chip.className = `ace-chip clickable ${cls}${followUid === uid ? " following" : ""}`;
    chip.dataset.uid = uid;
    chip.title = `Click to follow ${p.name} on map`;
    chip.textContent = `${p.medic_class > 0 ? "[+] " : ""}${p.name}${st ? `: ${st}` : ""}`;
    chip.addEventListener("click", () => {
      followUid = followUid === uid ? null : uid;
      syncFollowPill();
      if (followUid && p.pos && p.pos.length >= 2) {
        flyTo(p.pos[0] ?? cam.x, p.pos[1] ?? cam.y, Math.max(cam.scale, 0.22));
      } else {
        draw();
      }
    });
    strip.appendChild(chip);
  }
  const spectators = state.spectators || [];
  if (spectators.length > 0) {
    const sp = document.createElement("span");
    sp.className = "ace-chip spec";
    sp.textContent = `Spectating (${spectators.length}): ${spectators.join(", ")}`;
    strip.appendChild(sp);
  }
  syncFollowPill();

  // Feed Rows
  const feed = byId("feedList");
  feed.textContent = "";
  const props = [...(state.proposals || [])].reverse();
  if (props.length === 0) {
    const empty = document.createElement("div");
    empty.className = "muted";
    empty.style.padding = "14px 2px";
    empty.textContent = "No proposals yet.";
    feed.appendChild(empty);
  }
  for (const pr of props) {
    const card = document.createElement("div");
    const isNoop = Boolean(pr.action && pr.action.kind === "noop");
    const isPending = pr.status === "pending" && pr.guardrail_ok;
    card.className = `card ${pr.hat === "B" ? "hat-b" : ""} ${isPending ? "pending" : ""} ${!pr.guardrail_ok ? "rejected" : ""} ${isNoop ? "noop" : ""} ${hoveredProposalId === pr.proposal_id ? "previewing" : ""}`;
    if (!isNoop) {
      const setPreview = (): void => {
        if (hoveredProposalId !== pr.proposal_id) {
          hoveredProposalId = pr.proposal_id;
          draw();
        }
      };
      const clearPreview = (): void => {
        if (hoveredProposalId === pr.proposal_id) {
          hoveredProposalId = null;
          draw();
        }
      };
      card.addEventListener("mouseenter", setPreview);
      card.addEventListener("mouseleave", clearPreview);
      card.addEventListener("focusin", setPreview);
      card.addEventListener("focusout", clearPreview);
    }

    const top = document.createElement("div");
    const tgtPt = actionTargetPos(pr.action, true);
    top.className = `card-top mono${tgtPt && tgtPt.length >= 2 ? " clickable" : ""}`;
    if (tgtPt && tgtPt.length >= 2) {
      top.addEventListener("click", () => panTo(tgtPt));
    }
    const left = document.createElement("span");
    const prIn = pr.input_tokens ?? 0;
    const prOut = (pr.output_tokens ?? 0) + (pr.thought_tokens ?? 0);
    const prTok = prIn > 0 || prOut > 0 ? ` · ${(prIn / 1000).toFixed(1)}k/${(prOut / 1000).toFixed(1)}k tok` : "";
    left.textContent = `${fmtTime(pr.t)} · Hat ${pr.hat} · #${pr.snapshot_id} · ${pr.latency_ms}ms${prTok}`;
    const right = document.createElement("span");
    const stBadge = document.createElement("span");
    stBadge.className = `badge ${pr.guardrail_ok ? "ok" : "bad"}`;
    stBadge.textContent = pr.guardrail_ok ? pr.status.toUpperCase() : `GUARD: ${pr.guardrail_reason}`;
    right.appendChild(stBadge);
    if (pr.sqf_audit) {
      const sqfOk = pr.sqf_audit.startsWith("ok:");
      const ab = document.createElement("span");
      ab.className = `badge ${sqfOk ? "ok" : "bad"}`;
      ab.style.marginLeft = "4px";
      ab.textContent = sqfOk ? `SQF ${pr.sqf_audit.slice(3)}` : `SQF REJ: ${pr.sqf_audit.slice(4)}`;
      right.appendChild(ab);
    }
    if (pr.zeus_match && pr.zeus_match !== "CURATOR_ONLY" && !isNoop) {
      const zb = document.createElement("span");
      zb.className = `badge ${pr.zeus_match === "AGREED" ? "ok" : "warn"}`;
      zb.style.marginLeft = "4px";
      zb.textContent = pr.zeus_match;
      right.appendChild(zb);
    }
    top.appendChild(left);
    top.appendChild(right);
    card.appendChild(top);

    const rat = document.createElement("div");
    rat.className = "card-rationale";
    rat.textContent = pr.rationale || "";
    card.appendChild(rat);

    const actDiv = document.createElement("div");
    actDiv.className = "card-action mono";
    actDiv.textContent = JSON.stringify(pr.action);
    card.appendChild(actDiv);

    if ((pr.distorted_intel && pr.distorted_intel.length > 0) || pr.ground_truth_summary) {
      const det = document.createElement("details");
      det.className = "intel-box";
      const sum = document.createElement("summary");
      sum.textContent = "Enemy intel vs. ground truth";
      det.appendChild(sum);
      for (const line of pr.distorted_intel || []) {
        const d = document.createElement("div");
        d.className = "intel-line";
        d.textContent = line;
        det.appendChild(d);
      }
      if (pr.ground_truth_summary) {
        const gt = document.createElement("div");
        gt.className = "intel-line mono";
        gt.textContent = `GT: ${pr.ground_truth_summary}`;
        det.appendChild(gt);
      }
      card.appendChild(det);
    }

    if (!replayMode) {
      const foot = document.createElement("div");
      foot.className = "card-footer";
      const rateWrap = document.createElement("div");
      rateWrap.className = "rate-wrap";
      const rateOpts: readonly [number, boolean, string][] = [[1, true, "Good proposal"], [-1, false, "Bad proposal"]];
      for (const [val, isUp, lbl] of rateOpts) {
        const rb = document.createElement("button");
        rb.type = "button";
        rb.className = `rate-btn ${pr.rating === val ? "on" : ""}`;
        rb.title = lbl;
        rb.setAttribute("aria-label", lbl);
        rb.appendChild(makeThumbSvg(isUp));
        rb.onclick = () => { void postJson(`/api/proposal/${pr.proposal_id}/rate`, { rating: pr.rating === val ? 0 : val }); };
        rateWrap.appendChild(rb);
      }
      foot.appendChild(rateWrap);

      if (pr.status === "pending" && pr.guardrail_ok) {
        const decWrap = document.createElement("div");
        const okBtn = document.createElement("button");
        okBtn.type = "button";
        okBtn.className = "btn sm ok";
        okBtn.textContent = "Approve";
        okBtn.onclick = () => { void postJson(`/api/proposal/${pr.proposal_id}/decide`, { approve: true }); };
        const noBtn = document.createElement("button");
        noBtn.type = "button";
        noBtn.className = "btn sm bad";
        noBtn.style.marginLeft = "4px";
        noBtn.textContent = "Reject";
        noBtn.onclick = () => { void postJson(`/api/proposal/${pr.proposal_id}/decide`, { approve: false }); };
        decWrap.appendChild(okBtn);
        decWrap.appendChild(noBtn);
        foot.appendChild(decWrap);
      }
      card.appendChild(foot);
    }
    feed.appendChild(card);
  }

  // Live Event Log Tab
  const evLogs = [...(state.event_log || [])].reverse();
  const relays = state.pending_relays || [];
  const tabBtn = document.getElementById("tabEventsBtn");
  if (tabBtn) {
    tabBtn.textContent = relays.length > 0 ? `Events (${evLogs.length} · ${relays.length} TX)` : `Events (${evLogs.length})`;
  }
  const evList = document.getElementById("eventList");
  if (evList) {
    evList.textContent = "";
    for (const r of relays) {
      const rb = document.createElement("div");
      rb.className = "relay-banner mono";
      rb.textContent = `Radio relay: G${r.from_gid} (${r.kind}) · ${r.eta_s}s`;
      evList.appendChild(rb);
    }
    if (evLogs.length === 0 && relays.length === 0) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.style.padding = "14px 2px";
      empty.textContent = "No events yet.";
      evList.appendChild(empty);
    }
    for (const evItem of evLogs) {
      const row = document.createElement("div");
      const evPos = evItem.pos;
      row.className = `ev-row cat-${evItem.cat || "INFO"}${evPos ? " clickable" : ""}`;
      if (evPos) {
        row.title = `Click to pan map to [${evPos[0] ?? 0}, ${evPos[1] ?? 0}]`;
        row.onclick = () => panTo(evPos);
      }
      const tSpan = document.createElement("span");
      tSpan.className = "mono muted";
      tSpan.textContent = fmtTime(evItem.t);
      const cSpan = document.createElement("span");
      cSpan.className = "ev-cat mono";
      cSpan.textContent = evItem.cat || "INFO";
      const mSpan = document.createElement("span");
      mSpan.textContent = evItem.text || "";
      row.appendChild(tSpan);
      row.appendChild(cSpan);
      row.appendChild(mSpan);
      evList.appendChild(row);
    }
  }

  draw();
  ensureAnimLoop();
}

function setLayerMode(mode: LayerMode): void {
  layerMode = mode;
  document.querySelectorAll<HTMLButtonElement>("[data-layer]").forEach((b) => b.classList.toggle("active", b.dataset.layer === mode));
  draw();
  ensureAnimLoop();
}

async function postJson(url: string, body: Record<string, unknown>): Promise<void> {
  await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// Event wiring
document.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach((btn) => {
  btn.onclick = () => { void postJson("/api/mode", { mode: btn.dataset.mode }); };
});
document.querySelectorAll<HTMLButtonElement>("[data-layer]").forEach((btn) => {
  btn.onclick = () => setLayerMode((btn.dataset.layer as LayerMode) || "BOTH");
});
document.querySelectorAll<HTMLButtonElement>("[data-tab]").forEach((btn) => {
  btn.onclick = () => {
    sidebarTab = (btn.dataset.tab as SidebarTab) || "FEED";
    document.querySelectorAll<HTMLButtonElement>("[data-tab]").forEach((b) => {
      const active = b === btn;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    byId("feedList").classList.toggle("hidden", sidebarTab !== "FEED");
    byId("eventList").classList.toggle("hidden", sidebarTab !== "EVENTS");
  };
});
byId<HTMLSelectElement>("modelSel").onchange = (e) => {
  const target = e.target as HTMLSelectElement;
  const [model, thinking] = target.value.split("|");
  void postJson("/api/model", { model, thinking });
};
byId<HTMLFormElement>("noteForm").onsubmit = async (e) => {
  e.preventDefault();
  const inp = byId<HTMLInputElement>("noteInput");
  const txt = inp.value.trim();
  if (!txt) return;
  inp.value = "";
  await postJson("/api/note", { text: txt });
};
byId<HTMLButtonElement>("btnBookmark").onclick = () => {
  const lbl = prompt("Bookmark note (optional):", "Interesting moment");
  if (lbl !== null) void postJson("/api/bookmark", { label: lbl });
};
byId<HTMLButtonElement>("btnResync").onclick = () => { void postJson("/api/resync", {}); };
byId<HTMLButtonElement>("btnFitAo").onclick = fitAo;
byId<HTMLButtonElement>("btnFitAll").onclick = fitFullMap;
byId<HTMLButtonElement>("btnStopFollow").onclick = () => {
  followUid = null;
  syncFollowPill();
  draw();
};
byId<HTMLSelectElement>("trailSel").addEventListener("change", (e) => {
  trailSetting = (e.target as HTMLSelectElement).value as TrailSetting;
  draw();
});

const notifyBtn = byId<HTMLButtonElement>("btnNotify");
function syncNotifyBtn(): void {
  notifyBtn.setAttribute("aria-pressed", alertsEnabled ? "true" : "false");
  notifyBtn.classList.toggle("active", alertsEnabled);
  notifyBtn.textContent = alertsEnabled ? "Alerts on" : "Alerts";
}
alertsEnabled = localStorage.getItem("mco_curator_alerts") === "1";
syncNotifyBtn();
notifyBtn.addEventListener("click", async () => {
  alertsEnabled = !alertsEnabled;
  localStorage.setItem("mco_curator_alerts", alertsEnabled ? "1" : "0");
  syncNotifyBtn();
  if (alertsEnabled) {
    playAlertChime();
    if ("Notification" in window && Notification.permission === "default") {
      try { await Notification.requestPermission(); } catch { /* permission prompt ignored */ }
    }
  }
});

// Replay mode controls
const replayBar = byId("replayBar");
const recSel = byId<HTMLSelectElement>("recSelect");
const slider = byId<HTMLInputElement>("replaySlider");
const playBtn = byId<HTMLButtonElement>("btnReplayPlay");
const speedSel = byId<HTMLSelectElement>("replaySpeed");

function stopReplayPlayback(): void {
  replayPlaying = false;
  if (replayTimer) {
    clearTimeout(replayTimer);
    replayTimer = null;
  }
  playBtn.setAttribute("aria-pressed", "false");
  playBtn.textContent = "Play";
}

function scheduleReplayStep(): void {
  if (!replayPlaying || !replayMode) return;
  const idx = Number(slider.value);
  if (idx >= replayFrames.length - 1) {
    stopReplayPlayback();
    return;
  }
  const spd = Math.max(1, Number(speedSel.value) || 5);
  const curT = replayFrames[idx]?.mission_time || 0;
  const nxtT = replayFrames[idx + 1]?.mission_time || curT;
  const dtMs = Math.max(120, Math.min(1800, ((nxtT - curT) * 1000) / spd));
  replayTimer = setTimeout(() => {
    if (!replayPlaying || !replayMode) return;
    const nextIdx = Math.min(replayFrames.length - 1, Number(slider.value) + 1);
    slider.value = String(nextIdx);
    applyReplayIndex(nextIdx);
    scheduleReplayStep();
  }, dtMs);
}

playBtn.addEventListener("click", () => {
  if (!replayMode || replayFrames.length < 2) return;
  if (replayPlaying) {
    stopReplayPlayback();
  } else {
    if (Number(slider.value) >= replayFrames.length - 1) {
      slider.value = "0";
      applyReplayIndex(0);
    }
    replayPlaying = true;
    playBtn.setAttribute("aria-pressed", "true");
    playBtn.textContent = "Pause";
    scheduleReplayStep();
  }
});

byId<HTMLButtonElement>("btnReplayToggle").addEventListener("click", async () => {
  replayBar.classList.toggle("hidden");
  if (!replayBar.classList.contains("hidden")) {
    const r = (await (await fetch("/api/recordings")).json()) as RecordingsListResponse;
    recSel.textContent = "";
    for (const rec of r.recordings || []) {
      const opt = document.createElement("option");
      opt.value = rec.name;
      opt.textContent = `${rec.name} (${Math.round(rec.bytes / 1024)} KB)`;
      recSel.appendChild(opt);
    }
  }
});
byId<HTMLButtonElement>("btnLoadRec").addEventListener("click", async () => {
  if (!recSel.value) return;
  stopReplayPlayback();
  const data = (await (await fetch(`/api/recordings/${encodeURIComponent(recSel.value)}`)).json()) as ReplayResponse;
  replayFrames = data.frames || [];
  rebuildReplayTrails(replayFrames);
  followUid = null;
  replayMode = true;
  if (data.world) {
    await loadAtlasForWorld(data.world);
  }
  slider.max = String(Math.max(0, replayFrames.length - 1));
  slider.value = "0";
  applyReplayIndex(0);
  fitAo();
});
byId<HTMLButtonElement>("btnExitReplay").addEventListener("click", async () => {
  stopReplayPlayback();
  replayMode = false;
  followUid = null;
  replayBar.classList.add("hidden");
  state = (await (await fetch("/api/state", { cache: "no-store" })).json()) as CuratorState;
  lastStateWallMs = performance.now();
  renderUI();
  void fetchServerTrails();
});
slider.addEventListener("input", () => {
  stopReplayPlayback();
  applyReplayIndex(Number(slider.value));
});

function applyReplayIndex(idx: number): void {
  if (!replayFrames.length) {
    byId("replayLabel").textContent = "0 / 0";
    return;
  }
  const clamped = Math.max(0, Math.min(replayFrames.length - 1, idx));
  const frame = replayFrames[clamped];
  if (!frame) return;
  byId("replayLabel").textContent = `${fmtTime(frame.mission_time)} · ${clamped + 1} / ${replayFrames.length}`;
  state = frame;
  renderUI();
}

function setRulerMode(on: boolean): void {
  rulerMode = on;
  if (!on) ruler = null;
  const b = document.getElementById("btnRulerToggle");
  if (b) {
    b.setAttribute("aria-pressed", on ? "true" : "false");
    b.classList.toggle("active", on);
  }
  const mp = canvas.parentElement;
  if (mp) mp.classList.toggle("measuring", on);
  draw();
}
const rulerBtn = document.getElementById("btnRulerToggle");
if (rulerBtn) rulerBtn.addEventListener("click", () => setRulerMode(!rulerMode));

const mapStyleSel = document.getElementById("mapStyleSel") as HTMLSelectElement | null;
if (mapStyleSel) {
  mapStyleSel.addEventListener("change", (e) => {
    const target = e.target as HTMLSelectElement;
    mapStyle = target.value as MapStyle;
    draw();
  });
}

window.addEventListener("keydown", (e) => {
  const el = e.target;
  const tag = (el instanceof HTMLElement ? el.tagName : "") || "";
  const inputType = el instanceof HTMLInputElement ? el.type : "";
  const isTextInput = (
    tag === "TEXTAREA"
    || Boolean(el instanceof HTMLElement && el.isContentEditable)
    || (tag === "INPUT" && !["range", "button", "checkbox", "radio"].includes(inputType))
  );
  if (isTextInput || tag === "SELECT") return;
  if (e.ctrlKey || e.metaKey || e.altKey) return;

  const k = e.key.toLowerCase();
  if (k === "r") {
    setRulerMode(!rulerMode);
  } else if (k === "e") {
    const order: readonly LayerMode[] = ["BOTH", "TRUTH", "FOW"];
    const next = order[(order.indexOf(layerMode) + 1) % order.length];
    if (next) setLayerMode(next);
  } else if (k === "t") {
    const order: readonly TrailSetting[] = ["300", "900", "full", "0"];
    const next = order[(order.indexOf(trailSetting) + 1) % order.length];
    if (next) {
      trailSetting = next;
      byId<HTMLSelectElement>("trailSel").value = trailSetting;
      draw();
    }
  } else if (k === "c") {
    if (ruler) {
      ruler = null;
      draw();
    }
  } else if (k === "m" && mapStyleSel) {
    const enabled = [...mapStyleSel.options].filter((o) => !o.disabled).map((o) => o.value as MapStyle);
    if (enabled.length > 1) {
      const next = enabled[(enabled.indexOf(mapStyle) + 1) % enabled.length];
      if (next) {
        mapStyle = next;
        mapStyleSel.value = mapStyle;
        draw();
      }
    }
  } else if (e.key === "Escape") {
    if (rulerMode) setRulerMode(false);
    else if (followUid) { followUid = null; syncFollowPill(); draw(); }
  }
});

// Canvas interaction (Mouse + Touch/Stylus Pan, Pinch-Zoom, Double-Tap Zoom, Tactical Ruler)
const activePointers = new Map<number, PointerTrack>();
let pinch: PinchState | null = null;
let suppressUntilAllUp = false;
let downMeta: { id: number; x: number; y: number; t: number; moved: boolean } | null = null;
let lastTap: { t: number; x: number; y: number } | null = null;

function updateCursorReadout(wx: number, wy: number): void {
  const ws = worldSize();
  if (wx >= 0 && wy >= 0 && wx <= ws && wy <= ws) {
    const elevTxt = atlas ? ` · ${elevAt(wx, wy)}m ASL` : "";
    byId("cursorReadout").textContent =
      `Grid ${String(Math.floor(wx / 100)).padStart(3, "0")} ${String(Math.floor(wy / 100)).padStart(3, "0")}${elevTxt}`;
  }
}

function startPinch(): void {
  const pts = [...activePointers.values()];
  const p1 = pts[0];
  const p2 = pts[1];
  if (!p1 || !p2) return;
  const rect = canvas.getBoundingClientRect();
  const midX = ((p1.x + p2.x) / 2) - rect.left;
  const midY = ((p1.y + p2.y) / 2) - rect.top;
  const dist = Math.max(10, Math.hypot(p2.x - p1.x, p2.y - p1.y));
  const [anchorWx, anchorWy] = screenToWorld(midX, midY);
  flyAnim = null;
  dragging = false;
  if (ruler && ruler.dragging) {
    ruler = null;
    suppressUntilAllUp = true;
  }
  if (rulerMode) suppressUntilAllUp = true;
  pinch = { dist0: dist, scale0: cam.scale, anchorWx, anchorWy };
  draw();
}

canvas.addEventListener("pointerdown", (e) => {
  if (e.pointerType === "mouse" && e.button !== 0) return;
  if (document.activeElement instanceof HTMLElement && document.activeElement !== document.body) {
    document.activeElement.blur();
  }
  try { canvas.setPointerCapture(e.pointerId); } catch { /* pointer capture unsupported */ }
  activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY, type: e.pointerType });

  if (activePointers.size >= 2) {
    downMeta = null;
    startPinch();
    return;
  }

  suppressUntilAllUp = false;
  downMeta = { id: e.pointerId, x: e.clientX, y: e.clientY, t: performance.now(), moved: false };
  const rect = canvas.getBoundingClientRect();
  const [wx, wy] = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
  updateCursorReadout(wx, wy);

  if (rulerMode) {
    ruler = { a: [wx, wy], b: [wx, wy], dragging: true };
    draw();
    return;
  }
  flyAnim = null;
  dragging = true;
  dragStart = { x: e.clientX, y: e.clientY, cx: cam.x, cy: cam.y };
});

canvas.addEventListener("pointermove", (e) => {
  const tracked = activePointers.get(e.pointerId);
  if (tracked) {
    tracked.x = e.clientX;
    tracked.y = e.clientY;
  }
  if (downMeta && downMeta.id === e.pointerId && Math.hypot(e.clientX - downMeta.x, e.clientY - downMeta.y) > 10) {
    downMeta.moved = true;
  }

  if (pinch && activePointers.size >= 2) {
    const pts = [...activePointers.values()];
    const p1 = pts[0];
    const p2 = pts[1];
    if (p1 && p2) {
      const rect = canvas.getBoundingClientRect();
      const midX = ((p1.x + p2.x) / 2) - rect.left;
      const midY = ((p1.y + p2.y) / 2) - rect.top;
      const dist = Math.max(10, Math.hypot(p2.x - p1.x, p2.y - p1.y));
      cam.scale = Math.max(0.01, Math.min(MAX_CAM_SCALE, pinch.scale0 * (dist / pinch.dist0)));
      cam.x = pinch.anchorWx - (midX - canvas.width / 2) / cam.scale;
      cam.y = pinch.anchorWy + (midY - canvas.height / 2) / cam.scale;
      if (followUid) { followUid = null; syncFollowPill(); }
      draw();
      return;
    }
  }

  const rect = canvas.getBoundingClientRect();
  const [wx, wy] = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
  updateCursorReadout(wx, wy);

  if (suppressUntilAllUp) return;
  if (ruler && ruler.dragging) {
    ruler.b = [wx, wy];
    draw();
    return;
  }
  if (!dragging || !tracked) return;
  if (followUid) { followUid = null; syncFollowPill(); }
  cam.x = dragStart.cx - (e.clientX - dragStart.x) / cam.scale;
  cam.y = dragStart.cy + (e.clientY - dragStart.y) / cam.scale;
  draw();
});

function endCanvasPointer(e: PointerEvent): void {
  if (!activePointers.delete(e.pointerId)) return;

  if (activePointers.size >= 2) {
    startPinch();
    return;
  }

  if (pinch) {
    pinch = null;
    if (activePointers.size === 1 && !rulerMode) {
      const rem = [...activePointers.values()][0];
      if (rem) {
        dragging = true;
        dragStart = { x: rem.x, y: rem.y, cx: cam.x, cy: cam.y };
      }
    } else {
      dragging = false;
    }
    if (activePointers.size === 0) suppressUntilAllUp = false;
    return;
  }

  dragging = false;
  suppressUntilAllUp = false;

  const now = performance.now();
  const isQuickTouchTap = (
    e.pointerType === "touch"
    && !rulerMode
    && downMeta
    && downMeta.id === e.pointerId
    && !downMeta.moved
    && (now - downMeta.t) < 280
  );
  if (isQuickTouchTap) {
    if (lastTap && (now - lastTap.t) < 320 && Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 42) {
      lastTap = null;
      const rect = canvas.getBoundingClientRect();
      const [wx, wy] = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
      if (followUid) { followUid = null; syncFollowPill(); }
      flyTo(wx, wy, Math.min(MAX_CAM_SCALE, cam.scale * 2.0), 220);
    } else {
      lastTap = { t: now, x: e.clientX, y: e.clientY };
    }
  }
  if (downMeta && downMeta.id === e.pointerId) downMeta = null;

  if (ruler && ruler.dragging) {
    ruler.dragging = false;
    draw();
  }
}

for (const evName of ["pointerup", "pointercancel", "lostpointercapture"] as const) {
  canvas.addEventListener(evName, endCanvasPointer);
}

// Prevent Safari/iPadOS WebKit page pinch-zoom on the map canvas
for (const evName of ["gesturestart", "gesturechange", "gestureend"]) {
  canvas.addEventListener(evName, (e: Event) => e.preventDefault(), { passive: false });
}
canvas.addEventListener("touchmove", (e) => {
  if (e.touches.length >= 2) e.preventDefault();
}, { passive: false });

canvas.addEventListener("wheel", (e) => {
  e.preventDefault();
  flyAnim = null;
  const rect = canvas.getBoundingClientRect();
  const sx = e.clientX - rect.left;
  const sy = e.clientY - rect.top;
  const [wxBefore, wyBefore] = screenToWorld(sx, sy);
  let factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
  if (e.ctrlKey) {
    factor = Math.exp(-Math.max(-40, Math.min(40, e.deltaY)) * 0.012);
  }
  cam.scale = Math.max(0.01, Math.min(MAX_CAM_SCALE, cam.scale * factor));
  const [wxAfter, wyAfter] = screenToWorld(sx, sy);
  cam.x += wxBefore - wxAfter;
  cam.y += wyBefore - wyAfter;
  draw();
}, { passive: false });

window.addEventListener("resize", resize);
if (typeof ResizeObserver !== "undefined") {
  const mapParent = canvas.parentElement;
  if (mapParent) {
    const mapRo = new ResizeObserver(() => {
      const r = mapParent.getBoundingClientRect();
      const cw = Math.max(300, Math.floor(r.width));
      const ch = Math.max(200, Math.floor(r.height));
      if (cw !== canvas.width || ch !== canvas.height) resize();
    });
    mapRo.observe(mapParent);
  }
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    draw();
    ensureAnimLoop();
  }
});

async function boot(): Promise<void> {
  resize();

  let lastSseAt = 0;

  async function pollState(): Promise<void> {
    if (replayMode) return;
    try {
      const r = await fetch("/api/state", { cache: "no-store" });
      if (r.ok) {
        state = (await r.json()) as CuratorState;
        lastStateWallMs = performance.now();
        renderUI();
      }
    } catch { /* initial state fallback */ }
  }

  const [mpRes] = await Promise.allSettled([
    fetch("/api/modpack"),
    pollState(),
  ]);
  if (mpRes.status === "fulfilled" && mpRes.value.ok) {
    modpack = (await mpRes.value.json()) as ModpackCatalogData;
  }
  await Promise.allSettled([
    loadAtlasForWorld((state && state.world) || "Altis"),
    fetchServerTrails(),
  ]);

  const es = new EventSource("/api/stream");
  es.addEventListener("state", (ev) => {
    lastSseAt = Date.now();
    if (replayMode) return;
    state = JSON.parse((ev as MessageEvent<string>).data) as CuratorState;
    lastStateWallMs = performance.now();
    renderUI();
  });
  es.addEventListener("health", (ev) => {
    lastSseAt = Date.now();
    if (replayMode || !state) return;
    state.health = JSON.parse((ev as MessageEvent<string>).data) as HealthState;
    renderHealth();
  });
  es.addEventListener("ping", () => {
    lastSseAt = Date.now();
  });

  // Safety-net fallback poll whenever SSE is stalled or buffered by proxy
  setInterval(() => {
    if (es.readyState !== EventSource.OPEN || Date.now() - lastSseAt > 20000) {
      void pollState();
    }
  }, 5000);
}

void boot();
