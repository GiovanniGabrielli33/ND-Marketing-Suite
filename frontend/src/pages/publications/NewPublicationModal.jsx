/**
 * NewPublicationModal — pick the source (book / chapter / asset) and one or more
 * channels; one publication is created per channel. Optionally the AI writes the
 * channel version right away (POST /publications/{id}/adapt).
 */
import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { BookOpen, FileText, Image, Check, Sparkles } from 'lucide-react'

import { booksApi, assetsApi, publicationsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import { Spinner } from '@/components/ui/Spinner'
import { ChannelIcon, inputCls } from './PublicationBits'
import { CHANNELS, CHANNEL_KEYS, LANGUAGES, TONES } from './publicationUtils'

const TABS = [
  { key: 'book',    label: 'Libros',    icon: BookOpen },
  { key: 'chapter', label: 'Capítulos', icon: FileText },
  { key: 'asset',   label: 'Assets',    icon: Image },
]

const variantTag = (ch) => ch.segmentLabel || ch.language || null
// RF-MKT-05: flag sources that were not approved yet (the publication itself is reviewed again).
const reviewNote = (item) => ({
  approved: ' · ✓ Aprobado', rejected: ' · Rechazado', in_review: ' · En revisión',
  reviewed: ' · Revisado', changes_requested: ' · Cambios solicitados',
}[item.review?.status] ?? ' · Sin aprobar')
const Empty = ({ children }) => <p className="text-sm text-gray-400 py-6 text-center">{children}</p>

function SourceRow({ type, id, title, meta, bookRef, selected, onSelect }) {
  const active = selected?.type === type && selected?.refId === id
  return (
    <button type="button" onClick={() => onSelect({ type, refId: id, bookId: bookRef })}
      className={clsx(
        'w-full text-left px-3 py-2 rounded-lg border text-sm flex items-center justify-between gap-2 transition-colors',
        active ? 'border-primary-500 bg-primary-50' : 'border-gray-100 hover:bg-gray-50',
      )}>
      <span className="min-w-0">
        <span className="block truncate text-gray-800">{title || '(sin título)'}</span>
        {meta && <span className="block text-xs text-gray-400 truncate">{meta}</span>}
      </span>
      {active && <Check size={14} className="text-primary-600 flex-shrink-0" />}
    </button>
  )
}

export default function NewPublicationModal({ open, onClose, onCreated, initialSource = null }) {
  const qc = useQueryClient()
  // initialSource ({ type, refId, bookId? }) comes from the content library's "Crear publicación".
  const [tab, setTab] = useState(initialSource?.type ?? 'book')
  const [bookId, setBookId] = useState(initialSource?.type === 'chapter' ? initialSource.bookId : '')
  const [source, setSource] = useState(initialSource)
  const [channels, setChannels] = useState(['linkedin'])
  const [useAI, setUseAI] = useState(true)
  const [language, setLanguage] = useState('Español')
  const [tone, setTone] = useState('professional')
  const [instructions, setInstructions] = useState('')

  const booksQ = useQuery({
    queryKey: ['picker-books'],
    queryFn: () => booksApi.list({ limit: 100 }).then((r) => r.data?.data ?? []),
    enabled: open && (tab === 'book' || tab === 'chapter'),
  })
  const chaptersQ = useQuery({
    queryKey: ['picker-chapters', bookId],
    queryFn: () => booksApi.getChapters(bookId).then((r) => r.data ?? []),
    enabled: open && tab === 'chapter' && Boolean(bookId),
  })
  const assetsQ = useQuery({
    queryKey: ['picker-assets'],
    queryFn: () => assetsApi.list({ limit: 100 }).then((r) => r.data?.items ?? []),
    enabled: open && tab === 'asset',
  })

  const toggleChannel = (key) =>
    setChannels((cur) => (cur.includes(key) ? cur.filter((c) => c !== key) : [...cur, key]))

  const createMut = useMutation({
    mutationFn: async () => {
      const created = []
      for (const channel of channels) {            // sequential: clear errors per channel
        const { data: pub } = await publicationsApi.create({
          source: { type: source.type, refId: source.refId, bookId: source.type === 'chapter' ? source.bookId : undefined },
          channel,
        })
        let jobId = null
        if (useAI) {
          const { data: job } = await publicationsApi.adapt(pub.id, {
            language, tone, instructions: instructions.trim() || undefined,
          })
          jobId = job.job_id
        }
        created.push({ pub, jobId })
      }
      return created
    },
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['publications'] })
      if (created.length === 1) {
        onCreated?.(created[0].pub, created[0].jobId)
      } else {
        toast.success(`${created.length} publicaciones creadas${useAI ? '; la IA está escribiendo cada versión' : ''}`)
      }
      onClose()
    },
    onError: (err) => {
      qc.invalidateQueries({ queryKey: ['publications'] })
      toast.error(getErrorMessage(err, 'No se pudo crear la publicación.'))
    },
  })

  const books = booksQ.data ?? []
  const canSubmit = Boolean(source) && channels.length > 0

  return (
    <Modal open={open} onClose={onClose} title="Nueva publicación" maxWidth="2xl">
      <div className="space-y-5">
        {/* 1. Source */}
        <section>
          <p className="text-sm font-medium text-gray-700 mb-2">1. Contenido de origen</p>
          <div className="flex gap-1 border-b border-gray-100 mb-2">
            {TABS.map(({ key, label, icon: Icon }) => (
              <button key={key} type="button" onClick={() => { setTab(key); setSource(null) }}
                className={clsx(
                  'flex items-center gap-1.5 px-3 py-2 text-sm -mb-px border-b-2 transition-colors',
                  tab === key ? 'border-primary-600 text-primary-700 font-medium' : 'border-transparent text-gray-500 hover:text-gray-700',
                )}>
                <Icon size={14} /> {label}
              </button>
            ))}
          </div>
          <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
            {tab === 'book' && (
              booksQ.isLoading ? <div className="flex justify-center py-6"><Spinner /></div>
                : books.length === 0 ? <Empty>No tienes libros todavía.</Empty>
                : books.map((b) => <SourceRow key={b.id} type="book" id={b.id} title={b.title} meta={b.status}
                    selected={source} onSelect={setSource} />)
            )}
            {tab === 'chapter' && (
              <>
                <select className={inputCls} value={bookId} onChange={(e) => { setBookId(e.target.value); setSource(null) }}>
                  <option value="">Elige un libro…</option>
                  {books.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
                </select>
                {!bookId ? <Empty>Elige un libro para ver sus capítulos y variantes.</Empty>
                  : chaptersQ.isLoading ? <div className="flex justify-center py-6"><Spinner /></div>
                  : (chaptersQ.data ?? []).length === 0 ? <Empty>Este libro no tiene capítulos.</Empty>
                  : chaptersQ.data.map((ch) => (
                      <SourceRow key={ch.id} type="chapter" id={ch.id} bookRef={bookId} title={ch.title}
                        meta={(variantTag(ch) ? `Variante: ${variantTag(ch)}` : 'Original') + reviewNote(ch)}
                        selected={source} onSelect={setSource} />
                    ))}
              </>
            )}
            {tab === 'asset' && (
              assetsQ.isLoading ? <div className="flex justify-center py-6"><Spinner /></div>
                : (assetsQ.data ?? []).length === 0 ? <Empty>No hay assets generados todavía.</Empty>
                : assetsQ.data.map((a) => <SourceRow key={a.id} type="asset" id={a.id} title={a.title} meta={a.type + reviewNote(a)}
                    selected={source} onSelect={setSource} />)
            )}
          </div>
        </section>

        {/* 2. Channels */}
        <section>
          <p className="text-sm font-medium text-gray-700 mb-2">
            2. Canales <span className="text-gray-400 font-normal">(se crea una publicación por canal)</span>
          </p>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {CHANNEL_KEYS.map((key) => {
              const on = channels.includes(key)
              return (
                <button key={key} type="button" onClick={() => toggleChannel(key)} aria-pressed={on}
                  className={clsx(
                    'flex items-center gap-2 px-3 py-2 rounded-lg border text-sm transition-colors',
                    on ? 'border-primary-500 bg-primary-50 text-primary-800' : 'border-gray-200 text-gray-600 hover:bg-gray-50',
                  )}>
                  <ChannelIcon channel={key} size={14} className="p-1" />
                  {CHANNELS[key].label}
                  {on && <Check size={14} className="ml-auto text-primary-600" />}
                </button>
              )
            })}
          </div>
        </section>

        {/* 3. AI */}
        <section className="rounded-xl border border-gray-100 p-3 space-y-3">
          <label className="flex items-center gap-2 text-sm text-gray-700">
            <input type="checkbox" checked={useAI} onChange={(e) => setUseAI(e.target.checked)} />
            <Sparkles size={14} className="text-primary-600" /> Generar el texto de cada canal con IA
          </label>
          {useAI && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Idioma</label>
                <select className={inputCls} value={language} onChange={(e) => setLanguage(e.target.value)}>
                  {LANGUAGES.map((l) => <option key={l} value={l}>{l}</option>)}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-gray-600 mb-1">Tono</label>
                <select className={inputCls} value={tone} onChange={(e) => setTone(e.target.value)}>
                  {TONES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                </select>
              </div>
              <div className="sm:col-span-2">
                <label className="block text-xs font-medium text-gray-600 mb-1">
                  Indicaciones <span className="text-gray-400 font-normal">(opcional)</span>
                </label>
                <textarea className={inputCls} rows={2} maxLength={1000} value={instructions}
                  onChange={(e) => setInstructions(e.target.value)}
                  placeholder="Ej: invita al webinar del jueves 30 de octubre" />
              </div>
            </div>
          )}
        </section>

        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" size="sm" disabled={!canSubmit} isLoading={createMut.isPending}
            onClick={() => createMut.mutate()}>
            {channels.length > 1 ? `Crear ${channels.length} publicaciones` : 'Crear publicación'}
          </Button>
        </div>
      </div>
    </Modal>
  )
}
