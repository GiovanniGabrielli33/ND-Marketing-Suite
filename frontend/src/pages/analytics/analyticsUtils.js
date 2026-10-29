/**
 * analyticsUtils — labels and formatting for content analytics (RF-MKT-11).
 * Keep METRICS in sync with backend app/schemas/analytics.py (METRIC_FIELDS).
 */
import { format, subDays } from 'date-fns'

// Order = order of the form and of the CSV template.
export const METRICS = [
  { key: 'impressions', label: 'Impresiones', group: 'reach',      hint: 'Veces que se mostró' },
  { key: 'reach',       label: 'Alcance',     group: 'reach',      hint: 'Personas únicas (≤ impresiones)' },
  { key: 'clicks',      label: 'Clics',       group: 'engagement', hint: 'Clics al enlace o al post' },
  { key: 'likes',       label: 'Me gusta',    group: 'engagement', hint: 'Reacciones' },
  { key: 'comments',    label: 'Comentarios', group: 'engagement' },
  { key: 'shares',      label: 'Compartidos', group: 'engagement', hint: 'Compartidos, reposts, reenvíos' },
  { key: 'leads',       label: 'Leads',       group: 'leads',      hint: 'Contactos o formularios generados' },
]
export const METRIC_LABEL = Object.fromEntries(METRICS.map((m) => [m.key, m.label]))

export const GROUPS = {
  reach:      'Alcance',
  engagement: 'Interacción',
  leads:      'Generación de leads',
}

export const SORTS = [
  { value: 'interactions',   label: 'Interacciones' },
  { value: 'impressions',    label: 'Impresiones' },
  { value: 'leads',          label: 'Leads' },
  { value: 'engagementRate', label: 'Tasa de interacción' },
]

export const GROUP_BY = [
  { value: 'day',   label: 'Día' },
  { value: 'week',  label: 'Semana' },
  { value: 'month', label: 'Mes' },
]

// Series the timeline chart can show (one at a time: their scales differ a lot).
export const SERIES = [
  { key: 'impressions',  label: 'Impresiones',   color: '#6366f1' },
  { key: 'interactions', label: 'Interacciones', color: '#0d9488' },
  { key: 'clicks',       label: 'Clics',         color: '#f59e0b' },
  { key: 'leads',        label: 'Leads',         color: '#e11d48' },
]

export const RANGES = [
  { value: '30',  label: 'Últimos 30 días' },
  { value: '90',  label: 'Últimos 90 días' },
  { value: '365', label: 'Último año' },
  { value: 'all', label: 'Todo' },
  { value: 'custom', label: 'Personalizado' },
]

/** Range preset → { dateFrom, dateTo } as YYYY-MM-DD (undefined = open). */
export function rangeDates(range, custom = {}) {
  if (range === 'custom') return { dateFrom: custom.from || undefined, dateTo: custom.to || undefined }
  if (range === 'all') return {}
  const today = new Date()
  return { dateFrom: format(subDays(today, Number(range) - 1), 'yyyy-MM-dd'), dateTo: format(today, 'yyyy-MM-dd') }
}

// ── Formatting ────────────────────────────────────────────────────────────────
export const fmtInt = (n) => (n === null || n === undefined ? '—' : Number(n).toLocaleString('es-CL'))

/** 0.0532 → "5,3 %" ; null → "—" */
export function fmtPct(ratio) {
  if (ratio === null || ratio === undefined) return '—'
  return `${(ratio * 100).toLocaleString('es-CL', { maximumFractionDigits: 1 })} %`
}

/** Compact axis labels: 12500 → "12,5 mil". */
export function fmtCompact(n) {
  return Number(n || 0).toLocaleString('es-CL', { notation: 'compact', maximumFractionDigits: 1 })
}

// ── Snapshot form ─────────────────────────────────────────────────────────────
export const emptyMetricsForm = () => Object.fromEntries(METRICS.map((m) => [m.key, '']))

/** Form strings → API body (empty fields are left out). Returns { body, error }. */
export function metricsBody(form) {
  const body = {}
  for (const { key, label } of METRICS) {
    const raw = String(form[key] ?? '').trim()
    if (raw === '') continue
    const n = Number(raw)
    if (!Number.isInteger(n) || n < 0) return { error: `${label} debe ser un número entero mayor o igual a 0.` }
    body[key] = n
  }
  if (!Object.keys(body).length) return { error: 'Ingresa al menos una métrica.' }
  if (body.reach !== undefined && body.impressions !== undefined && body.reach > body.impressions) {
    return { error: 'El alcance (personas únicas) no puede superar las impresiones.' }
  }
  return { body }
}
