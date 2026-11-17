/**
 * ReviewQueue — RF-MKT-10: shared review tray of the approval workflow.
 *
 *  - "Por revisar": what other people sent and waits for me (revisor → en revisión,
 *    aprobador → revisado). Opening a piece shows its content and the actions.
 *  - "Mis envíos": what I sent and where it is.
 * Users without workflow roles (individual mode) only see their own submissions.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { BookOpen, ClipboardCheck, ExternalLink, Inbox, Info, Send, Sparkles } from 'lucide-react'

import { reviewsApi } from '@/api/axios'
import Modal from '@/components/ui/Modal'
import {
  ROLE_LABEL, ReviewActions, ReviewBadge, ReviewHistory, ReviewNote, fmtWhen, reviewSummary, useReviewerProfile,
} from '@/components/review/ReviewBar'
import { PREVIEW_CSP_META } from "@/lib/previewCsp";

const KIND = {
  chapter:     { label: 'Capítulo',     icon: BookOpen },
  asset:       { label: 'Contenido IA', icon: Sparkles },
  publication: { label: 'Publicación',  icon: Send },
}
const DETAIL = {
  linkedin: 'LinkedIn', x: 'X', facebook: 'Facebook', instagram: 'Instagram', blog: 'Blog', email: 'Email',
  article: 'Artículo', newsletter: 'Newsletter', one_pager: 'One-pager', whitepaper: 'Whitepaper',
  social_post: 'Posts para redes', infographic: 'Infografía',
}

const editorLink = (i) => ({
  chapter: `/books/${i.bookId}/editor`, publication: `/publications/${i.id}`, asset: '/assets',
}[i.kind])

function HtmlPreview({ html }) {
  const doc = `<!doctype html><html><head><meta charset="utf-8">${PREVIEW_CSP_META}<style>
    body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;font-size:14px;line-height:1.6;color:#1f2937;margin:16px}
    h1{font-size:22px}h2{font-size:18px}h3{font-size:16px}img{max-width:100%}</style></head><body>${html}</body></html>`
  return <iframe title="Contenido" sandbox="" srcDoc={doc} className="w-full h-[52vh] rounded-lg border border-gray-100 bg-white" />
}

function ContentView({ item }) {
  const content = item.content || ''
  if (item.kind === 'asset' && item.type === 'social_post') {
    let posts = []
    try { posts = JSON.parse(content) } catch { /* not JSON: shown as text below */ }
    if (Array.isArray(posts) && posts.length) {
      return (
        <div className="space-y-3 max-h-[52vh] overflow-y-auto">
          {posts.map((p, i) => (
            <div key={i} className="rounded-lg border border-gray-100 p-3">
              <p className="text-xs font-semibold text-gray-500 mb-1 capitalize">{p.platform}</p>
              <p className="text-sm text-gray-800 whitespace-pre-wrap">{p.content}</p>
            </div>
          ))}
        </div>
      )
    }
  }
  const html = /^\s*</.test(content) || item.mimeType === 'text/html'
  return html
    ? <HtmlPreview html={content} />
    : <div className="max-h-[52vh] overflow-y-auto rounded-lg border border-gray-100 p-4 text-sm text-gray-800 whitespace-pre-wrap">{content}</div>
}

function ReviewPanel({ entry, onClose }) {
  const qc = useQueryClient()
  const key = ['reviews', 'panel', entry.kind, entry.id, entry.bookId ?? null]
  const { data: item, isLoading, error } = useQuery({
    queryKey: key,
    queryFn: () => reviewsApi.get(entry.kind, entry.id, entry.bookId).then((r) => r.data),
  })

  return (
    <Modal open onClose={onClose} title={entry.title} maxWidth="2xl">
      <div className="p-5 space-y-4">
        {isLoading && <p className="text-sm text-gray-400">Cargando…</p>}
        {error && <p className="text-sm text-red-600">Este contenido ya no está disponible para revisión.</p>}
        {item && (
          <>
            <div className="flex items-center gap-2 flex-wrap text-xs text-gray-500">
              <ReviewBadge review={item.review} />
              <span>{KIND[item.kind].label}{entry.detail && ` · ${DETAIL[entry.detail] ?? entry.detail}`}</span>
              {item.ownerName && <span>· Autor: {item.ownerName}</span>}
            </div>
            <p className="text-xs text-gray-500">{reviewSummary(item.review, false)}</p>
            <ReviewNote review={item.review} />
            {item.subject && (
              <div className="text-sm"><span className="text-gray-500">Asunto:</span> <span className="font-medium">{item.subject}</span>
                {item.preheader && <span className="text-gray-400"> — {item.preheader}</span>}</div>
            )}
            <ContentView item={item} />
            <ReviewHistory history={item.review.history} className="border-t border-gray-100 pt-3" />
          </>
        )}
      </div>
      {item && (
        <div className="flex items-center justify-between gap-2 p-5 border-t border-gray-100 flex-wrap">
          {item.isOwner
            ? <Link to={editorLink(entry)} className="inline-flex items-center gap-1 text-sm text-primary-600 hover:underline">
                <ExternalLink size={14} /> Abrir en el editor
              </Link>
            : <span className="text-xs text-gray-400">Solo lectura: el autor edita el contenido.</span>}
          <ReviewActions kind={item.kind} id={item.id} bookId={item.bookId} actions={item.review.actions}
            onDone={(review) => {
              qc.setQueryData(key, (old) => (old ? { ...old, review } : old))
              if (!review.actions?.length) onClose()
            }} />
        </div>
      )}
    </Modal>
  )
}

