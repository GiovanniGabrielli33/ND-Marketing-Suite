/**
 * Small presentational pieces shared by the campaign pages.
 */
import clsx from 'clsx'
import { STATUS, pct } from './campaignUtils'

export function StatusBadge({ status, className }) {
  const cfg = STATUS[status] || STATUS.draft
  return (
    <span className={clsx('inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium', cfg.cls, className)}>
      {cfg.label}
    </span>
  )
}

export function ProgressBar({ ratio = 0, className, label }) {
  const value = Math.max(0, Math.min(1, ratio || 0))
  return (
    <div
      className={clsx('h-1.5 w-full rounded-full bg-slate-100 overflow-hidden', className)}
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(value * 100)}
      aria-label={label}
    >
      <div
        className={clsx('h-full rounded-full transition-all', value >= 1 ? 'bg-teal-500' : 'bg-primary-500')}
        style={{ width: pct(value) }}
      />
    </div>
  )
}

export const inputCls =
  'w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 bg-white'
