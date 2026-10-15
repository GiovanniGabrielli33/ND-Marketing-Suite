/**
 * campaignUtils — pure helpers for the Campaigns module (RF-MKT-12).
 * No React here: form <-> API mapping, validation (mirrors the backend rules so
 * the user gets feedback before the request) and progress maths.
 */
import { parseISO, isValid, format, differenceInCalendarDays, startOfDay } from 'date-fns'
import { es } from 'date-fns/locale'

// Limits — keep in sync with backend app/schemas/campaign.py
export const MAX_OBJECTIVES = 10
export const MAX_MILESTONES = 50

export const STATUS = {
  draft:     { label: 'Borrador',    cls: 'bg-slate-100 text-slate-600' },
  planned:   { label: 'Planificada', cls: 'bg-blue-100 text-blue-700' },
  active:    { label: 'Activa',      cls: 'bg-green-100 text-green-700' },
  paused:    { label: 'Pausada',     cls: 'bg-yellow-100 text-yellow-700' },
  completed: { label: 'Completada',  cls: 'bg-teal-100 text-teal-700' },
  cancelled: { label: 'Cancelada',   cls: 'bg-red-100 text-red-700' },
}
export const STATUS_KEYS = Object.keys(STATUS)

export const ITEM_TYPE_LABEL = { book: 'Libro', chapter: 'Capítulo', asset: 'Asset' }

export const SUGGESTED_CHANNELS = ['LinkedIn', 'Email', 'Blog', 'Webinar', 'Instagram', 'X / Twitter']

// ── Dates ─────────────────────────────────────────────────────────────────────
// The API sends dates as "YYYY-MM-DD". parseISO reads a date-only string as
// *local* midnight, so there is no off-by-one-day from time zones.
export function parseDate(value) {
  if (!value) return null
  const d = parseISO(String(value).slice(0, 10))
  return isValid(d) ? d : null
}

export function formatDate(value, pattern = 'd MMM yyyy') {
  const d = parseDate(value)
  return d ? format(d, pattern, { locale: es }) : ''
}

export function formatRange(start, end) {
  if (start && end) return `${formatDate(start)} → ${formatDate(end)}`
  if (start) return `Desde ${formatDate(start)}`
  if (end) return `Hasta ${formatDate(end)}`
  return 'Sin fechas'
}

// ── Milestones ────────────────────────────────────────────────────────────────
export function sortMilestones(milestones = []) {
  // ISO dates sort correctly as strings; the sort is stable for equal dates.
  return [...milestones].sort((a, b) => String(a.dueDate).localeCompare(String(b.dueDate)))
}

/** 'done' | 'overdue' | 'soon' (≤ 7 days) | 'pending' */
export function milestoneState(milestone, today = new Date()) {
  if (milestone.done) return 'done'
  const due = parseDate(milestone.dueDate)
  if (!due) return 'pending'
  const days = differenceInCalendarDays(due, startOfDay(today))
  if (days < 0) return 'overdue'
  if (days <= 7) return 'soon'
  return 'pending'
}

export function milestoneCounts(milestones = []) {
  const done = milestones.filter((m) => m.done).length
  return { done, total: milestones.length, ratio: milestones.length ? done / milestones.length : 0 }
}

// ── Objectives ────────────────────────────────────────────────────────────────
/** 0..1, or null when there is no numeric target to measure against. */
export function objectiveProgress(objective) {
  const target = Number(objective?.targetValue)
  if (!Number.isFinite(target) || target <= 0) return null
  const current = Number(objective?.currentValue)
  if (!Number.isFinite(current) || current < 0) return 0
  return Math.min(1, current / target)
}

export const pct = (ratio) => `${Math.round((ratio || 0) * 100)}%`

export const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

// ── Form <-> API ──────────────────────────────────────────────────────────────
export function emptyForm() {
  return {
    name: '', description: '', status: 'draft', startDate: '', endDate: '',
    channels: [], objectives: [], milestones: [],
  }
}

