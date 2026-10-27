/**
 * Labels and helpers for the content library (RF-MKT-04).
 */
import { BookOpen, FileText, Sparkles, LayoutTemplate, Send, Palette } from 'lucide-react'

export const TYPES = {
  book:        { label: 'Libros',          one: 'Libro',          icon: BookOpen,       color: 'bg-indigo-50 text-indigo-600' },
  chapter:     { label: 'Capítulos',       one: 'Capítulo',       icon: FileText,       color: 'bg-sky-50 text-sky-600' },
  asset:       { label: 'Contenido IA',    one: 'Contenido IA',   icon: Sparkles,       color: 'bg-violet-50 text-violet-600' },
  template:    { label: 'Plantillas',      one: 'Plantilla',      icon: LayoutTemplate, color: 'bg-amber-50 text-amber-600' },
  publication: { label: 'Publicaciones',   one: 'Publicación',    icon: Send,           color: 'bg-emerald-50 text-emerald-600' },
  brand_asset: { label: 'Activos de marca', one: 'Activo de marca', icon: Palette,      color: 'bg-rose-50 text-rose-600' },
}
export const TYPE_KEYS = Object.keys(TYPES)

export const BRAND_KINDS = {
  logo:     'Logo',
  image:    'Imagen',
  document: 'Documento',
}

// Subtitles the API sends as codes (asset type, template type, channel…).
const SUBTITLES = {
  article: 'Artículo', newsletter: 'Newsletter', one_pager: 'One-pager', whitepaper: 'Whitepaper',
  social_post: 'Post social', infographic: 'Infografía', image: 'Imagen',
  book_concept: 'Concepto de libro', chapter: 'Capítulo', proposal: 'Propuesta',
  linkedin: 'LinkedIn', x: 'X', facebook: 'Facebook', instagram: 'Instagram', blog: 'Blog', email: 'Email',
  logo: 'Logo', document: 'Documento', 'capítulo': 'Capítulo',
  ebook: 'E-book', guide: 'Guía', case_study: 'Caso de estudio', report: 'Informe', libro: 'Libro',
}
export const subtitleLabel = (code) => (code ? SUBTITLES[code] ?? code : null)

// Same limits as the API (schemas/library.py); checked here only for instant feedback.
export const MAX_TAGS = 15
export const MAX_TAG_LEN = 30
export const MAX_CATEGORY_LEN = 50
export const MAX_UPLOAD_MB = 5
export const ACCEPTED_FILES = '.png,.jpg,.jpeg,.webp,.svg,.pdf,image/png,image/jpeg,image/webp,image/svg+xml,application/pdf'

export function normalizeTags(tags) {
  const out = []
  for (const raw of tags) {
    const t = raw.trim().replace(/^#+/, '').replace(/\s+/g, ' ').toLowerCase()
    if (t && !out.includes(t)) out.push(t)
  }
  return out
}

export function formatBytes(n) {
  if (!n && n !== 0) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export function formatDate(iso) {
  if (!iso) return ''
  return new Date(iso).toLocaleDateString('es-CL', { day: 'numeric', month: 'short', year: 'numeric' })
}

/** Where "Abrir" takes each kind of item (null = no page of its own). */
export function openPath(item) {
  switch (item.type) {
    case 'book':        return `/books/${item.id}/editor`
    case 'chapter':     return `/books/${item.bookId}/editor?chapter=${item.id}`
    case 'asset':       return `/assets?open=${item.id}`
    case 'template':    return '/templates'
    case 'publication': return `/publications/${item.id}`
    default:            return null
  }
}

/** Items that can be the source of a publication (RF-MKT-08). */
export const PUBLISHABLE = new Set(['book', 'chapter', 'asset'])
