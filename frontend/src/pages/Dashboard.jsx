/**
 * Dashboard — Marketing home: real KPIs from GET /dashboard/summary.
 * Books (+ translations / segment variants), AI content, campaigns with
 * upcoming / overdue milestones, brand-guidelines status and recent activity.
 */
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { formatDistanceToNow } from 'date-fns'
import { es } from 'date-fns/locale'
import clsx from 'clsx'
import {
  BookOpen, Languages, Wand2, Megaphone, CalendarClock, AlertTriangle,
  Sparkles, FileText, Plus, ChevronRight, Briefcase,
} from 'lucide-react'

import { dashboardApi } from '@/api/axios'
import { Card } from '@/components/ui/Card'
import { useAuth } from '@/hooks/useAuth'

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

const QUICK_ACTIONS = [
  { label: 'Nuevo libro',        to: '/books/new',  icon: BookOpen,  color: 'bg-primary-600 hover:bg-primary-700' },
  { label: 'Generar contenido',  to: '/assets',     icon: Wand2,     color: 'bg-teal-600 hover:bg-teal-700' },
  { label: 'Campañas',           to: '/campaigns',  icon: Megaphone, color: 'bg-violet-600 hover:bg-violet-700' },
  { label: 'Lineamientos de marca', to: '/settings', icon: Sparkles, color: 'bg-slate-700 hover:bg-slate-800' },
  { label: 'Nueva propuesta',    to: '/proposals/new', icon: Briefcase, color: 'bg-slate-500 hover:bg-slate-600' },
]

const KIND = {
  book:     { icon: BookOpen,  label: 'Libro',   color: 'text-primary-600 bg-primary-50' },
  asset:    { icon: FileText,  label: 'Contenido', color: 'text-teal-600 bg-teal-50' },
  campaign: { icon: Megaphone, label: 'Campaña', color: 'text-violet-600 bg-violet-50' },
}

function KpiCard({ to, icon: Icon, label, value, sub, color, bg, loading }) {
  return (
    <Link to={to} className="block">
      <Card className="h-full hover:shadow-md transition-shadow">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-xs font-medium text-slate-500 uppercase tracking-wide">{label}</p>
            {loading
              ? <div className="h-8 w-16 mt-1 rounded bg-slate-100 animate-pulse" />
              : <p className="text-2xl font-bold text-slate-900 mt-1">{value}</p>}
            {!loading && sub && <p className="text-xs text-slate-500 mt-1 line-clamp-2">{sub}</p>}
          </div>
          <div className={`p-3 rounded-xl ${bg}`}><Icon size={22} className={color} /></div>
        </div>
      </Card>
    </Link>
  )
}

function MilestoneRow({ m, overdue }) {
  const when = overdue
    ? `Atrasado ${plural(Math.abs(m.daysLeft), 'día', 'días')}`
    : m.daysLeft === 0 ? 'Hoy' : m.daysLeft === 1 ? 'Mañana' : `En ${m.daysLeft} días`
  return (
    <li>
      <Link to={`/campaigns/${m.campaignId}`}
        className="flex items-center justify-between gap-3 py-2 px-2 -mx-2 rounded-lg hover:bg-slate-50">
        <div className="min-w-0">
          <p className="text-sm text-slate-800 truncate">{m.milestone}</p>
          <p className="text-xs text-slate-400 truncate">{m.campaign}</p>
        </div>
        <span className={clsx('text-xs font-medium px-2 py-0.5 rounded-full flex-shrink-0',
          overdue ? 'bg-red-100 text-red-700' : m.daysLeft <= 2 ? 'bg-amber-100 text-amber-700' : 'bg-slate-100 text-slate-600')}>
          {when}
        </span>
      </Link>
    </li>
  )
}

