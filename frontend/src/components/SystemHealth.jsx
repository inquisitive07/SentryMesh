import React from 'react'
import { ChevronRight, Wrench } from 'lucide-react'
import { useEvents } from '../hooks/useEvents'
import { useHealth } from '../hooks/useHealth'

function Row({ label, value, tone = 'text-slate-200' }) {
  return (
    <div className="flex items-center justify-between py-1.5 border-b border-slate-800/60 last:border-0 text-xs">
      <span className="text-slate-400">{label}</span>
      <span className={`font-mono font-semibold ${tone}`}>{value}</span>
    </div>
  )
}

/**
 * Diagnostics for the operator, collapsed by default: data source (backend / demo data), backend link,
 * and the backend's /health ingest counters. Not needed to follow the demo.
 */
export default function SystemHealth() {
  const { mode, setMode, isFallback, retryBackend } = useEvents()
  const h = useHealth()
  const live = !h.isMock && h.isConnected

  return (
    <details className="card !p-0 group" data-testid="system-health">
      <summary className="flex items-center gap-2 px-5 py-3 cursor-pointer select-none list-none [&::-webkit-details-marker]:hidden">
        <ChevronRight className="w-4 h-4 text-slate-500 transition-transform group-open:rotate-90" />
        <Wrench className="w-4 h-4 text-slate-400" />
        <span className="card-title">System health</span>
        <span className="text-xs text-slate-500">backend link, data source and message counters</span>
      </summary>

      <div className="px-5 pb-5 grid grid-cols-1 md:grid-cols-3 gap-5">
        <div>
          <h4 className="text-xs font-semibold text-slate-300 mb-2">Data source</h4>
          <div className="flex bg-slate-950 rounded-lg p-0.5 border border-slate-800 text-xs w-fit">
            {[
              ['live', 'Backend'],
              ['demo', 'Demo data'],
            ].map(([m, label]) => (
              <button
                key={m}
                type="button"
                onClick={() => (m === 'live' && mode === 'live' && isFallback ? retryBackend() : setMode(m))}
                className={`px-3 py-1 rounded-md transition-colors ${
                  mode === m ? 'bg-slate-700 text-white' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="text-xs text-slate-500 mt-2 leading-snug">
            {mode === 'demo'
              ? 'Showing generated demo data; nothing comes from the backend.'
              : isFallback
                ? 'Backend unreachable: showing demo data until it is reachable again (click Backend to retry).'
                : 'Showing real alerts from the backend.'}
          </p>
          <div className="mt-3">
            <Row label="Backend" value={live ? (h.isWsConnected ? 'real-time' : 'polling every 3 s') : 'not connected'} tone={live ? 'text-emerald-300' : 'text-slate-400'} />
            <Row label="MQTT broker" value={live ? (h.mqtt_connected ? 'connected' : 'disconnected') : '—'} tone={live && !h.mqtt_connected ? 'text-amber-300' : 'text-slate-200'} />
            <Row label="Dashboards connected" value={live ? h.ws_clients : '—'} />
          </div>
        </div>

        {!live ? (
          <div className="md:col-span-2 text-xs text-slate-400 self-center">
            Message counters come from the backend's /health and are only shown while it is connected.
          </div>
        ) : (
          <>
        <div>
          <h4 className="text-xs font-semibold text-slate-300 mb-2">Sensor messages (since backend start)</h4>
          <Row label="Alerts received" value={h.received} />
          <Row label="Alerts stored" value={h.stored} />
          <Row label="Alerts rejected (bad format)" value={h.rejected} tone={h.rejected > 0 ? 'text-amber-300' : 'text-slate-200'} />
          <Row label="Heartbeats" value={h.heartbeats} />
          <Row label="Status messages" value={h.status_messages} />
          <Row label="Other rejected" value={h.rejected_other} tone={h.rejected_other > 0 ? 'text-amber-300' : 'text-slate-200'} />
        </div>

        <div>
          <h4 className="text-xs font-semibold text-slate-300 mb-2">CV Camera messages</h4>
          <Row label="Events received" value={h.cv_received} />
          <Row label="Events stored" value={h.cv_stored} />
          <Row label="Rejected" value={h.cv_rejected} tone={h.cv_rejected > 0 ? 'text-amber-300' : 'text-slate-200'} />
          <Row label="Duplicates ignored" value={h.cv_duplicates} />
          <Row label="Heartbeats" value={h.health?.cv_heartbeats ?? 0} />
        </div>
          </>
        )}
      </div>
    </details>
  )
}
