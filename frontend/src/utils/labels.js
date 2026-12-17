// Intrusion class definitions, labels, colors, and node formatting
//
// Colour meaning used everywhere in the dashboard (status only):
//   green = ok / visually verified, amber = detected / not verified, red = active threat, grey = offline.
// Class colours below deliberately avoid those four so a class is never mistaken for a status.

export const CLASS_CONFIG = {
  normal_noise: {
    label: 'Normal/Noise',
    shortLabel: 'Normal',
    color: '#94a3b8',
    bg: 'bg-slate-500/15',
    text: 'text-slate-400',
    border: 'border-slate-500/30',
    badge: 'bg-slate-900 text-slate-200 border-slate-700',
    dot: 'bg-slate-400',
    isAlert: false,
  },
  walk_run: {
    label: 'Walk/Run',
    shortLabel: 'Walk/Run',
    color: '#38bdf8',
    bg: 'bg-sky-500/15',
    text: 'text-sky-400',
    border: 'border-sky-500/30',
    badge: 'bg-slate-900 text-slate-200 border-slate-700',
    dot: 'bg-sky-400',
    isAlert: true,
  },
  vehicle: {
    label: 'Vehicle',
    shortLabel: 'Vehicle',
    color: '#a78bfa',
    bg: 'bg-violet-500/15',
    text: 'text-violet-400',
    border: 'border-violet-500/30',
    badge: 'bg-slate-900 text-slate-200 border-slate-700',
    dot: 'bg-violet-400',
    isAlert: true,
  },
  digging: {
    label: 'Digging',
    shortLabel: 'Digging',
    color: '#f472b6',
    bg: 'bg-pink-500/15',
    text: 'text-pink-400',
    border: 'border-pink-500/30',
    badge: 'bg-slate-900 text-slate-200 border-slate-700',
    dot: 'bg-pink-400',
    isAlert: true,
  },
  climbing_cutting: {
    label: 'Climbing/Cutting',
    shortLabel: 'Climbing/Cutting',
    color: '#818cf8',
    bg: 'bg-indigo-500/15',
    text: 'text-indigo-400',
    border: 'border-indigo-500/30',
    badge: 'bg-slate-900 text-slate-200 border-slate-700',
    dot: 'bg-indigo-400',
    isAlert: true,
  },
  // Computer-vision class (posted by the edge CV camera over HTTP). NOT a sensor class: it is excluded from
  // ALL_CLASSES / ALERT_CLASSES below, so the sensor-class filter and chart stay exactly the five sensor classes.
  perimeter_breach: {
    label: 'Perimeter Breach (CV)',
    shortLabel: 'Perimeter Breach',
    color: '#22d3ee', // Cyan
    bg: 'bg-cyan-500/15',
    text: 'text-cyan-400',
    border: 'border-cyan-500/30',
    badge: 'bg-cyan-950/60 text-cyan-300 border-cyan-500/30',
    dot: 'bg-cyan-400',
    isAlert: true,
    isCv: true,
  },
}

export const ALL_CLASSES = Object.keys(CLASS_CONFIG).filter((cls) => !CLASS_CONFIG[cls].isCv)
export const ALERT_CLASSES = ALL_CLASSES.filter((cls) => CLASS_CONFIG[cls].isAlert)
export const CV_CLASSES = Object.keys(CLASS_CONFIG).filter((cls) => CLASS_CONFIG[cls].isCv)

// Where an event came from: 'iot' = ESP32 sensor nodes (MQTT), 'cv' = edge computer-vision camera (HTTP).
export const SOURCE_CONFIG = {
  iot: {
    label: 'Sensors',
    longLabel: 'Sensor nodes (seismic + acoustic)',
    badge: 'bg-slate-900 text-slate-300 border-slate-600/60',
  },
  cv: {
    label: 'CV Camera',
    longLabel: 'Computer-vision camera',
    badge: 'bg-cyan-950/60 text-cyan-300 border-cyan-500/30',
  },
}

export function getSourceConfig(source) {
  return SOURCE_CONFIG[source] || SOURCE_CONFIG.iot
}

export function getClassLabel(cls) {
  return CLASS_CONFIG[cls]?.label || cls || 'Unknown'
}

export function getClassConfig(cls) {
  return (
    CLASS_CONFIG[cls] || {
      label: cls || 'Unknown',
      shortLabel: cls || 'Unknown',
      color: '#94a3b8',
      bg: 'bg-slate-500/15',
      text: 'text-slate-400',
      border: 'border-slate-500/30',
      badge: 'bg-slate-900 text-slate-300 border-slate-700',
      dot: 'bg-slate-400',
      isAlert: true,
    }
  )
}

/**
 * Format raw node_id (e.g. "node_01") into human display label "Node 01"
 */
export function formatNodeName(nodeId) {
  if (!nodeId) return 'Unknown Node'
  const match = String(nodeId).match(/^node_?(\d+)$/i)
  if (match) {
    const num = match[1].padStart(2, '0')
    return `Node ${num}`
  }
  // CV cameras: cam_01 -> "Camera 01"
  const cam = String(nodeId).match(/^cam(?:era)?_?(\d+)$/i)
  if (cam) {
    return `Camera ${cam[1].padStart(2, '0')}`
  }
  return nodeId
}


// ---- Live / Simulation view ----
// Live = real devices (node_01, cam_01, ...); Simulation = simulated nodes (sim_02, sim_03, ...).
export function isSimNodeId(nodeId) {
  return String(nodeId || '').startsWith('sim_')
}

export function isInView(nodeId, view) {
  return view === 'sim' ? isSimNodeId(nodeId) : !isSimNodeId(nodeId)
}

// ---- Plain-language explanations used by the (i) tooltips ----
export const TIPS = {
  threat:
    'Threat % = how sure the node is that the signal is NOT normal background noise (1 − P(normal/noise)). 50% or more counts as "Detected".',
  predicted:
    "The ML model's best guess of the activity, with its probability. \"type unclear\" when it is less than 60% sure.",
  modelProb:
    "The ML model's probability for the predicted class. This is the score used in the table, the filters and the CSV.",
  consistency:
    "Share of the last 5 sensor windows (2.5 s) whose top class was the same as this alert. High = a steady signal, not a one-off blip.",
  visuallyVerified:
    'Only when the backend linked this alert to a CV Camera event: the camera covers the node, both happened within ±10 s, and the camera can see this activity (walk/run, climbing). Digging and vehicles cannot be verified by camera.',
  simVerified:
    "Simulated nodes: the simulator's camera model decides, not a real camera.",
  cvAgreement:
    'Whether the CV Camera saw the same thing: "Agreed" means a linked camera event. Otherwise the reason it could not verify.',
  activeNow: 'Sensor alerts (not normal/noise) in the last 5 minutes.',
  minConfidence: 'Hide alerts whose model probability is below this value.',
}
