/**
 * CampaignList — RF-MKT-12: overview of the user's campaigns.
 * Each card links to the detail page (objectives, schedule, associated content).
 */
import { useState } from 'react'
import { useNavigate, Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Plus, Search, Megaphone, CalendarDays, Layers, Flag } from 'lucide-react'

import { campaignsApi } from '@/api/axios'
import Button from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import CampaignFormModal from './CampaignFormModal'
import { StatusBadge, ProgressBar } from './CampaignBits'
import { STATUS, STATUS_KEYS, formatRange, milestoneCounts, pct, plural } from './campaignUtils'

function CampaignCard({ campaign: c }) {
  const { done, total, ratio } = milestoneCounts(c.milestones)
  return (
    <Link
      to={`/campaigns/${c.id}`}
      className="bg-white rounded-2xl border border-gray-100 shadow-card p-5 flex flex-col gap-3 hover:border-primary-200 transition-colors"
    >
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-semibold text-gray-900 line-clamp-2">{c.name}</p>
        <StatusBadge status={c.status} className="flex-shrink-0" />
      </div>

      {c.description && <p className="text-xs text-gray-500 line-clamp-2">{c.description}</p>}

      <p className="flex items-center gap-1.5 text-xs text-gray-500">
        <CalendarDays size={13} className="text-gray-400" /> {formatRange(c.startDate, c.endDate)}
      </p>

      {c.channels?.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {c.channels.map((ch) => (
            <span key={ch} className="text-xs px-2 py-0.5 rounded-full bg-gray-100 text-gray-500">{ch}</span>
          ))}
        </div>
      )}

      <div className="mt-auto pt-2 border-t border-gray-50 space-y-2">
        <div className="flex items-center justify-between text-xs text-gray-500">
          <span className="flex items-center gap-1"><Flag size={12} /> {total ? `${done}/${total} ${total === 1 ? 'hito' : 'hitos'}` : 'Sin hitos'}</span>
          <span className="flex items-center gap-1"><Layers size={12} /> {plural(c.itemCount ?? 0, 'pieza', 'piezas')}</span>
        </div>
        {total > 0 && <ProgressBar ratio={ratio} label={`Avance de hitos ${pct(ratio)}`} />}
      </div>
    </Link>
  )
}

export default function CampaignList() {
  const navigate = useNavigate()
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [showForm, setShowForm] = useState(false)

  const { data, isLoading, isError } = useQuery({
    queryKey: ['campaigns', search, status],
    queryFn: () => campaignsApi.list({
      search: search || undefined,
      status: status || undefined,
      limit: 100,
    }).then((r) => r.data),
  })

  const campaigns = data?.items ?? []
  const filtering = Boolean(search || status)

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex items-center justify-between mb-6 gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Campañas</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            Planifica objetivos, cronograma y el contenido que se publica en cada campaña
          </p>
        </div>
        <Button variant="primary" icon={<Plus size={16} />} onClick={() => setShowForm(true)}>
          Nueva campaña
        </Button>
      </div>

      <div className="flex gap-3 mb-5 flex-wrap">
        <div className="relative">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
          <input
            className="pl-8 pr-4 py-2 border border-gray-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 w-56"
            placeholder="Buscar campaña…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <select
          className="border border-gray-200 rounded-xl px-3 py-2 text-sm text-gray-600 focus:outline-none focus:ring-2 focus:ring-primary-500"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">Todos los estados</option>
          {STATUS_KEYS.map((k) => <option key={k} value={k}>{STATUS[k].label}</option>)}
        </select>
      </div>

      {isLoading ? (
        <div className="flex justify-center py-16"><Spinner /></div>
      ) : isError ? (
        <div className="py-16 text-center text-sm text-red-500">No se pudieron cargar las campañas.</div>
      ) : campaigns.length === 0 ? (
        <div className="flex flex-col items-center py-20 text-gray-400">
          <Megaphone size={40} className="mb-3 opacity-40" />
          <p className="text-sm">
            {filtering ? 'Ninguna campaña coincide con el filtro.' : 'Aún no hay campañas. Crea la primera.'}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {campaigns.map((c) => <CampaignCard key={c.id} campaign={c} />)}
        </div>
      )}

      {showForm && (
        <CampaignFormModal
          open={showForm}
          onClose={() => setShowForm(false)}
          onSaved={(created) => navigate(`/campaigns/${created.id}`)}
        />
      )}
    </div>
  )
}
