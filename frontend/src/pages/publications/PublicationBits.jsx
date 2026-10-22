/**
 * Small presentational pieces shared by the publication pages (RF-MKT-08).
 */
import clsx from 'clsx'
import { Linkedin, Twitter, Facebook, Instagram, Newspaper, Mail } from 'lucide-react'
import { CHANNELS, STATUS } from './publicationUtils'

const ICONS = { linkedin: Linkedin, x: Twitter, facebook: Facebook, instagram: Instagram, blog: Newspaper, email: Mail }
const ICON_CLS = {
  linkedin: 'bg-sky-50 text-sky-700', x: 'bg-gray-100 text-gray-800', facebook: 'bg-blue-50 text-blue-700',
  instagram: 'bg-pink-50 text-pink-600', blog: 'bg-amber-50 text-amber-700', email: 'bg-violet-50 text-violet-700',
}

export function ChannelIcon({ channel, size = 16, className }) {
  const Icon = ICONS[channel] || Newspaper
  return (
    <span className={clsx('inline-flex items-center justify-center rounded-lg p-1.5', ICON_CLS[channel], className)}
          title={CHANNELS[channel]?.label}>
      <Icon size={size} />
    </span>
  )
}

export function StatusBadge({ status, className }) {
  const cfg = STATUS[status] || STATUS.draft
  return (
    <span className={clsx('inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium', cfg.cls, className)}>
      {cfg.label}
    </span>
  )
}

export function CharCounter({ count, limit }) {
  if (!limit) return <span className="text-xs text-gray-400">{count.toLocaleString('es-CL')} caracteres</span>
  const over = count > limit
  return (
    <span className={clsx('text-xs tabular-nums', over ? 'text-red-600 font-medium' : count > limit * 0.9 ? 'text-amber-600' : 'text-gray-400')}>
      {count.toLocaleString('es-CL')} / {limit.toLocaleString('es-CL')}
    </span>
  )
}

export const inputCls =
  'w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 bg-white'
