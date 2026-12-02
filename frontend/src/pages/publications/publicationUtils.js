/**
 * publicationUtils — pure helpers for multichannel publishing (RF-MKT-08).
 * Keep CHANNELS / limits in sync with backend app/schemas/publication.py.
 */
import { format, isValid, parseISO } from 'date-fns'
import { es } from 'date-fns/locale'

export const CHANNELS = {
  linkedin:  { label: 'LinkedIn',    limit: 3000,  kind: 'post' },
  x:         { label: 'X (Twitter)', limit: 280,   kind: 'post' },
  facebook:  { label: 'Facebook',    limit: 63206, kind: 'post' },
  instagram: { label: 'Instagram',   limit: 2200,  kind: 'post' },
  blog:      { label: 'Blog',        limit: null,  kind: 'document' },
  email:     { label: 'Email',       limit: null,  kind: 'document' },
}
export const CHANNEL_KEYS = Object.keys(CHANNELS)

export const STATUS = {
  draft:     { label: 'Borrador',   cls: 'bg-slate-100 text-slate-600' },
  scheduled: { label: 'Programada', cls: 'bg-blue-100 text-blue-700' },
  published: { label: 'Publicada',  cls: 'bg-green-100 text-green-700' },
  failed:    { label: 'Fallida',    cls: 'bg-red-100 text-red-700' },
}
export const STATUS_KEYS = Object.keys(STATUS)

export const SOURCE_LABEL = { book: 'Libro', chapter: 'Capítulo', asset: 'Asset' }

export const TONES = [
  { value: 'professional',   label: 'Profesional' },
  { value: 'conversational', label: 'Cercano' },
  { value: 'persuasive',     label: 'Persuasivo' },
  { value: 'technical',      label: 'Técnico' },
  { value: 'creative',       label: 'Creativo' },
]
export const LANGUAGES = ['Español', 'English', 'Português', 'Français', 'Deutsch', 'Italiano']

export const HISTORY_LABEL = {
  created: 'Creada', updated: 'Editada', adapted: 'Generada con IA',
  scheduled: 'Programada', unscheduled: 'Desprogramada', published: 'Publicada', failed: 'Fallida',
}

export const EXPORTS = [
  { fmt: 'txt',  label: 'Texto (.txt)' },
  { fmt: 'md',   label: 'Markdown (.md)' },
  { fmt: 'html', label: 'HTML (.html)' },
  { fmt: 'eml',  label: 'Borrador de correo (.eml)', emailOnly: true },
]

export const isDocument = (channel) => CHANNELS[channel]?.kind === 'document'

// ── Assisted publishing: the post leaves the app ready, the person only presses "publish" ──────────
// No API, no OAuth, no per-post cost. X takes the text in its web intent (https://x.com/intent/tweet?text=...);
// LinkedIn, Facebook and Instagram have no composer that can be prefilled with plain text, so the text is copied
// to the clipboard and the network opens in a new tab.
export const SHARE_TARGETS = {
  x:         { prefill: true,  url: 'https://x.com/intent/tweet' },
  linkedin:  { prefill: false, url: 'https://www.linkedin.com/feed/' },
  facebook:  { prefill: false, url: 'https://www.facebook.com/' },
  instagram: { prefill: false, url: 'https://www.instagram.com/' },
}

/** Where to send the person to publish `text` on `channel`; null for channels without an assisted flow (blog, email). */
export function shareTarget(channel, text) {
  const t = SHARE_TARGETS[channel]
  if (!t) return null
  return { prefill: t.prefill, url: t.prefill ? `${t.url}?text=${encodeURIComponent(text)}` : t.url }
}

// ── Dates ─────────────────────────────────────────────────────────────────────
// The API sends/accepts timezone-aware ISO datetimes (stored in UTC).
export function parseDateTime(value) {
  if (!value) return null
  const d = parseISO(String(value))
  return isValid(d) ? d : null
}

export function formatDateTime(value, pattern = "d MMM yyyy, HH:mm") {
  const d = parseDateTime(value)
  return d ? format(d, pattern, { locale: es }) : ''
}

/** ISO from the API → value for <input type="datetime-local"> (local time). */
export function toLocalInput(value) {
  const d = parseDateTime(value)
  return d ? format(d, "yyyy-MM-dd'T'HH:mm") : ''
}

/** <input type="datetime-local"> value (local time) → ISO with the browser's offset. */
export function fromLocalInput(value) {
  if (!value) return null
  const d = new Date(value)
  if (!isValid(d)) return null
  const off = -d.getTimezoneOffset()
  const sign = off >= 0 ? '+' : '-'
  const pad = (n) => String(Math.floor(Math.abs(n))).padStart(2, '0')
  return `${format(d, "yyyy-MM-dd'T'HH:mm:ss")}${sign}${pad(off / 60)}:${pad(off % 60)}`
}

/** Characters left for a post (null when the channel has no hard limit). */
export function charsLeft(channel, content) {
  const limit = CHANNELS[channel]?.limit
  return limit ? limit - (content || '').length : null
}

/** File name from a Content-Disposition header, with a fallback. */
export function filenameFrom(disposition, fallback) {
  const m = /filename="([^"]+)"/.exec(disposition || '')
  return m ? m[1] : fallback
}

/** Most relevant date of a publication for lists. */
export function whenLabel(p) {
  if (p.status === 'published' && p.publishedAt) return `Publicada ${formatDateTime(p.publishedAt)}`
  if (p.scheduledAt) return `Programada ${formatDateTime(p.scheduledAt)}`
  return 'Sin fecha'
}
