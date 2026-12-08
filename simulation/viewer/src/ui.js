// DOM overlay: top bar (site, scenario, timer, MQTT), scenario control, conditions (weather / CCTV / correlator),
// node list, incident feed, collapsible panels, dismissible notice.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const FEED_MAX = 40;

// Short display names (the scenario files keep their full names).
const SHORT = {
  intruder_walk_along_fence: "Walk along fence",
  intruder_climb_at_one_point: "Climb at one point",
  vehicle_at_gate: "Vehicle at gate",
  digging_near_post: "Digging near post",
  storm_wind_rain: "Storm, no intruder",
  storm_with_intruder: "Storm + intruder",
  cctv_down_then_intruder: "CCTV down + intruder",
  node_failure_during_intrusion: "Node failure + intruder",
  quiet_baseline: "Quiet baseline",
};
export const shortName = (n) => SHORT[n] || String(n || "").replace(/_/g, " ");
const firstSentence = (s) => (String(s || "").match(/^.*?[.!?](\s|$)/)?.[0] || String(s || "")).trim();

function store(key, val) {
  try {
    if (val === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, val);
  } catch {
    return null;
  }
  return null;
}

export class UI {
  constructor({ onStart, onStop }) {
    this.onStart = onStart;
    this.scenarioNames = "";
    this.selected = store("sm.scenario") || null;
    this.feed = new Map(); // incident id -> element
    $("stopBtn").onclick = onStop;
    $("startBtn").onclick = () => {
      if (this.selected) this.onStart(this.selected, parseInt($("seed").value || "1", 10));
    };
    $("noticeClose").onclick = () => $("notice").classList.add("hidden");
    // collapsible panels, remembered per viewer
    for (const sec of document.querySelectorAll("section[data-panel]")) {
      const key = `sm.collapsed.${sec.dataset.panel}`;
      if (store(key) === "1") sec.classList.add("collapsed");
      sec.querySelector(".toggle").onclick = () => {
        sec.classList.toggle("collapsed");
        store(key, sec.classList.contains("collapsed") ? "1" : "0");
      };
    }
  }

  setConnection(text, ok) {
    const el = $("conn");
    el.className = `dot ${ok ? "ok" : "bad"}`;
    el.title = `MQTT: ${text}`;
    el.textContent = ok ? "MQTT" : "MQTT offline";
  }

  setSite(name) {
    $("siteName").textContent = name || "";
  }

  setSceneMode(mode, hasToken = true) {
    $("sceneMode").textContent = mode === "google" ? "Google 3D tiles"
      : hasToken ? "OSM buildings" : "no token: flat map";
  }

  /** Small dismissible notice (missing token, tiles fallback). Nothing shown when there is nothing to say. */
  notice(lines) {
    if (!lines || !lines.length) return $("notice").classList.add("hidden");
    $("noticeText").innerHTML = lines.map(esc).join("<br>");
    $("notice").classList.remove("hidden");
  }

  setSimState(st) {
    const chip = $("runChip"), name = $("runName"), timer = $("runTimer");
    if (!st || st.mode === "down") {
      chip.className = "chip nodata";
      chip.textContent = "NO SIM";
      name.textContent = "sim.serve not running";
      timer.textContent = "";
      $("simStatus").textContent = "start: python -m sim.serve";
    } else if (st.mode === "idle") {
      chip.className = "chip quiet";
      chip.textContent = "IDLE";
      name.textContent = "quiet, nodes online";
      timer.textContent = "";
      $("simStatus").textContent = "";
    } else {
      chip.className = "chip alerting";
      chip.textContent = "RUNNING";
      name.textContent = shortName(st.scenario);
      name.title = st.scenario;
      timer.textContent = `${Number(st.t).toFixed(0)} / ${Number(st.duration).toFixed(0)} s`;
      $("simStatus").textContent = `seed ${st.seed}`;
    }
    const names = (st?.scenarios || []).map((s) => s.name).join(",");
    if (names && names !== this.scenarioNames) {
      this.scenarioNames = names;
      const box = $("scenarioList");
      box.innerHTML = "";
      for (const s of st.scenarios) {
        const b = document.createElement("button");
        b.className = "scenario";
        b.innerHTML = `<span class="name">${esc(shortName(s.name))}</span><span class="desc">${esc(firstSentence(s.description))}</span>`;
        b.title = `${s.name}: ${s.description}`;
        b.dataset.name = s.name;
        b.onclick = () => this.select(s.name);
        b.ondblclick = () => this.onStart(s.name, parseInt($("seed").value || "1", 10));
        box.appendChild(b);
      }
      if (!st.scenarios.some((s) => s.name === this.selected)) this.selected = null;
      this.select(this.selected);
    }
    for (const b of $("scenarioList").children) b.classList.toggle("running", st?.mode === "scenario" && b.dataset.name === st.scenario);
  }

