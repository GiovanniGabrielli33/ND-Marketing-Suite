// Shared labels for the multi-agent orchestration pages (RF-MKT-03).
import { Search, PenLine, Gauge, Palette } from 'lucide-react'

export const AGENT_ICON = { research: Search, writing: PenLine, seo: Gauge, design: Palette }

export const RUN_STATUS = {
  queued:         { label: 'En cola',          cls: 'bg-slate-100 text-slate-600' },
  running:        { label: 'Trabajando',       cls: 'bg-sky-100 text-sky-700' },
  waiting_review: { label: 'Espera tu revisión', cls: 'bg-amber-100 text-amber-700' },
  done:           { label: 'Lista',            cls: 'bg-emerald-100 text-emerald-700' },
  failed:         { label: 'Falló',            cls: 'bg-red-100 text-red-700' },
}

export const ACTIVE = ['queued', 'running']

export const fmtWhen = (iso) => {
  const d = iso ? new Date(iso) : null
  return d && !Number.isNaN(d.getTime())
    ? d.toLocaleString('es-CL', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
    : ''
}

export function duration(stage) {
  if (!stage?.startedAt || !stage?.finishedAt) return ''
  const ms = new Date(stage.finishedAt) - new Date(stage.startedAt)
  if (Number.isNaN(ms)) return ''
  const s = Math.max(0, Math.round(ms / 1000))
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`
}

export const LANGUAGES = ['Español', 'English', 'Português']
export const TONES = [
  { value: 'professional', label: 'Profesional' },
  { value: 'conversational', label: 'Cercano' },
  { value: 'persuasive', label: 'Persuasivo' },
  { value: 'technical', label: 'Técnico' },
]
