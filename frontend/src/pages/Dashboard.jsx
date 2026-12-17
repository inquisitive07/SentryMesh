import React, { useState, useMemo, useEffect } from 'react'
import { ShieldAlert, AlertOctagon, ShieldCheck, Server, Camera, ArrowRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useEvents } from '../hooks/useEvents'
import StatCard from '../components/StatCard'
import FenceLine from '../components/FenceLine'
import ClassChart from '../components/ClassChart'
import TimelineChart from '../components/TimelineChart'
import AlertsTable from '../components/AlertsTable'
import AlertDetailsDrawer from '../components/AlertDetailsDrawer'
import CameraStatus from '../components/CameraStatus'
import SystemHealth from '../components/SystemHealth'
import { parseDate } from '../utils/time'
import { formatNodeName, TIPS } from '../utils/labels'

const MIN = 60 * 1000
const DAY = 24 * 60 * MIN

export default function Dashboard() {
  const { events, nodesStatus, cvNodes, newAlertIds, loading, view } = useEvents()
  const isSim = view === 'sim'

  // Node selected on the fence line: narrows the table and charts to that node
  const [selectedNode, setSelectedNode] = useState(null)
  const [drawerAlert, setDrawerAlert] = useState(null)
  // Show the latest version of the open alert (e.g. after it becomes visually verified)
  const drawerEvent = drawerAlert ? events.find((e) => e.id === drawerAlert.id) || drawerAlert : null

  // Switching Live / Simulation clears the node selection (that node is not in the other view)
  useEffect(() => {
    setSelectedNode(null)
  }, [view])

  const scopedEvents = useMemo(
    () => (selectedNode ? events.filter((e) => e.nodeId === selectedNode) : events),
    [events, selectedNode]
  )
  // Sensor alerts only: camera (CV) events have their own card and must not skew the sensor numbers/charts
  const sensorEvents = useMemo(() => scopedEvents.filter((e) => !e.isCv), [scopedEvents])

  const metrics = useMemo(() => {
    const now = Date.now()
    let alerts24h = 0
    let verified24h = 0
    let active5m = 0
    sensorEvents.forEach((ev) => {
      if (ev.class === 'normal_noise') return
      const t = parseDate(ev.timestamp)?.getTime() || 0
      if (t >= now - 5 * MIN) active5m += 1
      if (t >= now - DAY) {
        alerts24h += 1
        if (ev.verified) verified24h += 1
      }
    })
    let cv24h = 0
    let cv5m = 0
    events.forEach((ev) => {
      if (!ev.isCv) return
      const t = parseDate(ev.timestamp)?.getTime() || 0
      if (t >= now - DAY) cv24h += 1
      if (t >= now - 5 * MIN) cv5m += 1
    })
    return { alerts24h, verified24h, active5m, cv24h, cv5m }
  }, [sensorEvents, events])

  const recentAlerts = useMemo(
    () => scopedEvents.filter((e) => e.class !== 'normal_noise').slice(0, 10),
    [scopedEvents]
  )

  const verifiedPct = metrics.alerts24h > 0 ? Math.round((metrics.verified24h / metrics.alerts24h) * 100) : 0
  const { onlineCount, totalCount } = nodesStatus
  const offlineCount = totalCount - onlineCount

  return (
    <div className="space-y-6 pb-12">
      {/* Header: what this screen is + camera status */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">
            {isSim ? 'Simulated perimeter' : 'Perimeter overview'}
          </h1>
          <p className="text-sm text-slate-400 mt-1 max-w-2xl">
            {isSim
              ? 'Simulated sensor nodes along a virtual fence. Camera verification here comes from the simulator, not a real camera.'
              : 'Fence sensor node (vibration + sound) and the CV Camera that visually verifies what the sensors detect.'}
          </p>
        </div>
        {!isSim && <CameraStatus cameras={cvNodes} />}
      </div>

      {/* Key numbers */}
      <div className={`grid grid-cols-1 sm:grid-cols-2 gap-4 ${isSim ? 'lg:grid-cols-4' : 'lg:grid-cols-5'}`}>
        <StatCard
          title="Alerts (24h)"
          value={metrics.alerts24h}
          subtitle="Sensor alerts, background noise excluded"
          icon={ShieldAlert}
          loading={loading}
        />
        <StatCard
          title="Active now"
          value={metrics.active5m}
          subtitle={metrics.active5m > 0 ? 'Alerts in the last 5 minutes' : 'Quiet for the last 5 minutes'}
          icon={AlertOctagon}
          variant={metrics.active5m > 0 ? 'alert' : 'default'}
          tip={TIPS.activeNow}
          loading={loading}
        />
        <StatCard
          title={isSim ? 'Verified (simulated)' : 'Visually verified'}
          value={metrics.verified24h}
          subtitle={
            metrics.alerts24h > 0 ? `${verifiedPct}% of the last 24h alerts` : 'No alerts in the last 24h'
          }
          icon={ShieldCheck}
          variant={metrics.verified24h > 0 ? 'success' : 'default'}
          tip={isSim ? TIPS.simVerified : TIPS.visuallyVerified}
          loading={loading}
        />
        <StatCard
          title="Nodes online"
          value={`${onlineCount} / ${totalCount}`}
          subtitle={
            totalCount === 0
              ? 'No node has reported yet'
              : offlineCount > 0
                ? `${offlineCount} offline`
                : 'All nodes reporting'
          }
          icon={Server}
          variant={totalCount > 0 && offlineCount === 0 ? 'success' : 'offline'}
          loading={loading}
        />
        {!isSim && (
          <StatCard
            title="CV Camera alerts (24h)"
            value={metrics.cv24h}
            subtitle={metrics.cv5m > 0 ? `${metrics.cv5m} in the last 5 minutes` : 'Detections by the camera itself'}
            icon={Camera}
            variant={metrics.cv5m > 0 ? 'alert' : 'default'}
            loading={loading}
          />
        )}
      </div>

      {/* Fence line */}
      <FenceLine
        nodes={nodesStatus.allNodes}
        view={view}
        selectedNode={selectedNode}
        onSelectNode={setSelectedNode}
        onClearFilter={() => setSelectedNode(null)}
      />

      {/* Recent alerts */}
      <section className="space-y-3">
        <div className="flex items-end justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-100">Recent alerts</h2>
            <p className="text-xs text-slate-400">
              Latest 10{selectedNode ? ` for ${formatNodeName(selectedNode)}` : ''}, background noise hidden. Click a row for details.
            </p>
          </div>
          <Link to="/alerts" className="text-sm text-cyan-400 hover:text-cyan-300 font-medium flex items-center gap-1">
            All alerts
            <ArrowRight className="w-4 h-4" />
          </Link>
        </div>
        <AlertsTable
          events={recentAlerts}
          onSelectAlert={setDrawerAlert}
          newAlertIds={newAlertIds}
          loading={loading}
          emptyMessage={
            selectedNode
              ? `No alerts from ${formatNodeName(selectedNode)} yet`
              : isSim
                ? 'No simulated alerts yet'
                : 'No alerts yet – the perimeter is quiet'
          }
          emptyHint={
            isSim && !selectedNode
              ? 'Start a simulation scenario and its alerts will appear here.'
              : undefined
          }
        />
      </section>

      {/* Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <TimelineChart events={sensorEvents} simulated={isSim} />
        <ClassChart events={sensorEvents} includeNoise={false} />
      </div>

      {/* Diagnostics, collapsed */}
      <SystemHealth />

      <AlertDetailsDrawer isOpen={Boolean(drawerEvent)} onClose={() => setDrawerAlert(null)} event={drawerEvent} />
    </div>
  )
}
