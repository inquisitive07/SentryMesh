import React, { useEffect, useState } from 'react'
import { X, ShieldCheck, ShieldAlert, Video, Clock, Layers, ArrowUpRight, Camera, ImageOff, Info } from 'lucide-react'
import { Link } from 'react-router-dom'
import { ClassBadge, SourceBadge } from './StatusBadge'
import ConfidenceBar from './ConfidenceBar'
import ThreatSummary from './ThreatSummary'
import { formatDateTime, calculateLatency, formatRelativeTime } from '../utils/time'
import { TIPS } from '../utils/labels'
import InfoTip from './InfoTip'

function CvSnapshot({ url }) {
  const [failed, setFailed] = useState(false)
  if (!url || failed) {
    return (
      <div className="flex flex-col items-center justify-center gap-1.5 py-8 rounded-lg border border-dashed border-slate-700 text-slate-500 text-xs">
        <ImageOff className="w-5 h-5" />
        <span>{url ? 'The snapshot could not be loaded (backend unreachable?)' : 'No snapshot for this alert: the camera did not attach a picture.'}</span>
      </div>
    )
  }
  return (
    <a href={url} target="_blank" rel="noreferrer" title="Open full-size snapshot">
      <img
        src={url}
        alt="Camera snapshot taken when the alert fired"
        onError={() => setFailed(true)}
        className="w-full rounded-lg border border-slate-700 bg-slate-950"
        data-testid="cv-snapshot"
      />
    </a>
  )
}

function CvField({ label, children }) {
  return (
    <div className="p-3 bg-slate-950/60 rounded-lg border border-slate-800 space-y-1">
      <span className="text-slate-400 text-xs">{label}</span>
      <div className="font-mono font-semibold text-slate-200 text-sm break-words">{children ?? '—'}</div>
    </div>
  )
}

// Replaces the verification box and the "Sensor Breakdown" for camera alerts.
function CvDetails({ event }) {
  return (
    <>
      <div className="p-4 rounded-xl border bg-cyan-950/20 border-cyan-500/30 text-cyan-100">
        <div className="flex items-center gap-2 font-semibold text-sm mb-1.5">
          <Camera className="w-5 h-5 text-cyan-400 shrink-0" />
          <span>Computer-Vision Detection</span>
        </div>
        <p className="text-xs text-slate-300 leading-relaxed">
          Raised by the CV Camera's perimeter rules, independently of the seismic and acoustic sensors. It is a
          visual detection by itself, not an ML sensor prediction.
        </p>
        {event.linkedEventIds.length > 0 && (
          <p className="text-xs text-emerald-300 mt-2">
            This event visually verified sensor alert{event.linkedEventIds.length > 1 ? 's' : ''}{' '}
            {event.linkedEventIds.map((id) => `#${id}`).join(', ')} (camera covers the node, within ±10 s, class
            camera-verifiable).
          </p>
        )}
        {event.replayed && (
          <p className="text-xs text-amber-300 mt-2" data-testid="cv-replayed-note">
            Replayed: this alert was held on the camera laptop while the network was down and re-sent afterwards.
          </p>
        )}
      </div>

      <div className="p-4 bg-slate-900/90 rounded-xl border border-slate-800 space-y-3.5" data-testid="cv-details">
        <div className="flex items-center justify-between border-b border-slate-800 pb-2">
          <h4 className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
            <Video className="w-4 h-4 text-cyan-400" />
            Detection Details
          </h4>
        </div>

        <div className="grid grid-cols-2 gap-3 text-xs">
          <div className="col-span-2">
            <CvField label="Rule triggered">{event.reason}</CvField>
          </div>
          <CvField label="Track ID">{event.trackId !== null ? `#${event.trackId}` : null}</CvField>
          <CvField label="Person confidence">
            {event.personConfidencePercent !== null ? `${event.personConfidencePercent}%` : null}
          </CvField>
          <CvField label="Camera mode">{event.detectionMode}</CvField>
          <CvField label="Time near fence">
            {event.dwellSeconds !== null ? `${event.dwellSeconds.toFixed(1)} s` : null}
          </CvField>
          <div className="col-span-2">
            <CvField label="Video source">{event.sourceName}</CvField>
          </div>
        </div>

        <div className="space-y-1">
          <div className="flex items-center justify-between text-xs">
            <span className="text-slate-300 font-medium">Rule confidence</span>
            <span className="font-mono font-bold text-cyan-400">{event.confidencePercent}%</span>
          </div>
          <ConfidenceBar value={event.confidence} showValue={false} size="md" />
          <p className="text-[11px] text-slate-500">
            A fixed score per rule, not a probability. The detector's own confidence in the person is shown above.
          </p>
        </div>
      </div>

      <div className="p-4 bg-slate-900/90 rounded-xl border border-slate-800 space-y-3">
        <h4 className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
          <Camera className="w-4 h-4 text-cyan-400" />
          Snapshot
        </h4>
        <CvSnapshot key={event.snapshotUrl || `none-${event.id}`} url={event.snapshotUrl} />
      </div>
    </>
  )
}

