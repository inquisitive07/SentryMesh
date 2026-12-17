import React from 'react'
import { AlertTriangle, Brain, Camera, ShieldCheck, ShieldAlert } from 'lucide-react'
import { formatTime } from '../utils/time'
import InfoTip from './InfoTip'
import { TIPS } from '../utils/labels'

/**
 * Status of one alert in three separate lines (never merged):
 *   Detected           sensor activity: threat (1 - P(normal_noise)) >= 50%, with the threat %
 *   Predicted          ML class guess: "likely <class> (xx%)" or "type unclear"
 *   Visually verified  only when linked to a CV Camera event (camera, time, CV reason as evidence);
 *                      otherwise "Not visually verified" + why
 * CV Camera events are visual by themselves: they show "CV Camera detection" and the rule that fired.
 */
export default function ThreatSummary({ event, size = 'md' }) {
  if (!event) return null
  const big = size === 'md'
  const line = big ? 'text-sm' : 'text-[11px]'
  const icon = big ? 'w-4 h-4' : 'w-3 h-3'

  if (event.isCv) {
    return (
      <div className={big ? 'space-y-1' : 'space-y-0.5'}>
        <div className={`flex items-center gap-1.5 font-bold uppercase tracking-wide text-cyan-300 ${big ? 'text-base' : 'text-xs'}`}>
          <Camera className={big ? 'w-5 h-5' : 'w-3.5 h-3.5'} />
          <span>CV Camera detection</span>
        </div>
        <div className={`text-slate-300 ${line}`}>{event.likelyText}</div>
        {event.linkedEventIds.length > 0 && (
          <div className={`text-emerald-300 ${line}`}>
            Visually verified sensor alert{event.linkedEventIds.length > 1 ? 's' : ''}{' '}
            {event.linkedEventIds.map((id) => `#${id}`).join(', ')}
          </div>
        )}
      </div>
    )
  }

  if (!event.isThreat) {
    return <span className="text-slate-300 text-xs font-medium">No threat ({event.classLabel})</span>
  }

  return (
    <div className={big ? 'space-y-1' : 'space-y-0.5'} data-testid="status-summary">
      <div
        className={`flex items-center gap-1.5 font-bold uppercase tracking-wide ${
          !event.detected ? 'text-slate-300' : event.verified ? 'text-rose-400' : 'text-amber-300'
        } ${big ? 'text-base' : 'text-xs'}`}
      >
        <AlertTriangle className={big ? 'w-5 h-5' : 'w-3.5 h-3.5'} />
        <span>{event.detectedText}</span>
        {big && event.threatPercent !== null && <InfoTip text={TIPS.threat} align="left" />}
      </div>
      <div className={`flex items-center gap-1.5 text-slate-300 ${line}`}>
        <Brain className={`${icon} text-slate-400 shrink-0`} />
        <span>
          Predicted: {event.predictedText}
          {event.typeUnclear && (
            <span className="text-slate-500"> (model top class {event.classLabel} {event.confidencePercent}%)</span>
          )}
        </span>
      </div>
      {event.visuallyVerified ? (
        <div className={`flex items-start gap-1.5 text-emerald-300 ${line}`} data-testid="visual-evidence">
          <ShieldCheck className={`${icon} text-emerald-400 shrink-0 mt-0.5`} />
          <span>
            Visually verified by {event.cvNodeLabel}
            {event.cvReceivedAt ? ` at ${formatTime(event.cvReceivedAt)}` : ''}: {event.cvReason}
          </span>
        </div>
      ) : event.simulatedVerified ? (
        <div className={`flex items-center gap-1.5 text-emerald-300 ${line}`}>
          <ShieldCheck className={`${icon} text-emerald-400 shrink-0`} />
          <span>Verified (simulated camera)</span>
        </div>
      ) : (
        <div className={`flex items-center gap-1.5 text-amber-200/90 ${line}`}>
          <ShieldAlert className={`${icon} text-amber-400 shrink-0`} />
          <span>Not visually verified: {event.notVerifiedReason}</span>
        </div>
      )}
    </div>
  )
}
