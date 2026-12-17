import React from 'react'
import InfoTip from './InfoTip'

// Status colours (same meaning everywhere): success = green ok/verified, warning = amber detected/not verified,
// alert = red active threat, offline = grey. default = neutral.
const VARIANTS = {
  default: { border: 'border-slate-800', icon: 'bg-slate-800 text-slate-300', value: 'text-slate-100' },
  success: { border: 'border-emerald-500/30', icon: 'bg-emerald-500/15 text-emerald-400', value: 'text-emerald-300' },
  warning: { border: 'border-amber-500/40', icon: 'bg-amber-500/15 text-amber-400', value: 'text-amber-300' },
  alert: { border: 'border-rose-500/50', icon: 'bg-rose-500/15 text-rose-400', value: 'text-rose-300' },
  offline: { border: 'border-slate-700', icon: 'bg-slate-800 text-slate-500', value: 'text-slate-400' },
}

export default function StatCard({ title, value, subtitle, icon: Icon, variant = 'default', tip = null, loading = false }) {
  const v = VARIANTS[variant] || VARIANTS.default

  return (
    <div className={`card !p-4 border ${v.border}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-medium text-slate-400 flex items-center gap-1.5">
            <span>{title}</span>
            {tip && <InfoTip text={tip} align="left" />}
          </p>
          {loading ? (
            <div className="h-8 w-20 bg-slate-800 animate-pulse rounded mt-1.5" />
          ) : (
            <div className={`text-3xl font-bold tracking-tight mt-1 ${v.value}`}>{value}</div>
          )}
        </div>
        {Icon && (
          <div className={`p-2 rounded-lg shrink-0 ${v.icon}`}>
            <Icon className="w-5 h-5" />
          </div>
        )}
      </div>
      {subtitle && <p className="mt-2 text-xs text-slate-400 leading-snug">{subtitle}</p>}
    </div>
  )
}
