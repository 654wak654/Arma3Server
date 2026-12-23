/* MCo Tactical Map Graphics Library — shared by Debrief Studio & AI Curator Dashboard.
 * Provides NATO/vehicle silhouettes, mounted crew collapse, fireteam coloring,
 * facing wedges, suppression halos, timed Arma map markers, ordnance FX,
 * dynamic scale bar, and interactive Ruler with 2D terrain LOS profile.
 */

export type Vec2 = [number, number];
export type Vec3 = [number, number, number];
export type PosLike = readonly number[];
export type RgbaTuple = [number, number, number, number];
export type MapStyle = "topo" | "topodark" | "sat";
export type VehicleKind = "" | "UAV" | "MORTAR" | "STATIC" | "BOAT" | "PLANE" | "HELI" | "ARMOR" | "ARMED_VEH" | "VEH";
export type OrdnanceKind = "smoke" | "flare" | "rocket" | "shell" | "cannon" | "bomb" | "mortar" | "grenade" | (string & {});

export interface TeamStyle {
  pip: string;
  trail: string;
  trailLight: string;
  label: string;
}

export interface DrawVehicleOptions {
  isLightMap?: boolean;
  showHullWedge?: boolean;
}

export type ClassNameMap = Record<string, string>;

export interface ModpackCatalogData {
  vehicles?: Record<string, string>;
}

export interface MountedPlayerEntry {
  uid: string;
  name: string;
  isMedic: boolean;
  x: number;
  y: number;
  dir: number | null | undefined;
  tdir?: number | null | undefined;
  a: boolean;
  u: boolean;
  ca: boolean;
  bl: number;
  sp: number;
  vh: string;
  vid: string;
  vd: number;
  vf: number;
  tm: string;
}

export interface MountedVehicleGroup<T extends MountedPlayerEntry = MountedPlayerEntry> {
  vehCls: string;
  vehId: string;
  x: number;
  y: number;
  dir: number | null | undefined;
  tdir: number | null;
  vd: number;
  vf: number;
  crew: T[];
  aiCrew?: number;
}

export type SquadUnitTuple = [
  x: number,
  y: number,
  dir?: number | null,
  st?: number,
  role?: string,
  unitId?: number,
];

export type WorldToScreenFn = (wx: number, wy: number) => Vec2;
export type ScreenToWorldFn = (sx: number, sy: number) => Vec2;

export interface DrawSoldierOptions {
  wedgeRgb?: string;
  tagColor?: string;
  isLightMap?: boolean;
}

export interface DrawSquadUnitsOptions {
  presenterMode?: boolean;
  isLightMap?: boolean;
  tetherTo?: Vec2 | null;
}

export interface MountedSplit {
  mounted: SquadUnitTuple[];
  dismounted: SquadUnitTuple[];
  vehX: number;
  vehY: number;
  vehDir: number | null;
}

export type RawMarkerArray = [
  id: string,
  sh: string,
  tp: string,
  br: string,
  cn: string,
  txt: string,
  pos: PosLike,
  sz: PosLike,
];

export interface RawMarkerObject {
  id?: string;
  sh?: string;
  tp?: string;
  br?: string;
  cn?: string;
  col?: readonly number[];
  txt?: string;
  pos?: PosLike;
  sz?: PosLike;
  dir?: number;
  al?: number;
  ch?: number;
  by?: string;
  perm?: boolean;
}

export type RawMapMarker = RawMarkerArray | RawMarkerObject;

export interface NormalizedMarker {
  id: string;
  sh: string;
  tp: string;
  br: string;
  cn: string;
  col: readonly number[];
  txt: string;
  pos: PosLike;
  sz: PosLike;
  dir: number;
  al: number;
  ch: number;
  by: string;
  perm: boolean;
}

export interface OrdnanceEvent {
  t?: number;
  k?: string;
  kind?: string;
  col?: string;
  cls?: string;
  air?: boolean;
  dir?: number;
  pos?: PosLike | null;
  endPos?: PosLike | null;
  end_pos?: PosLike | null;
  impactT?: number | null;
  impact_t?: number | null;
  oid?: number | null;
  side?: string;
  by?: string;
}

export interface RulerState {
  a: Vec2;
  b: Vec2;
  dragging: boolean;
}

export interface AtlasElevData {
  grid?: {
    nx: number;
    ny: number;
    step: number;
  };
  _elev?: Int16Array | null;
}

export interface CameraState {
  x: number;
  y: number;
  scale: number;
}

export interface TileMeta {
  world?: string;
  worldSize?: number;
  worldSpan?: number;
  tileSize?: number;
  maxZoom?: number;
  layers?: string[];
  ext?: string;
  layerExts?: Record<string, string>;
  yOrigin?: string;
  oceanColor?: string;
  nativeGridZooms?: Record<string, number>;
}

export interface TileManagerOptions {
  maxEntries?: number;
  basePath?: string;
}

export interface DrawBaseResult {
  drawn: boolean;
  zoom: number;
  gridStep: number | null;
}

export interface TileManager {
  getMeta: () => TileMeta | null;
  setMeta: (nextMeta: TileMeta | null) => void;
  clear: () => void;
  drawBase: (
    ctx: CanvasRenderingContext2D,
    canvas: HTMLCanvasElement,
    cam: CameraState,
    worldToScreen: WorldToScreenFn,
    screenToWorld: ScreenToWorldFn,
    mapStyle: MapStyle,
    fallbackWorld: string,
    fallbackWs: number,
  ) => DrawBaseResult;
}

export interface GridOverlayOptions {
  drawLines?: boolean;
  lightMap?: boolean;
  gridStep?: number | null;
  topInset?: number;
  bottomInset?: number;
}

interface TileCacheEntry {
  status: "loading" | "ok" | "empty";
  img: ImageBitmap | HTMLImageElement | null;
}

export const TEAM_STYLES: Record<string, TeamStyle> & { MAIN: TeamStyle } = {
  MAIN: { pip: "#93c5fd", trail: "59, 130, 246", trailLight: "37, 99, 235", label: "" },
  RED: { pip: "#f87171", trail: "248, 113, 113", trailLight: "220, 38, 38", label: "R" },
  BLUE: { pip: "#38bdf8", trail: "56, 189, 248", trailLight: "2, 132, 199", label: "B" },
  GREEN: { pip: "#4ade80", trail: "74, 222, 128", trailLight: "22, 163, 74", label: "G" },
  YELLOW: { pip: "#facc15", trail: "250, 204, 21", trailLight: "202, 138, 4", label: "Y" },
};

const ARMA_COLOR_MAP: Record<string, RgbaTuple> & { Default: RgbaTuple } = {
  ColorBlack: [0.05, 0.05, 0.05, 1],
  ColorGrey: [0.5, 0.5, 0.5, 1],
  ColorRed: [0.9, 0.15, 0.15, 1],
  ColorBrown: [0.55, 0.3, 0.12, 1],
  ColorOrange: [0.92, 0.48, 0.08, 1],
  ColorYellow: [0.95, 0.85, 0.15, 1],
  ColorKhaki: [0.55, 0.65, 0.45, 1],
  ColorGreen: [0.15, 0.78, 0.25, 1],
  ColorBlue: [0.15, 0.52, 0.95, 1],
  ColorPink: [0.95, 0.45, 0.72, 1],
  ColorWhite: [0.95, 0.96, 0.98, 1],
  ColorWEST: [0.18, 0.52, 0.95, 1],
  ColorBLUFOR: [0.18, 0.52, 0.95, 1],
  ColorEAST: [0.88, 0.18, 0.18, 1],
  ColorOPFOR: [0.88, 0.18, 0.18, 1],
  ColorGUER: [0.18, 0.78, 0.28, 1],
  ColorIndependent: [0.18, 0.78, 0.28, 1],
  ColorCIV: [0.68, 0.34, 0.92, 1],
  ColorCivilian: [0.68, 0.34, 0.92, 1],
  ColorUNKNOWN: [0.85, 0.75, 0.2, 1],
  Default: [0.9, 0.92, 0.95, 1],
};

const ORD_RGB: Record<string, string> & { white: string } = {
  white: "226, 232, 240",
  red: "239, 68, 68",
  green: "34, 197, 94",
  blue: "56, 189, 248",
  yellow: "250, 204, 21",
  purple: "192, 132, 252",
  orange: "249, 115, 22",
};

const VEHICLE_SHORT_FALLBACK: Record<string, string> = {
  HELI: "HELI",
  PLANE: "AIR",
  UAV: "UAV",
  ARMOR: "ARMOR",
  ARMED_VEH: "TECH",
  VEH: "VEH",
  MORTAR: "MTR",
  STATIC: "STAT",
  BOAT: "BOAT",
};

export function teamStyle(tm?: string | null): TeamStyle {
  return TEAM_STYLES[String(tm || "MAIN").toUpperCase()] ?? TEAM_STYLES.MAIN;
}

const _vehCatDefaultCache = new Map<string, VehicleKind>();
const _vehCatModpackCache = new WeakMap<Record<string, string>, Map<string, VehicleKind>>();

export function classifyVehicle(cls?: string | null, modpack?: ModpackCatalogData | null): VehicleKind {
  if (!cls) return "";
  const vehMap = modpack?.vehicles;
  let cache = vehMap ? _vehCatModpackCache.get(vehMap) : _vehCatDefaultCache;
  if (!cache) {
    cache = new Map<string, VehicleKind>();
    if (vehMap) _vehCatModpackCache.set(vehMap, cache);
  }
  const hit = cache.get(cls);
  if (hit !== undefined) return hit;

  const low = String(cls).toLowerCase();
  const cat = (vehMap && vehMap[cls]) ? vehMap[cls] : "";
  const isWheeled = /hilux|offroad|uaz|ural|kamaz|tigr|hmmwv|m1151|m1025|m1038|m1165|m1240|m1245|m1277|mrap|datsun|lr_|truck|van|suv|pickup|lsv|jeep|dingo|fennek|rg31|maxxpro|jackal|coyote/i.test(low);
  let res: VehicleKind = "VEH";
  if (cat === "UAV_SENSOR" || /uav|mq9|pchela|drone/i.test(low)) res = "UAV";
  else if (cat === "STATIC_MORTAR" || (!isWheeled && /mortar|2b14|m252|podnos|m82/i.test(low))) res = "MORTAR";
  else if (cat === "STATIC_MG" || cat === "STATIC_AA" || (!isWheeled && /static|tripod|dshkm|kord|spg9|zu23|igla|kornet|metis|tow_tripod|mk19_tripod|aaa_system|sam_system|ship_mrls/i.test(low))) res = "STATIC";
  else if (/boat|sdv|rhib|ship|zodiac|rubber/i.test(low)) res = "BOAT";
  else if (/plane|f35|su25|su34|a10|c130|cessna|jas39|l39|av8|gr9|vtol|mv22|an2|b737|c47|p8|fighter|cas_01/i.test(low)) res = "PLANE";
  else if (cat === "AIR_SENSOR" || /heli|uh1|uh60|ch47|ch53|mi8|mi17|mi24|mi35|mi6|ka5|ka6|ah1|ah6|mh6|mh47|mh60|wildcat|merlin|puma|aw159|412|huey/i.test(low)) res = "HELI";
  else if (cat === "ARMORED_LR" || /tank|mbt|t55|t72|t90|t34|leopard|m1a1|m1a2|m60|challenger|bmp|bradley|btr|lav25|apc|m113|m112|boxer|fv432|fv510|mtlb|brdm|zsu|2s6|aav|mcv80|m163|mastiff|ridgback|wolfhound/i.test(low)) res = "ARMOR";
  else if (cat === "ARMED_TECH" || /(?:^|[^a-z])armed|lmg|hmg|gmg|m2|mk19|m134|m240|dshkm|pk_|kord|at_|tow|spg9|ags30|zu23|mlrs|ub32/i.test(low)) res = "ARMED_VEH";
  cache.set(cls, res);
  return res;
}

