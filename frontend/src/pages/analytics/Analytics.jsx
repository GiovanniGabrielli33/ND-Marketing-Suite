/**
 * Analytics — RF-MKT-11: performance of the published content.
 *   - period (presets or custom dates), channel and campaign filters
 *   - KPIs vs the previous period of the same length
 *   - trend (daily up to a month, weekly beyond), breakdown by channel, top 5
 *   - CSV import (template or the export of each network)
 */
import { useMemo, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import {
  Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { ArrowDownRight, ArrowUpRight, Download, Eye, Heart, MousePointerClick, Target, Upload } from 'lucide-react'

import { analyticsApi, campaignsApi } from '@/api/axios'
import Button from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { ChannelIcon, inputCls } from '@/pages/publications/PublicationBits'
import { CHANNELS, CHANNEL_KEYS, formatDateTime } from '@/pages/publications/publicationUtils'
import ImportMetricsModal, { downloadTemplate } from './ImportMetricsModal'
import {
  BROWSER_TZ, PRESETS, change, fmtCompact, fmtInt, fmtRate, periodLabel, rangeFor,
} from './analyticsUtils'

function Delta({ value }) {
  if (value === null || value === undefined) return <span className="text-xs text-gray-400">sin período anterior</span>
  const up = value >= 0
  const Icon = up ? ArrowUpRight : ArrowDownRight
  return (
    <span className={clsx('inline-flex items-center gap-0.5 text-xs font-medium', up ? 'text-green-600' : 'text-red-600')}>
      <Icon size={13} /> {fmtRate(Math.abs(value))} vs anterior
    </span>
  )
}

function Kpi({ icon: Icon, label, value, rateLabel, rate, delta, color }) {
  return (
    <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-4 space-y-2">
      <div className="flex items-center gap-2">
        <span className={clsx('w-9 h-9 rounded-xl flex items-center justify-center', color)}><Icon size={18} /></span>
        <p className="text-sm text-gray-500">{label}</p>
      </div>
      <p className="text-2xl font-bold text-gray-900 tabular-nums">{fmtInt(value)}</p>
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <Delta value={delta} />
        {rateLabel && <span className="text-xs text-gray-500">{rateLabel}: <b className="text-gray-700">{fmtRate(rate)}</b></span>}
      </div>
    </div>
  )
}

const Panel = ({ title, children, className }) => (
  <section className={clsx('bg-white rounded-2xl border border-gray-100 shadow-card p-5', className)}>
    <h2 className="text-sm font-semibold text-gray-700 mb-4">{title}</h2>
    {children}
  </section>
)

export default function Analytics() {
  const location = useLocation()
  const [preset, setPreset] = useState(location.state?.campaignId ? 365 : 30)
  const [custom, setCustom] = useState(() => rangeFor(30))
  const [channel, setChannel] = useState('')
  const [campaignId, setCampaignId] = useState(location.state?.campaignId || '')
  const [importing, setImporting] = useState(false)

  const range = preset ? rangeFor(preset) : custom
  const params = {
    ...range, tz: BROWSER_TZ, channel: channel || undefined, campaignId: campaignId || undefined,
  }

  const { data, isLoading, isError, isFetching } = useQuery({
    queryKey: ['analytics-summary', params],
    queryFn: () => analyticsApi.summary(params).then((r) => r.data),
    placeholderData: (prev) => prev,
  })

  const { data: campaigns } = useQuery({
    queryKey: ['campaigns', 'analytics-filter'],
    queryFn: () => campaignsApi.list({ limit: 100 }).then((r) => r.data?.items || []),
  })

  const trend = useMemo(() => (data?.trend || []).map((t) => ({ ...t, label: periodLabel(t.period, data.granularity) })), [data])
  const byChannel = useMemo(() => (data?.byChannel || []).map((c) => ({ ...c, name: CHANNELS[c.channel]?.label || c.channel })), [data])

  const k = data?.kpis
  const p = data?.previous

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Analítica de contenido</h1>
          <p className="text-sm text-gray-500 mt-1">Alcance, interacción y leads de lo que publicaste.</p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" size="sm" icon={<Download size={14} />} onClick={downloadTemplate}>Plantilla CSV</Button>
          <Button variant="primary" size="sm" icon={<Upload size={14} />} onClick={() => setImporting(true)}>Importar métricas</Button>
        </div>
      </div>

      {/* Filters */}
      <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-4 flex flex-wrap items-end gap-3">
        <div className="flex rounded-lg border border-gray-200 overflow-hidden" role="group" aria-label="Período">
          {PRESETS.map((pr) => (
            <button key={pr.days} type="button" onClick={() => setPreset(pr.days)}
              className={clsx('px-3 py-1.5 text-xs font-medium', preset === pr.days ? 'bg-primary-600 text-white' : 'text-gray-600 hover:bg-gray-50')}>
              {pr.label}
            </button>
          ))}
          <button type="button" onClick={() => { setCustom(range); setPreset(null) }}
            className={clsx('px-3 py-1.5 text-xs font-medium', !preset ? 'bg-primary-600 text-white' : 'text-gray-600 hover:bg-gray-50')}>
            Fechas
          </button>
        </div>
        {!preset && (
          <div className="flex items-center gap-2">
            <input type="date" className={clsx(inputCls, '!w-auto !py-1.5 text-xs')} value={custom.dateFrom} max={custom.dateTo}
              onChange={(e) => e.target.value && setCustom({ ...custom, dateFrom: e.target.value })} aria-label="Desde" />
            <span className="text-xs text-gray-400">a</span>
            <input type="date" className={clsx(inputCls, '!w-auto !py-1.5 text-xs')} value={custom.dateTo} min={custom.dateFrom}
              onChange={(e) => e.target.value && setCustom({ ...custom, dateTo: e.target.value })} aria-label="Hasta" />
          </div>
        )}
        <select className={clsx(inputCls, '!w-auto !py-1.5 text-xs')} value={channel} onChange={(e) => setChannel(e.target.value)} aria-label="Canal">
          <option value="">Todos los canales</option>
          {CHANNEL_KEYS.map((c) => <option key={c} value={c}>{CHANNELS[c].label}</option>)}
        </select>
        <select className={clsx(inputCls, '!w-auto !py-1.5 text-xs max-w-[14rem]')} value={campaignId} onChange={(e) => setCampaignId(e.target.value)} aria-label="Campaña">
          <option value="">Todas las campañas</option>
          {(campaigns || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        {isFetching && !isLoading && <Spinner size={16} />}
      </div>

      {isLoading ? <div className="flex justify-center py-24"><Spinner /></div> : isError || !data ? (
        <p className="text-center text-sm text-gray-400 py-16">No se pudo cargar la analítica. Revisa el período elegido.</p>
      ) : (
        <>
          {data.published > 0 && data.withMetrics < data.published && (
            <div className="rounded-xl bg-amber-50 border border-amber-100 px-4 py-2.5 text-sm text-amber-800 flex flex-wrap items-center justify-between gap-2">
              <span>{data.withMetrics} de {data.published} publicaciones del período tienen métricas. Las demás cuentan como 0.</span>
              <button type="button" className="text-xs font-medium underline" onClick={() => setImporting(true)}>Importar las que faltan</button>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
            <Kpi icon={Eye} label="Impresiones" value={k.impressions} delta={change(k.impressions, p.impressions)} color="bg-sky-50 text-sky-600" />
            <Kpi icon={Heart} label="Interacciones" value={k.interactions} rateLabel="Tasa" rate={k.engagementRate}
              delta={change(k.interactions, p.interactions)} color="bg-pink-50 text-pink-600" />
            <Kpi icon={MousePointerClick} label="Clics" value={k.clicks} rateLabel="CTR" rate={k.ctr}
              delta={change(k.clicks, p.clicks)} color="bg-teal-50 text-teal-600" />
            <Kpi icon={Target} label="Leads" value={k.leads} rateLabel="Conversión" rate={k.leadRate}
              delta={change(k.leads, p.leads)} color="bg-violet-50 text-violet-600" />
          </div>

          {data.published === 0 ? (
            <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-10 text-center space-y-2">
              <p className="text-sm text-gray-600">No hay publicaciones publicadas en este período{channel || campaignId ? ' con estos filtros' : ''}.</p>
              <Link to="/publications" className="text-sm text-primary-600 hover:underline">Ir a publicaciones</Link>
            </div>
          ) : (
            <>
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
                <Panel title={`Tendencia ${data.granularity === 'week' ? 'semanal' : 'diaria'} (por fecha de publicación)`} className="lg:col-span-2">
                  <ResponsiveContainer width="100%" height={260}>
                    <ComposedChart data={trend} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                      <XAxis dataKey="label" tick={{ fontSize: 11 }} interval="preserveStartEnd" minTickGap={16} />
                      <YAxis yAxisId="l" tick={{ fontSize: 11 }} tickFormatter={fmtCompact} width={48} />
                      <YAxis yAxisId="r" orientation="right" tick={{ fontSize: 11 }} tickFormatter={fmtCompact} width={40} />
                      <Tooltip formatter={(v) => fmtInt(v)} />
                      <Legend wrapperStyle={{ fontSize: 12 }} />
                      <Bar yAxisId="l" dataKey="impressions" name="Impresiones" fill="#bae6fd" radius={[4, 4, 0, 0]} maxBarSize={28} />
                      <Line yAxisId="r" type="linear" dataKey="interactions" name="Interacciones" stroke="#db2777" strokeWidth={2} dot={{ r: 2 }} />
                      <Line yAxisId="r" type="linear" dataKey="leads" name="Leads" stroke="#7c3aed" strokeWidth={2} dot={{ r: 2 }} />
                    </ComposedChart>
                  </ResponsiveContainer>
                </Panel>

                <Panel title="Por canal">
                  <ResponsiveContainer width="100%" height={260}>
                    <BarChart data={byChannel} layout="vertical" margin={{ top: 0, right: 10, left: 0, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" horizontal={false} />
                      <XAxis type="number" tick={{ fontSize: 11 }} tickFormatter={fmtCompact} />
                      <YAxis type="category" dataKey="name" tick={{ fontSize: 11 }} width={78} />
                      <Tooltip formatter={(v) => fmtInt(v)} />
                      <Legend wrapperStyle={{ fontSize: 12 }} />
                      <Bar dataKey="interactions" name="Interacciones" fill="#db2777" radius={[0, 4, 4, 0]} />
                      <Bar dataKey="clicks" name="Clics" fill="#0d9488" radius={[0, 4, 4, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </Panel>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
                <Panel title="Comparación por canal" className="lg:col-span-1">
                  <table className="w-full text-sm">
                    <thead><tr className="text-xs text-gray-500"><th className="text-left font-medium pb-2">Canal</th><th className="text-right font-medium pb-2">Piezas</th><th className="text-right font-medium pb-2">Interacción</th><th className="text-right font-medium pb-2">CTR</th></tr></thead>
                    <tbody className="divide-y divide-gray-50">
                      {byChannel.map((c) => (
                        <tr key={c.channel}>
                          <td className="py-1.5"><span className="inline-flex items-center gap-2"><ChannelIcon channel={c.channel} size={13} /> {c.name}</span></td>
                          <td className="py-1.5 text-right tabular-nums">{c.publications}</td>
                          <td className="py-1.5 text-right tabular-nums">{fmtRate(c.engagementRate)}</td>
                          <td className="py-1.5 text-right tabular-nums">{fmtRate(c.ctr)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Panel>

                <Panel title="Publicaciones con mejor desempeño" className="lg:col-span-2">
                  {data.top.length === 0 ? (
                    <p className="text-sm text-gray-400">Todavía no hay métricas registradas en este período.</p>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm min-w-[560px]">
                        <thead><tr className="text-xs text-gray-500">
                          <th className="text-left font-medium pb-2">Publicación</th>
                          <th className="text-right font-medium pb-2">Impresiones</th>
                          <th className="text-right font-medium pb-2">Interacciones</th>
                          <th className="text-right font-medium pb-2">Tasa</th>
                          <th className="text-right font-medium pb-2">Clics</th>
                          <th className="text-right font-medium pb-2">Leads</th>
                        </tr></thead>
                        <tbody className="divide-y divide-gray-50">
                          {data.top.map((t) => (
                            <tr key={t.publicationId}>
                              <td className="py-2 pr-2">
                                <Link to={`/publications/${t.publicationId}`} className="flex items-center gap-2 hover:text-primary-600 min-w-0">
                                  <ChannelIcon channel={t.channel} size={13} />
                                  <span className="min-w-0">
                                    <span className="block truncate max-w-[24rem]">{t.title || 'Sin título'}</span>
                                    <span className="block text-xs text-gray-400">{formatDateTime(t.publishedAt, 'd MMM yyyy')}</span>
                                  </span>
                                </Link>
                              </td>
                              <td className="py-2 text-right tabular-nums">{fmtInt(t.impressions)}</td>
                              <td className="py-2 text-right tabular-nums">{fmtInt(t.interactions)}</td>
                              <td className="py-2 text-right tabular-nums">{fmtRate(t.engagementRate)}</td>
                              <td className="py-2 text-right tabular-nums">{fmtInt(t.clicks)}</td>
                              <td className="py-2 text-right tabular-nums">{fmtInt(t.leads)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </Panel>
              </div>
            </>
          )}
          <p className="text-xs text-gray-400">
            Interacciones = reacciones + comentarios + compartidos + clics. Tasa de interacción = interacciones ÷ impresiones.
            CTR = clics ÷ impresiones. Conversión = leads ÷ clics. Se usa el último valor registrado de cada publicación.
          </p>
        </>
      )}

      <ImportMetricsModal open={importing} onClose={() => setImporting(false)} />
    </div>
  )
}