export function formFromCampaign(c) {
  return {
    name: c.name || '',
    description: c.description || '',
    status: c.status || 'draft',
    startDate: c.startDate || '',
    endDate: c.endDate || '',
    channels: [...(c.channels || [])],
    objectives: (c.objectives || []).map((o) => ({
      id: o.id,
      title: o.title || '',
      metric: o.metric || '',
      targetValue: o.targetValue ?? '',
      currentValue: o.currentValue ?? '',
    })),
    milestones: sortMilestones(c.milestones || []).map((m) => ({
      id: m.id, title: m.title || '', dueDate: m.dueDate || '', done: Boolean(m.done),
    })),
  }
}

const isBlank = (v) => v === '' || v === null || v === undefined
const toNumber = (v) => (isBlank(v) ? null : Number(v))
const objectiveRowEmpty = (o) =>
  !o.title.trim() && !o.metric.trim() && isBlank(o.targetValue) && isBlank(o.currentValue)
const milestoneRowEmpty = (m) => !m.title.trim() && !m.dueDate

/**
 * Returns a list of human-readable problems (empty list = valid). Mirrors the
 * server rules; the server still has the last word.
 */
export function validateForm(form) {
  const errors = []
  const { startDate, endDate } = form

  if (form.name.trim().length < 2) errors.push('El nombre debe tener al menos 2 caracteres.')
  if (startDate && endDate && endDate < startDate) {
    errors.push('La fecha de término debe ser igual o posterior a la de inicio.')
  }

  const objectives = form.objectives.filter((o) => !objectiveRowEmpty(o))
  objectives.forEach((o, i) => {
    const label = o.title.trim() ? `"${o.title.trim()}"` : `#${i + 1}`
    if (o.title.trim().length < 2) errors.push(`El objetivo ${label} necesita un título (mín. 2 caracteres).`)
    for (const [field, text] of [['targetValue', 'meta'], ['currentValue', 'valor actual']]) {
      const n = toNumber(o[field])
      if (n !== null && (!Number.isFinite(n) || n < 0)) {
        errors.push(`El objetivo ${label}: la ${text} debe ser un número igual o mayor que 0.`)
      }
    }
  })

  const milestones = form.milestones.filter((m) => !milestoneRowEmpty(m))
  milestones.forEach((m, i) => {
    const label = m.title.trim() ? `"${m.title.trim()}"` : `#${i + 1}`
    if (m.title.trim().length < 2) errors.push(`El hito ${label} necesita un nombre (mín. 2 caracteres).`)
    if (!m.dueDate) {
      errors.push(`El hito ${label} necesita una fecha.`)
    } else if ((startDate && m.dueDate < startDate) || (endDate && m.dueDate > endDate)) {
      errors.push(`El hito ${label} (${formatDate(m.dueDate)}) está fuera de las fechas de la campaña.`)
    }
  })

  return errors
}

/** Form state -> request body (empty rows dropped, blanks -> null, numbers parsed). */
export function buildPayload(form) {
  return {
    name: form.name.trim(),
    description: form.description.trim() || null,
    status: form.status,
    startDate: form.startDate || null,
    endDate: form.endDate || null,
    channels: form.channels,
    objectives: form.objectives
      .filter((o) => !objectiveRowEmpty(o))
      .map((o) => ({
        ...(o.id ? { id: o.id } : {}),
        title: o.title.trim(),
        metric: o.metric.trim() || null,
        targetValue: toNumber(o.targetValue),
        currentValue: toNumber(o.currentValue),
      })),
    milestones: form.milestones
      .filter((m) => !milestoneRowEmpty(m))
      .map((m) => ({
        ...(m.id ? { id: m.id } : {}),
        title: m.title.trim(),
        dueDate: m.dueDate,
        done: Boolean(m.done),
      })),
  }
}
