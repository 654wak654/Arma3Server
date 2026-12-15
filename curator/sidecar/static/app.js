(() => {
  const canvas = document.getElementById("mapCanvas");
  const ctx = canvas.getContext("2d");

  let atlas = null;
  let terrainCanvas = null;
  let state = null;
  let layerMode = "BOTH"; // BOTH | TRUTH | FOW
  let sidebarTab = "FEED"; // FEED | EVENTS

  // Camera state in world meters
  const cam = { x: 15360, y: 15360, scale: 0.03 };
  let dragging = false;
  let dragStart = { x: 0, y: 0, cx: 0, cy: 0 };

  // Replay mode
  let replayMode = false;
  let replayEvents = [];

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

  function buildTerrainCanvas(at) {
    const g = at.grid;
    const bin = atob(g.elev_i16_b64);
    const buf = new ArrayBuffer(bin.length);
    const u8 = new Uint8Array(buf);
    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
    const elev = new Int16Array(buf);

    const oc = document.createElement("canvas");
    oc.width = g.nx;
    oc.height = g.ny;
    const octx = oc.getContext("2d");
    const img = octx.createImageData(g.nx, g.ny);
    const d = img.data;

    for (let iy = 0; iy < g.ny; iy++) {
      // Flip Y so north (high Y) is top of image
      const dstY = g.ny - 1 - iy;
      for (let ix = 0; ix < g.nx; ix++) {
        const h = elev[iy * g.nx + ix];
        const p = (dstY * g.nx + ix) * 4;
        if (h <= 0) {
          const depth = Math.min(1, Math.abs(h) / 50);
          d[p] = Math.round(12 - depth * 6);
          d[p + 1] = Math.round(24 - depth * 10);
          d[p + 2] = Math.round(38 - depth * 12);
          d[p + 3] = 255;
        } else {
          // Subtle topographic contour banding every 50m
          const norm = Math.min(1, h / 350);
          const contour = (h % 50) < 4 ? 14 : 0;
          d[p] = Math.round(18 + norm * 32 + contour);
          d[p + 1] = Math.round(25 + norm * 38 + contour);
          d[p + 2] = Math.round(22 + norm * 28 + contour);
          d[p + 3] = 255;
        }
      }
    }
    octx.putImageData(img, 0, 0);
    at._elev = elev;
    return oc;
  }

  function elevAt(wx, wy) {
    if (!atlas || !atlas._elev) return 0;
    const g = atlas.grid;
    const ix = Math.max(0, Math.min(g.nx - 1, Math.round(wx / g.step)));
    const iy = Math.max(0, Math.min(g.ny - 1, Math.round(wy / g.step)));
    return atlas._elev[iy * g.nx + ix];
  }

  function resize() {
    const r = canvas.parentElement.getBoundingClientRect();
    canvas.width = Math.max(300, Math.floor(r.width));
    canvas.height = Math.max(200, Math.floor(r.height));
    draw();
  }

  function fitFullMap() {
    if (!atlas) return;
    cam.x = atlas.worldSize / 2;
    cam.y = atlas.worldSize / 2;
    cam.scale = Math.min(canvas.width, canvas.height) / (atlas.worldSize * 1.05);
    draw();
  }

  function fitAo() {
    if (!state) return fitFullMap();
    const pts = [];
    (state.players || []).forEach((p) => pts.push(p.pos));
    (state.groups || []).forEach((g) => pts.push(g.pos));
    (state.tasks || []).forEach((t) => { if (t.pos && t.pos.length >= 2) pts.push(t.pos); });
    if (pts.length === 0) return fitFullMap();
    let minX = 1e9, maxX = -1e9, minY = 1e9, maxY = -1e9;
    pts.forEach((p) => {
      if (p[0] < minX) minX = p[0];
      if (p[0] > maxX) maxX = p[0];
      if (p[1] < minY) minY = p[1];
      if (p[1] > maxY) maxY = p[1];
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

    if (atlas && terrainCanvas) {
      const [x0, yTop] = worldToScreen(0, atlas.worldSize);
      const [x1, yBot] = worldToScreen(atlas.worldSize, 0);
      ctx.imageSmoothingEnabled = true;
      ctx.drawImage(terrainCanvas, x0, yTop, x1 - x0, yBot - yTop);

      // Roads (tiered by road type & zoom level)
      const showTracks = cam.scale > 0.08;
      for (const rd of atlas.roads || []) {
        const [rtype, isBr, pts] = rd;
        if (rtype >= 2 && !showTracks) continue;
        if (pts.length < 2) continue;
        ctx.beginPath();
        const [sx0, sy0] = worldToScreen(pts[0][0], pts[0][1]);
        ctx.moveTo(sx0, sy0);
        for (let i = 1; i < pts.length; i++) {
          const [sx, sy] = worldToScreen(pts[i][0], pts[i][1]);
          ctx.lineTo(sx, sy);
        }
        if (rtype === 0) {
          ctx.strokeStyle = "rgba(180, 198, 218, 0.42)";
          ctx.lineWidth = Math.max(1.2, cam.scale * 16);
        } else if (rtype === 1) {
          ctx.strokeStyle = "rgba(130, 150, 172, 0.30)";
          ctx.lineWidth = Math.max(0.8, cam.scale * 10);
        } else {
          ctx.strokeStyle = "rgba(110, 125, 140, 0.22)";
          ctx.lineWidth = 0.8;
        }
        ctx.stroke();
      }

      // Named locations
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

    if (!state) return;

    const showTruth = layerMode === "BOTH" || layerMode === "TRUTH";
    const showFow = layerMode === "BOTH" || layerMode === "FOW";

    // Hollow NAI / Ellipse markers & Tasks
    for (const m of state.markers || []) {
      const [id, shape, mtype, brush, color, text, pos, sz] = m;
      if (shape === "ELLIPSE" && sz && sz[0] > 0) {
        const [sx, sy] = worldToScreen(pos[0], pos[1]);
        ctx.beginPath();
        ctx.ellipse(sx, sy, sz[0] * cam.scale, sz[1] * cam.scale, 0, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(245, 158, 11, 0.75)";
        ctx.lineWidth = 1.5;
        ctx.stroke();
        if (text) {
          ctx.fillStyle = "#fcd34d";
          ctx.font = "11px 'IBM Plex Mono', monospace";
          ctx.fillText(text, sx, sy - sz[1] * cam.scale - 4);
        }
      }
    }

    for (const tk of state.tasks || []) {
      if (!tk.pos || tk.pos.length < 2) continue;
      const [sx, sy] = worldToScreen(tk.pos[0], tk.pos[1]);
      ctx.strokeStyle = tk.state === "SUCCEEDED" ? "#22c55e" : "#f59e0b";
      ctx.lineWidth = 1.8;
      ctx.strokeRect(sx - 6, sy - 6, 12, 12);
      ctx.fillStyle = "#fde68a";
      ctx.font = "10px 'IBM Plex Mono', monospace";
      ctx.fillText(tk.title || tk.id, sx, sy - 10);
    }

    // Comms Links (in FOW or BOTH)
    if (showFow) {
      const gById = new Map((state.groups || []).map((g) => [g.gid, g]));
      ctx.save();
      ctx.setLineDash([4, 4]);
      for (const lk of state.comms_links || []) {
        const ga = gById.get(lk.a);
        const gb = gById.get(lk.b);
        if (!ga || !gb) continue;
        const [ax, ay] = worldToScreen(ga.pos[0], ga.pos[1]);
        const [bx, by] = worldToScreen(gb.pos[0], gb.pos[1]);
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

      // FOW Intel uncertainty circles
      for (const it of state.fow_intel || []) {
        if (!it.reported_pos) continue;
        const [sx, sy] = worldToScreen(it.reported_pos[0], it.reported_pos[1]);
        const radPx = Math.max(8, (it.uncertainty_m || 120) * cam.scale);
        ctx.beginPath();
        ctx.arc(sx, sy, radPx, 0, Math.PI * 2);
        ctx.fillStyle = it.kind === "missed_checkin" ? "rgba(239, 68, 68, 0.14)" : "rgba(250, 204, 21, 0.14)";
        ctx.fill();
        ctx.strokeStyle = it.kind === "missed_checkin" ? "#ef4444" : "#facc15";
        ctx.lineWidth = 1.2;
        ctx.stroke();
        ctx.fillStyle = "#fef08a";
        ctx.font = "10px 'IBM Plex Mono', monospace";
        ctx.fillText(it.kind === "missed_checkin" ? "SILENT?" : `INTEL ±${Math.round(it.uncertainty_m)}m`, sx, sy - radPx - 3);
      }

      // Enemy Commander's Fog-of-War mental map (when viewing FOW-only, show believed positions/strengths)
      if (!showTruth && state.commander_picture) {
        for (const bs of state.commander_picture.sites || []) {
          if (bs.checkin === "MISSED") {
            const [sx, sy] = worldToScreen(bs.pos[0], bs.pos[1]);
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
          const [sx, sy] = worldToScreen(bg.pos[0], bg.pos[1]);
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
      const gMap = new Map((state.groups || []).map((g) => [g.gid, g]));
      for (const pr of (state.proposals || []).slice(-6)) {
        const act = pr.action || {};
        if (act.kind === "noop") continue;
        const gid = act.group_id || act.from_group;
        const tgt = act.pos || act.center_pos || act.to_pos;
        const srcG = gMap.get(gid);
        if (srcG && tgt && tgt.length >= 2) {
          const [ax, ay] = worldToScreen(srcG.pos[0], srcG.pos[1]);
          const [bx, by] = worldToScreen(tgt[0], tgt[1]);
          ctx.beginPath();
          ctx.moveTo(ax, ay);
          ctx.lineTo(bx, by);
          ctx.strokeStyle = pr.guardrail_ok ? "#38bdf8" : "#ef4444";
          ctx.lineWidth = 1.6;
          ctx.stroke();
        }
      }
    }

    // Ground Truth Entities
    if (showTruth) {
      // FOBs & Rally Points
      for (const f of state.fobs || []) {
        const [sx, sy] = worldToScreen(f[0], f[1]);
        ctx.fillStyle = "#38bdf8";
        ctx.fillRect(sx - 4, sy - 4, 8, 8);
      }
      for (const rp of state.rally_points || []) {
        const [sx, sy] = worldToScreen(rp[1], rp[2]);
        ctx.strokeStyle = "#38bdf8";
        ctx.beginPath();
        ctx.arc(sx, sy, 6, 0, Math.PI * 2);
        ctx.stroke();
      }

      // Enemy & Civilian Groups
      const roleColors = {
        MOBILE_RESERVE: "#ef4444",
        SCREEN_PATROL: "#f97316",
        LOCKED: "#94a3b8",
        FIRE_SUPPORT: "#eab308",
        SCRIPTED_QRF: "#ec4899",
        CIVILIAN: "#c084fc",
      };
      for (const g of state.groups || []) {
        const [sx, sy] = worldToScreen(g.pos[0], g.pos[1]);
        const col = roleColors[g.role] || "#ef4444";
        ctx.fillStyle = col;
        ctx.beginPath();
        ctx.arc(sx, sy, g.side === "CIV" ? 3.5 : 5, 0, Math.PI * 2);
        ctx.fill();
        if (g.side !== "CIV" && cam.scale > 0.04) {
          ctx.fillStyle = "#e2e8f0";
          ctx.font = "10px 'IBM Plex Mono', monospace";
          ctx.fillText(`G${g.gid}(${g.eff}) ${g.radio}`, sx, sy - 8);
        }
      }

      // WEST Players with ACE medical rings
      for (const p of state.players || []) {
        const [sx, sy] = worldToScreen(p.pos[0], p.pos[1]);
        ctx.fillStyle = "#3b82f6";
        ctx.beginPath();
        ctx.arc(sx, sy, 5, 0, Math.PI * 2);
        ctx.fill();
        ctx.lineWidth = 2;
        if (!p.alive || p.cardiac_arrest) ctx.strokeStyle = "#ef4444";
        else if (p.unconscious) ctx.strokeStyle = "#f97316";
        else if (p.bleeding > 0.01) ctx.strokeStyle = "#facc15";
        else ctx.strokeStyle = "#22c55e";
        ctx.beginPath();
        ctx.arc(sx, sy, 8, 0, Math.PI * 2);
        ctx.stroke();
        ctx.fillStyle = "#bfdbfe";
        ctx.font = "10px 'IBM Plex Sans', sans-serif";
        ctx.fillText(p.name, sx, sy - 11);
      }
    }
  }

  function renderUI() {
    if (!state) return;
    document.getElementById("worldPill").textContent = (state.world || "ALTIS").toUpperCase();
    document.getElementById("clockPill").textContent = fmtTime(state.mission_time);
    document.getElementById("fsmPill").textContent = state.fsm_state || "STAGING";
    document.getElementById("yieldPill").classList.toggle("hidden", !state.zeus_yield);

    const h = state.health || {};
    const dot = document.getElementById("healthDot");
    dot.className = "dot " + (h.status_badge === "CONNECTED" ? "ok" : h.status_badge === "GEMINI_ERROR" ? "warn" : "");
    dot.title = h.status_badge || "DISCONNECTED";

    document.querySelectorAll("[data-mode]").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === state.mode);
    });

    const llm = h.llm || {};
    const mVal = `${llm.model || "gemini-4-hydrogen"}|${llm.thinking || "high"}`;
    const sel = document.getElementById("modelSel");
    if ([...sel.options].some((o) => o.value === mVal)) sel.value = mVal;

    const ev = state.eval || {};
    document.getElementById("evalSummary").textContent =
      `${ev.total_proposals || 0} props · agree ${Math.round((ev.agreement_rate || 0) * 100)}% · noop ${Math.round((ev.noop_ratio || 0) * 100)}%`;

    // Telemetry Footer
    document.getElementById("telemetryBar").textContent =
      `FPS ${(h.fps ?? 0).toFixed(1)} | AI ${h.ai ?? 0} | calls ${llm.calls ?? 0} | p50/p95 ${llm.latency_p50_ms ?? 0}/${llm.latency_p95_ms ?? 0}ms | $${(llm.est_cost_usd ?? 0).toFixed(4)}`;

    // ACE Strip
    const strip = document.getElementById("aceStrip");
    strip.textContent = "";
    const ace = state.ace_summary || {};
    const sumChip = document.createElement("span");
    sumChip.className = "ace-chip " + (ace.band === "CRITICAL_CASUALTIES" ? "crit" : ace.band === "STRAINED" ? "bleed" : "ok");
    sumChip.textContent = `SQUAD: ${ace.band || "HEALTHY"}`;
    strip.appendChild(sumChip);

    for (const p of state.players || []) {
      const chip = document.createElement("span");
      let cls = "ok";
      let st = "OK";
      if (!p.alive) { cls = "spec"; st = "KIA"; }
      else if (p.cardiac_arrest) { cls = "crit"; st = "CARDIAC"; }
      else if (p.unconscious) { cls = "crit"; st = "UNCON"; }
      else if (p.bleeding > 0.01) { cls = "bleed"; st = `BLEED ${p.blood_volume.toFixed(1)}L`; }
      else if (p.limping) { cls = "bleed"; st = "LIMP"; }
      chip.className = `ace-chip ${cls}`;
      chip.textContent = `${p.medic_class > 0 ? "[+] " : ""}${p.name}: ${st}`;
      strip.appendChild(chip);
    }
    if ((state.spectators || []).length > 0) {
      const sp = document.createElement("span");
      sp.className = "ace-chip spec";
      sp.textContent = `SPEC (${state.spectators.length}): ${state.spectators.join(", ")}`;
      strip.appendChild(sp);
    }

    // Feed Cards
    const feed = document.getElementById("feedList");
    feed.textContent = "";
    const props = [...(state.proposals || [])].reverse();
    if (props.length === 0) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.style.padding = "12px 4px";
      empty.textContent = "Waiting for earned Fog-of-War intel or Zeus Director Note...";
      feed.appendChild(empty);
    }
    for (const pr of props) {
      const card = document.createElement("div");
      const isNoop = pr.action && pr.action.kind === "noop";
      card.className = `card ${pr.hat === "B" ? "hat-b" : ""} ${!pr.guardrail_ok ? "rejected" : ""} ${isNoop ? "noop" : ""}`;

      const top = document.createElement("div");
      top.className = "card-top mono";
      const left = document.createElement("span");
      left.textContent = `${fmtTime(pr.t)} · HAT ${pr.hat} · #${pr.snapshot_id} · ${pr.latency_ms}ms`;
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
        sum.textContent = "Enemy Intel vs. Ground Truth";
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
        for (const [val, lbl] of [[1, "👍"], [-1, "👎"]]) {
          const rb = document.createElement("button");
          rb.className = `rate-btn ${pr.rating === val ? "on" : ""}`;
          rb.textContent = lbl;
          rb.onclick = () => postJson(`/api/proposal/${pr.proposal_id}/rate`, { rating: pr.rating === val ? 0 : val });
          rateWrap.appendChild(rb);
        }
        foot.appendChild(rateWrap);

        if (pr.status === "pending" && pr.guardrail_ok) {
          const decWrap = document.createElement("div");
          const okBtn = document.createElement("button");
          okBtn.className = "btn sm ok";
          okBtn.textContent = "Approve";
          okBtn.onclick = () => postJson(`/api/proposal/${pr.proposal_id}/decide`, { approve: true });
          const noBtn = document.createElement("button");
          noBtn.className = "btn sm bad";
          noBtn.style.marginLeft = "4px";
          noBtn.textContent = "Reject";
          noBtn.onclick = () => postJson(`/api/proposal/${pr.proposal_id}/decide`, { approve: false });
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
      tabBtn.textContent = relays.length > 0 ? `EVENTS (${evLogs.length} · ${relays.length} TX)` : `EVENTS (${evLogs.length})`;
    }
    const evList = document.getElementById("eventList");
    if (evList) {
      evList.textContent = "";
      for (const r of relays) {
        const rb = document.createElement("div");
        rb.className = "relay-banner mono";
        rb.textContent = `TX IN FLIGHT: G${r.from_gid} (${r.faction}/${r.tier}) — ${r.kind} · ETA ${r.eta_s}s`;
        evList.appendChild(rb);
      }
      if (evLogs.length === 0 && relays.length === 0) {
        const empty = document.createElement("div");
        empty.className = "muted";
        empty.style.padding = "12px 4px";
        empty.textContent = "No live battlefield events recorded yet.";
        evList.appendChild(empty);
      }
      for (const ev of evLogs) {
        const row = document.createElement("div");
        row.className = `ev-row cat-${ev.cat || "INFO"}${ev.pos ? " clickable" : ""}`;
        if (ev.pos) {
          row.title = `Click to pan map to [${ev.pos[0]}, ${ev.pos[1]}]`;
          row.onclick = () => {
            cam.x = ev.pos[0];
            cam.y = ev.pos[1];
            if (cam.scale < 0.08) cam.scale = 0.12;
            draw();
          };
        }
        const tSpan = document.createElement("span");
        tSpan.className = "mono muted";
        tSpan.textContent = fmtTime(ev.t);
        const cSpan = document.createElement("span");
        cSpan.className = "ev-cat mono";
        cSpan.textContent = ev.cat || "INFO";
        const mSpan = document.createElement("span");
        mSpan.textContent = ev.text || "";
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
    btn.onclick = () => postJson("/api/mode", { mode: btn.dataset.mode });
  });
  document.querySelectorAll("[data-layer]").forEach((btn) => {
    btn.onclick = () => {
      layerMode = btn.dataset.layer;
      document.querySelectorAll("[data-layer]").forEach((b) => b.classList.toggle("active", b === btn));
      draw();
    };
  });
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.onclick = () => {
      sidebarTab = btn.dataset.tab;
      document.querySelectorAll("[data-tab]").forEach((b) => b.classList.toggle("active", b === btn));
      document.getElementById("feedList").classList.toggle("hidden", sidebarTab !== "FEED");
      document.getElementById("eventList").classList.toggle("hidden", sidebarTab !== "EVENTS");
    };
  });
  document.getElementById("modelSel").onchange = (e) => {
    const [model, thinking] = e.target.value.split("|");
    postJson("/api/model", { model, thinking });
  };
  document.getElementById("noteForm").onsubmit = async (e) => {
    e.preventDefault();
    const inp = document.getElementById("noteInput");
    const txt = inp.value.trim();
    if (!txt) return;
    inp.value = "";
    await postJson("/api/note", { text: txt });
  };
  document.getElementById("btnBookmark").onclick = () => {
    const lbl = prompt("Bookmark note (optional):", "Interesting moment");
    if (lbl !== null) postJson("/api/bookmark", { label: lbl });
  };
  document.getElementById("btnResync").onclick = () => postJson("/api/resync", {});
  document.getElementById("btnFitAo").onclick = fitAo;
  document.getElementById("btnFitAll").onclick = fitFullMap;

  // Replay mode controls
  const replayBar = document.getElementById("replayBar");
  const recSel = document.getElementById("recSelect");
  const slider = document.getElementById("replaySlider");
  document.getElementById("btnReplayToggle").onclick = async () => {
    replayBar.classList.toggle("hidden");
    if (!replayBar.classList.contains("hidden")) {
      const r = await (await fetch("/api/recordings")).json();
      recSel.textContent = "";
      for (const rec of r.recordings || []) {
        const opt = document.createElement("option");
        opt.value = rec.name;
        opt.textContent = `${rec.name} (${Math.round(rec.bytes / 1024)} KB)`;
        recSel.appendChild(opt);
      }
    }
  };
  document.getElementById("btnLoadRec").onclick = async () => {
    if (!recSel.value) return;
    const data = await (await fetch(`/api/recordings/${encodeURIComponent(recSel.value)}`)).json();
    replayEvents = data.events || [];
    replayMode = true;
    slider.max = String(Math.max(0, replayEvents.length - 1));
    slider.value = slider.max;
    applyReplayIndex(Number(slider.value));
  };
  document.getElementById("btnExitReplay").onclick = async () => {
    replayMode = false;
    replayBar.classList.add("hidden");
    state = await (await fetch("/api/state")).json();
    renderUI();
  };
  slider.oninput = () => applyReplayIndex(Number(slider.value));

  function applyReplayIndex(idx) {
    document.getElementById("replayLabel").textContent = `${idx + 1} / ${replayEvents.length}`;
    const props = [];
    const intel = [];
    let fsmSt = "STAGING";
    let t = 0;
    for (let i = 0; i <= idx && i < replayEvents.length; i++) {
      const ev = replayEvents[i];
      t = ev.t || t;
      if (ev.rec === "fsm_transition") fsmSt = ev.data.state || fsmSt;
      if (ev.rec === "c2_intel") intel.push(ev.data);
      if (ev.rec === "proposal") props.push(ev.data.proposal || ev.data);
    }
    state = { ...(state || {}), mission_time: t, fsm_state: fsmSt, proposals: props, fow_intel: intel.slice(-20) };
    renderUI();
  }

  // Pan & zoom on canvas
  canvas.addEventListener("mousedown", (e) => {
    dragging = true;
    dragStart = { x: e.clientX, y: e.clientY, cx: cam.x, cy: cam.y };
  });
  window.addEventListener("mouseup", () => { dragging = false; });
  window.addEventListener("mousemove", (e) => {
    const rect = canvas.getBoundingClientRect();
    const [wx, wy] = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    if (atlas && wx >= 0 && wy >= 0 && wx <= atlas.worldSize && wy <= atlas.worldSize) {
      document.getElementById("cursorReadout").textContent =
        `Grid ${String(Math.floor(wx / 100)).padStart(3, "0")} ${String(Math.floor(wy / 100)).padStart(3, "0")} · ${elevAt(wx, wy)}m ASL`;
    }
    if (!dragging) return;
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
    try {
      const resp = await fetch("/api/atlas");
      if (resp.ok) {
        atlas = await resp.json();
        terrainCanvas = buildTerrainCanvas(atlas);
        fitFullMap();
      }
    } catch (e) {
      console.warn("Atlas load error:", e);
    }

    let lastSseAt = 0;

    async function pollState() {
      if (replayMode) return;
      try {
        const r = await fetch("/api/state", { cache: "no-store" });
        if (r.ok) {
          state = await r.json();
          renderUI();
        }
      } catch (_) {}
    }

    await pollState();

    const es = new EventSource("/api/stream");
    es.addEventListener("state", (ev) => {
      lastSseAt = Date.now();
      if (replayMode) return;
      state = JSON.parse(ev.data);
      renderUI();
    });
    es.addEventListener("health", (ev) => {
      lastSseAt = Date.now();
      if (replayMode || !state) return;
      state.health = JSON.parse(ev.data);
      renderUI();
    });

    // Safety-net fallback poll (3s) whenever SSE is stalled or buffered by proxy
    setInterval(() => {
      if (Date.now() - lastSseAt > 5000) {
        pollState();
      }
    }, 3000);
  }

  boot();
})();
