import React from 'react'
import { Camera } from 'lucide-react'
import { formatNodeName } from '../utils/labels'
import { formatRelativeTime } from '../utils/time'

/**
 * Link status of the edge CV camera(s), from the backend's /health cv_nodes and WS cv_status.
 * Separate from the sensor-node counts: cameras never count towards "Nodes Online / Total".
 */
export default function CameraStatus({ cameras = [] }) {
  if (!cameras || cameras.length === 0) {
    return (
      <div
        className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full border border-slate-700/60 bg-slate-900 text-xs text-slate-400"
        title="No camera has contacted the backend yet. Start cv/movement_analysis.py with --backend-url."
        data-testid="camera-status"
      >
        <Camera className="w-3.5 h-3.5" />
        <span>No camera linked</span>
      </div>
    )
  }

  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="camera-status">
      {cameras.map((cam) => {
        const online = cam.status === 'online'
        const details = [
          cam.source_name ? `Source: ${cam.source_name}` : null,
          cam.fps != null ? `${Number(cam.fps).toFixed(1)} fps` : null,
          cam.last_seen ? `Last contact ${formatRelativeTime(cam.last_seen)}` : null,
        ].filter(Boolean)
        return (
          <div
            key={cam.node_id}
            className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-full border text-xs font-medium ${
              online
                ? 'bg-emerald-950/60 text-emerald-300 border-emerald-500/30'
                : 'bg-slate-900 text-slate-400 border-slate-700/60'
            }`}
            title={details.join(' · ') || undefined}
          >
            <span className="relative flex h-2 w-2">
              {online && (
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
              )}
              <span className={`relative inline-flex rounded-full h-2 w-2 ${online ? 'bg-emerald-500' : 'bg-slate-500'}`} />
            </span>
            <Camera className="w-3.5 h-3.5" />
            <span>{formatNodeName(cam.node_id)}</span>
            <span className="font-normal">{online ? 'online' : 'offline'}</span>
            {cam.spooled > 0 && (
              <span
                className="px-1.5 rounded bg-amber-950/70 text-amber-300 border border-amber-500/30 font-mono text-[10px]"
                title="Alerts waiting on the camera laptop to be delivered"
              >
                {cam.spooled} queued
              </span>
            )}
          </div>
        )
      })}
    </div>
  )
}
