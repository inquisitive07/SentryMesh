// DOM overlay: scenario control, conditions (weather / CCTV / correlator state), node list, incident feed.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const FEED_MAX = 40;

export class UI {
  constructor({ onStart, onStop }) {
    this.onStart = onStart;
    this.scenarioNames = "";
    this.feed = new Map(); // incident id -> element
    $("stopBtn").onclick = onStop;
  }

  setConnection(text, ok) {
    $("conn").textContent = `MQTT: ${text}`;
    $("conn").style.color = ok ? "#22c55e" : "#f87171";
  }

  setSceneMode(mode, hasToken = true) {
    $("sceneMode").textContent = mode === "google" ? "scene: Google Photorealistic 3D Tiles"
      : hasToken ? "scene: fallback (Cesium OSM Buildings + imagery)" : "scene: no token (OpenStreetMap imagery, flat)";
  }

  notice(lines) {
    const el = $("notice");
    if (!lines || !lines.length) return el.classList.add("hidden");
    el.innerHTML = lines.map(esc).join("<br>");
    el.classList.remove("hidden");
  }

  setSimState(st) {
    const el = $("simStatus");
    if (!st || st.mode === "down") {
      el.textContent = "sim.serve not running (start: python -m sim.serve)";
    } else if (st.mode === "idle") {
      el.innerHTML = `<span class="chip quiet">IDLE</span> quiet conditions, nodes online`;
    } else {
      el.innerHTML = `<span class="chip alerting">RUNNING</span> <b>${esc(st.scenario)}</b> seed ${esc(st.seed)}<br>` +
        `<span class="muted small">t = ${Number(st.t).toFixed(0)} / ${Number(st.duration).toFixed(0)} s &middot; ${esc(st.run_dir || "")}</span>`;
    }
    const names = (st?.scenarios || []).map((s) => s.name).join(",");
    if (names && names !== this.scenarioNames) {
      this.scenarioNames = names;
      const box = $("scenarioButtons");
      box.innerHTML = "";
      for (const s of st.scenarios) {
        const b = document.createElement("button");
        b.innerHTML = `${esc(s.name)}<small>${esc(s.description)}</small>`;
        b.title = s.description;
        b.dataset.name = s.name;
        b.onclick = () => this.onStart(s.name, parseInt($("seed").value || "1", 10));
        box.appendChild(b);
      }
    }
    for (const b of $("scenarioButtons").children) b.classList.toggle("active", st?.mode === "scenario" && b.dataset.name === st.scenario);
  }

  setConditions({ weather, cctv, environmental, simMode }) {
    const w = weather || {};
    const wx = [w.wind > 0 ? `wind ${w.wind}` : null, w.rain > 0 ? `rain ${w.rain}` : null].filter(Boolean).join(", ") || "calm";
    const rows = [
      `<div class="condRow"><span>Weather (simulated)</span><span class="chip ${w.wind > 0 || w.rain > 0 ? "raised" : "quiet"}">${esc(wx)}</span></div>`,
      `<div class="condRow"><span>Correlator</span><span class="chip ${environmental ? "env" : "quiet"}">${environmental ? "ENVIRONMENTAL - suppressing" : "normal"}</span></div>`,
    ];
    for (const [id, on] of Object.entries(cctv || {}))
      rows.push(`<div class="condRow"><span>CCTV ${esc(id)}</span><span class="chip ${on ? "ok" : "down"}">${on ? "online" : "DOWN"}</span></div>`);
    if (simMode === "down") rows.push(`<div class="muted small">no simulator truth</div>`);
    $("conditions").innerHTML = rows.join("");
  }

  setNodes(list) {
    $("nodeList").innerHTML = list.map((n) =>
      `<div class="nodeRow"><span>${esc(n.id)}${n.real ? '<span class="real">REAL</span>' : ""}</span>` +
      `<span class="chip ${n.state}">${n.state === "nodata" ? "no data" : n.state}${n.state === "alerting" && n.cls ? " " + esc(n.cls) : ""}</span></div>`).join("");
  }

  setBanner(on) {
    $("banner").classList.toggle("hidden", !on);
  }

  /** Feed: one card per incident, updated in place, newest on top. */
  feedMessage(msg, kind) {
    let el = this.feed.get(msg.incident_id);
    if (!el) {
      el = document.createElement("div");
      this.feed.set(msg.incident_id, el);
      $("feed").prepend(el);
      while (this.feed.size > FEED_MAX) {
        const [k, old] = this.feed.entries().next().value;
        old.remove();
        this.feed.delete(k);
      }
    } else if (msg.status !== "closed" && el.dataset.kind !== kind) {
      $("feed").prepend(el); // promoted (watch -> incident): move to the top
    }
    if (!(el.dataset.kind === "incident" && kind === "watch")) el.dataset.kind = kind;
    const k = el.dataset.kind;
    const label = k === "incident" ? "INCIDENT" : k === "suppressed" ? "SUPPRESSED" : "WATCH";
    const time = new Date(msg.timestamp).toLocaleTimeString();
    const badges = [msg.verified ? '<span class="badge v">VERIFIED</span>' : '<span class="badge u">UNVERIFIED</span>']
      .concat((msg.flags || []).map((f) => `<span class="badge gap">${esc(f.replace("coverage_gap:", "gap "))}</span>`));
    el.className = `feedItem ${k}${msg.status === "closed" ? " closed" : ""}`;
    el.innerHTML = `<div class="head"><span>${label} ${esc(msg.incident_id)}</span><span class="muted small">${esc(time)}</span></div>` +
      `<div>${esc(msg.class || "?")} ${Math.round((msg.confidence || 0) * 100)}% ${badges.join("")}</div>` +
      `<div class="sub">${esc(msg.track_id)} &middot; s=${Number(msg.position_m).toFixed(0)} m &middot; ${esc(msg.direction)} ` +
      `${Number(msg.speed_mps || 0).toFixed(1)} m/s &middot; ${esc((msg.nodes || []).join(", "))}` +
      `${msg.suppressed_reason ? " &middot; " + esc(msg.suppressed_reason) : ""} &middot; ${esc(msg.verification || "")}` +
      `${msg.status === "closed" ? " &middot; closed" : ""}</div>`;
  }
}
