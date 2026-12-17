import React from 'react'
import { ShieldCheck, ShieldAlert, Wifi, WifiOff, Camera, Cpu } from 'lucide-react'
import { getClassConfig, getSourceConfig } from '../utils/labels'

export function ClassBadge({ cls, size = 'md' }) {
  const config = getClassConfig(cls)
  const sizeClasses = size === 'sm' ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-1 text-xs'

  return (
    <span
      className={`inline-flex items-center gap-1.5 font-medium rounded-full border ${config.badge} ${sizeClasses}`}
    >
      <span className={`w-1.5 h-1.5 rounded-full ${config.dot}`} />
      <span>{config.label}</span>
    </span>
  )
}

/**
 * Visual verification of one alert (normalized event). Green "Visually verified" ONLY when the sensor alert is linked
 * to a CV Camera event (event.visuallyVerified); sim_* nodes may show "Verified (simulated camera)". Everything else
 * is "Not visually verified" with the reason. CV Camera events show "CV Camera detection".
 */
export function VerificationBadge({ event, size = 'md' }) {
  if (!event) return null
  const isSmall = size === 'sm'
  const sizeClasses = isSmall ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-1 text-xs'
  const icon = isSmall ? 'w-3 h-3' : 'w-3.5 h-3.5'

  if (event.isCv) {
    return (
      <span
        className={`inline-flex items-center gap-1.5 font-medium rounded-full border bg-cyan-950/60 text-cyan-300 border-cyan-500/30 ${sizeClasses}`}
        title="Raised by the CV Camera itself: a visual detection, not an ML sensor prediction"
      >
        <Camera className={icon} />
        <span>CV Camera detection</span>
      </span>
    )
  }

  if (event.visuallyVerified) {
    return (
      <span
        className={`inline-flex items-center gap-1.5 font-medium rounded-full bg-emerald-950/60 text-emerald-300 border border-emerald-500/30 ${sizeClasses}`}
        title={`Linked to CV Camera event #${event.cvEventId} (${event.cvNodeLabel}: ${event.cvReason || 'no reason'})`}
        data-testid="visually-verified"
      >
        <ShieldCheck className={`${icon} text-emerald-400`} />
        <span>Visually verified</span>
      </span>
    )
  }

  if (event.simulatedVerified) {
    return (
      <span
        className={`inline-flex items-center gap-1.5 font-medium rounded-full bg-indigo-950/60 text-indigo-300 border border-indigo-500/30 ${sizeClasses}`}
        title="Simulated node: verified by the simulator's camera model, not by a real CV Camera"
      >
        <ShieldCheck className={`${icon} text-indigo-400`} />
        <span>Verified (simulated camera)</span>
      </span>
    )
  }

  return (
    <span
      className={`inline-flex items-center gap-1.5 font-medium rounded-full bg-slate-900 text-slate-300 border border-slate-600/60 ${sizeClasses}`}
      title={`Not visually verified: ${event.notVerifiedReason}`}
    >
      <ShieldAlert className={`${icon} text-slate-400`} />
      <span>Not visually verified</span>
    </span>
  )
}

// Where an alert came from: 'cv' = edge computer-vision camera, 'iot' = ESP32 sensor nodes.
export function SourceBadge({ source, size = 'md' }) {
  const config = getSourceConfig(source)
  const sizeClasses = size === 'sm' ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-1 text-xs'
  const Icon = source === 'cv' ? Camera : Cpu
  return (
    <span
      className={`inline-flex items-center gap-1.5 font-medium rounded-full border ${config.badge} ${sizeClasses}`}
      title={config.longLabel}
      data-testid="source-badge"
    >
      <Icon className={size === 'sm' ? 'w-3 h-3' : 'w-3.5 h-3.5'} />
      <span>{config.label}</span>
    </span>
  )
}

export function NodeStatusBadge({ online, size = 'md' }) {
  const isSmall = size === 'sm'
  const sizeClasses = isSmall ? 'px-2 py-0.5 text-xs' : 'px-2.5 py-1 text-xs'

  if (online) {
    return (
      <span
        className={`inline-flex items-center gap-1.5 font-medium rounded-full bg-emerald-950/60 text-emerald-300 border border-emerald-500/30 ${sizeClasses}`}
      >
        <span className="relative flex h-2 w-2">
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
          <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
        </span>
        <Wifi className={isSmall ? 'w-3 h-3' : 'w-3.5 h-3.5'} />
        <span>Online</span>
      </span>
    )
  }

  return (
    <span
      className={`inline-flex items-center gap-1.5 font-medium rounded-full bg-slate-900 text-slate-400 border border-slate-700/60 ${sizeClasses}`}
    >
      <span className="inline-flex rounded-full h-2 w-2 bg-slate-500" />
      <WifiOff className={isSmall ? 'w-3 h-3' : 'w-3.5 h-3.5'} />
      <span>Offline</span>
    </span>
  )
}

export function DemoDataBadge() {
  return (
    <span className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-semibold uppercase tracking-wider rounded border border-amber-500/40 bg-amber-500/15 text-amber-400">
      DEMO DATA
    </span>
  )
}

// Piezo sensor health reported in the node's heartbeats (vibration detector): ok | stuck | offset.
const PIEZO_HEALTH = {
  ok: {
    label: 'Piezo OK',
    cls: 'bg-emerald-950/60 text-emerald-300 border-emerald-500/30',
    dot: 'bg-emerald-400',
    title: 'Piezo sensor healthy',
  },
  stuck: {
    label: 'Piezo stuck',
    cls: 'bg-rose-950/60 text-rose-300 border-rose-500/30',
    dot: 'bg-rose-400',
    title: 'Piezo shows no signal at all: disconnected or ADC stuck',
  },
  offset: {
    label: 'Piezo offset',
    cls: 'bg-amber-950/60 text-amber-300 border-amber-500/30',
    dot: 'bg-amber-400',
    title: 'Piezo mid level has moved: loose wire or clamp-diode leak',
  },
}

export function PiezoHealthBadge({ health, online = true }) {
  if (!health) return null // node does not report piezo health
  const config = PIEZO_HEALTH[health] || {
    label: `Piezo ${health}`,
    cls: 'bg-slate-800/60 text-slate-300 border-slate-600/40',
    dot: 'bg-slate-400',
    title: 'Unknown piezo health value',
  }
  return (
    <span
      className={`inline-flex items-center gap-1.5 font-medium rounded-full border px-2 py-0.5 text-[11px] ${config.cls} ${online ? '' : 'opacity-50'}`}
      title={config.title + (online ? '' : ' (last known; node offline)')}
      data-testid="piezo-health-badge"
    >
      <span className={`w-1.5 h-1.5 rounded-full ${config.dot}`} />
      <span>{config.label}</span>
    </span>
  )
}

export default function StatusBadge({ type, ...props }) {
  if (type === 'class') return <ClassBadge {...props} />
  if (type === 'verification') return <VerificationBadge {...props} />
  if (type === 'source') return <SourceBadge {...props} />
  if (type === 'node') return <NodeStatusBadge {...props} />
  if (type === 'demo') return <DemoDataBadge />
  return null
}

