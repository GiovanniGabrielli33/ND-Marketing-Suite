/**
 * Analytics — RF-MKT-11: performance of the published content.
 *
 *   alcance      → impresiones, alcance
 *   interacción  → clics, me gusta, comentarios, compartidos (+ tasas)
 *   leads        → leads generados
 *
 * Filters by publish date, channel and campaign; shows totals, a timeline,
 * totals by channel and by campaign, a ranking of publications and the
 * published pieces that still have no figures.
 */
import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  BarChart, Bar, LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts'
import { Eye, Target, User, Users, MessageSquare, Upload, AlertCircle, ExternalLink } from 'lucide-react'

import { analyticsApi, campaignsApi } from '@/api/axios'
import Button from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { ChannelIcon, inputCls } from '@/pages/publications/PublicationBits'
import { CHANNELS, CHANNEL_KEYS, formatDateTime } from '@/pages/publications/publicationUtils'
import ImportMetricsModal from './ImportMetricsModal'
import {
  GROUP_BY, RANGES, SERIES, SORTS, fmtCompact, fmtInt, fmtPct, rangeDates,
} from './analyticsUtils'

// ── Pieces ────────────────────────────────────────────────────────────────────
function Kpi({ icon: Icon, label, value, sub, color }) {
  return (
    <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-4 flex items-start gap-3">
      <div className={clsx('w-10 h-10 rounded-xl flex items-center justify-center flex-shrink-0', color)}>
        <Icon size={18} />
      </div>
      <div className="min-w-0">
        <p className="text-xs text-gray-500">{label}</p>
        <p className="text-xl font-bold text-gray-900 tabular-nums">{value}</p>
        {sub && <p className="text-[11px] text-gray-400 mt-0.5">{sub}</p>}
      </div>
    </div>
  )
}

function Section({ title, actions, children, className }) {
  return (
    <section className={clsx('bg-white rounded-2xl border border-gray-100 shadow-card p-5', className)}>
      <div className="flex items-center justify-between gap-2 mb-4 flex-wrap">
        <h2 className="text-sm font-semibold text-gray-700">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  )
}

