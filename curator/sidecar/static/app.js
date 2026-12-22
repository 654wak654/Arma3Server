import * as G from "./tactical_gfx.js";
function byId(id) {
    const el = document.getElementById(id);
    if (!el)
        throw new Error(`Missing element #${id}`);
    return el;
}
const canvas = byId("mapCanvas");
const ctxOrNull = canvas.getContext("2d");
if (!ctxOrNull)
    throw new Error("2D canvas context unavailable");
const ctx = ctxOrNull;
let atlas = null;
let loadedWorld = "";
let terrainCanvas = null;
let tileMeta = null;
let mapStyle = "vector";
const tileMgr = G.createTileManager(() => draw(), { maxEntries: 480 });
let state = null;
let layerMode = "BOTH";
let sidebarTab = "FEED";
let hoveredProposalId = null;
const baseTitle = document.title;
// Assistant alerts (opt-in audio chime + background browser Notification)
let alertsEnabled = false;
let audioCtx = null;
const seenPendingIds = new Set();
let pendingInitialized = false;
// Camera state in world meters
const cam = { x: 15360, y: 15360, scale: 0.03 };
let dragging = false;
let dragStart = { x: 0, y: 0, cx: 0, cy: 0 };
let rulerMode = false;
let ruler = null;
// Replay mode
let replayMode = false;
let replayFrames = [];
let replayTimer = null;
let replayPlaying = false;
const ROLE_COLORS = {
    MOBILE_RESERVE: "#ef4444",
    SCREEN_PATROL: "#f97316",
    LOCKED: "#94a3b8",
    FIRE_SUPPORT: "#eab308",
    SCRIPTED_QRF: "#ec4899",
    CIVILIAN: "#c084fc",
    FRIENDLY: "#3b82f6",
};
function actionTargetPos(act, includeFrom = false) {
    if (!act)
        return null;
    return act.to_pos || act.pos || act.center_pos || act.avoid_pos || (includeFrom ? act.from_pos : null) || null;
}
function panTo(pt) {
    cam.x = pt[0] ?? cam.x;
    cam.y = pt[1] ?? cam.y;
    if (cam.scale < 0.08)
        cam.scale = 0.12;
    draw();
}
function worldSize() {
    if (atlas && atlas.worldSize)
        return atlas.worldSize;
    if (state && state.world_size)
        return state.world_size;
    return 30720;
}
function playAlertChime() {
    if (!alertsEnabled)
        return;
    try {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC)
            return;
        if (!audioCtx)
            audioCtx = new AC();
        if (audioCtx.state === "suspended")
            void audioCtx.resume();
        const t0 = audioCtx.currentTime;
        for (const [offset, freq] of [[0, 880], [0.11, 1175]]) {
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
    }
    catch { /* audio blocked or unavailable */ }
}
function notifyPendingProposals(st) {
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
    if (fresh.length === 0)
        return;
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
function syncMapStyleOptions() {
    const sel = document.getElementById("mapStyleSel");
    if (!sel)
        return;
    const layers = new Set((tileMeta && Array.isArray(tileMeta.layers)) ? tileMeta.layers : []);
    const hasTopo = layers.has("topo");
    const hasSat = layers.has("sat");
    for (const opt of sel.options) {
        if (opt.value === "topodark" || opt.value === "topo") {
            opt.hidden = !hasTopo;
            opt.disabled = !hasTopo;
        }
        else if (opt.value === "sat") {
            opt.hidden = !hasSat;
            opt.disabled = !hasSat;
        }
    }
    if ((mapStyle === "topo" || mapStyle === "topodark") && !hasTopo)
        mapStyle = "vector";
    if (mapStyle === "sat" && !hasSat)
        mapStyle = "vector";
    sel.classList.toggle("hidden", !hasTopo && !hasSat);
    sel.value = mapStyle;
}
async function loadAtlasForWorld(worldName) {
    const target = (worldName || "Altis").trim();
    if (!target || target.toLowerCase() === loadedWorld.toLowerCase())
        return;
    loadedWorld = target;
    tileMeta = null;
    tileMgr.clear();
    const [atlasRes, tilesRes] = await Promise.allSettled([
        fetch(`/api/atlas?world=${encodeURIComponent(target)}`),
        fetch(`/api/tiles/meta?world=${encodeURIComponent(target)}`),
    ]);
    if (atlasRes.status === "fulfilled" && atlasRes.value.ok) {
        atlas = (await atlasRes.value.json());
        terrainCanvas = buildTerrainCanvas(atlas);
    }
    else {
        atlas = null;
        terrainCanvas = null;
    }
    if (tilesRes.status === "fulfilled" && tilesRes.value.ok) {
        tileMeta = (await tilesRes.value.json());
        tileMgr.setMeta(tileMeta);
        if (mapStyle === "vector" && Array.isArray(tileMeta.layers)) {
            if (tileMeta.layers.includes("topo"))
                mapStyle = "topo";
            else if (tileMeta.layers.includes("sat"))
                mapStyle = "sat";
        }
    }
    syncMapStyleOptions();
    fitFullMap();
}
function fmtTime(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `T+${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}
function worldToScreen(wx, wy) {
    const cx = canvas.width / 2;
    const cy = canvas.height / 2;
    return [cx + (wx - cam.x) * cam.scale, cy - (wy - cam.y) * cam.scale];
}
function screenToWorld(sx, sy) {
    const cx = canvas.width / 2;
    const cy = canvas.height / 2;
    return [cam.x + (sx - cx) / cam.scale, cam.y - (sy - cy) / cam.scale];
}
function decodeBase64Bytes(b64) {
    const bin = atob(b64);
    const buf = new ArrayBuffer(bin.length);
    const u8 = new Uint8Array(buf);
    for (let i = 0; i < bin.length; i++)
        u8[i] = bin.charCodeAt(i);
    return u8;
}
function buildTerrainCanvas(at) {
    const g = at.grid;
    const u8 = decodeBase64Bytes(g.elev_i16_b64);
    const elev = new Int16Array(u8.buffer);
    const forest50 = g.forest_u8_b64 ? decodeBase64Bytes(g.forest_u8_b64) : null;
    const lc = at.landcover || null;
    const lcTrees = (!forest50 && lc && lc.trees_u8_b64) ? decodeBase64Bytes(lc.trees_u8_b64) : null;
    const oc = document.createElement("canvas");
    oc.width = g.nx;
    oc.height = g.ny;
    const octx = oc.getContext("2d");
    if (!octx)
        throw new Error("Offscreen 2D context unavailable");
    const img = octx.createImageData(g.nx, g.ny);
    const d = img.data;
    const invStep2 = 1.0 / (2.0 * g.step);
    const sampleLc = (arr, wx, wy) => {
        if (!arr || !lc)
            return 0;
        const fx = Math.max(0, Math.min(lc.nx - 1.001, wx / lc.step));
        const fy = Math.max(0, Math.min(lc.ny - 1.001, wy / lc.step));
        const x0 = Math.floor(fx);
        const y0 = Math.floor(fy);
        const tx = fx - x0;
        const ty = fy - y0;
        const i00 = y0 * lc.nx + x0;
        const a = (arr[i00] ?? 0) * (1 - tx) + (arr[i00 + 1] ?? 0) * tx;
        const b = (arr[i00 + lc.nx] ?? 0) * (1 - tx) + (arr[i00 + lc.nx + 1] ?? 0) * tx;
        return a * (1 - ty) + b * ty;
    };
    for (let iy = 0; iy < g.ny; iy++) {
        // Flip Y so north (high Y) is top of image
        const dstY = g.ny - 1 - iy;
        const iyP = Math.min(g.ny - 1, iy + 1);
        const iyM = Math.max(0, iy - 1);
        for (let ix = 0; ix < g.nx; ix++) {
            const idx = iy * g.nx + ix;
            const h = elev[idx] ?? 0;
            const p = (dstY * g.nx + ix) * 4;
            if (h <= 0) {
                const depth = Math.min(1, Math.abs(h) / 50);
                d[p] = Math.round(12 - depth * 6);
                d[p + 1] = Math.round(24 - depth * 10);
                d[p + 2] = Math.round(38 - depth * 12);
                d[p + 3] = 255;
            }
            else {
                const ixP = Math.min(g.nx - 1, ix + 1);
                const ixM = Math.max(0, ix - 1);
                const dzdx = ((elev[iy * g.nx + ixP] ?? 0) - (elev[iy * g.nx + ixM] ?? 0)) * invStep2;
                const dzdy = ((elev[iyP * g.nx + ix] ?? 0) - (elev[iyM * g.nx + ix] ?? 0)) * invStep2;
                const shade = Math.max(-0.35, Math.min(0.4, (-dzdx * 0.65 + dzdy * 0.65) * 1.6));
                const norm = Math.min(1, h / 340);
                let r = 24 + norm * 34;
                let gr = 31 + norm * 36;
                let bl = 26 + norm * 25;
                let fAmt = 0;
                if (forest50) {
                    const tc = forest50[idx] ?? 0;
                    if (tc >= 2)
                        fAmt = Math.min(1, (tc - 1) / 14);
                }
                else if (lcTrees) {
                    const tc = sampleLc(lcTrees, ix * g.step, iy * g.step);
                    if (tc >= 14)
                        fAmt = Math.min(0.85, (tc - 12) / 70);
                }
                if (fAmt > 0) {
                    r = r * (1 - fAmt * 0.55) + 22 * (fAmt * 0.55);
                    gr = gr * (1 - fAmt * 0.62) + 86 * (fAmt * 0.62);
                    bl = bl * (1 - fAmt * 0.55) + 34 * (fAmt * 0.55);
                }
                const hR = elev[iy * g.nx + ixP] ?? 0;
                const hU = elev[iyP * g.nx + ix] ?? 0;
                const majorC = (Math.floor(h / 50) !== Math.floor(hR / 50)) || (Math.floor(h / 50) !== Math.floor(hU / 50));
                const minorC = !majorC && ((Math.floor(h / 10) !== Math.floor(hR / 10)) || (Math.floor(h / 10) !== Math.floor(hU / 10)));
                const sMul = (1.0 + shade) * (majorC ? 1.24 : (minorC ? 1.07 : 1.0));
                d[p] = Math.max(0, Math.min(255, Math.round(r * sMul)));
                d[p + 1] = Math.max(0, Math.min(255, Math.round(gr * sMul)));
                d[p + 2] = Math.max(0, Math.min(255, Math.round(bl * sMul)));
                d[p + 3] = 255;
            }
        }
    }
    octx.putImageData(img, 0, 0);
    at._elev = elev;
    if (at.buildings && at.buildings.data_b64) {
        const bu8 = decodeBase64Bytes(at.buildings.data_b64);
        at._bldg = { count: Math.floor(bu8.byteLength / 8), dv: new DataView(bu8.buffer) };
    }
    else {
        at._bldg = null;
    }
    return oc;
}
function elevAt(wx, wy) {
    if (!atlas || !atlas._elev)
        return 0;
    const g = atlas.grid;
    const ix = Math.max(0, Math.min(g.nx - 1, Math.round(wx / g.step)));
    const iy = Math.max(0, Math.min(g.ny - 1, Math.round(wy / g.step)));
    return atlas._elev[iy * g.nx + ix] ?? 0;
}
function resize() {
    const parent = canvas.parentElement;
    if (!parent)
        return;
    const r = parent.getBoundingClientRect();
    canvas.width = Math.max(300, Math.floor(r.width));
    canvas.height = Math.max(200, Math.floor(r.height));
    draw();
}
function fitFullMap() {
    const ws = worldSize();
    cam.x = ws / 2;
    cam.y = ws / 2;
    cam.scale = Math.min(canvas.width, canvas.height) / (ws * 1.05);
    draw();
}
function fitAo() {
    if (!state) {
        fitFullMap();
        return;
    }
    const pts = [];
    (state.players || []).forEach((p) => pts.push(p.pos));
    (state.groups || []).forEach((g) => {
        if (g.side !== "WEST" || (g.veh !== "STATIC_MG" && g.veh !== "STATIC_AA"))
            pts.push(g.pos);
    });
    (state.tasks || []).forEach((t) => { if (t.pos && t.pos.length >= 2)
        pts.push(t.pos); });
    if (pts.length === 0) {
        fitFullMap();
        return;
    }
    let minX = 1e9;
    let maxX = -1e9;
    let minY = 1e9;
    let maxY = -1e9;
    pts.forEach((p) => {
        const px = p[0] ?? 0;
        const py = p[1] ?? 0;
        if (px < minX)
            minX = px;
        if (px > maxX)
            maxX = px;
        if (py < minY)
            minY = py;
        if (py > maxY)
            maxY = py;
    });
    const span = Math.max(1800, maxX - minX + 1200, maxY - minY + 1200);
    cam.x = (minX + maxX) / 2;
    cam.y = (minY + maxY) / 2;
    cam.scale = Math.min(canvas.width, canvas.height) / span;
    draw();
}
function draw() {
    ctx.fillStyle = "#080f18";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    // 1. Base Map: Human-Map Raster Tiles OR Machine Vector Atlas
    const tileState = tileMgr.drawBase(ctx, canvas, cam, worldToScreen, screenToWorld, mapStyle, loadedWorld, worldSize());
    const usingTiles = tileState.drawn;
    const isLightMap = usingTiles && mapStyle === "topo";
    if (!usingTiles && atlas && terrainCanvas) {
        const [x0, yTop] = worldToScreen(0, atlas.worldSize);
        const [x1, yBot] = worldToScreen(atlas.worldSize, 0);
        ctx.imageSmoothingEnabled = true;
        ctx.drawImage(terrainCanvas, x0, yTop, x1 - x0, yBot - yTop);
        // Roads (tiered by road type & zoom level)
        const showTracks = cam.scale > 0.08;
        for (const rd of atlas.roads || []) {
            const [rtype, , pts] = rd;
            if (rtype >= 2 && !showTracks)
                continue;
            const firstPt = pts[0];
            if (!firstPt || pts.length < 2)
                continue;
            ctx.beginPath();
            const [sx0, sy0] = worldToScreen(firstPt[0], firstPt[1]);
            ctx.moveTo(sx0, sy0);
            for (let i = 1; i < pts.length; i++) {
                const pt = pts[i];
                if (!pt)
                    continue;
                const [sx, sy] = worldToScreen(pt[0], pt[1]);
                ctx.lineTo(sx, sy);
            }
            if (rtype === 0) {
                ctx.strokeStyle = "rgba(180, 198, 218, 0.42)";
                ctx.lineWidth = Math.max(1.2, cam.scale * 16);
            }
            else if (rtype === 1) {
                ctx.strokeStyle = "rgba(130, 150, 172, 0.30)";
                ctx.lineWidth = Math.max(0.8, cam.scale * 10);
            }
            else {
                ctx.strokeStyle = "rgba(110, 125, 140, 0.22)";
                ctx.lineWidth = 0.8;
            }
            ctx.stroke();
        }
        // Rotated building footprints (schema 3 atlas)
        if (atlas._bldg && cam.scale > 0.055) {
            const { count, dv } = atlas._bldg;
            const [wxMin, wyTopView] = screenToWorld(-20, -20);
            const [wxMax, wyBotView] = screenToWorld(canvas.width + 20, canvas.height + 20);
            const bCols = ["rgba(166,150,130,0.85)", "rgba(217,119,6,0.88)", "rgba(125,145,168,0.85)", "rgba(226,232,240,0.9)", "rgba(130,122,114,0.7)"];
            for (let i = 0; i < count; i++) {
                const off = i * 8;
                const bx = dv.getUint16(off, true);
                const by = dv.getUint16(off + 2, true);
                if (bx < wxMin || bx > wxMax || by < wyBotView || by > wyTopView)
                    continue;
                const bw = dv.getUint8(off + 4);
                const bl = dv.getUint8(off + 5);
                const bdir = dv.getUint8(off + 6);
                const bkind = dv.getUint8(off + 7);
                const pw = Math.max(1.5, bw * cam.scale);
                const pl = Math.max(1.5, bl * cam.scale);
                const [sx, sy] = worldToScreen(bx, by);
                ctx.save();
                ctx.translate(sx, sy);
                if (bdir !== 0)
                    ctx.rotate((bdir * Math.PI) / 180);
                ctx.fillStyle = bCols[bkind] ?? bCols[0];
                ctx.fillRect(-pw / 2, -pl / 2, pw, pl);
                ctx.restore();
            }
        }
        // Named locations (shown on Vector and lightly overlaid on Satellite; Topo already has native labels)
        if (!usingTiles || mapStyle === "sat") {
            ctx.font = "11px 'IBM Plex Sans', sans-serif";
            ctx.textAlign = "center";
            for (const loc of atlas.locations || []) {
                const [name, ltype, lx, ly, elev] = loc;
                if (!name || ltype === "NameMarine")
                    continue;
                const major = ltype === "NameCityCapital" || ltype === "NameCity" || ltype === "Airport";
                if (!major && cam.scale < 0.055)
                    continue;
                const [sx, sy] = worldToScreen(lx, ly);
                if (sx < -40 || sx > canvas.width + 40 || sy < -20 || sy > canvas.height + 20)
                    continue;
                ctx.fillStyle = major ? "rgba(215, 228, 242, 0.72)" : "rgba(145, 165, 185, 0.55)";
                ctx.fillText(ltype === "Hill" ? `${name} (${elev}m)` : name, sx, sy);
            }
        }
    }
    // Live MGRS Grid Margin Coordinates (and grid lines when not using baked-grid topo tiles)
    const hasNativeGrid = usingTiles && mapStyle !== "sat" && tileState.gridStep != null;
    G.drawGridOverlay(ctx, canvas, worldToScreen, screenToWorld, worldSize(), cam.scale, {
        drawLines: !hasNativeGrid,
        lightMap: isLightMap,
        gridStep: tileState.gridStep,
        topInset: 54,
        bottomInset: 44,
    });
    if (!state) {
        G.drawScaleBar(ctx, canvas, cam.scale);
        return;
    }
    const showTruth = layerMode === "BOTH" || layerMode === "TRUTH";
    const showFow = layerMode === "BOTH" || layerMode === "FOW";
    // Full-fidelity Arma Map Markers & Tasks
    for (const m of state.markers || []) {
        G.drawMapMarker(ctx, m, worldToScreen, cam.scale);
    }
    for (const tk of state.tasks || []) {
        if (!tk.pos || tk.pos.length < 2)
            continue;
        const [sx, sy] = worldToScreen(tk.pos[0] ?? 0, tk.pos[1] ?? 0);
        ctx.strokeStyle = tk.state === "SUCCEEDED" ? "#22c55e" : "#f59e0b";
        ctx.lineWidth = 1.8;
        ctx.strokeRect(sx - 6, sy - 6, 12, 12);
        ctx.font = "600 10px 'IBM Plex Mono', monospace";
        ctx.textAlign = "center";
        ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
        ctx.lineWidth = 3;
        ctx.strokeText(tk.title || tk.id, sx, sy - 10);
        ctx.fillStyle = "#fde68a";
        ctx.fillText(tk.title || tk.id, sx, sy - 10);
    }
    const gMap = (showFow || hoveredProposalId) ? new Map((state.groups || []).map((g) => [g.gid, g])) : null;
    // Comms Links (in FOW or BOTH)
    if (showFow && gMap) {
        ctx.save();
        ctx.setLineDash([4, 4]);
        for (const lk of state.comms_links || []) {
            const ga = gMap.get(lk.a);
            const gb = gMap.get(lk.b);
            if (!ga || !gb)
                continue;
            const [ax, ay] = worldToScreen(ga.pos[0] ?? 0, ga.pos[1] ?? 0);
            const [bx, by] = worldToScreen(gb.pos[0] ?? 0, gb.pos[1] ?? 0);
            ctx.beginPath();
            ctx.moveTo(ax, ay);
            ctx.lineTo(bx, by);
            if (!lk.alive)
                ctx.strokeStyle = "rgba(239, 68, 68, 0.5)";
            else if (lk.mode === "LR")
                ctx.strokeStyle = "rgba(56, 189, 248, 0.35)";
            else if (lk.mode.startsWith("SR"))
                ctx.strokeStyle = "rgba(245, 158, 11, 0.35)";
            else
                ctx.strokeStyle = "rgba(148, 163, 184, 0.25)";
            ctx.lineWidth = 1;
            ctx.stroke();
        }
        ctx.restore();
        // FOW Intel uncertainty circles
        for (const it of state.fow_intel || []) {
            if (!it.reported_pos)
                continue;
            const [sx, sy] = worldToScreen(it.reported_pos[0] ?? 0, it.reported_pos[1] ?? 0);
            const radPx = Math.max(8, (it.uncertainty_m || 120) * cam.scale);
            ctx.beginPath();
            ctx.arc(sx, sy, radPx, 0, Math.PI * 2);
            ctx.fillStyle = it.kind === "missed_checkin" ? "rgba(239, 68, 68, 0.14)" : "rgba(250, 204, 21, 0.14)";
            ctx.fill();
            ctx.strokeStyle = it.kind === "missed_checkin" ? "#ef4444" : "#facc15";
            ctx.lineWidth = 1.2;
            ctx.stroke();
            ctx.font = "600 10px 'IBM Plex Mono', monospace";
            ctx.textAlign = "center";
            ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
            ctx.lineWidth = 3;
            const fLbl = it.kind === "missed_checkin" ? "SILENT?" : `INTEL ±${Math.round(it.uncertainty_m)}m`;
            ctx.strokeText(fLbl, sx, sy - radPx - 3);
            ctx.fillStyle = "#fef08a";
            ctx.fillText(fLbl, sx, sy - radPx - 3);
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
                if (isDark)
                    ctx.setLineDash([2, 2]);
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
            if (!act || act.kind === "noop")
                continue;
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
        // FOBs & Rally Points
        for (const f of state.fobs || []) {
            const [sx, sy] = worldToScreen(f[0] ?? 0, f[1] ?? 0);
            ctx.fillStyle = "#38bdf8";
            ctx.fillRect(sx - 4, sy - 4, 8, 8);
        }
        for (const rp of state.rally_points || []) {
            const [sx, sy] = worldToScreen(rp[1] ?? 0, rp[2] ?? 0);
            ctx.strokeStyle = "#38bdf8";
            ctx.beginPath();
            ctx.arc(sx, sy, 6, 0, Math.PI * 2);
            ctx.stroke();
        }
        // Pre-group mounted players so shared friendly AI vehicles don't draw duplicate overlapping silhouettes
        const normPlayers = (state.players || []).map((p) => ({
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
        const playerVehById = new Map();
        for (const vg of vehicles) {
            if (vg.vehId)
                playerVehById.set(vg.vehId, vg);
        }
        // AI Groups: OPFOR, Friendly BLUFOR AI & Civilian (Smart LOD: vehicle silhouettes, NATO icons, zoomed soldiers + tethers)
        const showEnemyUnits = cam.scale >= 0.14;
        for (const g of state.groups || []) {
            const [sx, sy] = worldToScreen(g.pos[0] ?? 0, g.pos[1] ?? 0);
            const isCiv = g.side === "CIV";
            const isFriendly = g.side === "WEST";
            if (isFriendly && g.veh_id) {
                const sharedVeh = playerVehById.get(g.veh_id);
                if (sharedVeh) {
                    sharedVeh.aiCrew = (sharedVeh.aiCrew || 0) + (g.count || g.eff || 0);
                    if (sharedVeh.tdir == null && g.tdir != null)
                        sharedVeh.tdir = g.tdir;
                    continue;
                }
            }
            const col = isFriendly ? "#3b82f6" : (ROLE_COLORS[g.role] || "#ef4444");
            const vCls = g.veh_cls || g.veh || "";
            const vKind = (!isCiv && vCls) ? G.classifyVehicle(vCls, null) : "";
            let lblX = sx;
            let lblY = sy;
            if (vKind) {
                G.drawVehicleIcon(ctx, vKind, sx, sy, g.dir || 0, 8.2, isFriendly ? "#2563eb" : col, isFriendly ? "#38bdf8" : "#0b111b", g.tdir);
            }
            else if (!isCiv && showEnemyUnits && Array.isArray(g.units) && g.units.length > 0) {
                [lblX, lblY] = G.drawSquadUnits(ctx, g.units, sx, sy, col, g.side, worldToScreen, cam.scale, {
                    presenterMode: false,
                    isLightMap,
                });
            }
            else if (isCiv) {
                ctx.fillStyle = col;
                ctx.beginPath();
                ctx.arc(sx, sy, 3.5, 0, Math.PI * 2);
                ctx.fill();
            }
            else if (isFriendly) {
                G.drawFriendlyBox(ctx, sx, sy, 5.8, col, g.tactic === "COMBAT");
            }
            else {
                G.drawEnemyDiamond(ctx, sx, sy, 5.8, col, g.tactic === "COMBAT");
            }
            if (!isCiv && cam.scale > 0.04) {
                const vTag = vKind ? ` ${G.shortVehicleLabel(vCls, vKind)}` : "";
                const gLbl = isFriendly ? `G${g.gid}(${g.eff})${vTag}` : `G${g.gid}(${g.eff}) ${g.radio}${vTag}`;
                ctx.font = "600 10px 'IBM Plex Mono', monospace";
                ctx.textAlign = "center";
                ctx.strokeStyle = "rgba(8, 13, 20, 0.92)";
                ctx.lineWidth = 3;
                ctx.strokeText(gLbl, lblX, lblY - 9);
                ctx.fillStyle = isFriendly ? "#bfdbfe" : "#f1f5f9";
                ctx.fillText(gLbl, lblX, lblY - 9);
            }
        }
        // Recent special ordnance FX (smokes, flares, rockets, grenades, mortars)
        const nowMT = Number(state.mission_time || 0);
        for (const ord of state.ordnance || []) {
            G.drawOrdnanceFx(ctx, ord, Math.max(0, nowMT - Number(ord.t || 0)), worldToScreen, cam.scale);
        }
        // Recent kill-lines with weapon/range badges
        for (const kl of state.recent_kills || []) {
            const age = Math.max(0, nowMT - Number(kl.t || 0));
            if (age > 45 || !kl.pos || kl.pos.length < 2)
                continue;
            const [vx, vy] = worldToScreen(kl.pos[0] ?? 0, kl.pos[1] ?? 0);
            const alpha = Math.max(0.25, 1 - age / 45);
            ctx.save();
            if (kl.k_pos && kl.k_pos.length >= 2 && age < 22) {
                const [kx, ky] = worldToScreen(kl.k_pos[0] ?? 0, kl.k_pos[1] ?? 0);
                ctx.strokeStyle = `rgba(248, 113, 113, ${(alpha * 0.9).toFixed(3)})`;
                ctx.lineWidth = age < 8 ? 2.2 : 1.4;
                ctx.setLineDash(age < 8 ? [] : [5, 4]);
                ctx.beginPath();
                ctx.moveTo(kx, ky);
                ctx.lineTo(vx, vy);
                ctx.stroke();
                ctx.setLineDash([]);
            }
            ctx.strokeStyle = `rgba(239, 68, 68, ${alpha.toFixed(3)})`;
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.moveTo(vx - 5, vy - 5);
            ctx.lineTo(vx + 5, vy + 5);
            ctx.moveTo(vx + 5, vy - 5);
            ctx.lineTo(vx - 5, vy + 5);
            ctx.stroke();
            ctx.restore();
        }
        // WEST Players (Mounted Crew Collapse + Vehicle Silhouettes + Fireteams + Facing Wedges + Suppression)
        const animNow = performance.now();
        for (const vg of vehicles) {
            const [sx, sy] = worldToScreen(vg.x, vg.y);
            const vKind = G.classifyVehicle(vg.vehCls, null);
            const anyKia = vg.crew.some((c) => !c.a || c.ca);
            const anyUncon = vg.crew.some((c) => c.u);
            const anyBleed = vg.crew.some((c) => c.bl > 0.01);
            const haloCol = anyKia ? "#ef4444" : anyUncon ? "#f97316" : anyBleed ? "#facc15" : "#38bdf8";
            G.drawVehicleIcon(ctx, vKind, sx, sy, vg.dir || 0, 9.5, "#2563eb", haloCol, vg.tdir);
            const aiTxt = vg.aiCrew ? `+${vg.aiCrew} AI` : "";
            const lbl = `${G.shortVehicleLabel(vg.vehCls, vKind)} [${vg.crew.length}${aiTxt}]`;
            ctx.fillStyle = "#e0f2fe";
            ctx.font = "700 10px 'IBM Plex Sans', sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(lbl, sx, sy - 13);
        }
        for (const s of dismounted) {
            const [sx, sy] = worldToScreen(s.x, s.y);
            const tSt = G.teamStyle(s.tm);
            if (s.dir != null && s.a && !s.u) {
                G.drawFacingWedge(ctx, sx, sy, s.dir, 18, `rgba(${tSt.trail}, 0.22)`);
            }
            if (s.a && s.sp >= 0.35) {
                G.drawSuppressionHalo(ctx, sx, sy, 5, s.sp, animNow);
            }
            ctx.fillStyle = "#3b82f6";
            ctx.beginPath();
            ctx.arc(sx, sy, 5, 0, Math.PI * 2);
            ctx.fill();
            ctx.lineWidth = 2;
            if (!s.a || s.ca)
                ctx.strokeStyle = "#ef4444";
            else if (s.u)
                ctx.strokeStyle = "#f97316";
            else if (s.bl > 0.01)
                ctx.strokeStyle = "#facc15";
            else
                ctx.strokeStyle = "#22c55e";
            ctx.beginPath();
            ctx.arc(sx, sy, 8, 0, Math.PI * 2);
            ctx.stroke();
            const lbl = `${s.isMedic ? "[+] " : ""}${s.name}`;
            ctx.font = "600 10px 'IBM Plex Sans', sans-serif";
            const tw = ctx.measureText(lbl).width;
            const hasPip = Boolean(tSt.label);
            const pw = tw + (hasPip ? 14 : 6);
            const bx = sx - pw / 2;
            const by = sy - 23;
            ctx.fillStyle = "rgba(8, 13, 20, 0.78)";
            ctx.fillRect(bx, by, pw, 13);
            if (hasPip) {
                ctx.fillStyle = tSt.pip;
                ctx.fillRect(bx + 2, by + 2, 4, 9);
            }
            ctx.fillStyle = "#bfdbfe";
            ctx.textAlign = "left";
            ctx.fillText(lbl, bx + (hasPip ? 9 : 3), by + 10);
        }
    }
    if (ruler)
        G.drawRulerAndLosProfile(ctx, canvas, ruler, worldToScreen, atlas);
    G.drawScaleBar(ctx, canvas, cam.scale);
}
function makeThumbSvg(up) {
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
function renderHealth() {
    if (!state)
        return;
    const h = state.health || {};
    const badge = h.status_badge || "DISCONNECTED";
    const hp = byId("healthPill");
    if (badge === "CONNECTED") {
        hp.classList.add("hidden");
    }
    else {
        hp.classList.remove("hidden");
        hp.className = "pill " + (badge === "GEMINI_ERROR" ? "warn" : "bad");
        hp.textContent = badge === "GEMINI_ERROR" ? "API error" : badge === "UNCONFIGURED" ? "No API key" : "Disconnected";
    }
    const llm = h.llm || {};
    const mVal = `${llm.model || "gemini-helium"}|${llm.thinking || "high"}`;
    const sel = byId("modelSel");
    if ([...sel.options].some((o) => o.value === mVal))
        sel.value = mVal;
    // Telemetry Footer
    const costPart = llm.calls ? ` · ${llm.calls} calls (${llm.latency_p50_ms ?? 0}ms) · $${(llm.est_cost_usd ?? 0).toFixed(4)}` : "";
    byId("telemetryBar").textContent =
        `FPS ${(h.fps ?? 0).toFixed(1)} · AI ${h.ai ?? 0}${costPart}`;
}
function renderUI() {
    if (!state)
        return;
    if (state.world && state.world.toLowerCase() !== loadedWorld.toLowerCase()) {
        void loadAtlasForWorld(state.world);
    }
    notifyPendingProposals(state);
    const fsmLabel = String(state.fsm_state || "STAGING").toLowerCase().replace(/_/g, " ");
    byId("statusLine").textContent =
        `${state.world || "Altis"} · ${fmtTime(state.mission_time)} · ${fsmLabel.charAt(0).toUpperCase() + fsmLabel.slice(1)}`;
    byId("yieldPill").classList.toggle("hidden", !state.zeus_yield);
    document.querySelectorAll("[data-mode]").forEach((b) => {
        b.classList.toggle("active", b.dataset.mode === state?.mode);
    });
    renderHealth();
    const ev = state.eval || {};
    const totalP = ev.total_proposals || 0;
    byId("evalSummary").textContent = totalP > 0
        ? `${totalP} proposals · ${Math.round((ev.agreement_rate || 0) * 100)}% agree`
        : "0 proposals";
    // ACE Strip (only emphasize non-healthy states)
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
        const chip = document.createElement("span");
        let cls = "ok";
        let st = "";
        if (!p.alive) {
            cls = "spec";
            st = "KIA";
        }
        else if (p.cardiac_arrest) {
            cls = "crit";
            st = "Cardiac";
        }
        else if (p.unconscious) {
            cls = "crit";
            st = "Uncon";
        }
        else if ((p.bleeding ?? 0) > 0.01) {
            cls = "bleed";
            st = `Bleed ${p.blood_volume.toFixed(1)}L`;
        }
        else if (p.limping) {
            cls = "bleed";
            st = "Limp";
        }
        chip.className = `ace-chip ${cls}`;
        chip.textContent = `${p.medic_class > 0 ? "[+] " : ""}${p.name}${st ? `: ${st}` : ""}`;
        strip.appendChild(chip);
    }
    const spectators = state.spectators || [];
    if (spectators.length > 0) {
        const sp = document.createElement("span");
        sp.className = "ace-chip spec";
        sp.textContent = `Spectating (${spectators.length}): ${spectators.join(", ")}`;
        strip.appendChild(sp);
    }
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
            const setPreview = () => {
                if (hoveredProposalId !== pr.proposal_id) {
                    hoveredProposalId = pr.proposal_id;
                    draw();
                }
            };
            const clearPreview = () => {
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
        left.textContent = `${fmtTime(pr.t)} · Hat ${pr.hat} · #${pr.snapshot_id} · ${pr.latency_ms}ms`;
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
            const rateOpts = [[1, true, "Good proposal"], [-1, false, "Bad proposal"]];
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
}
async function postJson(url, body) {
    await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
}
// Event wiring
document.querySelectorAll("[data-mode]").forEach((btn) => {
    btn.onclick = () => { void postJson("/api/mode", { mode: btn.dataset.mode }); };
});
document.querySelectorAll("[data-layer]").forEach((btn) => {
    btn.onclick = () => {
        layerMode = btn.dataset.layer || "BOTH";
        document.querySelectorAll("[data-layer]").forEach((b) => b.classList.toggle("active", b === btn));
        draw();
    };
});
document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.onclick = () => {
        sidebarTab = btn.dataset.tab || "FEED";
        document.querySelectorAll("[data-tab]").forEach((b) => {
            const active = b === btn;
            b.classList.toggle("active", active);
            b.setAttribute("aria-selected", active ? "true" : "false");
        });
        byId("feedList").classList.toggle("hidden", sidebarTab !== "FEED");
        byId("eventList").classList.toggle("hidden", sidebarTab !== "EVENTS");
    };
});
byId("modelSel").onchange = (e) => {
    const target = e.target;
    const [model, thinking] = target.value.split("|");
    void postJson("/api/model", { model, thinking });
};
byId("noteForm").onsubmit = async (e) => {
    e.preventDefault();
    const inp = byId("noteInput");
    const txt = inp.value.trim();
    if (!txt)
        return;
    inp.value = "";
    await postJson("/api/note", { text: txt });
};
byId("btnBookmark").onclick = () => {
    const lbl = prompt("Bookmark note (optional):", "Interesting moment");
    if (lbl !== null)
        void postJson("/api/bookmark", { label: lbl });
};
byId("btnResync").onclick = () => { void postJson("/api/resync", {}); };
byId("btnFitAo").onclick = fitAo;
byId("btnFitAll").onclick = fitFullMap;
const notifyBtn = byId("btnNotify");
function syncNotifyBtn() {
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
            try {
                await Notification.requestPermission();
            }
            catch { /* permission prompt ignored */ }
        }
    }
});
// Replay mode controls
const replayBar = byId("replayBar");
const recSel = byId("recSelect");
const slider = byId("replaySlider");
const playBtn = byId("btnReplayPlay");
const speedSel = byId("replaySpeed");
function stopReplayPlayback() {
    replayPlaying = false;
    if (replayTimer) {
        clearTimeout(replayTimer);
        replayTimer = null;
    }
    playBtn.setAttribute("aria-pressed", "false");
    playBtn.textContent = "Play";
}
function scheduleReplayStep() {
    if (!replayPlaying || !replayMode)
        return;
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
        if (!replayPlaying || !replayMode)
            return;
        const nextIdx = Math.min(replayFrames.length - 1, Number(slider.value) + 1);
        slider.value = String(nextIdx);
        applyReplayIndex(nextIdx);
        scheduleReplayStep();
    }, dtMs);
}
playBtn.addEventListener("click", () => {
    if (!replayMode || replayFrames.length < 2)
        return;
    if (replayPlaying) {
        stopReplayPlayback();
    }
    else {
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
byId("btnReplayToggle").addEventListener("click", async () => {
    replayBar.classList.toggle("hidden");
    if (!replayBar.classList.contains("hidden")) {
        const r = (await (await fetch("/api/recordings")).json());
        recSel.textContent = "";
        for (const rec of r.recordings || []) {
            const opt = document.createElement("option");
            opt.value = rec.name;
            opt.textContent = `${rec.name} (${Math.round(rec.bytes / 1024)} KB)`;
            recSel.appendChild(opt);
        }
    }
});
byId("btnLoadRec").addEventListener("click", async () => {
    if (!recSel.value)
        return;
    stopReplayPlayback();
    const data = (await (await fetch(`/api/recordings/${encodeURIComponent(recSel.value)}`)).json());
    replayFrames = data.frames || [];
    replayMode = true;
    if (data.world) {
        await loadAtlasForWorld(data.world);
    }
    slider.max = String(Math.max(0, replayFrames.length - 1));
    slider.value = "0";
    applyReplayIndex(0);
    fitAo();
});
byId("btnExitReplay").addEventListener("click", async () => {
    stopReplayPlayback();
    replayMode = false;
    replayBar.classList.add("hidden");
    state = (await (await fetch("/api/state", { cache: "no-store" })).json());
    renderUI();
});
slider.addEventListener("input", () => {
    stopReplayPlayback();
    applyReplayIndex(Number(slider.value));
});
function applyReplayIndex(idx) {
    if (!replayFrames.length) {
        byId("replayLabel").textContent = "0 / 0";
        return;
    }
    const clamped = Math.max(0, Math.min(replayFrames.length - 1, idx));
    const frame = replayFrames[clamped];
    if (!frame)
        return;
    byId("replayLabel").textContent = `${fmtTime(frame.mission_time)} · ${clamped + 1} / ${replayFrames.length}`;
    state = frame;
    renderUI();
}
function setRulerMode(on) {
    rulerMode = on;
    if (!on)
        ruler = null;
    const b = document.getElementById("btnRulerToggle");
    if (b) {
        b.setAttribute("aria-pressed", on ? "true" : "false");
        b.classList.toggle("active", on);
    }
    const mp = canvas.parentElement;
    if (mp)
        mp.classList.toggle("measuring", on);
    draw();
}
const rulerBtn = document.getElementById("btnRulerToggle");
if (rulerBtn)
    rulerBtn.addEventListener("click", () => setRulerMode(!rulerMode));
const mapStyleSel = document.getElementById("mapStyleSel");
if (mapStyleSel) {
    mapStyleSel.addEventListener("change", (e) => {
        const target = e.target;
        mapStyle = target.value;
        draw();
    });
}
window.addEventListener("keydown", (e) => {
    const tag = (e.target instanceof HTMLElement ? e.target.tagName : "") || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT")
        return;
    if (e.key.toLowerCase() === "r")
        setRulerMode(!rulerMode);
    else if (e.key.toLowerCase() === "m" && mapStyleSel) {
        const enabled = [...mapStyleSel.options].filter((o) => !o.disabled).map((o) => o.value);
        if (enabled.length > 1) {
            const next = enabled[(enabled.indexOf(mapStyle) + 1) % enabled.length];
            if (next) {
                mapStyle = next;
                mapStyleSel.value = mapStyle;
                draw();
            }
        }
    }
    else if (e.key === "Escape" && rulerMode)
        setRulerMode(false);
});
// Pan, zoom & tactical ruler on canvas
canvas.addEventListener("mousedown", (e) => {
    if (e.button !== 0)
        return;
    if (rulerMode) {
        const rect = canvas.getBoundingClientRect();
        const pt = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
        ruler = { a: pt, b: pt, dragging: true };
        draw();
        return;
    }
    dragging = true;
    dragStart = { x: e.clientX, y: e.clientY, cx: cam.x, cy: cam.y };
});
window.addEventListener("mouseup", () => {
    dragging = false;
    if (ruler && ruler.dragging) {
        ruler.dragging = false;
        draw();
    }
});
window.addEventListener("mousemove", (e) => {
    const rect = canvas.getBoundingClientRect();
    const [wx, wy] = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    const ws = worldSize();
    if (wx >= 0 && wy >= 0 && wx <= ws && wy <= ws) {
        const elevTxt = atlas ? ` · ${elevAt(wx, wy)}m ASL` : "";
        byId("cursorReadout").textContent =
            `Grid ${String(Math.floor(wx / 100)).padStart(3, "0")} ${String(Math.floor(wy / 100)).padStart(3, "0")}${elevTxt}`;
    }
    if (ruler && ruler.dragging) {
        ruler.b = [wx, wy];
        draw();
        return;
    }
    if (!dragging)
        return;
    cam.x = dragStart.cx - (e.clientX - dragStart.x) / cam.scale;
    cam.y = dragStart.cy + (e.clientY - dragStart.y) / cam.scale;
    draw();
});
canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
    cam.scale = Math.max(0.01, Math.min(2.5, cam.scale * factor));
    draw();
}, { passive: false });
window.addEventListener("resize", resize);
async function boot() {
    resize();
    let lastSseAt = 0;
    async function pollState() {
        if (replayMode)
            return;
        try {
            const r = await fetch("/api/state", { cache: "no-store" });
            if (r.ok) {
                state = (await r.json());
                renderUI();
            }
        }
        catch { /* initial state fallback */ }
    }
    await pollState();
    await loadAtlasForWorld((state && state.world) || "Altis");
    const es = new EventSource("/api/stream");
    es.addEventListener("state", (ev) => {
        lastSseAt = Date.now();
        if (replayMode)
            return;
        state = JSON.parse(ev.data);
        renderUI();
    });
    es.addEventListener("health", (ev) => {
        lastSseAt = Date.now();
        if (replayMode || !state)
            return;
        state.health = JSON.parse(ev.data);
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