function QueueTable({ items, onOpen, mine }) {
  return (
    <div className="bg-white rounded-xl border border-gray-100 shadow-card divide-y divide-gray-50">
      {items.map((i) => {
        const Icon = KIND[i.kind].icon
        return (
          <button key={`${i.kind}-${i.bookId}-${i.id}`} type="button" onClick={() => onOpen(i)}
            className="w-full flex items-center gap-3 px-4 py-3 text-left hover:bg-gray-50">
            <span className="w-8 h-8 rounded-lg bg-slate-100 text-slate-600 flex items-center justify-center flex-shrink-0">
              <Icon size={16} />
            </span>
            <span className="flex-1 min-w-0">
              <span className="block text-sm font-medium text-gray-900 truncate">{i.title}</span>
              <span className="block text-xs text-gray-500 truncate">
                {KIND[i.kind].label}{i.detail && ` · ${DETAIL[i.detail] ?? i.detail}`}
                {!mine && i.ownerName && ` · ${i.ownerName}`}
                {i.submittedAt && ` · enviado ${fmtWhen(i.submittedAt)}`}
              </span>
            </span>
            <ReviewBadge review={{ status: i.status }} />
          </button>
        )
      })}
    </div>
  )
}

export default function ReviewQueue() {
  const { data: profile } = useReviewerProfile()
  const reviewer = (profile?.queueStatuses ?? []).length > 0
  const [tab, setTab] = useState(null)
  const scope = tab ?? (reviewer ? 'todo' : 'mine')
  const [open, setOpen] = useState(null)

  const { data, isLoading } = useQuery({
    queryKey: ['reviews', 'queue', scope],
    queryFn: () => reviewsApi.queue(scope).then((r) => r.data),
    enabled: !!profile,
    refetchInterval: 60_000,
  })
  const items = data?.items ?? []

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <div className="flex items-start justify-between gap-4 mb-5 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-gray-900 flex items-center gap-2"><ClipboardCheck size={20} /> Revisiones</h1>
          <p className="text-sm text-gray-500 mt-0.5">Flujo de aprobación: redactor → revisor → aprobador. Solo se publica lo aprobado.</p>
        </div>
        {profile && (
          <div className="flex items-center gap-1.5 flex-wrap">
            {profile.mode === 'roles'
              ? profile.roles.map((r) => (
                  <span key={r} className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 text-xs font-medium">{ROLE_LABEL[r] ?? r}</span>))
              : <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 text-xs">Modo individual</span>}
          </div>
        )}
      </div>

      {profile?.mode === 'individual' && (
        <div className="mb-4 flex gap-2 rounded-xl bg-sky-50 text-sky-800 text-sm px-4 py-3">
          <Info size={16} className="flex-shrink-0 mt-0.5" />
          <span>Tu usuario no tiene roles del flujo (redactor, revisor o aprobador), así que apruebas tu propio contenido
            directamente desde cada editor. Un administrador asigna los roles en Keycloak.</span>
        </div>
      )}

      <div className="flex gap-1 mb-4 border-b border-gray-100">
        {[['todo', 'Por revisar'], ['mine', 'Mis envíos']].map(([v, label]) => (
          (v === 'todo' && !reviewer) ? null : (
            <button key={v} type="button" onClick={() => setTab(v)}
              className={clsx('px-3 py-2 text-sm font-medium border-b-2 -mb-px',
                scope === v ? 'border-primary-600 text-primary-700' : 'border-transparent text-gray-500 hover:text-gray-700')}>
              {label}{v === scope && data ? ` (${data.total})` : ''}
            </button>
          )
        ))}
      </div>

      {isLoading || !profile
        ? <p className="text-sm text-gray-400">Cargando…</p>
        : items.length
          ? <QueueTable items={items} onOpen={setOpen} mine={scope === 'mine'} />
          : (
            <div className="text-center py-16 text-gray-400">
              <Inbox size={36} className="mx-auto mb-2" />
              <p className="text-sm">{scope === 'todo' ? 'No hay contenido esperando tu revisión.' : 'No tienes envíos en revisión.'}</p>
            </div>
          )}

      {open && <ReviewPanel entry={open} onClose={() => setOpen(null)} />}
    </div>
  )
}