const AGREEMENT_LABEL = {
  agreed: 'Agreed',
  no_cv_event: 'No CV event',
  no_camera: 'No camera',
  not_visual: 'Not visual',
  simulated: 'Simulated camera',
}

function VerificationBox({ event }) {
  if (event.visuallyVerified) {
    return (
      <div className="p-4 rounded-xl border bg-emerald-950/20 border-emerald-500/30 text-emerald-200" data-testid="visual-evidence-box">
        <div className="flex items-center gap-2 font-semibold text-sm mb-1.5">
          <ShieldCheck className="w-5 h-5 text-emerald-400 shrink-0" />
          <span>Visually verified</span>
          <InfoTip text={TIPS.visuallyVerified} />
        </div>
        <p className="text-xs text-slate-300 leading-relaxed mb-2">
          Linked to a CV Camera event: the camera covers this node, both arrived within ±10 s, and the camera
          rule supports this class.
        </p>
        <div className="grid grid-cols-2 gap-2 text-xs">
          <CvField label="Camera">{event.cvNodeLabel}</CvField>
          <CvField label="CV event">#{event.cvEventId}</CvField>
          <CvField label="CV time">{event.cvReceivedAt ? formatDateTime(event.cvReceivedAt) : null}</CvField>
          <CvField label="CV rule confidence">
            {event.cvEventConfidence !== null ? `${Math.round(event.cvEventConfidence * 100)}%` : null}
          </CvField>
          <div className="col-span-2">
            <CvField label="CV reason">{event.cvReason}</CvField>
          </div>
        </div>
      </div>
    )
  }
  if (event.simulatedVerified) {
    return (
      <div className="p-4 rounded-xl border border-dashed bg-emerald-950/20 border-emerald-500/40 text-emerald-200">
        <div className="flex items-center gap-2 font-semibold text-sm mb-1.5">
          <ShieldCheck className="w-5 h-5 text-emerald-400 shrink-0" />
          <span>Verified (simulated camera)</span>
        </div>
        <p className="text-xs text-slate-300 leading-relaxed">
          Simulated node: the simulator's camera model set this flag. No real CV Camera event is linked.
        </p>
      </div>
    )
  }
  return (
    <div className="p-4 rounded-xl border bg-amber-950/20 border-amber-500/30 text-amber-100">
      <div className="flex items-center gap-2 font-semibold text-sm mb-1.5">
        <ShieldAlert className="w-5 h-5 text-amber-400 shrink-0" />
        <span>Not visually verified</span>
        <InfoTip text={TIPS.visuallyVerified} />
      </div>
      <p className="text-xs text-slate-300 leading-relaxed">
        Reason: {event.notVerifiedReason}. The alert is based on the node's acoustic + seismic sensors only.
      </p>
    </div>
  )
}