export default function Dashboard() {
  const { user } = useAuth()
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => dashboardApi.summary().then((r) => r.data),
    staleTime: 30_000,
  })

  const books = data?.books
  const content = data?.content
  const camps = data?.campaigns
  const versions = (books?.translatedChapters ?? 0) + (books?.segmentVariants ?? 0)
  const milestonePct = camps?.milestonesTotal ? Math.round((camps.milestonesDone / camps.milestonesTotal) * 100) : null
  const maxType = Math.max(1, ...(content?.byType ?? []).map((t) => t.count))

  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">
            Bienvenido, {user?.name?.split(' ')[0] || 'usuario'} 👋
          </h1>
          <p className="text-slate-500 text-sm mt-1">Resumen de tu actividad en NoonDalton AI Marketing Suite</p>
        </div>
        {data?.brand && (
          <Link to="/settings" className={clsx('inline-flex items-center gap-1.5 text-xs font-medium px-3 py-1.5 rounded-full',
            data.brand.active ? 'bg-green-100 text-green-700' : 'bg-slate-100 text-slate-500')}>
            <Sparkles size={13} />
            {data.brand.active
              ? `Lineamientos de marca activos${data.brand.forbiddenCount ? ` · ${plural(data.brand.forbiddenCount, 'palabra prohibida', 'palabras prohibidas')}` : ''}`
              : 'Lineamientos de marca sin configurar'}
          </Link>
        )}
      </div>

      {isError && (
        <Card className="border-red-100 bg-red-50">
          <p className="text-sm text-red-700">
            No se pudo cargar el resumen. <button type="button" className="underline" onClick={() => refetch()}>Reintentar</button>
          </p>
        </Card>
      )}

      {/* KPIs */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <KpiCard to="/books" icon={BookOpen} label="Libros" loading={isLoading}
          value={books?.total ?? 0} color="text-primary-600" bg="bg-primary-50"
          sub={books && plural(books.chapters, 'capítulo', 'capítulos')} />
        <KpiCard to="/books" icon={Languages} label="Versiones" loading={isLoading}
          value={versions} color="text-sky-600" bg="bg-sky-50"
          sub={books && [
            books.translatedChapters ? `${plural(books.translatedChapters, 'traducción', 'traducciones')}${books.languages?.length ? ` (${books.languages.join(', ')})` : ''}` : null,
            books.segmentVariants ? plural(books.segmentVariants, 'variante por segmento', 'variantes por segmento') : null,
          ].filter(Boolean).join(' · ') || 'Sin traducciones ni variantes'} />
        <KpiCard to="/assets" icon={Wand2} label="Contenido IA" loading={isLoading}
          value={content?.total ?? 0} color="text-teal-600" bg="bg-teal-50"
          sub={content && [`${content.ready} listos`, content.inProgress ? `${content.inProgress} generando` : null,
            content.failed ? `${content.failed} con error` : null].filter(Boolean).join(' · ')} />
        <KpiCard to="/campaigns" icon={Megaphone} label="Campañas activas" loading={isLoading}
          value={camps ? `${camps.active}/${camps.total}` : 0} color="text-violet-600" bg="bg-violet-50"
          sub={camps && (milestonePct !== null ? `${milestonePct}% de hitos cumplidos · ${plural(camps.items, 'pieza', 'piezas')}` : plural(camps.items, 'pieza', 'piezas'))} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Milestones */}
        <Card className="lg:col-span-2">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-slate-700 flex items-center gap-2">
              <CalendarClock size={16} className="text-violet-500" /> Próximos hitos de campañas
            </h2>
            <Link to="/campaigns" className="text-xs text-primary-600 hover:underline flex items-center">Ver campañas <ChevronRight size={12} /></Link>
          </div>
          {isLoading ? (
            <div className="space-y-2">{[0, 1, 2].map((i) => <div key={i} className="h-10 rounded bg-slate-100 animate-pulse" />)}</div>
          ) : (camps?.overdueMilestones?.length || camps?.upcomingMilestones?.length) ? (
            <ul className="divide-y divide-slate-50">
              {camps.overdueMilestones.map((m, i) => <MilestoneRow key={`o${i}`} m={m} overdue />)}
              {camps.upcomingMilestones.map((m, i) => <MilestoneRow key={`u${i}`} m={m} />)}
            </ul>
          ) : (
            <p className="text-sm text-slate-400 py-6 text-center">
              {camps?.total ? 'No hay hitos pendientes en los próximos 14 días.' : 'Aún no tienes campañas.'}
            </p>
          )}
          {camps?.overdueMilestones?.length > 0 && (
            <p className="mt-2 text-xs text-red-600 flex items-center gap-1">
              <AlertTriangle size={12} /> {plural(camps.overdueMilestones.length, 'hito atrasado', 'hitos atrasados')}
            </p>
          )}
        </Card>

        {/* Content by type */}
        <Card>
          <h2 className="text-sm font-semibold text-slate-700 mb-3 flex items-center gap-2">
            <Wand2 size={16} className="text-teal-500" /> Contenido por tipo
          </h2>
          {isLoading ? (
            <div className="space-y-2">{[0, 1, 2].map((i) => <div key={i} className="h-5 rounded bg-slate-100 animate-pulse" />)}</div>
          ) : content?.byType?.length ? (
            <ul className="space-y-2.5">
              {content.byType.map((t) => (
                <li key={t.type}>
                  <div className="flex justify-between text-xs text-slate-600 mb-1">
                    <span>{t.label}</span><span className="font-medium">{t.count}</span>
                  </div>
                  <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                    <div className="h-full rounded-full bg-teal-500" style={{ width: `${(t.count / maxType) * 100}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-400 py-6 text-center">Aún no has generado contenido.</p>
          )}
        </Card>
      </div>

      {/* Quick actions */}
      <Card>
        <h2 className="text-sm font-semibold text-slate-700 mb-4">Acciones rápidas</h2>
        <div className="flex flex-wrap gap-3">
          {QUICK_ACTIONS.map(({ label, to, icon: Icon, color }) => (
            <Link key={to} to={to}
              className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-white transition-colors ${color}`}>
              {to.endsWith('/new') ? <Plus size={15} /> : <Icon size={15} />} {label}
            </Link>
          ))}
        </div>
      </Card>

      {/* Recent activity */}
      <Card>
        <h2 className="text-sm font-semibold text-slate-700 mb-3">Actividad reciente</h2>
        {isLoading ? (
          <div className="space-y-2">{[0, 1, 2, 3].map((i) => <div key={i} className="h-10 rounded bg-slate-100 animate-pulse" />)}</div>
        ) : data?.recentActivity?.length ? (
          <ul className="divide-y divide-slate-50">
            {data.recentActivity.map((e, i) => {
              const k = KIND[e.kind] ?? KIND.asset
              const Icon = k.icon
              return (
                <li key={i}>
                  <Link to={e.link} className="flex items-center gap-3 py-2.5 px-2 -mx-2 rounded-lg hover:bg-slate-50">
                    <span className={`w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0 ${k.color}`}><Icon size={15} /></span>
                    <div className="min-w-0 flex-1">
                      <p className="text-sm text-slate-800 truncate">{e.title}</p>
                      <p className="text-xs text-slate-400">{e.label || k.label}</p>
                    </div>
                    {e.at && (
                      <span className="text-xs text-slate-400 flex-shrink-0">
                        {formatDistanceToNow(new Date(e.at), { addSuffix: true, locale: es })}
                      </span>
                    )}
                  </Link>
                </li>
              )
            })}
          </ul>
        ) : (
          <p className="text-slate-400 text-sm text-center py-8">
            Aquí aparecerán tus libros, contenido y campañas a medida que los crees.
          </p>
        )}
      </Card>
    </div>
  )
}
