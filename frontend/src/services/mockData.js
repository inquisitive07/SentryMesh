// Mock data for the dashboard's demo / fallback mode (no backend). Clearly labelled "Demo data" in the UI.
// Produces raw objects in the backend's /events, /nodes and /health formats, matching the real setup:
//   Live view       -> node_01 (the real ESP32 node) + cam_01 (CV Camera covering node_01)
//   Simulation view -> sim_02 .. sim_05 (simulated nodes; camera verification comes from the simulator)

const LIVE_NODE = 'node_01'
const CAMERA = 'cam_01'
const SIM_NODES = ['sim_02', 'sim_03', 'sim_04', 'sim_05']
const OFFLINE_SIM_NODE = 'sim_05' // shown offline so the grey state is visible in the demo

// Same camera rules as the backend (backend/fusion.py): only walk_run / climbing_cutting are camera-verifiable.
const VISUAL_REASON = { walk_run: 'CROSSED INTO RESTRICTED AREA', climbing_cutting: 'CLIMBING WALL' }

// normal_noise 35%, walk_run 25%, vehicle 15%, digging 15%, climbing_cutting 10%
function randomClass() {
  const r = Math.random()
  if (r < 0.35) return 'normal_noise'
  if (r < 0.6) return 'walk_run'
  if (r < 0.75) return 'vehicle'
  if (r < 0.9) return 'digging'
  return 'climbing_cutting'
}

function randomConfidence(cls) {
  const c = cls === 'normal_noise' ? 0.45 + Math.random() * 0.4 : 0.6 + Math.random() * 0.35
  return +Math.min(0.99, c).toFixed(2)
}

function sqliteDate(d) {
  return d.toISOString().slice(0, 19).replace('T', ' ')
}

function randomNode() {
  if (Math.random() < 0.5) return LIVE_NODE
  // the offline sim node only has older events
  return SIM_NODES[Math.floor(Math.random() * (SIM_NODES.length - 1))]
}

/**
 * One sensor alert (raw backend format). For node_01 a camera-verifiable alert may be linked to a CV event:
 * pass `linkTo` = { cvId, cvTime } to set the link fields (the CV event itself comes from createRawCvEvent).
 */
export function createRawSensorEvent(id, date, nodeId = null, cls = null, { linkTo = null, simVerified = null } = {}) {
  const node = nodeId || randomNode()
  const klass = cls || randomClass()
  const isSim = node.startsWith('sim_')
  const isNormal = klass === 'normal_noise'
  const visual = Boolean(VISUAL_REASON[klass])
  const received = new Date(date.getTime() + Math.floor(120 + Math.random() * 450))

  const raw = {
    id,
    node_id: node,
    timestamp: date.toISOString(),
    class: klass,
    confidence: randomConfidence(klass),
    verified: 0,
    received_at: sqliteDate(received),
  }

  if (isSim) {
    // The simulator publishes only the base alert format; its own camera model sets `verified`.
    const v = simVerified !== null ? simVerified : visual && Math.random() < 0.5
    raw.verified = v ? 1 : 0
    return raw
  }

  // node_01 (live bridge) also sends threat, consistency and the 4-group display
  raw.threat = isNormal ? +(Math.random() * 0.3).toFixed(2) : +(0.55 + Math.random() * 0.44).toFixed(2)
  raw.consistency = [0.4, 0.6, 0.8, 1.0][Math.floor(Math.random() * 4)]
  raw.group = !isNormal && Math.random() < 0.12 ? 'unclear' : null
  raw.cv_agreement = visual ? 'no_cv_event' : 'not_visual'
  if (linkTo && visual) {
    raw.verified = 1
    raw.cv_agreement = 'agreed'
    raw.cv_event_id = linkTo.cvId
    raw.cv_reason = VISUAL_REASON[klass]
    raw.cv_confidence = 0.9
    raw.cv_node_id = CAMERA
    raw.cv_received_at = sqliteDate(linkTo.cvTime)
  }
  return raw
}

/** One CV Camera event (raw backend format, source "cv"). No snapshot in demo mode (shows the empty state). */
export function createRawCvEvent(id, date, { cls = 'walk_run', linkedIds = [] } = {}) {
  const reason = VISUAL_REASON[cls] || VISUAL_REASON.walk_run
  return {
    id,
    node_id: CAMERA,
    source: 'cv',
    timestamp: date.toISOString(),
    received_at: sqliteDate(new Date(date.getTime() + 300)),
    class: 'perimeter_breach',
    confidence: 0.9,
    verified: 1,
    reason,
    has_snapshot: false,
    linked_event_ids: linkedIds,
    metadata: {
      track_id: Math.floor(1 + Math.random() * 40),
      person_confidence: +(0.7 + Math.random() * 0.25).toFixed(2),
      mode: cls === 'climbing_cutting' ? 'climb' : 'zone',
      dwell_seconds: +(1 + Math.random() * 6).toFixed(1),
      source_name: 'demo',
    },
  }
}

/** Is this sensor alert a node_01 alert the camera could verify? */
export function isCameraVerifiable(raw) {
  return raw.node_id === LIVE_NODE && Boolean(VISUAL_REASON[raw.class])
}

