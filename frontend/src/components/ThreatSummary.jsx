import React from 'react'
import { AlertTriangle } from 'lucide-react'

/**
 * Threat-first summary of one alert: "Threat detected" (prominent), the class as "likely <class> (conf)",
 * and the node's threat score (1 - P(normal_noise)) when the alert carries one (node_01 bridge).
 */
export default function ThreatSummary({ event, size = 'md' }) {
  if (!event) return null
  const big = size === 'md'
  if (!event.isThreat) {
    return <span className="text-emerald-400 text-xs font-medium">No threat ({event.classLabel})</span>
  }
  return (
    <div className={big ? 'space-y-1' : 'space-y-0.5'}>
      <div className={`flex items-center gap-1.5 font-bold uppercase tracking-wide text-rose-400 ${big ? 'text-base' : 'text-xs'}`}>
        <AlertTriangle className={big ? 'w-5 h-5' : 'w-3.5 h-3.5'} />
        <span>Threat detected</span>
        {event.threatPercent !== null && (
          <span className="font-mono text-rose-300 normal-case">{event.threatPercent}%</span>
        )}
      </div>
      <div className={`text-slate-300 ${big ? 'text-sm' : 'text-[11px]'}`}>{event.likelyText}</div>
    </div>
  )
}
