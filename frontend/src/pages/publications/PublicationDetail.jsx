/**
 * PublicationDetail — RF-MKT-08: one publication for one channel.
 *   - edit the text (posts with a live character counter; blog / email as HTML
 *     with a sandboxed preview, email with subject + preheader)
 *   - generate / regenerate it with AI from its source (async job)
 *   - schedule it, export it for manual publishing, record it as published
 */
import { useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import {
  ArrowLeft, Trash2, Sparkles, CalendarClock, Download, Send, History, Copy, Eye, Code, ExternalLink,
} from 'lucide-react'

import { publicationsApi, getErrorMessage, getBlobErrorMessage } from '@/api/axios'
import { useJobPolling } from '@/hooks/useJobPolling'
import ReviewBar from '@/components/review/ReviewBar'
import SeoPanel from '@/components/seo/SeoPanel'
import PublicationMetricsCard from '@/pages/analytics/PublicationMetricsCard'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import { Spinner } from '@/components/ui/Spinner'
import { ChannelIcon, StatusBadge, CharCounter, inputCls } from './PublicationBits'
import {
  CHANNELS, EXPORTS, HISTORY_LABEL, LANGUAGES, SHARE_TARGETS, SOURCE_LABEL, TONES,
  formatDateTime, fromLocalInput, filenameFrom, isDocument, shareTarget, toLocalInput,
} from './publicationUtils'
import { PREVIEW_CSP_META } from "@/lib/previewCsp";

function Card({ icon: Icon, title, children }) {
  return (
    <section className="bg-white rounded-2xl border border-gray-100 shadow-card p-4 space-y-3">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-800"><Icon size={15} className="text-gray-400" /> {title}</h2>
      {children}
    </section>
  )
}

const formFrom = (p) => ({
  title: p?.title || '', content: p?.content || '', subject: p?.subject || '', preheader: p?.preheader || '',
})

/** Sandboxed preview: the HTML can come from the AI or be edited by hand, so it
 *  never runs scripts in the app's origin. */
function HtmlPreview({ html }) {
  const doc = `<!doctype html><html><head><meta charset="utf-8">${PREVIEW_CSP_META}<style>
    body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;font-size:14px;line-height:1.6;color:#1f2937;margin:16px}
    h1{font-size:22px}h2{font-size:18px}h3{font-size:16px}</style></head><body>${html}</body></html>`
  return <iframe title="Vista previa" sandbox="" srcDoc={doc} className="w-full h-[480px] rounded-lg border border-gray-100 bg-white" />
}

export default function PublicationDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const qc = useQueryClient()

  const { data: pub, isLoading, isError, refetch } = useQuery({
    queryKey: ['publication', id],
    queryFn: () => publicationsApi.get(id).then((r) => r.data),
  })

  const [form, setForm] = useState(formFrom(null))
  const [dirty, setDirty] = useState(false)
  const [htmlMode, setHtmlMode] = useState('preview')
  const [schedule, setSchedule] = useState('')
  const [ai, setAi] = useState({ language: 'Español', tone: 'professional', instructions: '' })
  const [jobId, setJobId] = useState(location.state?.adaptJobId || null)
  const [publishUrl, setPublishUrl] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)

  // Load server data into the form unless the user has unsaved edits.
  useEffect(() => {
    if (pub && !dirty) {
      setForm(formFrom(pub))
      setSchedule(toLocalInput(pub.scheduledAt))
    }
  }, [pub?.id, pub?.updatedAt]) // eslint-disable-line react-hooks/exhaustive-deps

  const setField = (key) => (e) => { setForm((f) => ({ ...f, [key]: e.target.value })); setDirty(true) }
  const applyServer = (data) => { qc.setQueryData(['publication', id], data); qc.invalidateQueries({ queryKey: ['publications'] }) }

  // ── AI job ──────────────────────────────────────────────────────────────────
  const { job } = useJobPolling(jobId, {
    onComplete: async () => {
      setDirty(false)
      await refetch()
      qc.invalidateQueries({ queryKey: ['publications'] })
      toast.success('Texto generado con IA')
      setJobId(null)
    },
    onError: (msg) => { toast.error(msg || 'La IA no pudo generar el texto.'); setJobId(null) },
  })
  const generating = Boolean(jobId)

  const adaptMut = useMutation({
    mutationFn: () => publicationsApi.adapt(id, {
      language: ai.language, tone: ai.tone, instructions: ai.instructions.trim() || undefined,
    }),
    onSuccess: ({ data }) => setJobId(data.job_id),
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo iniciar la generación.')),
  })

  // ── Save / schedule / publish / delete ─────────────────────────────────────
  const saveMut = useMutation({
    mutationFn: () => {
      const body = { title: form.title, content: form.content }
      if (pub.channel === 'email') Object.assign(body, { subject: form.subject || null, preheader: form.preheader || null })
      return publicationsApi.update(id, body)
    },
    onSuccess: ({ data }) => { setDirty(false); applyServer(data); toast.success('Cambios guardados') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudieron guardar los cambios.')),
  })

  const scheduleMut = useMutation({
    mutationFn: (scheduledAt) => publicationsApi.update(id, { scheduledAt }),
    onSuccess: ({ data }) => {
      applyServer(data)
      toast.success(data.scheduledAt ? 'Publicación programada' : 'Programación quitada')
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo cambiar la programación.')),
  })

  const publishMut = useMutation({
    mutationFn: () => publicationsApi.publish(id, publishUrl.trim() ? { externalUrl: publishUrl.trim() } : {}),
    onSuccess: ({ data }) => { applyServer(data); setPublishUrl(''); toast.success('Marcada como publicada') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo marcar como publicada.')),
  })

  const deleteMut = useMutation({
    mutationFn: () => publicationsApi.delete(id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['publications'] }); toast.success('Publicación eliminada'); navigate('/publications') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo eliminar.')),
  })

  const [exporting, setExporting] = useState(null)
  const download = async (fmt) => {
    if (dirty) { toast.error('Guarda los cambios antes de exportar.'); return }
    setExporting(fmt)
    try {
      const res = await publicationsApi.export(id, fmt)
      const url = URL.createObjectURL(new Blob([res.data], { type: res.headers['content-type'] }))
      const a = document.createElement('a')
      a.href = url
      a.download = filenameFrom(res.headers['content-disposition'], `publicacion.${fmt}`)
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      toast.error(await getBlobErrorMessage(err, 'No se pudo exportar.'))
    } finally {
      setExporting(null)
    }
  }

  const copyText = async () => {
    const text = isDocument(pub.channel)
      ? new DOMParser().parseFromString(form.content, 'text/html').body.innerText
      : form.content
    try { await navigator.clipboard.writeText(text); toast.success('Texto copiado') }
    catch { toast.error('No se pudo copiar') }
  }

  // Assisted publishing: open the network with the post ready. The copy starts inside the click, before the new tab
  // takes focus (the clipboard needs a focused document).
  const publishAssisted = () => {
    const target = shareTarget(pub.channel, form.content)
    if (!target) return
    const copied = target.prefill ? null : navigator.clipboard?.writeText(form.content)
    window.open(target.url, '_blank', 'noopener,noreferrer')
    if (!target.prefill) {
      Promise.resolve(copied)
        .then(() => toast.success('Texto copiado: pégalo en la publicación y presiona publicar'))
        .catch(() => toast.error('No se pudo copiar: usa el botón Copiar del editor'))
    }
  }

  const history = useMemo(() => [...(pub?.history || [])].reverse(), [pub?.history])

  if (isLoading) return <div className="flex justify-center py-24"><Spinner /></div>
  if (isError || !pub) return (
    <div className="p-6 text-center text-sm text-red-500">
      No se pudo cargar la publicación. <Link to="/publications" className="underline">Volver</Link>
    </div>
  )

  const channel = CHANNELS[pub.channel]
  const published = pub.status === 'published'
  const doc = isDocument(pub.channel)
  const overLimit = channel.limit && form.content.length > channel.limit
  const emptyContent = !form.content.trim()
  const approved = pub.review?.status === 'approved'

  return (
    <div className="p-6 max-w-6xl mx-auto">
      {/* Header */}
      <div className="flex items-start justify-between gap-3 mb-5 flex-wrap">
        <div className="flex items-start gap-3 min-w-0">
          <Link to="/publications" className="mt-1 text-gray-400 hover:text-gray-600" aria-label="Volver"><ArrowLeft size={18} /></Link>
          <ChannelIcon channel={pub.channel} size={20} />
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="text-xl font-bold text-gray-900 truncate">{pub.title || '(sin título)'}</h1>
              <StatusBadge status={pub.status} />
            </div>
            <p className="text-sm text-gray-500">
              {channel.label} · {SOURCE_LABEL[pub.source?.type]}: {pub.source?.title || '—'}
              {pub.scheduledAt && !published && <> · Programada {formatDateTime(pub.scheduledAt)}</>}
              {published && pub.publishedAt && <> · Publicada {formatDateTime(pub.publishedAt)}</>}
            </p>
          </div>
        </div>
        <Button variant="secondary" size="sm" icon={<Trash2 size={14} />} onClick={() => setConfirmDelete(true)}>
          Eliminar
        </Button>
      </div>

      {/* RF-MKT-05: the content must be approved before it is published */}
      {!published && (
        <ReviewBar
          className="mb-4" kind="publication" id={id} review={pub.review}
          disabled={emptyContent || generating}
          beforeDecide={dirty ? async () => { const { data } = await saveMut.mutateAsync(); return data } : undefined}
          onChanged={(review) => { applyServer({ ...qc.getQueryData(['publication', id]), review }) }}
        />
      )}

      {/* RF-MKT-06: SEO of blog posts (metadata goes into the HTML / Markdown export) */}
      {pub.channel === 'blog' && pub.content && (
        <SeoPanel className="mb-4" kind="publication" id={id} version={pub.updatedAt} unsaved={dirty} />
      )}

      {pub.status === 'failed' && pub.error && (
        <div className="mb-4 rounded-xl bg-red-50 text-red-700 text-sm px-4 py-2">Falló la publicación: {pub.error}</div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Editor */}
        <div className="lg:col-span-2 space-y-4">
          <section className="bg-white rounded-2xl border border-gray-100 shadow-card p-4 space-y-3 relative">
            {generating && (
              <div className="absolute inset-0 z-10 bg-white/80 rounded-2xl flex flex-col items-center justify-center gap-2 text-sm text-gray-600">
                <Spinner />
                La IA está escribiendo la versión para {channel.label}… {job?.progress ? `${job.progress}%` : ''}
              </div>
            )}

            {(doc || pub.channel === 'email') && (
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Título</label>
                <input className={inputCls} value={form.title} maxLength={300} disabled={published} onChange={setField('title')} />
              </div>
            )}

            {pub.channel === 'email' && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="flex justify-between text-xs font-medium text-gray-600 mb-1">
                    Asunto <span className={clsx('font-normal', form.subject.length > 60 ? 'text-amber-600' : 'text-gray-400')}>{form.subject.length}/60 recomendado</span>
                  </label>
                  <input className={inputCls} value={form.subject} maxLength={150} disabled={published} onChange={setField('subject')} />
                </div>
                <div>
                  <label className="flex justify-between text-xs font-medium text-gray-600 mb-1">
                    Preheader <span className={clsx('font-normal', form.preheader.length > 100 ? 'text-amber-600' : 'text-gray-400')}>{form.preheader.length}/100 recomendado</span>
                  </label>
                  <input className={inputCls} value={form.preheader} maxLength={150} disabled={published} onChange={setField('preheader')} />
                </div>
              </div>
            )}

            <div>
              <div className="flex items-center justify-between mb-1">
                <span className="text-xs font-medium text-gray-600">Contenido</span>
                <div className="flex items-center gap-3">
                  {doc && (
                    <div className="flex rounded-lg border border-gray-200 overflow-hidden text-xs">
                      <button type="button" onClick={() => setHtmlMode('preview')}
                        className={clsx('px-2 py-1 flex items-center gap-1', htmlMode === 'preview' ? 'bg-gray-100 text-gray-800' : 'text-gray-500')}>
                        <Eye size={12} /> Vista previa
                      </button>
                      <button type="button" onClick={() => setHtmlMode('html')}
                        className={clsx('px-2 py-1 flex items-center gap-1', htmlMode === 'html' ? 'bg-gray-100 text-gray-800' : 'text-gray-500')}>
                        <Code size={12} /> HTML
                      </button>
                    </div>
                  )}
                  <CharCounter count={form.content.length} limit={channel.limit} />
                </div>
              </div>

              {doc && htmlMode === 'preview' ? (
                emptyContent
                  ? <div className="h-40 flex items-center justify-center text-sm text-gray-400 border border-dashed border-gray-200 rounded-lg">Sin contenido todavía. Genéralo con IA o escríbelo en la pestaña HTML.</div>
                  : <HtmlPreview html={form.content} />
              ) : (
                <textarea
                  className={clsx(inputCls, 'font-normal', doc && 'font-mono text-xs', overLimit && 'border-red-400 focus:ring-red-400')}
                  rows={doc ? 20 : 14}
                  value={form.content}
                  disabled={published}
                  onChange={setField('content')}
                  placeholder={published ? '' : 'Escribe el texto o genéralo con IA →'}
                />
              )}
              {overLimit && <p className="text-xs text-red-600 mt-1">Supera el límite de {channel.label}: no se podrá guardar así.</p>}
            </div>

            <div className="flex justify-between items-center gap-2 flex-wrap">
              <Button variant="secondary" size="sm" icon={<Copy size={14} />} disabled={emptyContent} onClick={copyText}>
                Copiar texto
              </Button>
              {!published && (
                <div className="flex items-center gap-2">
                  {dirty && <span className="text-xs text-amber-600">Cambios sin guardar</span>}
                  {dirty && <Button variant="secondary" size="sm" onClick={() => { setForm(formFrom(pub)); setDirty(false) }}>Descartar</Button>}
                  <Button variant="primary" size="sm" disabled={!dirty || overLimit} isLoading={saveMut.isPending}
                    onClick={() => saveMut.mutate()}>Guardar</Button>
                </div>
              )}
            </div>
          </section>
        </div>

        {/* Side panel */}
        <div className="space-y-4">
          {!published && (
            <Card icon={Sparkles} title="Generar con IA">
              <p className="text-xs text-gray-500">
                Escribe la versión para {channel.label} a partir de “{pub.source?.title || 'la fuente'}”.
                {pub.content ? ' Reemplaza el texto actual.' : ''}
              </p>
              <div className="grid grid-cols-2 gap-2">
                <select className={inputCls} value={ai.language} onChange={(e) => setAi({ ...ai, language: e.target.value })} aria-label="Idioma">
                  {LANGUAGES.map((l) => <option key={l} value={l}>{l}</option>)}
                </select>
                <select className={inputCls} value={ai.tone} onChange={(e) => setAi({ ...ai, tone: e.target.value })} aria-label="Tono">
                  {TONES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                </select>
              </div>
              <textarea className={inputCls} rows={2} maxLength={1000} value={ai.instructions}
                onChange={(e) => setAi({ ...ai, instructions: e.target.value })} placeholder="Indicaciones (opcional)" />
              <Button variant="primary" size="sm" className="w-full" icon={<Sparkles size={14} />}
                isLoading={adaptMut.isPending || generating} disabled={generating}
                onClick={() => {
                  if (dirty && !window.confirm('Tienes cambios sin guardar que se perderán. ¿Generar igual?')) return
                  adaptMut.mutate()
                }}>
                {pub.content ? 'Regenerar con IA' : 'Generar con IA'}
              </Button>
            </Card>
          )}

          {!published && (
            <Card icon={CalendarClock} title="Programación">
              <input type="datetime-local" className={inputCls} value={schedule} onChange={(e) => setSchedule(e.target.value)} />
              <div className="flex gap-2">
                <Button variant="primary" size="sm" className="flex-1" disabled={!schedule} isLoading={scheduleMut.isPending}
                  onClick={() => scheduleMut.mutate(fromLocalInput(schedule))}>
                  {pub.scheduledAt ? 'Reprogramar' : 'Programar'}
                </Button>
                {pub.scheduledAt && (
                  <Button variant="secondary" size="sm" isLoading={scheduleMut.isPending}
                    onClick={() => { setSchedule(''); scheduleMut.mutate(null) }}>Quitar</Button>
                )}
              </div>
              <p className="text-xs text-gray-400">Hora de tu zona horaria. Recordatorio para publicar a mano (no se publica sola).</p>
            </Card>
          )}

          {!published && shareTarget(pub.channel, '') && (
            <Card icon={ExternalLink} title={`Publicar en ${channel.label}`}>
              <Button variant="primary" size="sm" className="w-full"
                disabled={!pub.content || dirty || !approved || overLimit} onClick={publishAssisted}>
                {SHARE_TARGETS[pub.channel].prefill
                  ? `Abrir ${channel.label} con el texto`
                  : `Copiar texto y abrir ${channel.label}`}
              </Button>
              <p className="text-xs text-gray-400">
                {approved
                  ? 'Solo te queda presionar publicar. Después pega el link más abajo y márcala como publicada.'
                  : 'Primero aprueba el contenido (arriba).'}
              </p>
            </Card>
          )}

          <Card icon={Download} title="Exportar para publicar">
            <div className="grid grid-cols-2 gap-2">
              {EXPORTS.filter((e) => !e.emailOnly || pub.channel === 'email').map((e) => (
                <Button key={e.fmt} variant="secondary" size="sm" disabled={!pub.content}
                  isLoading={exporting === e.fmt} onClick={() => download(e.fmt)}
                  className={e.emailOnly ? 'col-span-2' : ''}>
                  {e.label}
                </Button>
              ))}
            </div>
          </Card>

          <Card icon={Send} title={published ? 'Publicada' : 'Marcar como publicada'}>
            {published ? (
              <div className="text-sm text-gray-600 space-y-1">
                <p>{formatDateTime(pub.publishedAt)}</p>
                {pub.externalUrl && (
                  <a href={pub.externalUrl} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-primary-600 hover:underline break-all">
                    <ExternalLink size={13} /> {pub.externalUrl}
                  </a>
                )}
              </div>
            ) : (
              <>
                <input className={inputCls} type="url" value={publishUrl} onChange={(e) => setPublishUrl(e.target.value)}
                  placeholder="Link donde quedó publicada (opcional)" />
                <Button variant="primary" size="sm" className="w-full" disabled={!pub.content || dirty || !approved}
                  isLoading={publishMut.isPending} onClick={() => publishMut.mutate()}>
                  Marcar como publicada
                </Button>
                <p className="text-xs text-gray-400">
                  {approved ? 'Después de publicarla ya no se puede editar.' : 'Primero aprueba el contenido (arriba).'}
                </p>
              </>
            )}
          </Card>

          {published && <PublicationMetricsCard publication={pub} />}

          <Card icon={History} title="Historial">
            <ul className="space-y-1.5 max-h-56 overflow-y-auto">
              {history.map((h, i) => (
                <li key={`${h.at}-${i}`} className="text-xs text-gray-600 flex justify-between gap-2">
                  <span>{HISTORY_LABEL[h.action] || h.action}{h.note ? <span className="text-gray-400"> · {h.note}</span> : null}</span>
                  <span className="text-gray-400 flex-shrink-0">{formatDateTime(h.at, 'd MMM, HH:mm')}</span>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>

      <Modal open={confirmDelete} onClose={() => setConfirmDelete(false)} title="Eliminar publicación">
        <p className="text-sm text-gray-600 mb-4">Se elimina esta publicación y su historial. El contenido de origen no se toca.</p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={() => setConfirmDelete(false)}>Cancelar</Button>
          <Button variant="destructive" size="sm" isLoading={deleteMut.isPending} onClick={() => deleteMut.mutate()}>Eliminar</Button>
        </div>
      </Modal>
    </div>
  )
}