function BreakdownRow({ label, hint, tip, children }) {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <span className="text-slate-300 font-medium inline-flex items-center gap-1.5">
          {label}
          {tip && <InfoTip text={tip} align="left" />}
        </span>
        {children}
      </div>
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
    </div>
  )
}

// model_prob, consistency and cv_agreement, shown separately (no merged formula). See frontend/README.md.
function ConfidenceBreakdown({ event }) {
  return (
    <div className="p-4 bg-slate-900/90 rounded-xl border border-slate-800 space-y-3.5" data-testid="confidence-breakdown">
      <div className="flex items-center justify-between border-b border-slate-800 pb-2">
        <h4 className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
          <Layers className="w-4 h-4 text-cyan-400" />
          Confidence breakdown
        </h4>
      </div>

      <BreakdownRow label="Model probability" tip={TIPS.modelProb}>
        <span className="font-mono font-bold text-slate-100">{event.confidencePercent}%</span>
      </BreakdownRow>
      <ConfidenceBar value={event.modelProb} showValue={false} size="md" />

      <BreakdownRow label="Consistency" tip={TIPS.consistency}>
        <span className="font-mono font-bold text-slate-100">
          {event.consistencyPercent !== null ? `${event.consistencyPercent}%` : 'not reported'}
        </span>
      </BreakdownRow>
      {event.consistency !== null && (
        <ConfidenceBar value={event.consistency} showValue={false} size="md" />
      )}

      <BreakdownRow
        label="Camera agreement"
        tip={TIPS.cvAgreement}
        hint={event.visuallyVerified ? 'Linked to a CV Camera event (evidence above).' : event.notVerifiedReason}
      >
        <span
          className={`text-[11px] font-mono px-1.5 py-0.5 rounded border ${
            event.cvAgreement === 'agreed' || (event.cvAgreement === 'simulated' && event.verified)
              ? 'text-emerald-300 bg-emerald-950/60 border-emerald-500/30'
              : 'text-amber-300 bg-amber-950/40 border-amber-500/30'
          }`}
        >
          {AGREEMENT_LABEL[event.cvAgreement] || 'Not checked'}
        </span>
      </BreakdownRow>

      <div className="pt-2 border-t border-slate-800/80 text-xs text-slate-400 leading-relaxed space-y-1" data-testid="score-explainer">
        <div className="flex items-center gap-1.5 text-slate-300 font-semibold">
          <Info className="w-3.5 h-3.5 text-slate-400" />
          How this score is made
        </div>
        <p>
          The score shown for an alert is the model probability. Consistency and CV Camera agreement are qualifiers
          shown next to it; they are not multiplied or averaged into it.
        </p>
        <p>
          "Detected" uses the threat score (1 - probability of normal/noise, at least 50%). "Visually verified" needs a
          CV Camera event from a camera covering this node within ±10 s; only walk/run (any person event) and
          climbing/cutting (a climbing event) can be verified. Digging and vehicles cannot be seen by the camera rules.
        </p>
      </div>
    </div>
  )
}