  select(name) {
    this.selected = name;
    if (name) store("sm.scenario", name);
    for (const b of $("scenarioList").children) b.classList.toggle("active", b.dataset.name === name);
    $("startBtn").disabled = !name;
    $("startBtn").textContent = "Start";
    $("startBtn").title = name ? `Start ${shortName(name)} (seed below)` : "Pick a scenario in the list first";
  }

  setConditions({ weather, cctv, environmental, simMode }) {
    const w = weather || {};
    const wx = [w.wind > 0 ? `wind ${w.wind}` : null, w.rain > 0 ? `rain ${w.rain}` : null].filter(Boolean).join(", ") || "calm";
    const rows = [
      `<div class="condRow"><span>Weather (sim)</span><span class="chip ${w.wind > 0 || w.rain > 0 ? "raised" : "quiet"}">${esc(wx)}</span></div>`,
      `<div class="condRow"><span>Correlator</span><span class="chip ${environmental ? "env" : "quiet"}">${environmental ? "WEATHER - suppressing" : "normal"}</span></div>`,
    ];
    for (const [id, on] of Object.entries(cctv || {}))
      rows.push(`<div class="condRow"><span>CCTV ${esc(id)}</span><span class="chip ${on ? "ok" : "down"}">${on ? "online" : "DOWN"}</span></div>`);
    if (simMode === "down") rows.push(`<div class="muted">no simulator truth</div>`);
    const html = rows.join("");
    if (html !== this.condHtml) $("conditions").innerHTML = this.condHtml = html;
  }

  setNodes(list) {
    const html = list.map((n) =>
      `<div class="nodeRow"><span>${esc(n.id)}${n.real ? '<span class="real">REAL</span>' : ""}</span>` +
      `<span class="chip ${n.state}">${n.state === "nodata" ? "no data" : n.state}${n.state === "alerting" && n.cls ? " " + esc(n.cls) : ""}</span></div>`).join("");
    if (html !== this.nodesHtml) $("nodeList").innerHTML = this.nodesHtml = html;
  }

  setBanner(on) {
    $("banner").classList.toggle("hidden", !on);
  }

  setPointed(text) {
    $("pointed").textContent = text;
  }

  clearFeed() {
    this.feed.clear();
    $("feed").innerHTML = '<div class="muted empty">No incidents yet.</div>';
  }

  /** Feed: one card per incident, updated in place, newest on top. */
  feedMessage(msg, kind) {
    let el = this.feed.get(msg.incident_id);
    if (!el) {
      $("feed").querySelector(".empty")?.remove();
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
    el.innerHTML = `<div class="head"><span>${label} ${esc(msg.incident_id)}</span><span class="muted">${esc(time)}</span></div>` +
      `<div>${esc(msg.class || "?")} ${Math.round((msg.confidence || 0) * 100)}% ${badges.join("")}</div>` +
      `<div class="sub">${esc(msg.track_id)} &middot; s=${Number(msg.position_m).toFixed(0)} m &middot; ${esc(msg.direction)} ` +
      `${Number(msg.speed_mps || 0).toFixed(1)} m/s &middot; ${esc((msg.nodes || []).join(", "))}` +
      `${msg.suppressed_reason ? " &middot; " + esc(msg.suppressed_reason) : ""} &middot; ${esc(msg.verification || "")}` +
      `${msg.status === "closed" ? " &middot; closed" : ""}</div>`;
  }
}
