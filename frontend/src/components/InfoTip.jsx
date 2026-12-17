import React from 'react'
import { Info } from 'lucide-react'

/**
 * Small (i) icon that shows a plain-language explanation on hover or keyboard focus. Pure Tailwind, no library.
 * side: 'top' | 'bottom' (use 'bottom' inside scrolling containers such as table headers)
 * align: 'center' | 'left' | 'right' (which edge of the bubble lines up with the icon)
 */
export default function InfoTip({ text, side = 'top', align = 'center', className = '' }) {
  if (!text) return null
  const vertical = side === 'bottom' ? 'top-full mt-2' : 'bottom-full mb-2'
  const horizontal =
    align === 'left' ? 'left-0' : align === 'right' ? 'right-0' : 'left-1/2 -translate-x-1/2'
  return (
    <span
      className={`relative inline-flex items-center group align-middle normal-case tracking-normal ${className}`}
      tabIndex={0}
      aria-label={text}
    >
      <Info className="w-3.5 h-3.5 text-slate-500 group-hover:text-slate-200 group-focus:text-slate-200 cursor-help" />
      <span
        role="tooltip"
        className={`pointer-events-none absolute z-50 ${vertical} ${horizontal} w-64 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs font-normal text-slate-200 leading-snug shadow-xl text-left whitespace-normal opacity-0 invisible group-hover:opacity-100 group-hover:visible group-focus:opacity-100 group-focus:visible transition-opacity`}
      >
        {text}
      </span>
    </span>
  )
}
