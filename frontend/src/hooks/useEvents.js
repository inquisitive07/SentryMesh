// Central event and application state hook + context provider
import React, { createContext, useContext, useState, useEffect, useRef, useMemo, useCallback } from 'react'
import { fetchEvents, fetchHealth, getNodes, connectAlertsSocket, normalizeEvent } from '../services/api'
import {
  generateInitialMockEvents,
  createRawSensorEvent,
  isCameraVerifiable,
  linkSensorToCv,
  getMockHealth,
  getMockNodes,
  getMockCameras,
  incrementMockHealth,
} from '../services/mockData'
import { isInView } from '../utils/labels'
import { parseDate } from '../utils/time'
import { playAlarmBeep } from '../utils/sound'
import { usePolling } from './usePolling'

export const EventContext = createContext(null)

// A CV alert re-sent from the camera's offline spool (metadata.replayed) that is older than this only raises a
// toast: no alarm beep for something that happened minutes ago while the link was down.
const REPLAY_BEEP_MAX_AGE_MS = 2 * 60 * 1000

export function EventProvider({ children }) {
  // Mode: 'live' or 'demo'
  const [mode, setModeState] = useState(() => {
    try {
      return localStorage.getItem('sentrymesh_mode') || 'live'
    } catch {
      return 'live'
    }
  })

  // View: 'live' (real devices: node_01, cam_01, ...) or 'sim' (simulated sim_* nodes). Default Live.
  const [view, setViewState] = useState(() => {
    try {
      // ?view=sim / ?view=live in the URL wins (handy as a bookmark for the demo)
      const fromUrl = new URLSearchParams(window.location.search).get('view')
      if (fromUrl === 'sim' || fromUrl === 'live') return fromUrl
      return localStorage.getItem('sentrymesh_view') === 'sim' ? 'sim' : 'live'
    } catch {
      return 'live'
    }
  })
  const viewRef = useRef(view)
  viewRef.current = view
  const setView = useCallback((v) => {
    const next = v === 'sim' ? 'sim' : 'live'
    setViewState(next)
    try {
      localStorage.setItem('sentrymesh_view', next)
    } catch (err) {
      console.warn('Failed to save view to localStorage', err)
    }
  }, [])

  // Mute state
  const [isMuted, setIsMuted] = useState(() => {
    try {
      return localStorage.getItem('sentrymesh_muted') === 'true'
    } catch {
      return false
    }
  })

  // Backend connection state
  const [isConnected, setIsConnected] = useState(true)
  const [isWsConnected, setIsWsConnected] = useState(false)
  const [isFallback, setIsFallback] = useState(false)
  const [loading, setLoading] = useState(true)

  // Events & health data
  const [events, setEvents] = useState([])
  const eventsRef = useRef(events) // latest events, for WebSocket handlers
  useEffect(() => {
    eventsRef.current = events
  }, [events])
  const [health, setHealth] = useState({
    received: 0,
    stored: 0,
    rejected: 0,
    status: 'ok',
    heartbeats: 0,
    status_messages: 0,
    rejected_other: 0,
    mqtt_connected: true,
    ws_clients: 0,
    nodes_total: 0,
    nodes_online: 0,
    heartbeat_timeout_s: 30,
    cv_received: 0,
    cv_stored: 0,
    cv_rejected: 0,
    cv_duplicates: 0,
    cv_heartbeats: 0,
    cv_nodes: [],
  })

  // Backend node list from GET /nodes and WebSocket messages
  const [rawNodes, setRawNodes] = useState([])

  // CV camera link status (separate from sensor nodes: cameras never count towards Nodes Online / Total).
  // Sources: GET /health cv_nodes (authoritative, every 5 s), WS snapshot.cv_nodes, WS cv_status.
  const [cvNodes, setCvNodes] = useState([])

  // New alert highlights (set of alert IDs)
  const [newAlertIds, setNewAlertIds] = useState(() => new Set())

  // Toasts queue: array of { id, title, message, type, timestamp }
  const [toasts, setToasts] = useState([])

  // Tracking seen events to avoid beeping on initial load
  const isInitialLoadRef = useRef(true)
  const seenEventIdsRef = useRef(new Set())
  const mockEventsRef = useRef([])
  const mockMaxIdRef = useRef(60)

  // Helper to persist mute state
  const toggleMute = useCallback(() => {
    setIsMuted((prev) => {
      const next = !prev
      try {
        localStorage.setItem('sentrymesh_muted', String(next))
      } catch (err) {
        console.warn('Failed to save mute state to localStorage', err)
      }
      return next
    })
  }, [])

  // Helper to persist mode
  const setMode = useCallback((newMode) => {
    setModeState(newMode)
    try {
      localStorage.setItem('sentrymesh_mode', newMode)
    } catch (err) {
      console.warn('Failed to save mode to localStorage', err)
    }
  }, [])

  // Toast management
  const addToast = useCallback((toast) => {
    const id = Date.now() + Math.random().toString(36).slice(2, 6)
    setToasts((prev) => [...prev.slice(-4), { ...toast, id }]) // keep at most 5 toasts
  }, [])

  const dismissToast = useCallback((id) => {
    setToasts((prev) => prev.filter((t) => t.id !== id))
  }, [])

  // Determine if we are showing mock/demo data
  const isMock = mode === 'demo' || isFallback

  // Trigger alert notification for brand-new alerts
  const handleNewAlerts = useCallback(
    (incomingEvents) => {
      if (isInitialLoadRef.current) {
        // Record all existing events without beeping or toasting
        incomingEvents.forEach((ev) => seenEventIdsRef.current.add(ev.id))
        isInitialLoadRef.current = false
        return
      }

      const freshlyArrived = []
      incomingEvents.forEach((ev) => {
        if (!seenEventIdsRef.current.has(ev.id)) {
          seenEventIdsRef.current.add(ev.id)
          freshlyArrived.push(ev)
        }
      })

      if (freshlyArrived.length > 0) {
        // Highlight rows
        setNewAlertIds((prev) => {
          const next = new Set(prev)
          freshlyArrived.forEach((e) => next.add(e.id))
          return next
        })

        // Remove highlights after 8 seconds
        setTimeout(() => {
          setNewAlertIds((prev) => {
            const next = new Set(prev)
            freshlyArrived.forEach((e) => next.delete(e.id))
            return next
          })
        }, 8000)

        // Filter out normal_noise (only true intrusion alerts trigger sound/toast)
        // and only alerts of the current Live / Simulation view raise a toast or a beep.
        const intrusionAlerts = freshlyArrived.filter(
          (e) => e.class !== 'normal_noise' && isInView(e.nodeId, viewRef.current)
        )

        if (intrusionAlerts.length > 0) {
          // CV alerts replayed from the camera's spool long after they happened: toast only, never a beep.
          const nowMs = Date.now()
          const isStaleReplay = (e) => {
            if (!e.isCv || !e.replayed) return false
            const t = parseDate(e.timestamp)?.getTime()
            return t != null && nowMs - t > REPLAY_BEEP_MAX_AGE_MS
          }
          const stale = intrusionAlerts.filter(isStaleReplay)
          const live = intrusionAlerts.filter((e) => !isStaleReplay(e))

          if (live.length > 0) {
            playAlarmBeep(isMuted)
          }

          live.forEach((alert) => {
            if (alert.isCv) {
              addToast({
                title: `CV Camera detection at ${alert.nodeLabel}`,
                message: `${alert.reason || alert.classLabel} (${alert.confidencePercent}%)`,
                type: 'critical',
                timestamp: new Date(),
                alertId: alert.id,
              })
              return
            }
            const verifiedText = alert.visuallyVerified
              ? `Visually verified by ${alert.cvNodeLabel}: ${alert.cvReason}`
              : alert.simulatedVerified
                ? 'Verified (simulated camera)'
                : `Not visually verified (${alert.notVerifiedReason})`
            addToast({
              title: `${alert.detectedText} at ${alert.nodeLabel}`,
              message: `Predicted: ${alert.predictedText} – ${verifiedText}`,
              type: alert.verified ? 'critical' : 'warning',
              timestamp: new Date(),
              alertId: alert.id,
            })
          })

          // Replays after a reconnect can arrive as a burst: one summary toast instead of flooding the screen.
          if (stale.length === 1) {
            const a = stale[0]
            addToast({
              title: `Replayed CV alert from ${a.nodeLabel}`,
              message: `${a.reason || a.classLabel} – detected earlier, delivered after the camera reconnected`,
              type: 'warning',
              timestamp: new Date(),
              alertId: a.id,
            })
          } else if (stale.length > 1) {
            addToast({
              title: `${stale.length} CV alerts replayed from ${stale[0].nodeLabel}`,
              message: 'Detected while the camera link was down; delivered after it reconnected (no alarm sound).',
              type: 'warning',
              timestamp: new Date(),
              alertId: stale[0].id,
            })
          }
        }
      }
    },
    [isMuted, addToast]
  )

  // A stored sensor alert became visually verified (CV Camera event arrived after it): one toast, no beep.
  const notifyVerified = useCallback(
    (prevEv, nextEv) => {
      if (!nextEv || nextEv.isCv || !nextEv.visuallyVerified || prevEv?.visuallyVerified) return
      if (!isInView(nextEv.nodeId, viewRef.current)) return
      addToast({
        title: `Visually verified: ${nextEv.nodeLabel} alert #${nextEv.id}`,
        message: `${nextEv.cvNodeLabel}: ${nextEv.cvReason} – Predicted: ${nextEv.predictedText}`,
        type: 'critical',
        timestamp: new Date(),
        alertId: nextEv.id,
      })
    },
    [addToast]
  )

  // Initialize mock data when needed
  const initMockData = useCallback(() => {
    if (mockEventsRef.current.length === 0) {
      const initialRaws = generateInitialMockEvents(60)
      mockEventsRef.current = initialRaws.map(normalizeEvent)
      mockMaxIdRef.current = Math.max(...mockEventsRef.current.map((e) => e.id), 60)
    }
    setEvents([...mockEventsRef.current])
    setHealth(getMockHealth())
    setCvNodes(getMockCameras())
    handleNewAlerts(mockEventsRef.current)
    setLoading(false)
  }, [handleNewAlerts])

  // Helper to merge or update node objects in rawNodes state
  const updateNodesState = useCallback((nodeOrNodes) => {
    setRawNodes((prev) => {
      const map = new Map(prev.map((n) => [n.node_id, n]))
      const incoming = Array.isArray(nodeOrNodes) ? nodeOrNodes : [nodeOrNodes]
      incoming.forEach((node) => {
        if (node && node.node_id) {
          map.set(node.node_id, { ...map.get(node.node_id), ...node })
        }
      })
      return Array.from(map.values())
    })
  }, [])

  // Merge camera status objects ({node_id, status, last_seen, fps, ...}) into cvNodes
  const updateCvNodes = useCallback((camOrCams, { replace = false } = {}) => {
    setCvNodes((prev) => {
      const map = new Map(replace ? [] : prev.map((c) => [c.node_id, c]))
      const incoming = Array.isArray(camOrCams) ? camOrCams : [camOrCams]
      incoming.forEach((cam) => {
        if (cam && cam.node_id) {
          map.set(cam.node_id, { ...map.get(cam.node_id), ...cam })
        }
      })
      return Array.from(map.values()).sort((a, b) => a.node_id.localeCompare(b.node_id))
    })
  }, [])

  // Initial load of history & nodes from HTTP
  const loadInitialData = useCallback(async () => {
    if (mode === 'demo') {
      return
    }

    try {
      const [healthData, eventsData, nodesData] = await Promise.all([
        fetchHealth(),
        fetchEvents({ limit: 500 }),
        getNodes().catch(() => []),
      ])

      setIsConnected(true)
      setIsFallback(false)
      setHealth(healthData)
      updateCvNodes(healthData.cv_nodes || [], { replace: true })
      setEvents(eventsData)
      if (nodesData && nodesData.length > 0) {
        updateNodesState(nodesData)
      }
      handleNewAlerts(eventsData)
      setLoading(false)
    } catch (err) {
      // Backend unreachable: switch to fallback demo data
      setIsConnected(false)
      setIsFallback(true)
      initMockData()
    }
  }, [mode, handleNewAlerts, initMockData, updateNodesState, updateCvNodes])

  // Try the backend again after an automatic fallback to demo data (System health -> Backend)
  const retryBackend = useCallback(() => {
    if (mode !== 'live') return
    isInitialLoadRef.current = true
    loadInitialData()
  }, [mode, loadInitialData])

  // Polling fallback for events: ONLY runs when mode === 'live' and WebSocket is NOT connected and not in fallback
  const pollEventsFallback = useCallback(async () => {
    if (mode === 'demo' || isFallback || isWsConnected) {
      return
    }
    try {
      const eventsData = await fetchEvents({ limit: 500 })
      setIsConnected(true)
      setEvents(eventsData)
      handleNewAlerts(eventsData)
    } catch {
      setIsConnected(false)
      setIsFallback(true)
    }
  }, [mode, isFallback, isWsConnected, handleNewAlerts])

  // Poll health every 5s if connected
  const pollHealthOnly = useCallback(async () => {
    if (mode === 'demo' || isFallback) {
      setHealth(getMockHealth())
      return
    }
    try {
      const h = await fetchHealth()
      setHealth(h)
      updateCvNodes(h.cv_nodes || [], { replace: true })
      setIsConnected(true)
    } catch {
      setIsConnected(false)
      setIsFallback(true)
    }
  }, [mode, isFallback, updateCvNodes])

  // Refresh /nodes every 10 s for last_seen
  const refreshNodes = useCallback(async () => {
    if (mode === 'demo' || isFallback) {
      return
    }
    try {
      const nodesList = await getNodes()
      if (nodesList) {
        updateNodesState(nodesList)
      }
    } catch {
      // ignore transient errors in background refresh
    }
  }, [mode, isFallback, updateNodesState])

  // Connect WebSocket when in 'live' mode
  useEffect(() => {
    if (mode === 'demo' || isFallback) {
      setIsWsConnected(false)
      return
    }

    const disconnect = connectAlertsSocket(
      (msg) => {
        if (!msg || !msg.type) return

        if (msg.type === 'snapshot') {
          if (msg.data?.nodes) {
            updateNodesState(msg.data.nodes)
          }
          if (Array.isArray(msg.data?.cv_nodes)) {
            updateCvNodes(msg.data.cv_nodes, { replace: true })
          }
        } else if (msg.type === 'cv_status') {
          if (msg.data) {
            updateCvNodes(msg.data)
          }
        } else if (msg.type === 'node_status') {
          if (msg.data) {
            updateNodesState(msg.data)
          }
        } else if (msg.type === 'alert') {
          if (msg.data) {
            const normalized = normalizeEvent(msg.data)
            if (normalized) {
              setEvents((prev) => {
                // Deduplicate by ID
                if (prev.some((e) => e.id === normalized.id)) {
                  return prev
                }
                return [normalized, ...prev]
              })
              handleNewAlerts([normalized])
            }
          }
        } else if (msg.type === 'alert_update') {
          // A stored event changed (sensor alert visually verified by a CV Camera event, or a CV event's links)
          const normalized = msg.data ? normalizeEvent(msg.data) : null
          const old = normalized ? eventsRef.current.find((e) => e.id === normalized.id) : null
          if (old) {
            setEvents((prev) => prev.map((e) => (e.id === normalized.id ? normalized : e)))
            notifyVerified(old, normalized)
          }
        }
      },
      (status) => {
        setIsWsConnected(status === 'connected')
        if (status === 'connected') {
          setIsConnected(true)
        }
      }
    )

    return () => {
      disconnect()
      setIsWsConnected(false)
    }
  }, [mode, isFallback, handleNewAlerts, updateNodesState, updateCvNodes, notifyVerified])

  // Initial load effect
  useEffect(() => {
    isInitialLoadRef.current = true
    if (mode === 'demo') {
      setIsConnected(false)
      setIsWsConnected(false)
      setIsFallback(false)
      initMockData()
    } else {
      loadInitialData()
    }
  }, [mode, loadInitialData, initMockData])

  // Poll events every 3s ONLY as a fallback while the socket is disconnected
  usePolling(pollEventsFallback, 3000, mode === 'live' && !isFallback && !isWsConnected)

  // Poll health every 5s
  usePolling(pollHealthOnly, 5000, mode === 'live' && !isFallback)

  // Refresh /nodes every 10s
  usePolling(refreshNodes, 10000, mode === 'live' && !isFallback)

  // Demo simulation timer: add new mock event every 8-15 s when mock data is active
  useEffect(() => {
    if (!isMock) return

    let timeoutId = null
    let isCancelled = false
    const pendingTimers = []

    function scheduleNextMockEvent() {
      // Random delay between 8,000ms and 14,000ms
      const delay = Math.floor(8000 + Math.random() * 6000)
      timeoutId = setTimeout(() => {
        if (isCancelled) return

        mockMaxIdRef.current += 1
        const raw = createRawSensorEvent(mockMaxIdRef.current, new Date())
        const normalized = normalizeEvent(raw)

        incrementMockHealth(true)
        mockEventsRef.current = [normalized, ...mockEventsRef.current.slice(0, 499)]
        setEvents([...mockEventsRef.current])
        setHealth(getMockHealth())
        handleNewAlerts([normalized])

        // Like the real backend: a CV Camera event arriving a few seconds later links to the sensor alert,
        // which then "becomes verified" (alert_update + toast).
        if (isCameraVerifiable(raw) && Math.random() < 0.6) {
          const later = setTimeout(() => {
            if (isCancelled) return
            mockMaxIdRef.current += 1
            const sensorRaw = { ...raw }
            const cv = normalizeEvent(linkSensorToCv(sensorRaw, mockMaxIdRef.current, new Date()))
            const updated = normalizeEvent(sensorRaw)
            const old = mockEventsRef.current.find((e) => e.id === updated.id)
            mockEventsRef.current = [
              cv,
              ...mockEventsRef.current.map((e) => (e.id === updated.id ? updated : e)).slice(0, 499),
            ]
            setEvents([...mockEventsRef.current])
            handleNewAlerts([cv])
            notifyVerified(old, updated)
          }, 3000)
          pendingTimers.push(later)
        }

        scheduleNextMockEvent()
      }, delay)
    }

    scheduleNextMockEvent()

    return () => {
      isCancelled = true
      if (timeoutId) clearTimeout(timeoutId)
      pendingTimers.forEach(clearTimeout)
    }
  }, [isMock, handleNewAlerts, notifyVerified])

  // Calculate unique nodes and online status
  // When live: use rawNodes (GET /nodes + node_status) as the source of truth for online/offline
  // When in demo mode: fallback to event activity within last 60s
  const nodesStatus = useMemo(() => {
    const nodeMap = new Map()
    const now = Date.now()
    const twentyFourHoursAgo = now - 24 * 60 * 60 * 1000

    // Node list in the backend's /nodes format (demo data uses the same format). Nodes are only shown if they
    // exist: no placeholder nodes.
    const nodeSource = isMock ? getMockNodes(now) : rawNodes
    nodeSource.forEach((node) => {
      if (!isInView(node.node_id, view)) return
      nodeMap.set(node.node_id, {
        id: node.node_id,
        online: node.status === 'online',
        status: node.status,
        lastSeenTime: node.last_seen ? parseDate(node.last_seen) : null,
        firstSeenTime: node.first_seen ? parseDate(node.first_seen) : null,
        firmwareVersion: node.firmware_version || null,
        ip: node.ip || null,
        piezoHealth: node.piezo_health || null,
        alertCount: node.alert_count !== undefined && node.alert_count !== null ? node.alert_count : null,
        lastAlertAt: node.last_alert_at ? parseDate(node.last_alert_at) : null,
        lastEvent: null,
        eventsCount24h: 0,
        alertsCount24h: 0,
        verifiedCount24h: 0,
        classCounts: {},
      })
    })

    // Correlate with alerts for recent alert state and 24h metrics
    events.forEach((ev) => {
      // CV camera events are not sensor-node events: a camera must never appear as an (offline) node,
      // and must not count towards node alert stats. Camera link status lives in `cvNodes`.
      if (ev.isCv) return
      if (!isInView(ev.nodeId, view)) return

      if (!nodeMap.has(ev.nodeId)) {
        nodeMap.set(ev.nodeId, {
          id: ev.nodeId,
          online: false,
          status: 'offline',
          lastEvent: null,
          lastSeenTime: null,
          firstSeenTime: null,
          firmwareVersion: null,
          ip: null,
          alertCount: null,
          lastAlertAt: null,
          eventsCount24h: 0,
          alertsCount24h: 0,
          verifiedCount24h: 0,
          classCounts: {},
        })
      }

      const nodeData = nodeMap.get(ev.nodeId)
      const evDate = parseDate(ev.timestamp)
      const evTime = evDate ? evDate.getTime() : 0

      // Keep latest event (used for fence-line hover and 60s coloring)
      if (!nodeData.lastEvent || evTime > (parseDate(nodeData.lastEvent.timestamp)?.getTime() || 0)) {
        nodeData.lastEvent = ev
      }

      // 24h stats
      if (evTime >= twentyFourHoursAgo) {
        nodeData.eventsCount24h += 1
        if (ev.class !== 'normal_noise') {
          nodeData.alertsCount24h += 1
          if (ev.verified) {
            nodeData.verifiedCount24h += 1
          }
        }
        nodeData.classCounts[ev.class] = (nodeData.classCounts[ev.class] || 0) + 1
      }
    })

    const nodesList = Array.from(nodeMap.values()).sort((a, b) => a.id.localeCompare(b.id))
    const onlineNodes = nodesList.filter((n) => n.online)

    return {
      allNodes: nodesList,
      onlineNodes,
      totalCount: nodesList.length,
      onlineCount: onlineNodes.length,
    }
  }, [events, rawNodes, isMock, view])

  // Events and cameras of the current view (pages only ever see these)
  const viewEvents = useMemo(() => events.filter((e) => isInView(e.nodeId, view)), [events, view])
  const viewCvNodes = useMemo(() => (view === 'sim' ? [] : cvNodes), [cvNodes, view])

  const contextValue = {
    events: viewEvents,
    allEvents: events,
    view,
    setView,
    retryBackend,
    health,
    isConnected,
    isWsConnected,
    isFallback,
    isMock,
    mode,
    setMode,
    isMuted,
    toggleMute,
    loading,
    nodesStatus,
    cvNodes: viewCvNodes,
    newAlertIds,
    toasts,
    dismissToast,
    refreshEvents: pollEventsFallback,
  }

  return React.createElement(EventContext.Provider, { value: contextValue }, children)
}

export function useEvents() {
  const context = useContext(EventContext)
  if (!context) {
    throw new Error('useEvents must be used within an EventProvider')
  }
  return context
}
