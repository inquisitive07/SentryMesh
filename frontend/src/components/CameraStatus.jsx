import React from 'react'
import { Camera } from 'lucide-react'
import { formatNodeName } from '../utils/labels'
import { formatRelativeTime } from '../utils/time'

/**
 * CV Camera status card, from the backend's /health cv_nodes and WS cv_status.
 * Separate from the sensor-node counts: cameras never count towards "Nodes online".
 */
export default function CameraStatus({ cameras = [] }) {
  return (
    <div className="card !p-4 min-w-[260px]" data-testid="camera-status">
      <div className="flex items-center gap-2 mb-2">
        <Camera className="w-4 h-4 text-cyan-400" />
        <h3 className="card-title">CV Camera</h3>
      </div>

      {!cameras || cameras.length === 0 ? (
        <div className="flex items-start gap-2 text-xs text-slate-400">
          <span className="mt-1 inline-flex rounded-full h-2 w-2 bg-slate-500 shrink-0" />
          <p>
            No camera connected yet. Alerts can't be visually verified until the camera starts sending to the
            backend.
          </p>
        </div>
      ) : (
        <ul className="space-y-2">
          {cameras.map((cam) => {
            const online = cam.status === 'online'
            return (
              <li key={cam.node_id} className="text-xs">
                <div className="flex items-center gap-2">
                  <span
                    className={`inline-flex rounded-full h-2 w-2 shrink-0 ${online ? 'bg-emerald-500' : 'bg-slate-500'}`}
                  />
                  <span className="font-semibold text-slate-200">{formatNodeName(cam.node_id)}</span>
                  <span className={online ? 'text-emerald-300' : 'text-slate-400'}>{online ? 'Online' : 'Offline'}</span>
                  {cam.spooled > 0 && (
                    <span
                      className="px-1.5 rounded bg-amber-950/70 text-amber-300 border border-amber-500/30"
                      title="Alerts waiting on the camera laptop to be delivered"
                    >
                      {cam.spooled} queued
                    </span>
                  )}
                </div>
                <p className="text-slate-500 mt-0.5 pl-4">
                  {online
                    ? [
                        cam.fps != null ? `${Number(cam.fps).toFixed(1)} fps` : null,
                        cam.last_seen ? `last contact ${formatRelativeTime(cam.last_seen)}` : null,
                      ]
                        .filter(Boolean)
                        .join(' · ') || 'Watching the fence'
                    : `${cam.last_seen ? `Last contact ${formatRelativeTime(cam.last_seen)}. ` : ''}New alerts can't be visually verified while it is offline.`}
                </p>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