export function formatClassName(cls?: string | null, classNames?: ClassNameMap | null): string {
  const raw = String(cls || "").trim();
  if (!raw) return "";
  const mapped = classNames && classNames[raw];
  if (mapped) return mapped.replace(/\u00a0/g, " ").trim();
  const cleaned = raw
    .replace(/^(?:CUP|ACE|RHS|RHSUSAF|RHSAFRF|UK3CB|BWA3|MCo|NRC)_(?:O_KPA_CUP_)?/i, "")
    .replace(/^(?:B|O|I|C|I_G|I_C|O_G)_(?:T_)?/i, "")
    .replace(/^(?:arifle|srifle|lmg|mmg|smg|hgun|launch|sgun|Vhmg|Vmg|Land|Box|Module)_/i, "")
    .replace(/_(?:IND_G|SYNDIKAT|SYND|NAPA|F)$/i, "")
    .replace(/_(?:veh|F)$/i, "")
    .replace(/_/g, " ")
    .trim();
  return cleaned || raw;
}

export function formatWeaponName(raw?: string | null, classNames?: ClassNameMap | null, compact = false): string {
  const s = String(raw || "").trim();
  if (!s) return "";
  const m = /^([^\s(]+)\s*\(([^)]+)\)$/.exec(s);
  if (m) {
    const vCls = m[1] || "";
    const wCls = m[2] || "";
    const vName = formatClassName(vCls, classNames);
    const wName = /horn|fakeweapon|mastersafe|smokelauncher|flare/i.test(wCls) ? "" : formatClassName(wCls, classNames);
    if (!wName) return vName;
    const vLow = vName.toLowerCase();
    const wLow = wName.toLowerCase();
    if (compact) {
      return vLow.includes(wLow) ? vName.replace(/\s*\((?:Raised|Low|CAS)\)$/i, "") : wName;
    }
    if (vLow.includes(wLow)) return vName;
    return `${vName} (${wName})`;
  }
  const name = formatClassName(s, classNames);
  if (!compact) return name;
  return name.replace(/\s*\((?:Grip|Tan|Black|Olive|Woodland|Desert|Sand|Camo|Khaki|Hex|Green|Arid|Tropic)\)$/i, "");
}

export function shortVehicleLabel(cls?: string | null, kind?: string, classNames?: ClassNameMap | null): string {
  const raw = String(cls || "").trim();
  if (raw && classNames && classNames[raw]) {
    const dn = classNames[raw].replace(/\u00a0/g, " ").replace(/\s*\((?:Raised|Low|CAS)\)$/i, "").trim();
    if (dn && dn.length <= 22) return dn;
  }
  const low = raw.toLowerCase();
  if (/uh60|mh60/.test(low)) return "UH-60";
  if (/ch47|mh47/.test(low)) return "CH-47";
  if (/ah64|apache/.test(low)) return "AH-64";
  if (/heli_attack_01/.test(low)) return "AH-99";
  if (/mh6|ah6|heli_light_01/.test(low)) return "MH-6";
  if (/heli_transport_01/.test(low)) return "UH-80";
  if (/uh1|huey/.test(low)) return "UH-1";
  if (/plane_cas_01/.test(low)) return "A-164";
  if (/plane_cas_02/.test(low)) return "To-199";
  if (/plane_fighter_01/.test(low)) return "F/A-181";
  if (/a10/.test(low)) return "A-10";
  if (/mi8|mi17/.test(low)) return "Mi-8";
  if (/mi24|mi35/.test(low)) return "Mi-24";
  if (/ah1/.test(low)) return "AH-1";
  if (/ka5/.test(low)) return "Ka-52";
  if (/merlin/.test(low)) return "Merlin";
  if (/wildcat|aw159/.test(low)) return "Wildcat";
  if (/m1a1|m1a2/.test(low)) return "Abrams";
  if (/leopard/.test(low)) return "Leopard";
  if (/t90/.test(low)) return "T-90";
  if (/t72/.test(low)) return "T-72";
  if (/t55/.test(low)) return "T-55";
  if (/bradley/.test(low)) return "Bradley";
  if (/bmp/.test(low)) return "BMP";
  if (/btr/.test(low)) return "BTR";
  if (/brdm/.test(low)) return "BRDM";
  if (/m113/.test(low)) return "M113";
  if (/hmmwv|m1025|m1151|m1038|m1165/.test(low)) return "HMMWV";
  if (/m1240|m1245|m1277|mrap|maxxpro|rg31/.test(low)) return "MRAP";
  if (/hilux/.test(low)) return "Hilux";
  if (/offroad/.test(low)) return "Tech";
  if (/tigr/.test(low)) return "Tigr";
  if (/uaz/.test(low)) return "UAZ";
  if (/ural|kamaz|mtvr|truck/.test(low)) return "Truck";
  return (kind ? VEHICLE_SHORT_FALLBACK[kind] : undefined) || "VEH";
}