export function AlertDetailsContent({ event, showFullPageLink = true }) {
  if (!event) return null

  const latency = calculateLatency(event.timestamp, event.receivedAt)

  return (
    <div className="space-y-6">
      {/* Threat first: "Threat detected", class as "likely <class> (conf)" */}
      <div
        className={`p-4 rounded-xl border ${
          event.isCv
            ? 'bg-cyan-950/20 border-cyan-500/30'
            : !event.isThreat || !event.detected
              ? 'bg-slate-900/80 border-slate-700'
              : event.verified
                ? 'bg-rose-950/30 border-rose-500/40'
                : 'bg-amber-950/20 border-amber-500/30'
        }`}
      >
        <ThreatSummary event={event} />
      </div>

      {/* Visual verification (sensor alerts only; camera alerts use <CvDetails /> below) */}
      {!event.isCv && <VerificationBox event={event} />}

      {/* Identity (the status, prediction and score are shown above and in the breakdown) */}
      <div className="grid grid-cols-3 gap-3 text-xs">
        <CvField label="Alert">#{event.id}</CvField>
        <CvField label={event.isCv ? 'Camera' : 'Node'}>{event.nodeLabel}</CvField>
        <div className="p-3 bg-slate-950/60 rounded-lg border border-slate-800 space-y-1">
          <span className="text-slate-400 text-xs">{event.isCv ? 'Source' : 'Class'}</span>
          <div>{event.isCv ? <SourceBadge source="cv" size="sm" /> : <ClassBadge cls={event.class} size="sm" />}</div>
        </div>
      </div>

      {event.isCv ? (
        <CvDetails event={event} />
      ) : (
      <ConfidenceBreakdown event={event} />
      )}

      {/* Timestamps & Telemetry Latency */}
      <div className="p-4 bg-slate-900/90 rounded-xl border border-slate-800 space-y-3">
        <h4 className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
          <Clock className="w-4 h-4 text-slate-400" />
          Timing
        </h4>

        <div className="space-y-2 text-xs">
          <div className="flex justify-between items-center py-1 border-b border-slate-800/60">
            <span className="text-slate-400">{event.isCv ? 'Camera time' : 'Node time'}</span>
            <span className="font-mono text-slate-200">{formatDateTime(event.timestamp)}</span>
          </div>

          <div className="flex justify-between items-center py-1 border-b border-slate-800/60">
            <span className="text-slate-400">Received by backend</span>
            <span className="font-mono text-slate-200">{formatDateTime(event.receivedAt)}</span>
          </div>

          <div className="flex justify-between items-center py-1 border-b border-slate-800/60">
            <span className="text-slate-400">Delivery delay</span>
            <span className="font-mono text-slate-200">{latency || '—'}</span>
          </div>

          <div className="flex justify-between items-center py-1">
            <span className="text-slate-400">Age</span>
            <span className="text-slate-300">{formatRelativeTime(event.timestamp)}</span>
          </div>
        </div>
      </div>

      {/* Link to dedicated alert page */}
      {showFullPageLink && (
        <div className="pt-2">
          <Link
            to={`/alerts/${event.id}`}
            className="flex items-center justify-center gap-1.5 w-full py-2 px-4 rounded-lg bg-slate-800 hover:bg-slate-750 text-slate-300 hover:text-white border border-slate-700 text-xs font-medium transition-colors"
          >
            <span>Open standalone page</span>
            <ArrowUpRight className="w-3.5 h-3.5" />
          </Link>
        </div>
      )}
    </div>
  )
}

export default function AlertDetailsDrawer({
  isOpen,
  onClose,
  event,
}) {
  // ESC key handler to close drawer
  useEffect(() => {
    function handleKeyDown(e) {
      if (e.key === 'Escape' && isOpen) {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isOpen, onClose])

  if (!isOpen || !event) return null

  return (
    <div className="fixed inset-0 z-50 overflow-hidden">
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-black/60 backdrop-blur-sm transition-opacity"
        onClick={onClose}
      />

      {/* Right Drawer Panel */}
      <div className="fixed inset-y-0 right-0 max-w-full flex pl-10">
        <div className="w-screen max-w-md bg-[#0e1628] border-l border-slate-800 shadow-2xl flex flex-col">
          {/* Header */}
          <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-[#0b1120]">
            <div>
              <h2 className="text-base font-bold text-slate-100 flex items-center gap-2">
                Alert #{event.id}
              </h2>
              <p className="text-xs text-slate-400">
                {event.isCv ? `CV Camera detection · ${event.nodeLabel}` : `Sensor alert · ${event.nodeLabel}`}
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 border border-slate-800 transition-colors"
              title="Close drawer (Esc)"
            >
              <X className="w-5 h-5" />
            </button>
          </div>

          {/* Drawer Body */}
          <div className="flex-1 overflow-y-auto px-6 py-6 custom-scrollbar">
            <AlertDetailsContent event={event} showFullPageLink={true} />
          </div>
        </div>
      </div>
    </div>
  )
}

