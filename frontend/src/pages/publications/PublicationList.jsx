/**
 * PublicationList — RF-MKT-08: every piece prepared for a channel, with its
 * status and date. "Nueva publicación" picks the source content and the channel.
 */
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Plus, Send } from 'lucide-react'

import { publicationsApi } from '@/api/axios'
import Button from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import NewPublicationModal from './NewPublicationModal'
import { ReviewBadge } from '@/components/review/ReviewBar'
import { ChannelIcon, StatusBadge } from './PublicationBits'
import { CHANNELS, CHANNEL_KEYS, SOURCE_LABEL, STATUS, STATUS_KEYS, whenLabel } from './publicationUtils'

function Row({ p }) {
  const limit = CHANNELS[p.channel]?.limit
  return (
    <Link
      to={`/publications/${p.id}`}
      className="flex items-center gap-4 px-4 py-3 bg-white border border-gray-100 rounded-xl hover:border-primary-200 transition-colors"
    >
      <ChannelIcon channel={p.channel} />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-gray-900 truncate">{p.title || '(sin título)'}</p>
        <p className="text-xs text-gray-500 truncate">
          {CHANNELS[p.channel]?.label} · {SOURCE_LABEL[p.source?.type]}: {p.source?.title || '—'}
        </p>
      </div>
      <div className="hidden sm:block text-right flex-shrink-0">
        <p className="text-xs text-gray-500">{whenLabel(p)}</p>
        <p className="text-xs text-gray-400">
          {p.content ? (limit ? `${p.characterCount} / ${limit} car.` : `${p.characterCount.toLocaleString('es-CL')} car.`) : 'Sin contenido'}
        </p>
      </div>
      {p.status !== 'published' && <ReviewBadge review={p.review} className="hidden md:inline-flex flex-shrink-0" />}
      <StatusBadge status={p.status} className="flex-shrink-0" />
    </Link>
  )
}

export default function PublicationList() {
  const navigate = useNavigate()
  const [status, setStatus] = useState('')
  const [channel, setChannel] = useState('')
  const [showNew, setShowNew] = useState(false)

  const { data, isLoading, isError } = useQuery({
    queryKey: ['publications', status, channel],
    queryFn: () => publicationsApi.list({
      status: status || undefined,
      channel: channel || undefined,
      limit: 100,
    }).then((r) => r.data),
    // While the AI is writing new publications (created from the modal with several
    // channels) refresh the list; give up after 3 min so a failed job never polls forever.
    refetchInterval: (query) => {
      const pending = (query.state.data?.items ?? []).some((p) =>
        !p.content && p.adaptJobId && Date.now() - Date.parse(p.updatedAt) < 180_000)
      return pending ? 4000 : false
    },
  })
  const items = data?.items ?? []
  const filtering = Boolean(status || channel)

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <div className="flex items-center justify-between mb-6 gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Publicaciones</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            Adapta tu contenido a cada canal, prográmalo y expórtalo para publicarlo
          </p>
        </div>
        <Button variant="primary" icon={<Plus size={16} />} onClick={() => setShowNew(true)}>
          Nueva publicación
        </Button>
      </div>

      <div className="flex gap-3 mb-5 flex-wrap">
        <select
          className="border border-gray-200 rounded-xl px-3 py-2 text-sm text-gray-600 focus:outline-none focus:ring-2 focus:ring-primary-500"
          value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Filtrar por estado"
        >
          <option value="">Todos los estados</option>
          {STATUS_KEYS.map((k) => <option key={k} value={k}>{STATUS[k].label}</option>)}
        </select>
        <select
          className="border border-gray-200 rounded-xl px-3 py-2 text-sm text-gray-600 focus:outline-none focus:ring-2 focus:ring-primary-500"
          value={channel} onChange={(e) => setChannel(e.target.value)} aria-label="Filtrar por canal"
        >
          <option value="">Todos los canales</option>
          {CHANNEL_KEYS.map((k) => <option key={k} value={k}>{CHANNELS[k].label}</option>)}
        </select>
        {data && <span className="self-center text-xs text-gray-400">{data.total} en total</span>}
      </div>

      {isLoading ? (
        <div className="flex justify-center py-16"><Spinner /></div>
      ) : isError ? (
        <div className="py-16 text-center text-sm text-red-500">No se pudieron cargar las publicaciones.</div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center py-20 text-gray-400">
          <Send size={40} className="mb-3 opacity-40" />
          <p className="text-sm">
            {filtering ? 'Ninguna publicación coincide con el filtro.' : 'Aún no hay publicaciones. Crea la primera desde un libro, capítulo o asset.'}
          </p>
        </div>
      ) : (
        <div className="space-y-2">
          {items.map((p) => <Row key={p.id} p={p} />)}
        </div>
      )}

      {showNew && (
        <NewPublicationModal
          open={showNew}
          onClose={() => setShowNew(false)}
          onCreated={(pub, adaptJobId) => navigate(`/publications/${pub.id}`, { state: { adaptJobId } })}
        />
      )}
    </div>
  )
}