export function drawVehicleIcon(
  ctx: CanvasRenderingContext2D,
  kind: VehicleKind | string,
  sx: number,
  sy: number,
  dirDeg: number,
  size: number,
  fillCol: string,
  strokeCol: string,
  turretDirDeg?: number | null,
  opts?: DrawVehicleOptions,
): void {
  const isLightMap = Boolean(opts?.isLightMap);
  const showHullWedge = opts?.showHullWedge !== false;
  const hasTurret = turretDirDeg != null && !Number.isNaN(Number(turretDirDeg));
  const tRelRad = hasTurret ? (((Number(turretDirDeg) - (dirDeg || 0)) * Math.PI) / 180) : 0;

  if (hasTurret && (kind === "ARMOR" || kind === "ARMED_VEH" || kind === "HELI" || kind === "STATIC" || kind === "MORTAR")) {
    const tWedge = isLightMap ? "rgba(15, 23, 42, 0.28)" : "rgba(226, 232, 240, 0.24)";
    drawFacingWedge(ctx, sx, sy, Number(turretDirDeg), size * 2.6, tWedge);
  } else if (showHullWedge && kind === "VEH") {
    const hWedge = isLightMap ? "rgba(15, 23, 42, 0.18)" : "rgba(186, 230, 253, 0.16)";
    drawFacingWedge(ctx, sx, sy, dirDeg, size * 2.1, hWedge);
  }

  ctx.save();
  ctx.translate(sx, sy);
  ctx.rotate(((dirDeg || 0) * Math.PI) / 180);
  ctx.fillStyle = fillCol;
  ctx.strokeStyle = strokeCol;
  ctx.lineWidth = 1.6;
  ctx.lineJoin = "round";

  const s = size;
  if (kind === "HELI") {
    // Fuselage + tail boom + tailplane
    ctx.beginPath();
    ctx.ellipse(0, -s * 0.15, s * 0.42, s * 0.62, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(0, s * 0.42);
    ctx.lineTo(0, s * 1.15);
    ctx.moveTo(-s * 0.38, s * 1.05);
    ctx.lineTo(s * 0.38, s * 1.05);
    ctx.stroke();
    // 4-blade rotor cross
    const r = s * 1.05;
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1.7;
    ctx.beginPath();
    ctx.moveTo(-r * 0.72, -s * 0.15 - r * 0.72);
    ctx.lineTo(r * 0.72, -s * 0.15 + r * 0.72);
    ctx.moveTo(r * 0.72, -s * 0.15 - r * 0.72);
    ctx.lineTo(-r * 0.72, -s * 0.15 + r * 0.72);
    ctx.stroke();
  } else if (kind === "PLANE") {
    ctx.beginPath();
    ctx.moveTo(0, -s * 1.2);
    ctx.lineTo(s * 0.25, -s * 0.3);
    ctx.lineTo(s * 1.15, s * 0.15);
    ctx.lineTo(s * 1.15, s * 0.42);
    ctx.lineTo(s * 0.22, s * 0.28);
    ctx.lineTo(s * 0.18, s * 0.85);
    ctx.lineTo(s * 0.55, s * 1.05);
    ctx.lineTo(s * 0.55, s * 1.2);
    ctx.lineTo(0, s * 1.02);
    ctx.lineTo(-s * 0.55, s * 1.2);
    ctx.lineTo(-s * 0.55, s * 1.05);
    ctx.lineTo(-s * 0.18, s * 0.85);
    ctx.lineTo(-s * 0.22, s * 0.28);
    ctx.lineTo(-s * 1.15, s * 0.42);
    ctx.lineTo(-s * 1.15, s * 0.15);
    ctx.lineTo(-s * 0.25, -s * 0.3);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  } else if (kind === "UAV") {
    ctx.beginPath();
    ctx.moveTo(0, -s * 0.9);
    ctx.lineTo(s * 1.0, s * 0.55);
    ctx.lineTo(0, s * 0.18);
    ctx.lineTo(-s * 1.0, s * 0.55);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  } else if (kind === "ARMOR") {
    // Heavy tracked hull with front glacis chevron + independent turret & cannon barrel
    ctx.fillRect(-s * 0.72, -s * 0.88, s * 1.44, s * 1.76);
    ctx.strokeRect(-s * 0.72, -s * 0.88, s * 1.44, s * 1.76);
    ctx.beginPath();
    ctx.moveTo(-s * 0.72, -s * 0.44);
    ctx.lineTo(0, -s * 0.88);
    ctx.lineTo(s * 0.72, -s * 0.44);
    ctx.stroke();
    ctx.save();
    if (hasTurret) ctx.rotate(tRelRad);
    ctx.beginPath();
    ctx.arc(0, 0, s * 0.42, 0, Math.PI * 2);
    ctx.stroke();
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.moveTo(0, -s * 0.42);
    ctx.lineTo(0, -s * 1.38);
    ctx.stroke();
    ctx.restore();
  } else if (kind === "ARMED_VEH") {
    // Tapered-hood chassis + independent weapon mount pip
    ctx.beginPath();
    ctx.moveTo(-s * 0.34, -s * 0.92);
    ctx.lineTo(s * 0.34, -s * 0.92);
    ctx.lineTo(s * 0.58, -s * 0.52);
    ctx.lineTo(s * 0.58, s * 0.82);
    ctx.lineTo(-s * 0.58, s * 0.82);
    ctx.lineTo(-s * 0.58, -s * 0.52);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.save();
    ctx.translate(0, -s * 0.08);
    if (hasTurret) ctx.rotate(tRelRad);
    ctx.beginPath();
    ctx.moveTo(0, -s * 0.03);
    ctx.lineTo(0, -s * 1.08);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(0, 0, s * 0.24, 0, Math.PI * 2);
    ctx.fillStyle = "#e2e8f0";
    ctx.fill();
    ctx.restore();
  } else if (kind === "MORTAR") {
    ctx.save();
    if (hasTurret) ctx.rotate(tRelRad);
    ctx.beginPath();
    ctx.arc(0, s * 0.25, s * 0.52, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.moveTo(0, s * 0.25);
    ctx.lineTo(0, -s * 0.95);
    ctx.stroke();
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(-s * 0.4, -s * 0.45);
    ctx.lineTo(0, -s * 0.95);
    ctx.lineTo(s * 0.4, -s * 0.45);
    ctx.stroke();
    ctx.restore();
  } else if (kind === "STATIC") {
    ctx.save();
    if (hasTurret) ctx.rotate(tRelRad);
    ctx.beginPath();
    ctx.moveTo(0, -s * 0.95);
    ctx.lineTo(0, s * 0.2);
    ctx.moveTo(0, s * 0.2);
    ctx.lineTo(-s * 0.65, s * 0.78);
    ctx.moveTo(0, s * 0.2);
    ctx.lineTo(s * 0.65, s * 0.78);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(0, s * 0.1, s * 0.3, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  } else if (kind === "BOAT") {
    ctx.beginPath();
    ctx.moveTo(0, -s * 1.05);
    ctx.lineTo(s * 0.55, -s * 0.2);
    ctx.lineTo(s * 0.46, s * 0.88);
    ctx.lineTo(-s * 0.46, s * 0.88);
    ctx.lineTo(-s * 0.55, -s * 0.2);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  } else {
    // Tapered-nose wheeled vehicle / MRAP / truck
    ctx.beginPath();
    ctx.moveTo(0, -s * 1.02);
    ctx.lineTo(s * 0.54, -s * 0.50);
    ctx.lineTo(s * 0.54, s * 0.82);
    ctx.lineTo(-s * 0.54, s * 0.82);
    ctx.lineTo(-s * 0.54, -s * 0.50);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(-s * 0.44, -s * 0.24);
    ctx.lineTo(0, -s * 0.48);
    ctx.lineTo(s * 0.44, -s * 0.24);
    ctx.stroke();
  }
  ctx.restore();
}

export function groupMountedPlayers<T extends MountedPlayerEntry>(
  entries: readonly T[],
): { dismounted: T[]; vehicles: MountedVehicleGroup<T>[] } {
  const dismounted: T[] = [];
  const vehById = new Map<string, MountedVehicleGroup<T>>();
  const legacyVehs: MountedVehicleGroup<T>[] = [];

  for (const e of entries) {
    if (!e.vh) {
      dismounted.push(e);
      continue;
    }
    if (e.vid) {
      let g = vehById.get(e.vid);
      if (!g) {
        g = { vehCls: e.vh, vehId: e.vid, x: e.x, y: e.y, dir: e.dir, tdir: e.tdir ?? null, vd: e.vd || 0, vf: e.vf ?? 1, crew: [] };
        vehById.set(e.vid, g);
      }
      g.crew.push(e);
    } else {
      // Legacy recording fallback: collapse players within 24m in identical vehicle class
      let matched: MountedVehicleGroup<T> | null = null;
      for (const g of legacyVehs) {
        if (g.vehCls === e.vh && Math.hypot(g.x - e.x, g.y - e.y) <= 24) {
          matched = g;
          break;
        }
      }
      if (!matched) {
        matched = { vehCls: e.vh, vehId: "", x: e.x, y: e.y, dir: e.dir, tdir: e.tdir ?? null, vd: e.vd || 0, vf: e.vf ?? 1, crew: [] };
        legacyVehs.push(matched);
      }
      matched.crew.push(e);
    }
  }

  const vehicles = [...vehById.values(), ...legacyVehs].map((g) => {
    let sx = 0;
    let sy = 0;
    for (const c of g.crew) {
      sx += c.x;
      sy += c.y;
    }
    g.x = sx / g.crew.length;
    g.y = sy / g.crew.length;
    if (g.dir == null) {
      const dEntry = g.crew.find((c) => c.dir != null);
      g.dir = dEntry ? dEntry.dir : 0;
    }
    if (g.tdir == null) {
      const tdEntry = g.crew.find((c) => c.tdir != null);
      g.tdir = tdEntry && tdEntry.tdir != null ? tdEntry.tdir : null;
    }
    return g;
  });
  return { dismounted, vehicles };
}

export function drawFacingWedge(
  ctx: CanvasRenderingContext2D,
  sx: number,
  sy: number,
  dirDeg: number | null | undefined,
  radius: number,
  rgba: string,
): void {
  if (dirDeg == null || Number.isNaN(dirDeg)) return;
  const rad = ((dirDeg - 90) * Math.PI) / 180;
  const spread = 0.42;
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(sx, sy);
  ctx.arc(sx, sy, radius, rad - spread, rad + spread);
  ctx.closePath();
  ctx.fillStyle = rgba;
  ctx.fill();
  ctx.restore();
}

export function drawSuppressionHalo(
  ctx: CanvasRenderingContext2D,
  sx: number,
  sy: number,
  rad: number,
  sp: number,
  nowMs?: number,
): void {
  if (!sp || sp < 0.35) return;
  const pulse = 0.55 + 0.45 * Math.sin((nowMs || performance.now()) * 0.012);
  const alpha = Math.min(0.9, (sp - 0.25) * 1.1) * pulse;
  ctx.save();
  ctx.strokeStyle = sp >= 0.7 ? `rgba(239, 68, 68, ${alpha})` : `rgba(250, 204, 21, ${alpha})`;
  ctx.lineWidth = 2;
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.arc(sx, sy, rad + 6.5, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();
}

export function drawHeadingPip(
  ctx: CanvasRenderingContext2D,
  sx: number,
  sy: number,
  dirDeg: number | null | undefined,
  offsetR: number,
  size: number,
  fillCol: string,
  strokeCol = "rgba(8, 13, 20, 0.92)",
): void {
  if (dirDeg == null || Number.isNaN(dirDeg)) return;
  ctx.save();
  ctx.translate(sx, sy);
  ctx.rotate((dirDeg * Math.PI) / 180);
  ctx.beginPath();
  ctx.moveTo(0, -(offsetR + size * 1.45));
  ctx.lineTo(size * 0.85, -(offsetR - size * 0.15));
  ctx.lineTo(-size * 0.85, -(offsetR - size * 0.15));
  ctx.closePath();
  ctx.fillStyle = fillCol;
  ctx.fill();
  ctx.strokeStyle = strokeCol;
  ctx.lineWidth = 1.1;
  ctx.lineJoin = "round";
  ctx.stroke();
  ctx.restore();
}

export function drawEnemyDiamond(
  ctx: CanvasRenderingContext2D,
  sx: number,
  sy: number,
  r: number,
  fillCol: string,
  combatRing: boolean,
  dirDeg?: number | null,
  isLightMap = false,
): void {
  if (dirDeg != null && !Number.isNaN(dirDeg)) {
    const wedgeRgb = fillCol === "#ef4444" ? "239, 68, 68" : "249, 115, 22";
    drawFacingWedge(ctx, sx, sy, dirDeg, r * 2.6, `rgba(${wedgeRgb}, ${isLightMap ? 0.28 : 0.20})`);
  }
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(sx, sy - r);
  ctx.lineTo(sx + r, sy);
  ctx.lineTo(sx, sy + r);
  ctx.lineTo(sx - r, sy);
  ctx.closePath();
  ctx.fillStyle = fillCol;
  ctx.fill();
  ctx.strokeStyle = combatRing ? "#fde047" : "rgba(15, 23, 34, 0.9)";
  ctx.lineWidth = combatRing ? 1.8 : 1.1;
  ctx.stroke();
  ctx.restore();
  if (dirDeg != null && !Number.isNaN(dirDeg)) {
    drawHeadingPip(ctx, sx, sy, dirDeg, r * 0.95, 2.7, combatRing ? "#fde047" : fillCol);
  }
}

export function drawFriendlyBox(
  ctx: CanvasRenderingContext2D,
  sx: number,
  sy: number,
  r: number,
  fillCol: string,
  combatRing: boolean,
  dirDeg?: number | null,
  isLightMap = false,
): void {
  if (dirDeg != null && !Number.isNaN(dirDeg)) {
    drawFacingWedge(ctx, sx, sy, dirDeg, r * 2.6, `rgba(59, 130, 246, ${isLightMap ? 0.28 : 0.20})`);
  }
  const hw = r * 1.15;
  const hh = r * 0.78;
  ctx.save();
  ctx.fillStyle = fillCol;
  ctx.fillRect(sx - hw, sy - hh, hw * 2, hh * 2);
  ctx.strokeStyle = "rgba(226, 232, 240, 0.48)";
  ctx.lineWidth = 0.9;
  ctx.beginPath();
  ctx.moveTo(sx - hw, sy - hh); ctx.lineTo(sx + hw, sy + hh);
  ctx.moveTo(sx + hw, sy - hh); ctx.lineTo(sx - hw, sy + hh);
  ctx.stroke();
  ctx.strokeStyle = combatRing ? "#fde047" : "rgba(15, 23, 34, 0.9)";
  ctx.lineWidth = combatRing ? 1.8 : 1.2;
  ctx.strokeRect(sx - hw, sy - hh, hw * 2, hh * 2);
  ctx.restore();
  if (dirDeg != null && !Number.isNaN(dirDeg)) {
    drawHeadingPip(ctx, sx, sy, dirDeg, r * 1.0, 2.7, combatRing ? "#fde047" : "#93c5fd");
  }
}

export function drawEnemySoldier(
  ctx: CanvasRenderingContext2D,
  sx: number,
  sy: number,
  dirDeg: number | null | undefined,
  st: number,
  role: string,
  fillCol: string,
  scale: number,
  presenterMode: boolean,
  opts?: DrawSoldierOptions,
): void {
  const o = opts || {};
  const wedgeRgb = o.wedgeRgb || "239, 68, 68";
  const wedgeAlpha = o.isLightMap ? 0.30 : 0.22;
  const r = presenterMode ? 4.8 : 4.0;
  if (st === 0 && dirDeg != null) {
    drawFacingWedge(ctx, sx, sy, dirDeg, presenterMode ? 18 : 14, `rgba(${wedgeRgb}, ${wedgeAlpha})`);
  }
  ctx.save();
  ctx.translate(sx, sy);
  if (dirDeg != null) ctx.rotate((dirDeg * Math.PI) / 180);
  ctx.beginPath();
  ctx.moveTo(0, -r * 1.25);
  ctx.lineTo(r * 0.9, r * 0.95);
  ctx.lineTo(0, r * 0.5);
  ctx.lineTo(-r * 0.9, r * 0.95);
  ctx.closePath();
  ctx.fillStyle = st === 1 ? "#f97316" : st === 2 ? "#38bdf8" : fillCol;
  ctx.fill();
  const isLeader = role === "L" || role === "LV";
  ctx.strokeStyle = isLeader ? "#fde047" : "rgba(10, 14, 20, 0.85)";
  ctx.lineWidth = isLeader ? 1.5 : 1.0;
  ctx.stroke();
  ctx.restore();

  if (role && scale > 0.24) {
    const tag = isLeader ? "★" : role === "A" ? "AT" : role === "G" ? "MG" : role === "M" ? "+" : role === "V" ? "V" : "";
    if (tag) {
      ctx.save();
      ctx.font = "bold 9px 'IBM Plex Mono', monospace";
      ctx.textAlign = "center";
      ctx.lineJoin = "round";
      ctx.strokeStyle = "rgba(8, 13, 20, 0.90)";
      ctx.lineWidth = 2.6;
      ctx.strokeText(tag, sx, sy - r - 3);
      ctx.fillStyle = isLeader ? "#fde047" : (o.tagColor || "#fecaca");
      ctx.fillText(tag, sx, sy - r - 3);
      ctx.restore();
    }
  }
}

export function splitMountedSquadUnits(
  units: readonly (SquadUnitTuple | null | undefined)[] | null | undefined,
  fallbackX: number,
  fallbackY: number,
  fallbackDir: number | null | undefined,
  vKind: string,
): MountedSplit | null {
  if (!Array.isArray(units) || units.length === 0) return null;
  const valid = units.filter((u): u is SquadUnitTuple => Boolean(u && u.length >= 2));
  if (valid.length === 0) return null;

  const lvUnits: SquadUnitTuple[] = [];
  const vUnits: SquadUnitTuple[] = [];
  const lUnits: SquadUnitTuple[] = [];
  const footUnits: SquadUnitTuple[] = [];
  for (const u of valid) {
    const role = u[4] || "";
    if (role === "LV") lvUnits.push(u);
    else if (role === "V") vUnits.push(u);
    else if (role === "L") lUnits.push(u);
    else footUnits.push(u);
  }

  const isSingleSeatStatic = vKind === "STATIC" || vKind === "MORTAR";
  const mounted: SquadUnitTuple[] = [...lvUnits, ...vUnits];
  const dismounted: SquadUnitTuple[] = [...footUnits];
  for (const lu of lUnits) {
    if (lvUnits.length > 0) {
      dismounted.push(lu);
    } else if (vUnits.length === 0) {
      mounted.push(lu);
    } else if (isSingleSeatStatic) {
      dismounted.push(lu);
    } else {
      let minD = Infinity;
      for (const vu of vUnits) {
        const d = Math.hypot(lu[0] - vu[0], lu[1] - vu[1]);
        if (d < minD) minD = d;
      }
      if (minD <= 12) mounted.push(lu);
      else dismounted.push(lu);
    }
  }

  let vehX = fallbackX;
  let vehY = fallbackY;
  let vehDir: number | null = fallbackDir ?? null;
  if (mounted.length > 0 && dismounted.length > 0) {
    let sx = 0;
    let sy = 0;
    for (const mu of mounted) {
      sx += mu[0];
      sy += mu[1];
    }
    vehX = sx / mounted.length;
    vehY = sy / mounted.length;
    if (mounted.length === 1 && mounted[0]?.[2] != null) {
      vehDir = mounted[0][2];
    } else if (vehDir == null && mounted[0]?.[2] != null) {
      vehDir = mounted[0][2];
    }
  } else if (vehDir == null && mounted[0]?.[2] != null) {
    vehDir = mounted[0][2];
  }
  return { mounted, dismounted, vehX, vehY, vehDir };
}

export function drawSquadUnits(
  ctx: CanvasRenderingContext2D,
  units: readonly (SquadUnitTuple | null | undefined)[],
  fallbackSx: number,
  fallbackSy: number,
  col: string,
  side: string,
  worldToScreen: WorldToScreenFn,
  scale: number,
  opts?: DrawSquadUnitsOptions,
): Vec2 {
  const o = opts || {};
  const presenterMode = Boolean(o.presenterMode);
  const isLightMap = Boolean(o.isLightMap);
  const isWest = side === "WEST";
  const isEast = side === "EAST";
  const wedgeRgb = isWest ? "59, 130, 246" : isEast ? "239, 68, 68" : "249, 115, 22";
  const tagColor = isWest ? "#bfdbfe" : isEast ? "#fecaca" : "#fed7aa";
  const tetherCol = isWest
    ? (isLightMap ? "rgba(29, 78, 216, 0.90)" : "rgba(96, 165, 250, 0.78)")
    : isEast
      ? (isLightMap ? "rgba(220, 38, 38, 0.90)" : "rgba(248, 113, 113, 0.78)")
      : (isLightMap ? "rgba(217, 119, 6, 0.92)" : "rgba(251, 146, 60, 0.80)");

  const ldrU = units.find((u): u is SquadUnitTuple => Boolean(u && (u[4] === "L" || u[4] === "LV")));
  const [lx, ly] = ldrU ? worldToScreen(ldrU[0], ldrU[1]) : [fallbackSx, fallbackSy];

  // High-contrast two-pass dashed tether lines (dark backing + faction foreground) so lines stay crisp on any map
  const segs: Vec2[] = [];
  for (const u of units) {
    if (!u || u.length < 2) continue;
    const [ux, uy] = worldToScreen(u[0], u[1]);
    if (Math.hypot(ux - lx, uy - ly) > 1.5) segs.push([ux, uy]);
  }
  if (o.tetherTo && Math.hypot(o.tetherTo[0] - lx, o.tetherTo[1] - ly) > 1.5) {
    segs.push(o.tetherTo);
  }
  if (segs.length > 0) {
    ctx.save();
    ctx.lineCap = "round";
    ctx.setLineDash([4, 3]);
    ctx.strokeStyle = isLightMap ? "rgba(15, 23, 34, 0.52)" : "rgba(8, 13, 20, 0.58)";
    ctx.lineWidth = presenterMode ? 2.8 : 2.3;
    ctx.beginPath();
    for (const [ux, uy] of segs) { ctx.moveTo(lx, ly); ctx.lineTo(ux, uy); }
    ctx.stroke();

    ctx.strokeStyle = tetherCol;
    ctx.lineWidth = presenterMode ? 1.6 : 1.25;
    ctx.beginPath();
    for (const [ux, uy] of segs) { ctx.moveTo(lx, ly); ctx.lineTo(ux, uy); }
    ctx.stroke();
    ctx.restore();
  }

  for (const u of units) {
    if (!u || u.length < 2) continue;
    const [ux, uy] = worldToScreen(u[0], u[1]);
    drawEnemySoldier(ctx, ux, uy, u[2], u[3] || 0, u[4] || "", col, scale, presenterMode, {
      wedgeRgb,
      tagColor,
      isLightMap,
    });
  }
  return [lx, ly];
}

export function normalizeMarker(m: RawMapMarker | null | undefined): NormalizedMarker | null {
  if (!m) return null;
  if (Array.isArray(m)) {
    const [id, sh, tp, br, cn, txt, pos, sz] = m;
    const col = ARMA_COLOR_MAP[cn] ?? ARMA_COLOR_MAP.Default;
    return { id, sh, tp, br, cn, col, txt, pos, sz, dir: 0, al: 1, ch: -1, by: "", perm: true };
  }
  const col = Array.isArray(m.col) && m.col.length >= 3
    ? m.col
    : ((m.cn ? ARMA_COLOR_MAP[m.cn] : undefined) ?? ARMA_COLOR_MAP.Default);
  return {
    id: String(m.id || ""),
    sh: String(m.sh || "ICON"),
    tp: String(m.tp || ""),
    br: String(m.br || "Solid"),
    cn: String(m.cn || "Default"),
    col,
    txt: String(m.txt || ""),
    pos: m.pos || [0, 0],
    sz: m.sz || [1, 1],
    dir: Number(m.dir || 0),
    al: m.al != null ? Number(m.al) : 1,
    ch: m.ch != null ? Number(m.ch) : -1,
    by: String(m.by || ""),
    perm: Boolean(m.perm),
  };
}

function rgbaStr(col: readonly number[], alphaMul = 1): string {
  const r = Math.round(Math.max(0, Math.min(1, col[0] ?? 0.9)) * 255);
  const g = Math.round(Math.max(0, Math.min(1, col[1] ?? 0.9)) * 255);
  const b = Math.round(Math.max(0, Math.min(1, col[2] ?? 0.9)) * 255);
  const a = Math.max(0, Math.min(1, (col[3] ?? 1) * alphaMul));
  return `rgba(${r}, ${g}, ${b}, ${a.toFixed(3)})`;
}

function drawMarkerGlyph(ctx: CanvasRenderingContext2D, tp: string, sz: number): void {
  const low = String(tp || "").toLowerCase();
  if (low.includes("objective") || low.includes("circle")) {
    ctx.beginPath(); ctx.arc(0, 0, sz, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.arc(0, 0, sz * 0.35, 0, Math.PI * 2); ctx.fill();
  } else if (low.includes("destroy")) {
    ctx.beginPath();
    ctx.moveTo(-sz, -sz); ctx.lineTo(sz, sz);
    ctx.moveTo(sz, -sz); ctx.lineTo(-sz, sz);
    ctx.stroke();
  } else if (low.includes("arrow") || low.includes("ambush")) {
    ctx.beginPath();
    ctx.moveTo(0, -sz * 1.3);
    ctx.lineTo(sz * 0.85, sz * 0.4);
    ctx.lineTo(sz * 0.32, sz * 0.4);
    ctx.lineTo(sz * 0.32, sz * 1.2);
    ctx.lineTo(-sz * 0.32, sz * 1.2);
    ctx.lineTo(-sz * 0.32, sz * 0.4);
    ctx.lineTo(-sz * 0.85, sz * 0.4);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  } else if (low.includes("warning") || low.includes("triangle")) {
    ctx.beginPath();
    ctx.moveTo(0, -sz * 1.15);
    ctx.lineTo(sz * 1.05, sz * 0.9);
    ctx.lineTo(-sz * 1.05, sz * 0.9);
    ctx.closePath();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(0, -sz * 0.45); ctx.lineTo(0, sz * 0.3);
    ctx.stroke();
  } else if (low.includes("flag")) {
    ctx.beginPath();
    ctx.moveTo(-sz * 0.45, sz * 1.1);
    ctx.lineTo(-sz * 0.45, -sz * 1.05);
    ctx.lineTo(sz * 0.95, -sz * 0.55);
    ctx.lineTo(-sz * 0.45, 0);
    ctx.fill();
    ctx.stroke();
  } else if (low.includes("pickup") || low.includes("start") || low.includes("end") || low.includes("box") || low.startsWith("b_")) {
    ctx.strokeRect(-sz, -sz * 0.72, sz * 2, sz * 1.44);
    if (low.includes("inf")) {
      ctx.beginPath();
      ctx.moveTo(-sz, -sz * 0.72); ctx.lineTo(sz, sz * 0.72);
      ctx.moveTo(sz, -sz * 0.72); ctx.lineTo(-sz, sz * 0.72);
      ctx.stroke();
    }
  } else if (low.startsWith("o_") || low.includes("unknown")) {
    ctx.beginPath();
    ctx.moveTo(0, -sz * 1.1); ctx.lineTo(sz * 1.1, 0); ctx.lineTo(0, sz * 1.1); ctx.lineTo(-sz * 1.1, 0);
    ctx.closePath();
    ctx.stroke();
  } else {
    ctx.beginPath(); ctx.arc(0, 0, sz * 0.6, 0, Math.PI * 2); ctx.fill();
  }
}

export function drawMapMarker(
  ctx: CanvasRenderingContext2D,
  rawMk: RawMapMarker | null | undefined,
  worldToScreen: WorldToScreenFn,
  scale: number,
): void {
  const mk = normalizeMarker(rawMk);
  if (!mk || !mk.pos || mk.pos.length < 2 || mk.al <= 0.01) return;
  if (mk.sh === "ICON" && (mk.tp === "Empty" || mk.tp === "") && !mk.txt) return;
  const [sx, sy] = worldToScreen(mk.pos[0] ?? 0, mk.pos[1] ?? 0);
  const dirRad = (mk.dir * Math.PI) / 180;

  ctx.save();
  if (mk.sh === "ELLIPSE" || mk.sh === "RECTANGLE") {
    const rx = (mk.sz[0] || 0) * scale;
    const ry = (mk.sz[1] || 0) * scale;
    if (rx < 1 && ry < 1) { ctx.restore(); return; }
    ctx.translate(sx, sy);
    if (dirRad !== 0) ctx.rotate(dirRad);
    const isBorderOnly = mk.br === "Border";
    const fillAlpha = isBorderOnly ? 0 : (mk.br === "SolidFull" ? 0.42 : 0.16) * mk.al;
    ctx.strokeStyle = rgbaStr(mk.col, 0.85 * mk.al);
    ctx.fillStyle = rgbaStr(mk.col, fillAlpha);
    ctx.lineWidth = 1.6;
    if (mk.br && mk.br !== "Solid" && mk.br !== "SolidFull" && mk.br !== "Border" && mk.br !== "SolidBorder") {
      ctx.setLineDash([5, 4]);
    }
    ctx.beginPath();
    if (mk.sh === "ELLIPSE") ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
    else ctx.rect(-rx, -ry, rx * 2, ry * 2);
    if (!isBorderOnly) ctx.fill();
    ctx.stroke();
    ctx.setLineDash([]);
    if (mk.txt) {
      ctx.rotate(-dirRad);
      ctx.font = "600 11px 'IBM Plex Mono', monospace";
      ctx.textAlign = "center";
      ctx.strokeStyle = "rgba(8, 13, 20, 0.85)";
      ctx.lineWidth = 3;
      ctx.strokeText(mk.txt, 0, -ry - 5);
      ctx.fillStyle = rgbaStr(mk.col, 0.95);
      ctx.fillText(mk.txt, 0, -ry - 5);
    }
  } else if (mk.sh === "ICON") {
    const sz = Math.max(5.5, Math.min(11, 7 * Math.max(mk.sz[0] || 1, mk.sz[1] || 1)));
    ctx.translate(sx, sy);
    if (dirRad !== 0) ctx.rotate(dirRad);
    ctx.strokeStyle = rgbaStr(mk.col, 0.95 * mk.al);
    ctx.fillStyle = rgbaStr(mk.col, 0.85 * mk.al);
    ctx.lineWidth = 2;
    if (mk.tp && mk.tp !== "Empty") drawMarkerGlyph(ctx, mk.tp, sz);
    if (dirRad !== 0) ctx.rotate(-dirRad);
    if (mk.txt) {
      ctx.font = "600 11px 'IBM Plex Sans', sans-serif";
      ctx.textAlign = "left";
      ctx.strokeStyle = "rgba(8, 13, 20, 0.9)";
      ctx.lineWidth = 3;
      ctx.strokeText(mk.txt, sz + 5, 4);
      ctx.fillStyle = rgbaStr(mk.col, 0.98 * mk.al);
      ctx.fillText(mk.txt, sz + 5, 4);
    }
    if (mk.by && scale > 0.14) {
      ctx.font = "10px 'IBM Plex Mono', monospace";
      ctx.textAlign = "left";
      ctx.fillStyle = "rgba(180, 198, 218, 0.78)";
      ctx.fillText(`(${mk.by})`, sz + 5, 16);
    }
  }
  ctx.restore();
}

export function normalizeOrdnanceKind(ord?: OrdnanceEvent | null): OrdnanceKind {
  const rawK = String((ord && (ord.k || ord.kind)) || "smoke").toLowerCase();
  const cls = String((ord && ord.cls) || "");
  if (rawK === "smoke" && cls) {
    if (/chemlight|handflare/i.test(cls)) return "flare";
    if (/m84|cts9|m14|incinerate/i.test(cls)) return "grenade";
  }
  if (rawK === "mortar" && cls) {
    if (/smoke_/i.test(cls)) return "smoke";
    if (!/(?:^|[^0-9])(?:60|81|82|122|152|155|230)mm|mortar|amos|arty|howitzer|2b14|m252|podnos/i.test(cls)) {
      if (/(?:^|[^0-9])(?:20|25|30|35|40)mm|gatling|gau8|autocannon/i.test(cls)) return "cannon";
      if (/bomb|gbu|mk82|fab|kab|cluster/i.test(cls)) return "bomb";
      if (/rocket|missile|hydra|agm|aam|dar|dagr|skyfire|scalpel|hellfire/i.test(cls)) return "rocket";
      if (/(?:^|[^0-9])(?:73|90|100|105|120|125)mm|apfsds|heat|sabot|m829|m830|sh_/i.test(cls)) return "shell";
    }
  }
  return rawK;
}

export function ordnanceLabel(k: string, ord?: OrdnanceEvent | null): string {
  const cls = String((ord && ord.cls) || "");
  if (k === "cannon") return (ord && ord.air) || /gatling|cas|plane/i.test(cls) ? "CAS GUN" : "CANNON";
  if (k === "shell") return "SHELL";
  if (k === "bomb") return "BOMB";
  if (k === "mortar") return "MORTAR";
  if (k === "grenade" && /m84|cts9|flash|stun/i.test(cls)) return "FLASH";
  if (k === "rocket") {
    if (/_aa(?:_|\b)|titan_aa|igla|stinger|strela|aim9|r73|aam/i.test(cls)) return "AA";
    if (/missile|agm|scalpel|macer|hellfire|tow|kornet|metis|titan/i.test(cls)) return "MISSILE";
    if ((ord && ord.air) || /rocket_0|hydra|dar|dagr|skyfire|s5|s8|ub32/i.test(cls)) return "ROCKET";
    return "AT/RPG";
  }
  return k.toUpperCase();
}

function drawOrdHaloText(
  ctx: CanvasRenderingContext2D,
  txt: string,
  x: number,
  y: number,
  fillStyle: string,
  font?: string,
): void {
  ctx.font = font || "bold 10px 'IBM Plex Mono', monospace";
  ctx.textAlign = "center";
  ctx.lineJoin = "round";
  ctx.strokeStyle = "rgba(8, 13, 20, 0.90)";
  ctx.lineWidth = 3;
  ctx.strokeText(txt, x, y);
  ctx.fillStyle = fillStyle;
  ctx.fillText(txt, x, y);
}

export function drawOrdnanceFx(
  ctx: CanvasRenderingContext2D,
  ord: OrdnanceEvent | null | undefined,
  ageS: number,
  worldToScreen: WorldToScreenFn,
  scale: number,
): void {
  if (!ord || !ord.pos || ord.pos.length < 2 || ageS < 0) return;
  const k = normalizeOrdnanceKind(ord);
  const [sx, sy] = worldToScreen(ord.pos[0] ?? 0, ord.pos[1] ?? 0);
  const rgb = ORD_RGB[ord.col || "white"] ?? ORD_RGB.white;
  const endPos = Array.isArray(ord.endPos) && ord.endPos.length >= 2
    ? ord.endPos
    : (Array.isArray(ord.end_pos) && ord.end_pos.length >= 2 ? ord.end_pos : null);
  const impactT = ord.impactT != null ? Number(ord.impactT) : (ord.impact_t != null ? Number(ord.impact_t) : null);
  const flightS = (endPos && impactT != null && ord.t != null && impactT >= Number(ord.t))
    ? Math.max(0.2, impactT - Number(ord.t))
    : null;

  ctx.save();
  if (k === "smoke" && ageS <= 52) {
    // Static real-world smoke cloud (~13m radius on terrain, matching Arma M18 smoke relative to buildings)
    const fade = ageS < 3 ? (ageS / 3) : Math.max(0, 1 - (ageS - 3) / 49);
    const baseR = Math.max(2.5, 13 * scale);
    const puffs: readonly [number, number, number][] = [[0, 0, 1], [0.42, -0.25, 0.72], [-0.38, 0.22, 0.75], [0.18, 0.38, 0.65]];
    for (const [ox, oy, rm] of puffs) {
      ctx.beginPath();
      ctx.arc(sx + ox * baseR, sy + oy * baseR, baseR * rm, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${rgb}, ${(0.30 * fade).toFixed(3)})`;
      ctx.fill();
    }
    ctx.strokeStyle = `rgba(${rgb}, ${(0.72 * fade).toFixed(3)})`;
    ctx.lineWidth = Math.max(0.8, Math.min(1.4, baseR * 0.12));
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.arc(sx, sy, baseR * 0.9, 0, Math.PI * 2);
    ctx.stroke();
    if (ageS < 18 && scale >= 0.14) {
      ctx.setLineDash([]);
      drawOrdHaloText(ctx, `SMOKE (${ord.col || "white"})`, sx, sy - baseR - 4, `rgba(${rgb}, ${(0.95 * fade).toFixed(3)})`, "600 9px 'IBM Plex Mono', monospace");
    }
  } else if (k === "flare" && ageS <= 38) {
    const fade = Math.max(0, 1 - ageS / 38);
    const rad = Math.max(12, Math.min(54, 65 * scale));
    const grad = ctx.createRadialGradient(sx, sy, 2, sx, sy, rad);
    grad.addColorStop(0, `rgba(${rgb}, ${(0.7 * fade).toFixed(3)})`);
    grad.addColorStop(1, `rgba(${rgb}, 0)`);
    ctx.fillStyle = grad;
    ctx.beginPath(); ctx.arc(sx, sy, rad, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = `rgba(255, 255, 255, ${(0.95 * fade).toFixed(3)})`;
    ctx.beginPath(); ctx.arc(sx, sy, 3.2, 0, Math.PI * 2); ctx.fill();
  } else if (k === "rocket" || k === "shell" || k === "cannon") {
    const maxAge = Math.max(k === "cannon" ? 7 : 10, (flightS || 0) + 7);
    if (ageS <= maxAge) {
      const lbl = ordnanceLabel(k, ord);
      const lineRgb = k === "cannon" ? "251, 191, 36" : k === "shell" ? "250, 204, 21" : "249, 115, 22";
      const tipCol = k === "cannon" ? "#fef08a" : k === "shell" ? "#fef9c3" : "#fde047";
      const postImpact = flightS != null ? Math.max(0, ageS - flightS) : ageS;
      const fade = flightS != null
        ? (ageS < flightS ? 1 : Math.max(0, 1 - postImpact / 7))
        : Math.max(0, 1 - ageS / maxAge);

      let ex: number;
      let ey: number;
      if (endPos) {
        const [tx, ty] = worldToScreen(endPos[0] ?? 0, endPos[1] ?? 0);
        const prog = flightS != null ? Math.min(1, ageS / flightS) : 1;
        ex = sx + (tx - sx) * prog;
        ey = sy + (ty - sy) * prog;
      } else {
        const radAng = (((ord.dir || 0) - 90) * Math.PI) / 180;
        const len = (k === "cannon" ? 42 : 28) + ageS * 4;
        ex = sx + Math.cos(radAng) * len;
        ey = sy + Math.sin(radAng) * len;
      }

      ctx.strokeStyle = `rgba(${lineRgb}, ${fade.toFixed(3)})`;
      ctx.lineWidth = k === "cannon" ? 2.2 : k === "shell" ? 2.0 : 2.4;
      if (k === "cannon") ctx.setLineDash([7, 4]);
      ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(ex, ey); ctx.stroke();
      ctx.setLineDash([]);

      if (endPos && (flightS == null || ageS >= flightS)) {
        const impR = 4 + Math.min(20, postImpact * 3.2);
        ctx.strokeStyle = `rgba(${lineRgb}, ${(fade * 0.9).toFixed(3)})`;
        ctx.fillStyle = `rgba(${lineRgb}, ${(fade * 0.22).toFixed(3)})`;
        ctx.lineWidth = 1.8;
        ctx.beginPath(); ctx.arc(ex, ey, impR, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      } else {
        ctx.fillStyle = tipCol;
        ctx.globalAlpha = fade;
        ctx.beginPath(); ctx.arc(ex, ey, 3.0, 0, Math.PI * 2); ctx.fill();
        ctx.globalAlpha = 1;
      }
      if ((flightS != null ? postImpact : ageS) < 5) {
        drawOrdHaloText(ctx, lbl, ex, ey - 8, tipCol);
      }
    }
  } else if (k === "bomb") {
    const maxAge = Math.max(14, (flightS || 0) + 12);
    if (ageS <= maxAge) {
      const postImpact = flightS != null ? Math.max(0, ageS - flightS) : ageS;
      const fade = flightS != null
        ? (ageS < flightS ? 1 : Math.max(0, 1 - postImpact / 12))
        : Math.max(0, 1 - ageS / maxAge);
      let bx = sx;
      let by = sy;
      if (endPos) {
        const [tx, ty] = worldToScreen(endPos[0] ?? 0, endPos[1] ?? 0);
        ctx.strokeStyle = `rgba(251, 146, 60, ${(fade * 0.55).toFixed(3)})`;
        ctx.lineWidth = 1.4;
        ctx.setLineDash([4, 4]);
        ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(tx, ty); ctx.stroke();
        ctx.setLineDash([]);
        const prog = flightS != null ? Math.min(1, ageS / flightS) : 1;
        bx = sx + (tx - sx) * prog;
        by = sy + (ty - sy) * prog;
      }
      if (!endPos || flightS == null || ageS >= flightS) {
        const r = 9 + Math.min(34, postImpact * 3.0);
        ctx.strokeStyle = `rgba(249, 115, 22, ${fade.toFixed(3)})`;
        ctx.fillStyle = `rgba(249, 115, 22, ${(0.24 * fade).toFixed(3)})`;
        ctx.lineWidth = 2.2;
        ctx.beginPath(); ctx.arc(bx, by, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        if (postImpact < 7) drawOrdHaloText(ctx, "BOMB", bx, by - r - 4, "#fdba74");
      } else {
        ctx.fillStyle = "#fdba74";
        ctx.beginPath(); ctx.arc(bx, by, 3.5, 0, Math.PI * 2); ctx.fill();
        drawOrdHaloText(ctx, "BOMB", bx, by - 7, "#fdba74");
      }
    }
  } else if (k === "mortar") {
    const maxAge = Math.max(14, (flightS || 0) + 12);
    if (ageS <= maxAge) {
      const postImpact = flightS != null ? Math.max(0, ageS - flightS) : ageS;
      const fade = flightS != null
        ? (ageS < flightS ? 1 : Math.max(0, 1 - postImpact / 12))
        : Math.max(0, 1 - ageS / maxAge);
      let mx = sx;
      let my = sy;
      if (endPos) {
        const [tx, ty] = worldToScreen(endPos[0] ?? 0, endPos[1] ?? 0);
        ctx.strokeStyle = `rgba(250, 204, 21, ${(fade * 0.48).toFixed(3)})`;
        ctx.lineWidth = 1.4;
        ctx.setLineDash([4, 4]);
        ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(tx, ty); ctx.stroke();
        ctx.setLineDash([]);
        if (ageS < 3) {
          ctx.strokeStyle = `rgba(250, 204, 21, ${(1 - ageS / 3).toFixed(3)})`;
          ctx.lineWidth = 1.6;
          ctx.beginPath(); ctx.arc(sx, sy, 4 + ageS * 2.5, 0, Math.PI * 2); ctx.stroke();
        }
        const prog = flightS != null ? Math.min(1, ageS / flightS) : 1;
        mx = sx + (tx - sx) * prog;
        my = sy + (ty - sy) * prog;
      }
      if (!endPos || flightS == null || ageS >= flightS) {
        const r = 8 + Math.min(30, postImpact * 2.2);
        ctx.strokeStyle = `rgba(250, 204, 21, ${fade.toFixed(3)})`;
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(mx, my, r, 0, Math.PI * 2); ctx.stroke();
        ctx.beginPath(); ctx.arc(mx, my, r * 0.55, 0, Math.PI * 2); ctx.stroke();
        if (postImpact < 6) {
          drawOrdHaloText(ctx, "MORTAR", mx, my - r - 4, `rgba(254, 240, 138, ${fade.toFixed(3)})`);
        }
      } else {
        ctx.fillStyle = "#fde047";
        ctx.beginPath(); ctx.arc(mx, my, 3.2, 0, Math.PI * 2); ctx.fill();
        drawOrdHaloText(ctx, "MORTAR", mx, my - 7, "#fef08a");
      }
    }
  } else if (k === "grenade" && ageS <= 8) {
    const fade = Math.max(0, 1 - ageS / 8);
    const r = 5 + ageS * 2.5;
    const isFlash = ordnanceLabel(k, ord) === "FLASH";
    const gRgb = isFlash ? "224, 242, 254" : "251, 146, 60";
    ctx.strokeStyle = `rgba(${gRgb}, ${fade.toFixed(3)})`;
    ctx.fillStyle = `rgba(${gRgb}, ${(0.25 * fade).toFixed(3)})`;
    ctx.lineWidth = 1.8;
    ctx.beginPath(); ctx.arc(sx, sy, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    if (isFlash && ageS < 4 && scale >= 0.14) {
      drawOrdHaloText(ctx, "FLASH", sx, sy - r - 4, `rgba(224, 242, 254, ${fade.toFixed(3)})`, "600 9px 'IBM Plex Mono', monospace");
    }
  }
  ctx.restore();
}

export function drawScaleBar(ctx: CanvasRenderingContext2D, canvas: HTMLCanvasElement, scale: number): void {
  if (!scale || scale <= 0) return;
  const steps = [25, 50, 100, 250, 500, 1000, 2000, 5000, 10000];
  let meters = 500;
  for (const st of steps) {
    const px = st * scale;
    if (px >= 72 && px <= 190) { meters = st; break; }
    if (px < 72) meters = st;
  }
  const pxW = Math.max(36, Math.min(220, meters * scale));
  const x1 = canvas.width - 14;
  const x0 = x1 - pxW;
  const y = canvas.height - 18;

  ctx.save();
  ctx.fillStyle = "rgba(10, 16, 24, 0.84)";
  ctx.strokeStyle = "rgba(35, 51, 72, 0.9)";
  ctx.lineWidth = 1;
  ctx.fillRect(x0 - 8, y - 20, pxW + 16, 28);
  ctx.strokeRect(x0 - 8, y - 20, pxW + 16, 28);

  ctx.strokeStyle = "#cbd5e1";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(x0, y - 5); ctx.lineTo(x0, y);
  ctx.lineTo(x1, y); ctx.lineTo(x1, y - 5);
  ctx.moveTo((x0 + x1) / 2, y - 3); ctx.lineTo((x0 + x1) / 2, y);
  ctx.stroke();

  ctx.fillStyle = "#e2ebf5";
  ctx.font = "600 10px 'IBM Plex Mono', monospace";
  ctx.textAlign = "center";
  const lbl = meters >= 1000 ? `${meters / 1000} km` : `${meters} m`;
  ctx.fillText(lbl, (x0 + x1) / 2, y - 8);
  ctx.restore();
}

function sampleElev(atlas: AtlasElevData | null | undefined, wx: number, wy: number): number {
  if (!atlas || !atlas._elev || !atlas.grid) return 0;
  const g = atlas.grid;
  const ix = Math.max(0, Math.min(g.nx - 1, Math.round(wx / g.step)));
  const iy = Math.max(0, Math.min(g.ny - 1, Math.round(wy / g.step)));
  return atlas._elev[iy * g.nx + ix] ?? 0;
}

export function drawRulerAndLosProfile(
  ctx: CanvasRenderingContext2D,
  canvas: HTMLCanvasElement,
  ruler: RulerState | null | undefined,
  worldToScreen: WorldToScreenFn,
  atlas: AtlasElevData | null | undefined,
): void {
  if (!ruler || !ruler.a || !ruler.b) return;
  const [ax, ay] = ruler.a;
  const [bx, by] = ruler.b;
  const dist = Math.hypot(bx - ax, by - ay);
  if (dist < 1) return;

  const [sax, say] = worldToScreen(ax, ay);
  const [sbx, sby] = worldToScreen(bx, by);
  const az = ((Math.atan2(bx - ax, by - ay) * 180) / Math.PI + 360) % 360;
  const hasElev = Boolean(atlas && atlas._elev);
  const eA = hasElev ? sampleElev(atlas, ax, ay) : 0;
  const eB = hasElev ? sampleElev(atlas, bx, by) : 0;
  const dElev = Math.round(eB - eA);

  // Sample 64 terrain points along segment for LOS check (+2m eye height)
  const N = 64;
  const prof: { f: number; th: number; losH: number }[] = [];
  let blockedIdx = -1;
  let maxBlockDiff = 0;
  let minE = Math.min(eA, eB);
  let maxE = Math.max(eA, eB);
  if (hasElev) {
    for (let i = 0; i <= N; i++) {
      const f = i / N;
      const wx = ax + (bx - ax) * f;
      const wy = ay + (by - ay) * f;
      const th = sampleElev(atlas, wx, wy);
      const losH = (eA + 2) + ((eB + 2) - (eA + 2)) * f;
      prof.push({ f, th, losH });
      if (th < minE) minE = th;
      if (th > maxE) maxE = th;
      if (i > 1 && i < N - 1 && th > losH + 1.5) {
        const over = th - losH;
        if (over > maxBlockDiff) {
          maxBlockDiff = over;
          blockedIdx = i;
        }
      }
    }
  }

  const clear = blockedIdx < 0;
  const lineCol = hasElev ? (clear ? "#22c55e" : "#ef4444") : "#38bdf8";

  ctx.save();
  ctx.strokeStyle = lineCol;
  ctx.lineWidth = 2.2;
  ctx.setLineDash([6, 4]);
  ctx.beginPath(); ctx.moveTo(sax, say); ctx.lineTo(sbx, sby); ctx.stroke();
  ctx.setLineDash([]);

  for (const [px, py] of [[sax, say], [sbx, sby]] as const) {
    ctx.fillStyle = lineCol;
    ctx.beginPath(); ctx.arc(px, py, 4, 0, Math.PI * 2); ctx.fill();
  }

  if (!clear && blockedIdx > 0) {
    const bf = blockedIdx / N;
    const [mx, my] = worldToScreen(ax + (bx - ax) * bf, ay + (by - ay) * bf);
    ctx.strokeStyle = "#facc15";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(mx - 5, my - 5); ctx.lineTo(mx + 5, my + 5);
    ctx.moveTo(mx + 5, my - 5); ctx.lineTo(mx - 5, my + 5);
    ctx.stroke();
  }

  const dTxt = dist >= 1000 ? `${(dist / 1000).toFixed(2)} km` : `${Math.round(dist)} m`;
  const eTxt = hasElev ? ` · Δ${dElev >= 0 ? "+" : ""}${dElev}m` : "";
  const tag = `${dTxt} · ${String(Math.round(az)).padStart(3, "0")}°${eTxt}`;
  const midX = (sax + sbx) / 2;
  const midY = (say + sby) / 2 - 12;
  ctx.font = "600 11px 'IBM Plex Mono', monospace";
  const tw = ctx.measureText(tag).width;
  ctx.fillStyle = "rgba(8, 13, 20, 0.9)";
  ctx.fillRect(midX - tw / 2 - 6, midY - 11, tw + 12, 18);
  ctx.strokeStyle = lineCol;
  ctx.lineWidth = 1;
  ctx.strokeRect(midX - tw / 2 - 6, midY - 11, tw + 12, 18);
  ctx.fillStyle = "#e2ebf5";
  ctx.textAlign = "center";
  ctx.fillText(tag, midX, midY + 2);

  // 2D Terrain Elevation & LOS Profile Panel (top-right)
  if (hasElev && prof.length > 2) {
    const pw = 248;
    const ph = 92;
    const bx0 = canvas.width - pw - 14;
    const by0 = 56;
    ctx.fillStyle = "rgba(9, 15, 23, 0.92)";
    ctx.strokeStyle = lineCol;
    ctx.lineWidth = 1.2;
    ctx.fillRect(bx0, by0, pw, ph);
    ctx.strokeRect(bx0, by0, pw, ph);

    ctx.font = "600 10px 'IBM Plex Mono', monospace";
    ctx.textAlign = "left";
    ctx.fillStyle = clear ? "#86efac" : "#fca5a5";
    const losLbl = clear ? "LOS CLEAR (+2m eye)" : `BLOCKED @ ${Math.round((blockedIdx / N) * dist)}m`;
    ctx.fillText(losLbl, bx0 + 8, by0 + 14);
    ctx.textAlign = "right";
    ctx.fillStyle = "#94a3b8";
    ctx.fillText(`${Math.round(eA)}m -> ${Math.round(eB)}m`, bx0 + pw - 8, by0 + 14);

    const gx0 = bx0 + 8;
    const gy0 = by0 + 22;
    const gw = pw - 16;
    const gh = ph - 30;
    const spanE = Math.max(20, (maxE + 6) - (minE - 4));
    const yFor = (h: number): number => gy0 + gh - ((h - (minE - 4)) / spanE) * gh;

    // Terrain polygon
    ctx.beginPath();
    ctx.moveTo(gx0, gy0 + gh);
    for (const pt of prof) {
      ctx.lineTo(gx0 + pt.f * gw, yFor(pt.th));
    }
    ctx.lineTo(gx0 + gw, gy0 + gh);
    ctx.closePath();
    ctx.fillStyle = "rgba(74, 130, 88, 0.42)";
    ctx.fill();
    ctx.strokeStyle = "#86efac";
    ctx.lineWidth = 1.3;
    ctx.stroke();

    // Sightline
    ctx.beginPath();
    ctx.moveTo(gx0, yFor(eA + 2));
    ctx.lineTo(gx0 + gw, yFor(eB + 2));
    ctx.strokeStyle = lineCol;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([4, 3]);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  ctx.restore();
}

function closeBitmap(img: ImageBitmap | HTMLImageElement | null): void {
  if (img && "close" in img && typeof img.close === "function") {
    try { img.close(); } catch { /* ignore */ }
  }
}

export function createTileManager(onTileLoaded?: () => void, opts?: TileManagerOptions): TileManager {
  const cache = new Map<string, TileCacheEntry>();
  const maxEntries = (opts && opts.maxEntries) || 480;
  const basePath = (opts && opts.basePath) || "/api/tiles";
  let meta: TileMeta | null = null;

  function requestTile(world: string, layer: string, z: number, x: number, y: number, ext: string): TileCacheEntry {
    const key = `${world}/${layer}/${z}/${x}/${y}.${ext}`;
    const existing = cache.get(key);
    if (existing) {
      cache.delete(key);
      cache.set(key, existing);
      return existing;
    }
    if (cache.size >= maxEntries) {
      const oldest = cache.keys().next().value;
      if (oldest !== undefined) {
        const oldEntry = cache.get(oldest);
        if (oldEntry) closeBitmap(oldEntry.img);
        cache.delete(oldest);
      }
    }
    const entry: TileCacheEntry = { status: "loading", img: null };
    cache.set(key, entry);
    fetch(`${basePath}/${encodeURIComponent(world)}/${encodeURIComponent(layer)}/${z}/${x}/${y}.${ext}`)
      .then((resp) => {
        if (resp.status === 204 || !resp.ok) {
          entry.status = "empty";
          if (onTileLoaded) onTileLoaded();
          return null;
        }
        return resp.blob();
      })
      .then((blob) => {
        if (!blob) return;
        if (typeof createImageBitmap === "function") {
          return createImageBitmap(blob).then((bmp) => {
            entry.img = bmp;
            entry.status = "ok";
            if (onTileLoaded) onTileLoaded();
          });
        }
        const url = URL.createObjectURL(blob);
        const im = new Image();
        im.onload = () => {
          URL.revokeObjectURL(url);
          entry.img = im;
          entry.status = "ok";
          if (onTileLoaded) onTileLoaded();
        };
        im.onerror = () => {
          URL.revokeObjectURL(url);
          entry.status = "empty";
        };
        im.src = url;
        return;
      })
      .catch(() => { entry.status = "empty"; });
    return entry;
  }

  function clear(): void {
    for (const e of cache.values()) {
      closeBitmap(e.img);
    }
    cache.clear();
  }

  function setMeta(nextMeta: TileMeta | null): void {
    clear();
    meta = nextMeta || null;
    if (!meta || !Array.isArray(meta.layers)) return;
    const world = String(meta.world || "altis").toLowerCase();
    const layer = meta.layers.includes("topo") ? "topo" : meta.layers[0];
    if (!layer) return;
    const ext = (meta.layerExts && meta.layerExts[layer]) || meta.ext || "webp";
    const maxZ = Math.min(2, Number(meta.maxZoom ?? 0));
    // Warm overview pyramid (z=0..2) so deep-ocean & zoom-transition ancestor fallback is instant
    for (let z = 0; z <= maxZ; z++) {
      const n = 1 << z;
      for (let ty = 0; ty < n; ty++) {
        for (let tx = 0; tx < n; tx++) {
          requestTile(world, layer, z, tx, ty, ext);
        }
      }
    }
  }

  function drawBase(
    ctx: CanvasRenderingContext2D,
    canvas: HTMLCanvasElement,
    cam: CameraState,
    worldToScreen: WorldToScreenFn,
    screenToWorld: ScreenToWorldFn,
    mapStyle: MapStyle,
    fallbackWorld: string,
    fallbackWs: number,
  ): DrawBaseResult {
    if (!meta) return { drawn: false, zoom: 0, gridStep: null };
    const layer = mapStyle === "sat" ? "sat" : "topo";
    if (!Array.isArray(meta.layers) || !meta.layers.includes(layer)) {
      return { drawn: false, zoom: 0, gridStep: null };
    }

    const world = String(meta.world || fallbackWorld || "altis").toLowerCase();
    const ws = Number(meta.worldSize || fallbackWs || 30720);
    const worldSpan = Number(meta.worldSpan || ws);
    const tileSize = Number(meta.tileSize || 256);
    const maxZoom = Number(meta.maxZoom ?? 6);
    const ext = (meta.layerExts && meta.layerExts[layer]) || meta.ext || "webp";
    const yOrigin = meta.yOrigin || "top";

    const rawZ = Math.ceil(Math.log2(Math.max(1e-6, (cam.scale * worldSpan) / tileSize)));
    const z = Math.max(0, Math.min(maxZoom, rawZ));
    const n = 1 << z;
    const tileM = worldSpan / n;

    const [wxMin, wyTopView] = screenToWorld(0, 0);
    const [wxMax, wyBotView] = screenToWorld(canvas.width, canvas.height);

    const tx0 = Math.max(0, Math.floor(wxMin / tileM));
    const tx1 = Math.min(n - 1, Math.floor(wxMax / tileM));
    let ty0: number;
    let ty1: number;
    if (yOrigin === "top") {
      ty0 = Math.max(0, Math.floor((ws - wyTopView) / tileM));
      ty1 = Math.min(n - 1, Math.floor((ws - wyBotView) / tileM));
    } else {
      ty0 = Math.max(0, Math.floor(wyBotView / tileM));
      ty1 = Math.min(n - 1, Math.floor(wyTopView / tileM));
    }

    ctx.save();
    if (mapStyle === "topodark") {
      ctx.filter = "invert(0.88) hue-rotate(180deg) saturate(0.75) brightness(0.90)";
    }
    // Seamless native ocean fill inside world bounds so skipped open-sea tiles blend invisibly
    const [bx0, byTop] = worldToScreen(0, ws);
    const [bx1, byBot] = worldToScreen(ws, 0);
    ctx.fillStyle = meta.oceanColor || "#94a8c3";
    ctx.fillRect(bx0, byTop, bx1 - bx0, byBot - byTop);

    ctx.imageSmoothingEnabled = true;

    for (let ty = ty0; ty <= ty1; ty++) {
      for (let tx = tx0; tx <= tx1; tx++) {
        const wx0 = tx * tileM;
        const wx1 = (tx + 1) * tileM;
        const wy1 = yOrigin === "top" ? (ws - ty * tileM) : ((ty + 1) * tileM);
        const wy0 = yOrigin === "top" ? (ws - (ty + 1) * tileM) : (ty * tileM);
        const [sx0, syTop] = worldToScreen(wx0, wy1);
        const [sx1, syBot] = worldToScreen(wx1, wy0);
        const entry = requestTile(world, layer, z, tx, ty, ext);
        if (entry.status === "ok" && entry.img) {
          ctx.drawImage(entry.img, sx0, syTop, sx1 - sx0 + 0.6, syBot - syTop + 0.6);
        } else {
          // Both loading and skipped deep-ocean (204) tiles fall back cleanly to nearest cached ancestor
          let drewAncestor = false;
          for (let pz = z - 1; pz >= 0; pz--) {
            const shift = z - pz;
            const px = tx >> shift;
            const py = ty >> shift;
            const pEntry = cache.get(`${world}/${layer}/${pz}/${px}/${py}.${ext}`);
            if (pEntry && pEntry.status === "ok" && pEntry.img) {
              const subN = 1 << shift;
              const subX = tx - (px << shift);
              const subY = ty - (py << shift);
              const sw = pEntry.img.width / subN;
              const sh = pEntry.img.height / subN;
              ctx.drawImage(pEntry.img, subX * sw, subY * sh, sw, sh, sx0, syTop, sx1 - sx0 + 0.6, syBot - syTop + 0.6);
              drewAncestor = true;
              break;
            }
          }
          if (!drewAncestor && entry.status === "empty" && z > 3) {
            // Ensure full-ocean z=3 ancestor is requested for open-sea areas
            const shift3 = z - 3;
            requestTile(world, layer, 3, tx >> shift3, ty >> shift3, ext);
          }
        }
      }
    }
    ctx.restore();

    const nativeGrids = meta.nativeGridZooms || null;
    const rawStep = nativeGrids ? nativeGrids[String(z)] : undefined;
    const gStep = rawStep ? Number(rawStep) : null;
    return { drawn: true, zoom: z, gridStep: gStep };
  }

  return {
    getMeta: () => meta,
    setMeta,
    clear,
    drawBase,
  };
}

export function drawGridOverlay(
  ctx: CanvasRenderingContext2D,
  canvas: HTMLCanvasElement,
  worldToScreen: WorldToScreenFn,
  screenToWorld: ScreenToWorldFn,
  worldSize: number,
  scale: number,
  opts?: GridOverlayOptions,
): void {
  const o = opts || {};
  const drawLines = Boolean(o.drawLines);
  const lightMap = Boolean(o.lightMap);
  const topInset = o.topInset != null ? o.topInset : 52;
  const bottomInset = o.bottomInset != null ? o.bottomInset : 44;

  let step = o.gridStep ? Number(o.gridStep) : 0;
  if (!step) {
    if (100 * scale >= 48) step = 100;
    else if (1000 * scale >= 42) step = 1000;
    else step = 10000;
  }
  // Avoid overlapping labels if zoomed slightly out before tier transition
  while (step < 10000 && step * scale < 28) {
    step *= 10;
  }

  const [wxMinRaw, wyTopRaw] = screenToWorld(0, 0);
  const [wxMaxRaw, wyBotRaw] = screenToWorld(canvas.width, canvas.height);
  const xStart = Math.max(0, Math.floor(wxMinRaw / step) * step);
  const xEnd = Math.min(worldSize, Math.ceil(wxMaxRaw / step) * step);
  const yStart = Math.max(0, Math.floor(wyBotRaw / step) * step);
  const yEnd = Math.min(worldSize, Math.ceil(wyTopRaw / step) * step);
  if (xStart > xEnd || yStart > yEnd) return;

  const [worldLeft, worldTop] = worldToScreen(0, worldSize);
  const [worldRight, worldBot] = worldToScreen(worldSize, 0);
  const clipX0 = Math.max(0, worldLeft);
  const clipX1 = Math.min(canvas.width, worldRight);
  const clipY0 = Math.max(0, worldTop);
  const clipY1 = Math.min(canvas.height, worldBot);
  if (clipX1 <= clipX0 + 8 || clipY1 <= clipY0 + 8) return;

  const majorStep = step * 10;
  const digits = step === 100 ? 3 : step === 1000 ? 2 : 1;
  const fmtGrid = (val: number): string => String(Math.floor(val / step)).padStart(digits, "0");

  ctx.save();
  if (drawLines) {
    for (let gx = xStart; gx <= xEnd; gx += step) {
      const [sx] = worldToScreen(gx, 0);
      if (sx < clipX0 - 1 || sx > clipX1 + 1) continue;
      const isMaj = gx % majorStep === 0;
      ctx.strokeStyle = lightMap
        ? (isMaj ? "rgba(18, 28, 12, 0.42)" : "rgba(18, 28, 12, 0.22)")
        : (isMaj ? "rgba(148, 178, 208, 0.28)" : "rgba(148, 178, 208, 0.13)");
      ctx.lineWidth = isMaj ? 1.2 : 0.8;
      ctx.beginPath();
      ctx.moveTo(sx, clipY0);
      ctx.lineTo(sx, clipY1);
      ctx.stroke();
    }
    for (let gy = yStart; gy <= yEnd; gy += step) {
      const [, sy] = worldToScreen(0, gy);
      if (sy < clipY0 - 1 || sy > clipY1 + 1) continue;
      const isMaj = gy % majorStep === 0;
      ctx.strokeStyle = lightMap
        ? (isMaj ? "rgba(18, 28, 12, 0.42)" : "rgba(18, 28, 12, 0.22)")
        : (isMaj ? "rgba(148, 178, 208, 0.28)" : "rgba(148, 178, 208, 0.13)");
      ctx.lineWidth = isMaj ? 1.2 : 0.8;
      ctx.beginPath();
      ctx.moveTo(clipX0, sy);
      ctx.lineTo(clipX1, sy);
      ctx.stroke();
    }
  }

  // Arma-style viewport-edge MGRS coordinate labels aligned to exact grid lines
  const lblFill = lightMap ? "rgba(20, 24, 20, 0.90)" : "rgba(210, 224, 240, 0.86)";
  const lblHalo = lightMap ? "rgba(232, 234, 226, 0.82)" : "rgba(9, 13, 19, 0.84)";
  const tickCol = lightMap ? "rgba(20, 28, 18, 0.55)" : "rgba(160, 184, 210, 0.45)";
  const cellPx = step * scale;
  const minSpacingPx = 30;
  const labelEvery = cellPx >= minSpacingPx ? 1 : Math.ceil(minSpacingPx / Math.max(1, cellPx));

  const drawLbl = (txt: string, x: number, y: number, align: CanvasTextAlign, bold: boolean): void => {
    ctx.font = `${bold ? "700" : "600"} 10px 'IBM Plex Mono', monospace`;
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.strokeStyle = lblHalo;
    ctx.lineWidth = 3.2;
    ctx.lineJoin = "round";
    ctx.strokeText(txt, x, y);
    ctx.fillStyle = lblFill;
    ctx.fillText(txt, x, y);
  };

  // Eastings (X) along top edge (clear of floating toolbar) and bottom edge (clear of legend & scale bar)
  const botY = Math.min(clipY1, canvas.height) - 10;
  const topEdge = Math.max(clipY0, topInset - 10);
  const topY = topEdge + 10;
  const drawTopRow = topY < Math.min(clipY1, canvas.height) - 24;
  const drawBottomRow = botY > topY + 60;
  for (let gx = xStart; gx < xEnd; gx += step) {
    const idx = Math.round(gx / step);
    if (idx % labelEvery !== 0) continue;
    const [sxLine] = worldToScreen(gx, 0);
    const sxMid = sxLine + cellPx * 0.5;
    if (sxMid < Math.max(clipX0 + 28, 36) || sxMid > Math.min(clipX1 - 28, canvas.width - 36)) continue;
    const txt = fmtGrid(gx);
    const isMaj = gx % majorStep === 0;
    if (drawTopRow) {
      drawLbl(txt, sxMid, topY, "center", isMaj);
    }
    if (drawBottomRow && sxMid > 260 && sxMid < canvas.width - 170) {
      drawLbl(txt, sxMid, botY, "center", isMaj);
    }
    if (sxLine >= clipX0 && sxLine <= clipX1 && sxLine > 32 && sxLine < canvas.width - 32) {
      ctx.strokeStyle = tickCol;
      ctx.lineWidth = 1;
      ctx.beginPath();
      if (drawTopRow) {
        ctx.moveTo(sxLine, topEdge);
        ctx.lineTo(sxLine, topEdge + 5);
      }
      if (drawBottomRow && sxLine > 250 && sxLine < canvas.width - 160) {
        ctx.moveTo(sxLine, Math.min(clipY1, canvas.height));
        ctx.lineTo(sxLine, Math.min(clipY1, canvas.height) - 5);
      }
      ctx.stroke();
    }
  }

  // Northings (Y) along left & right edges (clear of top Eastings row & bottom corners)
  const leftX = Math.max(clipX0, 0) + 6;
  const rightX = Math.min(clipX1, canvas.width) - 6;
  const showRight = (rightX - leftX) > 220;
  const northingMinY = drawTopRow ? (topY + 14) : Math.max(clipY0 + 18, topInset);
  const northingMaxY = Math.min(clipY1 - 18, canvas.height - bottomInset);
  for (let gy = yStart; gy < yEnd; gy += step) {
    const idx = Math.round(gy / step);
    if (idx % labelEvery !== 0) continue;
    const [, syLine] = worldToScreen(0, gy);
    const syMid = syLine - cellPx * 0.5;
    if (syMid < northingMinY || syMid > northingMaxY) continue;
    const txt = fmtGrid(gy);
    const isMaj = gy % majorStep === 0;
    drawLbl(txt, leftX, syMid, "left", isMaj);
    if (showRight) {
      drawLbl(txt, rightX, syMid, "right", isMaj);
    }
  }
  ctx.restore();
}
