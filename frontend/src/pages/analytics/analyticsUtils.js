/**
 * analyticsUtils — pure helpers for content analytics (RF-MKT-11).
 * Keep METRICS in sync with backend app/schemas/analytics.py.
 */
import { format, isValid, parseISO, subDays } from 'date-fns'
import { es } from 'date-fns/locale'
import { fromLocalInput } from '@/pages/publications/publicationUtils'

export const METRICS = [
  { key: 'impressions', label: 'Impresiones', hint: 'Alcance / vistas (aperturas en email)' },
  { key: 'reactions',   label: 'Reacciones',  hint: 'Me gusta / reacciones' },
  { key: 'comments',    label: 'Comentarios', hint: 'Comentarios / respuestas' },
  { key: 'shares',      label: 'Compartidos', hint: 'Compartidos / reposts' },
  { key: 'clicks',      label: 'Clics',       hint: 'Clics en el enlace' },
  { key: 'leads',       label: 'Leads',       hint: 'Leads atribuidos a la pieza' },
]
export const METRIC_KEYS = METRICS.map((m) => m.key)

export const PRESETS = [
  { days: 7,   label: '7 días' },
  { days: 30,  label: '30 días' },
  { days: 90,  label: '90 días' },
  { days: 365, label: '12 meses' },
]

export const IMPORT_FORMAT = {
  generic:  'Plantilla / genérico',
  linkedin: 'Exportación de LinkedIn',
  x:        'Exportación de X',
  meta:     'Exportación de Meta (Facebook / Instagram)',
  email:    'Exportación de email marketing',
}

export const ROW_STATUS = {
  imported: { label: 'Nueva',      cls: 'bg-green-100 text-green-700' },
  updated:  { label: 'Actualiza',  cls: 'bg-blue-100 text-blue-700' },
  skipped:  { label: 'Se omite',   cls: 'bg-amber-100 text-amber-700' },
}

/** Time zone sent to the API so "today" and the period limits match the user's calendar. */
export const BROWSER_TZ = (() => {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Santiago' } catch { return 'America/Santiago' }
})()

// ── Numbers ───────────────────────────────────────────────────────────────────
export const fmtInt = (n) => Number(n || 0).toLocaleString('es-CL')

export function fmtCompact(n) {
  return new Intl.NumberFormat('es-CL', { notation: 'compact', maximumFractionDigits: 1 }).format(Number(n || 0))
}

/** 0.0345 → "3,5 %"; null → "—" (no denominator). */
export function fmtRate(r) {
  if (r === null || r === undefined) return '—'
  return `${(r * 100).toLocaleString('es-CL', { maximumFractionDigits: 1 })} %`
}

/** Relative change vs the previous period; null when there is nothing to compare with. */
export function change(current, previous) {
  if (!previous) return null
  return (Number(current || 0) - previous) / previous
}

// ── Dates ─────────────────────────────────────────────────────────────────────
export const toDateInput = (d) => format(d, 'yyyy-MM-dd')

export function rangeFor(days, today = new Date()) {
  return { dateFrom: toDateInput(subDays(today, days - 1)), dateTo: toDateInput(today) }
}

export function periodLabel(period, granularity) {
  const d = parseISO(String(period))
  if (!isValid(d)) return String(period)
  return granularity === 'week' ? `Sem. ${format(d, 'd MMM', { locale: es })}` : format(d, 'd MMM', { locale: es })
}

/** <input type="date"> → measuredAt: today = "now" (null), another day = noon local time. */
export function measuredAtFrom(dateInput, today = new Date()) {
  if (!dateInput || dateInput === toDateInput(today)) return null
  return fromLocalInput(`${dateInput}T12:00`)
}

// ── Manual form ───────────────────────────────────────────────────────────────
export const emptyMetricForm = (today = new Date()) => ({
  date: toDateInput(today), note: '', ...Object.fromEntries(METRIC_KEYS.map((k) => [k, ''])),
})

/** Form strings → API body. Returns { body } or { error }. */
export function toMetricBody(form, today = new Date()) {
  const body = {}
  for (const { key, label } of METRICS) {
    const raw = String(form[key] ?? '').trim().replace(/[.\s]/g, '')
    if (raw === '') continue
    if (!/^\d+$/.test(raw)) return { error: `${label}: ingresa un número entero.` }
    body[key] = Number(raw)
  }
  if (Object.keys(body).length === 0) return { error: 'Ingresa al menos una métrica.' }
  const measuredAt = measuredAtFrom(form.date, today)
  if (measuredAt) body.measuredAt = measuredAt
  if (form.note?.trim()) body.note = form.note.trim()
  return { body }
}