/** Builds the CV event + link for a node_01 sensor alert (mutates `sensorRaw`). */
export function linkSensorToCv(sensorRaw, cvId, cvDate) {
  const cv = createRawCvEvent(cvId, cvDate, { cls: sensorRaw.class, linkedIds: [sensorRaw.id] })
  Object.assign(sensorRaw, {
    verified: 1,
    cv_agreement: 'agreed',
    cv_event_id: cvId,
    cv_reason: cv.reason,
    cv_confidence: cv.confidence,
    cv_node_id: CAMERA,
    cv_received_at: cv.received_at,
  })
  return cv
}

/**
 * ~`count` events over the last 24 h, newest first, ids descending. Includes a few very recent alerts
 * so the fence line shows live colours, and CV events linked to some node_01 alerts.
 */
export function generateInitialMockEvents(count = 60) {
  const now = Date.now()
  const items = [] // { raw, linkedTo?: sensor item }

  const add = (raw) => {
    const item = { raw }
    items.push(item)
    return item
  }

  // Fresh activity: a visually verified node_01 alert, an unverified sim alert, a noise event
  const fresh = add(createRawSensorEvent(0, new Date(now - 12 * 1000), LIVE_NODE, 'walk_run'))
  fresh.wantsLink = true
  add(createRawSensorEvent(0, new Date(now - 35 * 1000), 'sim_03', 'digging', { simVerified: false }))
  add(createRawSensorEvent(0, new Date(now - 55 * 1000), 'sim_02', 'normal_noise'))
  add(createRawSensorEvent(0, new Date(now - 3 * 60 * 60 * 1000), OFFLINE_SIM_NODE, 'vehicle'))

  const span = 24 * 60 * 60 * 1000
  while (items.length < count) {
    const t = new Date(now - Math.floor(Math.pow(Math.random(), 1.4) * span) - 60 * 1000)
    const it = add(createRawSensorEvent(0, t))
    if (isCameraVerifiable(it.raw) && Math.random() < 0.55) it.wantsLink = true
  }

  // CV events for the linked alerts (+2 s) and two stand-alone camera detections
  items.slice().forEach((it) => {
    if (!it.wantsLink) return
    const t = new Date(new Date(it.raw.timestamp).getTime() + 2000)
    const cv = add(createRawCvEvent(0, t, { cls: it.raw.class }))
    cv.verifies = it
  })
  add(createRawCvEvent(0, new Date(now - 2 * 60 * 60 * 1000)))
  add(createRawCvEvent(0, new Date(now - 9 * 60 * 60 * 1000)))

  // Newest first; ids descending; then resolve the links with the final ids
  items.sort((a, b) => new Date(b.raw.timestamp) - new Date(a.raw.timestamp))
  items.forEach((it, idx) => {
    it.raw.id = items.length - idx
  })
  items.forEach((it) => {
    if (!it.verifies) return
    const sensor = it.verifies.raw
    it.raw.linked_event_ids = [sensor.id]
    Object.assign(sensor, {
      verified: 1,
      cv_agreement: 'agreed',
      cv_event_id: it.raw.id,
      cv_reason: it.raw.reason,
      cv_confidence: it.raw.confidence,
      cv_node_id: CAMERA,
      cv_received_at: it.raw.received_at,
    })
  })

  return items.map((it) => it.raw)
}

// ---- Nodes, cameras and health in the backend's /nodes and /health formats ----

export function getMockNodes(now = Date.now()) {
  const iso = (msAgo) => new Date(now - msAgo).toISOString()
  return [
    {
      node_id: LIVE_NODE,
      status: 'online',
      last_seen: iso(4000),
      first_seen: iso(26 * 3600 * 1000),
      firmware_version: '1.0.0',
      ip: '192.168.1.50',
      piezo_health: 'ok',
    },
    ...SIM_NODES.map((id) => ({
      node_id: id,
      status: id === OFFLINE_SIM_NODE ? 'offline' : 'online',
      last_seen: iso(id === OFFLINE_SIM_NODE ? 3 * 3600 * 1000 : 6000),
      first_seen: iso(26 * 3600 * 1000),
      firmware_version: 'sim',
      ip: null,
    })),
  ]
}

export function getMockCameras(now = Date.now()) {
  return [
    {
      node_id: CAMERA,
      status: 'online',
      last_seen: new Date(now - 3000).toISOString(),
      fps: 12.5,
      source_name: 'demo',
      spooled: 0,
    },
  ]
}

const mockHealthCounters = { received: 74, stored: 71, rejected: 3, heartbeats: 412, status_messages: 9 }

export function getMockHealth() {
  return {
    status: 'ok',
    ...mockHealthCounters,
    rejected_other: 0,
    mqtt_connected: true,
    ws_clients: 1,
    cv_received: 12,
    cv_stored: 12,
    cv_rejected: 0,
    cv_duplicates: 0,
    cv_heartbeats: 180,
    cv_nodes: getMockCameras(),
  }
}

export function incrementMockHealth(stored = true) {
  mockHealthCounters.received += 1
  if (stored) mockHealthCounters.stored += 1
  else mockHealthCounters.rejected += 1
}
