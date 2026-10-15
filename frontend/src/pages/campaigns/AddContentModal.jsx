/**
 * AddContentModal — attach a book, a chapter (original / translation / segment
 * variant) or a marketing asset to a campaign, with an optional channel and
 * publication date. Stays open after each add so several pieces can be linked.
 */
import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { BookOpen, FileText, Image, Check } from 'lucide-react'

import { booksApi, assetsApi, campaignsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import { Spinner } from '@/components/ui/Spinner'
import { SUGGESTED_CHANNELS } from './campaignUtils'
import { inputCls } from './CampaignBits'

const TABS = [
  { key: 'book',    label: 'Libros',    icon: BookOpen },
  { key: 'chapter', label: 'Capítulos', icon: FileText },
  { key: 'asset',   label: 'Assets',    icon: Image },
]

const variantTag = (ch) => ch.segmentLabel || ch.language || null

const Empty = ({ children }) => <p className="text-sm text-gray-400 py-6 text-center">{children}</p>

function Row({ type, id, title, meta, bookRef, taken, selected, onSelect }) {
  const disabled = taken.has(`${type}:${id}`)
  const active = selected?.type === type && selected?.refId === id
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={() => onSelect({ type, refId: id, bookId: bookRef })}
      className={clsx(
        'w-full text-left px-3 py-2 rounded-lg border text-sm flex items-center justify-between gap-2 transition-colors',
        active ? 'border-primary-500 bg-primary-50' : 'border-gray-100 hover:bg-gray-50',
        disabled && 'opacity-50 cursor-not-allowed hover:bg-transparent',
      )}
    >
      <span className="min-w-0">
        <span className="block truncate text-gray-800">{title || '(sin título)'}</span>
        {meta && <span className="block text-xs text-gray-400 truncate">{meta}</span>}
      </span>
      {disabled
        ? <span className="text-xs text-gray-400 flex items-center gap-1 flex-shrink-0"><Check size={12} /> En la campaña</span>
        : active && <Check size={14} className="text-primary-600 flex-shrink-0" />}
    </button>
  )
}

export default function AddContentModal({ open, onClose, campaign }) {
  const qc = useQueryClient()
  const [tab, setTab] = useState('book')
  const [bookId, setBookId] = useState('')          // chapter tab: which book
  const [selected, setSelected] = useState(null)     // { type, refId, bookId? }
  const [channel, setChannel] = useState('')
  const [scheduledDate, setScheduledDate] = useState('')

  const taken = new Set((campaign.items || []).map((i) => `${i.type}:${i.refId}`))
  const rowProps = { taken, selected, onSelect: setSelected }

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

  const addMut = useMutation({
    mutationFn: (body) => campaignsApi.addItem(campaign.id, body),
    onSuccess: ({ data }) => {
      toast.success('Contenido agregado a la campaña')
      qc.setQueryData(['campaign', campaign.id], data)
      qc.invalidateQueries({ queryKey: ['campaigns'] })
      setSelected(null)
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo agregar el contenido.')),
  })

  const switchTab = (key) => { setTab(key); setSelected(null) }

  const submit = () => {
    if (!selected) return
    addMut.mutate({
      type: selected.type,
      refId: selected.refId,
      bookId: selected.type === 'chapter' ? selected.bookId : undefined,
      channel: channel.trim() || null,
      scheduledDate: scheduledDate || null,
    })
  }

  const books = booksQ.data ?? []

  return (
    <Modal open={open} onClose={onClose} title="Agregar contenido a la campaña" maxWidth="xl">
      <div className="space-y-4">
        <div className="flex gap-1 border-b border-gray-100">
          {TABS.map(({ key, label, icon: Icon }) => (
            <button key={key} type="button" onClick={() => switchTab(key)}
              className={clsx(
                'flex items-center gap-1.5 px-3 py-2 text-sm -mb-px border-b-2 transition-colors',
                tab === key ? 'border-primary-600 text-primary-700 font-medium' : 'border-transparent text-gray-500 hover:text-gray-700',
              )}>
              <Icon size={14} /> {label}
            </button>
          ))}
        </div>

        {/* Picker list */}
        <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
          {tab === 'book' && (
            booksQ.isLoading ? <div className="flex justify-center py-6"><Spinner /></div>
              : books.length === 0 ? <Empty>No tienes libros todavía.</Empty>
              : books.map((b) => <Row key={b.id} {...rowProps} type="book" id={b.id} title={b.title} meta={b.status} />)
          )}

          {tab === 'chapter' && (
            <>
              <select className={inputCls} value={bookId} onChange={(e) => { setBookId(e.target.value); setSelected(null) }}>
                <option value="">Elige un libro…</option>
                {books.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
              </select>
              {!bookId ? <Empty>Elige un libro para ver sus capítulos y variantes.</Empty>
                : chaptersQ.isLoading ? <div className="flex justify-center py-6"><Spinner /></div>
                : (chaptersQ.data ?? []).length === 0 ? <Empty>Este libro no tiene capítulos.</Empty>
                : chaptersQ.data.map((ch) => (
                    <Row key={ch.id} {...rowProps} type="chapter" id={ch.id} bookRef={bookId} title={ch.title}
                      meta={variantTag(ch) ? `Variante: ${variantTag(ch)}` : 'Original'} />
                  ))}
            </>
          )}

          {tab === 'asset' && (
            assetsQ.isLoading ? <div className="flex justify-center py-6"><Spinner /></div>
              : (assetsQ.data ?? []).length === 0 ? <Empty>No hay assets generados todavía.</Empty>
              : assetsQ.data.map((a) => <Row key={a.id} {...rowProps} type="asset" id={a.id} title={a.title} meta={a.type} />)
          )}
        </div>

        {/* Scheduling */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Canal <span className="text-gray-400 font-normal">(opcional)</span></label>
            <input className={inputCls} list="campaign-channels" value={channel} maxLength={40}
              onChange={(e) => setChannel(e.target.value)} placeholder="LinkedIn, Email…" />
            <datalist id="campaign-channels">
              {[...new Set([...(campaign.channels || []), ...SUGGESTED_CHANNELS])].map((c) => <option key={c} value={c} />)}
            </datalist>
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Fecha de publicación <span className="text-gray-400 font-normal">(opcional)</span></label>
            <input type="date" className={inputCls} value={scheduledDate}
              min={campaign.startDate || undefined} max={campaign.endDate || undefined}
              onChange={(e) => setScheduledDate(e.target.value)} />
          </div>
        </div>

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="secondary" size="sm" onClick={onClose}>Listo</Button>
          <Button variant="primary" size="sm" disabled={!selected} isLoading={addMut.isPending} onClick={submit}>
            Agregar a la campaña
          </Button>
        </div>
      </div>
    </Modal>
  )
}