function Segmented({ options, value, onChange, label }) {
  return (
    <div className="flex rounded-lg border border-gray-200 overflow-hidden text-xs" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value ?? o.key} type="button" onClick={() => onChange(o.value ?? o.key)}
          className={clsx('px-2.5 py-1', (o.value ?? o.key) === value ? 'bg-gray-100 text-gray-800 font-medium' : 'text-gray-500 hover:bg-gray-50')}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

/** Table shared by "por canal" and "por campaña". */
function GroupTable({ rows, renderName }) {
  if (!rows.length) return <p className="text-sm text-gray-400">Sin datos en este período.</p>
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-xs text-gray-500">
          <tr className="text-right">
            <th className="text-left font-medium py-1.5">Nombre</th>
            <th className="font-medium">Publ.</th>
            <th className="font-medium">Impresiones</th>
            <th className="font-medium">Interacciones</th>
            <th className="font-medium">Tasa</th>
            <th className="font-medium">Leads</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} className="border-t border-gray-100 text-right tabular-nums text-gray-700">
              <td className="text-left py-2">{renderName(r)}</td>
              <td title={`${r.measured} con métricas`}>{r.measured}/{r.publications}</td>
              <td>{fmtInt(r.impressions)}</td>
              <td>{fmtInt(r.interactions)}</td>
              <td>{fmtPct(r.engagementRate)}</td>
              <td className="font-medium">{fmtInt(r.leads)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const tooltipStyle = { fontSize: 12, borderRadius: 8, border: '1px solid #e5e7eb' }

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Analytics() {
  // ?campaign=<id> (link from a campaign's objectives) opens the page filtered.
  const [searchParams] = useSearchParams()
  const fromCampaign = searchParams.get('campaign') || ''
  const [range, setRange] = useState(fromCampaign ? 'all' : '90')
  const [custom, setCustom] = useState({ from: '', to: '' })
  const [channel, setChannel] = useState('')
  const [campaignId, setCampaignId] = useState(fromCampaign)
  const [groupBy, setGroupBy] = useState('week')
  const [sort, setSort] = useState('interactions')
  const [series, setSeries] = useState('impressions')
  const [importing, setImporting] = useState(false)

  const params = useMemo(() => ({
    ...rangeDates(range, custom),
    channel: channel || undefined,
    campaignId: campaignId || undefined,
    groupBy, sort, limit: 10,
  }), [range, custom, channel, campaignId, groupBy, sort])

  const { data, isLoading, isError, isFetching } = useQuery({
    queryKey: ['analytics-overview', params],
    queryFn: () => analyticsApi.overview(params).then((r) => r.data),
    placeholderData: (prev) => prev,
  })

  const { data: campaigns } = useQuery({
    queryKey: ['campaigns', 'analytics-filter'],
    queryFn: () => campaignsApi.list({ limit: 100 }).then((r) => r.data.items),
  })

  const t = data?.totals
  const activeSeries = SERIES.find((s) => s.key === series) || SERIES[0]
  const channelChart = (data?.byChannel || []).map((g) => ({ ...g, name: g.label }))

  return (
    <div className="p-6 max-w-6xl mx-auto space-y-5">
      {/* Header */}
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Analítica de contenido</h1>
          <p className="text-sm text-gray-500 mt-0.5">Alcance, interacción y leads de lo que ya se publicó.</p>
        </div>
        <Button variant="secondary" icon={<Upload size={15} />} onClick={() => setImporting(true)}>
          Importar CSV
        </Button>
      </div>

      {/* Filters */}
      <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-3 flex flex-wrap items-end gap-3">
        <label className="text-xs text-gray-500">
          Período
          <select className={clsx(inputCls, 'mt-1 w-44')} value={range} onChange={(e) => setRange(e.target.value)}>
            {RANGES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </select>
        </label>
        {range === 'custom' && (
          <>
            <label className="text-xs text-gray-500">
              Desde
              <input type="date" className={clsx(inputCls, 'mt-1 w-40')} value={custom.from}
                onChange={(e) => setCustom((c) => ({ ...c, from: e.target.value }))} />
            </label>
            <label className="text-xs text-gray-500">
              Hasta
              <input type="date" className={clsx(inputCls, 'mt-1 w-40')} value={custom.to} min={custom.from || undefined}
                onChange={(e) => setCustom((c) => ({ ...c, to: e.target.value }))} />
            </label>
          </>
        )}
        <label className="text-xs text-gray-500">
          Canal
          <select className={clsx(inputCls, 'mt-1 w-40')} value={channel} onChange={(e) => setChannel(e.target.value)}>
            <option value="">Todos</option>
            {CHANNEL_KEYS.map((k) => <option key={k} value={k}>{CHANNELS[k].label}</option>)}
          </select>
        </label>
        <label className="text-xs text-gray-500">
          Campaña
          <select className={clsx(inputCls, 'mt-1 w-52')} value={campaignId} onChange={(e) => setCampaignId(e.target.value)}>
            <option value="">Todas</option>
            {(campaigns || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
        {isFetching && !isLoading && <Spinner />}
      </div>

      {isLoading && <div className="flex justify-center py-20"><Spinner /></div>}
      {isError && !data && (
        <div className="rounded-xl bg-red-50 text-red-700 text-sm px-4 py-3">No se pudo cargar la analítica.</div>
      )}

      {data && (
        <>
          {t.publications === 0 ? (
            <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-10 text-center text-sm text-gray-500">
              No hay publicaciones publicadas en este período.{' '}
              <Link to="/publications" className="text-primary-600 hover:underline">Ir a Publicaciones</Link>
            </div>
          ) : (
            <>
              {/* KPIs: alcance / interacción / leads */}
              <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
                <Kpi icon={Eye} label="Impresiones" value={fmtInt(t.impressions)} color="bg-indigo-50 text-indigo-600"
                  sub={`${t.measured} de ${t.publications} publicaciones con métricas`} />
                <Kpi icon={Users} label="Alcance" value={fmtInt(t.reach)} color="bg-sky-50 text-sky-600" sub="personas únicas (suma)" />
                <Kpi icon={MessageSquare} label="Interacciones" value={fmtInt(t.interactions)} color="bg-teal-50 text-teal-600"
                  sub={`Tasa ${fmtPct(t.engagementRate)}`} />
                <Kpi icon={Target} label="Clics" value={fmtInt(t.clicks)} color="bg-amber-50 text-amber-600"
                  sub={`CTR ${fmtPct(t.clickThroughRate)}`} />
                <Kpi icon={User} label="Leads" value={fmtInt(t.leads)} color="bg-rose-50 text-rose-600"
                  sub={`${fmtPct(t.leadRate)} de los clics`} />
              </div>
              <p className="text-[11px] text-gray-400 -mt-2">
                Interacciones = clics + me gusta + comentarios + compartidos. Tasa = interacciones / impresiones.
                Se usa la última medición de cada publicación.
              </p>

              {/* Timeline */}
              <Section
                title="Evolución por fecha de publicación"
                actions={(
                  <div className="flex gap-2 flex-wrap">
                    <Segmented label="Serie" options={SERIES} value={series} onChange={setSeries} />
                    <Segmented label="Agrupar por" options={GROUP_BY} value={groupBy} onChange={setGroupBy} />
                  </div>
                )}
              >
                {data.timeline.length === 0 ? (
                  <p className="text-sm text-gray-400">Sin datos.</p>
                ) : (
                  <ResponsiveContainer width="100%" height={240}>
                    <LineChart data={data.timeline} margin={{ top: 5, right: 10, bottom: 0, left: -10 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                      <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#94a3b8' }} />
                      <YAxis tick={{ fontSize: 11, fill: '#94a3b8' }} tickFormatter={fmtCompact} allowDecimals={false} />
                      <Tooltip contentStyle={tooltipStyle} formatter={(v) => [fmtInt(v), activeSeries.label]} />
                      <Line type="monotone" dataKey={activeSeries.key} stroke={activeSeries.color} strokeWidth={2} dot={{ r: 3 }} />
                    </LineChart>
                  </ResponsiveContainer>
                )}
              </Section>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                <Section title="Por canal">
                  {channelChart.length > 0 && (
                    <ResponsiveContainer width="100%" height={180}>
                      <BarChart data={channelChart} margin={{ top: 5, right: 10, bottom: 0, left: -10 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
                        <XAxis dataKey="name" tick={{ fontSize: 11, fill: '#94a3b8' }} />
                        <YAxis tick={{ fontSize: 11, fill: '#94a3b8' }} tickFormatter={fmtCompact} />
                        <Tooltip contentStyle={tooltipStyle} formatter={(v, n) => [fmtInt(v), n]} />
                        <Bar dataKey="interactions" name="Interacciones" fill="#0d9488" radius={[4, 4, 0, 0]} />
                        <Bar dataKey="leads" name="Leads" fill="#e11d48" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  )}
                  <GroupTable rows={data.byChannel} renderName={(r) => (
                    <span className="inline-flex items-center gap-2"><ChannelIcon channel={r.key} size={12} /> {r.label}</span>
                  )} />
                </Section>

                <Section title="Por campaña">
                  <GroupTable rows={data.byCampaign} renderName={(r) => (
                    <Link to={`/campaigns/${r.key}`} className="text-primary-600 hover:underline">{r.label}</Link>
                  )} />
                  {data.byCampaign.length > 0 && (
                    <p className="text-[11px] text-gray-400 mt-3">
                      Los objetivos de campaña con métrica de leads, impresiones, alcance, clics o interacciones
                      toman su valor actual de aquí.
                    </p>
                  )}
                </Section>
              </div>

              {/* Ranking */}
              <Section
                title="Publicaciones con mejor desempeño"
                actions={<Segmented label="Ordenar por" options={SORTS} value={sort} onChange={setSort} />}
              >
                {data.topPublications.length === 0 ? (
                  <p className="text-sm text-gray-400">Todavía no hay métricas registradas en este período.</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead className="text-xs text-gray-500">
                        <tr className="text-right">
                          <th className="text-left font-medium py-1.5">Publicación</th>
                          <th className="font-medium">Impresiones</th>
                          <th className="font-medium">Interacciones</th>
                          <th className="font-medium">Tasa</th>
                          <th className="font-medium">Clics</th>
                          <th className="font-medium">Leads</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.topPublications.map((p) => (
                          <tr key={p.id} className="border-t border-gray-100 text-right tabular-nums text-gray-700">
                            <td className="text-left py-2">
                              <div className="flex items-center gap-2 min-w-0">
                                <ChannelIcon channel={p.channel} size={12} />
                                <div className="min-w-0">
                                  <Link to={`/publications/${p.id}`} className="block truncate max-w-xs text-gray-800 hover:text-primary-600">
                                    {p.title}
                                  </Link>
                                  <span className="text-[11px] text-gray-400">{formatDateTime(p.publishedAt, 'd MMM yyyy')}</span>
                                </div>
                                {p.externalUrl && (
                                  <a href={p.externalUrl} target="_blank" rel="noreferrer" aria-label="Ver publicación"
                                    className="text-gray-300 hover:text-gray-500"><ExternalLink size={12} /></a>
                                )}
                              </div>
                            </td>
                            <td>{fmtInt(p.impressions)}</td>
                            <td>{fmtInt(p.interactions)}</td>
                            <td>{fmtPct(p.engagementRate)}</td>
                            <td>{fmtInt(p.clicks)}</td>
                            <td className="font-medium">{fmtInt(p.leads)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Section>

              {data.unmeasured.length > 0 && (
                <Section title="Publicadas sin métricas">
                  <p className="text-xs text-gray-500 mb-3 flex items-center gap-1.5">
                    <AlertCircle size={13} className="text-amber-500" />
                    Registra sus cifras para que cuenten en los totales.
                  </p>
                  <ul className="divide-y divide-gray-100">
                    {data.unmeasured.map((p) => (
                      <li key={p.id} className="py-2 flex items-center justify-between gap-3 text-sm">
                        <span className="flex items-center gap-2 min-w-0">
                          <ChannelIcon channel={p.channel} size={12} />
                          <span className="truncate text-gray-700">{p.title}</span>
                          <span className="text-[11px] text-gray-400 flex-shrink-0">{formatDateTime(p.publishedAt, 'd MMM')}</span>
                        </span>
                        <Link to={`/publications/${p.id}`} className="text-xs text-primary-600 hover:underline flex-shrink-0">
                          Registrar
                        </Link>
                      </li>
                    ))}
                  </ul>
                </Section>
              )}
            </>
          )}
        </>
      )}

      <ImportMetricsModal open={importing} onClose={() => setImporting(false)} />
    </div>
  )
}
