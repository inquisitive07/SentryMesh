import React from 'react'
import { useNavigate } from 'react-router-dom'
import { Server, ArrowRight } from 'lucide-react'
import { useEvents } from '../hooks/useEvents'
import { NodeStatusBadge, ClassBadge, PiezoHealthBadge } from '../components/StatusBadge'
import { formatNodeName, TIPS } from '../utils/labels'
import { formatRelativeTime } from '../utils/time'
import ThreatSummary from '../components/ThreatSummary'
import CameraStatus from '../components/CameraStatus'
import InfoTip from '../components/InfoTip'

// Most common alert class in the last 24h (background noise ignored)
function topAlertClass(classCounts) {
  let top = null
  let max = 0
  Object.entries(classCounts || {}).forEach(([cls, count]) => {
    if (cls !== 'normal_noise' && count > max) {
      max = count
      top = cls
    }
  })
  return top
}

function Row({ label, children, tip }) {
  return (
    <div className="flex items-center justify-between py-1.5 border-b border-slate-800/60 last:border-0">
      <span className="text-slate-400 inline-flex items-center gap-1.5">
        {label}
        {tip && <InfoTip text={tip} align="left" />}
      </span>
      <span className="text-slate-200">{children}</span>
    </div>
  )
}

export default function Nodes() {
  const { nodesStatus, cvNodes, loading, view } = useEvents()
  const navigate = useNavigate()
  const isSim = view === 'sim'
  const nodes = nodesStatus.allNodes

  return (
    <div className="space-y-6 pb-12">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">{isSim ? 'Simulated nodes' : 'Nodes'}</h1>
          <p className="text-sm text-slate-400 mt-1">
            {isSim
              ? 'Simulated sensor nodes from the simulation engine.'
              : 'ESP32 fence nodes (vibration + sound sensors) and the CV Camera.'}{' '}
            <span className="text-slate-300 font-medium">
              {nodesStatus.onlineCount} of {nodesStatus.totalCount} nodes online.
            </span>
          </p>
        </div>
        {!isSim && <CameraStatus cameras={cvNodes} />}
      </div>

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
          {[...Array(3)].map((_, i) => (
            <div key={i} className="h-56 bg-slate-900/60 rounded-xl animate-pulse border border-slate-800" />
          ))}
        </div>
      ) : nodes.length === 0 ? (
        <div className="card text-center py-12">
          <Server className="w-8 h-8 text-slate-500 mx-auto mb-3" />
          <p className="text-sm font-semibold text-slate-200">
            {isSim ? 'No simulated nodes yet' : 'No sensor node has reported yet'}
          </p>
          <p className="text-xs text-slate-400 mt-1">
            {isSim
              ? 'Start the simulator; its nodes appear here as soon as they send a heartbeat.'
              : 'Power on Node 01 (or start the mic bridge); it appears here with its first heartbeat.'}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
          {nodes.map((node) => {
            const topClass = topAlertClass(node.classCounts)
            const hasBackendCount = node.alertCount !== null && node.alertCount !== undefined
            return (
              <div
                key={node.id}
                onClick={() => navigate(`/alerts?node=${node.id}`)}
                className={`card group cursor-pointer hover:border-slate-600 transition-colors flex flex-col justify-between ${
                  node.online ? '' : 'opacity-80'
                }`}
              >
                <div>
                  <div className="flex items-start justify-between mb-3">
                    <div>
                      <h3 className="text-base font-bold text-slate-100">{formatNodeName(node.id)}</h3>
                      {formatNodeName(node.id) !== node.id && (
                        <span className="font-mono text-xs text-slate-500">{node.id}</span>
                      )}
                    </div>
                    <div className="flex flex-col items-end gap-1.5">
                      <NodeStatusBadge online={node.online} size="sm" />
                      <PiezoHealthBadge health={node.piezoHealth} online={node.online} />
                    </div>
                  </div>

                  {node.lastEvent ? (
                    <div className="p-3 rounded-lg border border-slate-800 bg-slate-950/50">
                      <ThreatSummary event={node.lastEvent} size="sm" />
                      <span className="block text-xs text-slate-500 mt-1">
                        Last alert {formatRelativeTime(node.lastEvent.timestamp)}
                      </span>
                    </div>
                  ) : (
                    <div className="p-3 rounded-lg border border-dashed border-slate-800 text-xs text-slate-400">
                      No alerts from this node yet.
                    </div>
                  )}

                  <div className="mt-3 text-xs">
                    <Row label="Last heard from">
                      {node.lastSeenTime ? formatRelativeTime(node.lastSeenTime) : 'never'}
                    </Row>
                    <Row label={hasBackendCount ? 'Alerts (all time)' : 'Alerts (24h)'}>
                      <span className="font-mono">{hasBackendCount ? node.alertCount : node.alertsCount24h}</span>
                    </Row>
                    <Row label={isSim ? 'Verified, simulated (24h)' : 'Visually verified (24h)'} tip={isSim ? TIPS.simVerified : TIPS.visuallyVerified}>
                      <span className="font-mono">
                        {node.verifiedCount24h} of {node.alertsCount24h}
                      </span>
                    </Row>
                    <Row label="Most common (24h)">
                      {topClass ? <ClassBadge cls={topClass} size="sm" /> : <span className="text-slate-500">—</span>}
                    </Row>
                    {node.firmwareVersion && (
                      <Row label="Firmware">
                        <span className="font-mono">{node.firmwareVersion}</span>
                      </Row>
                    )}
                    {node.ip && (
                      <Row label="IP address">
                        <span className="font-mono">{node.ip}</span>
                      </Row>
                    )}
                  </div>
                </div>

                <div className="pt-3 mt-3 border-t border-slate-800 flex items-center justify-between text-sm text-cyan-400 group-hover:text-cyan-300">
                  <span>Show this node's alerts</span>
                  <ArrowRight className="w-4 h-4" />
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
