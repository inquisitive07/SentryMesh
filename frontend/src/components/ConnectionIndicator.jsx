import React from 'react'
import { AlertTriangle } from 'lucide-react'

/**
 * Backend link in plain words: green "Connected" (WebSocket), "Connected (slow updates)" (HTTP polling while the
 * WebSocket reconnects), grey "Demo data" when the backend is off or demo data was chosen in System health.
 */
export default function ConnectionIndicator({
  isConnected,
  isWsConnected = false,
  isMock = false,
  isFallback = false,
  mqttConnected = true,
}) {
  const live = !isMock && isConnected
  const text = live
    ? isWsConnected
      ? 'Connected'
      : 'Connected (slow updates)'
    : isFallback
      ? 'Backend offline · demo data'
      : 'Demo data'
  const title = live
    ? isWsConnected
      ? 'Receiving alerts in real time from the backend'
      : 'Real-time link is reconnecting; checking the backend every 3 s meanwhile'
    : isFallback
      ? 'The backend could not be reached, so the dashboard shows demo data. It reconnects when you switch back in System health.'
      : 'Showing demo data (switch back in System health on the Dashboard)'

  return (
    <div className="flex items-center gap-2">
      {live && !mqttConnected && (
        <div
          className="flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border bg-amber-950/60 text-amber-300 border-amber-500/40"
          title="The backend cannot reach the MQTT broker: no new sensor alerts will arrive"
        >
          <AlertTriangle className="w-3.5 h-3.5" />
          <span className="hidden md:inline">Sensor link down</span>
        </div>
      )}

      <div
        className={`flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border ${
          live
            ? 'bg-emerald-950/40 text-emerald-300 border-emerald-500/30'
            : 'bg-slate-800 text-slate-300 border-slate-600'
        }`}
        title={title}
        data-testid="connection-indicator"
      >
        <span className={`inline-flex rounded-full h-2 w-2 ${live ? 'bg-emerald-500' : 'bg-slate-400'}`} />
        <span className="hidden sm:inline">{text}</span>
      </div>
    </div>
  )
}
