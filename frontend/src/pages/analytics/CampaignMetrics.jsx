/**
 * CampaignMetrics — RF-MKT-11 summary inside a campaign (RF-MKT-12): totals of
 * the campaign's published pieces over the last 12 months, with a link to the
 * full analytics filtered by it.
 */
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { BarChart3 } from 'lucide-react'

import { analyticsApi } from '@/api/axios'
import { Spinner } from '@/components/ui/Spinner'
import { BROWSER_TZ, fmtInt, fmtRate, rangeFor } from './analyticsUtils'

export default function CampaignMetrics({ campaignId }) {
  const params = { ...rangeFor(366), campaignId, tz: BROWSER_TZ }
  const { data, isLoading } = useQuery({
    queryKey: ['analytics-summary', params],
    queryFn: () => analyticsApi.summary(params).then((r) => r.data),
  })

  const k = data?.kpis
  const items = k ? [
    ['Impresiones', fmtInt(k.impressions)], ['Interacciones', fmtInt(k.interactions)],
    ['Tasa de interacción', fmtRate(k.engagementRate)], ['Clics', fmtInt(k.clicks)],
    ['CTR', fmtRate(k.ctr)], ['Leads', fmtInt(k.leads)],
  ] : []

  return (
    <section className="bg-white rounded-2xl border border-gray-100 shadow-card p-5">
      <div className="flex items-center justify-between gap-2 mb-4">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-800"><BarChart3 size={15} className="text-gray-400" /> Desempeño</h2>
        <Link to="/analytics" state={{ campaignId }} className="text-xs text-primary-600 hover:underline">Ver analítica</Link>
      </div>
      {isLoading ? <div className="flex justify-center py-4"><Spinner /></div> : !data || data.published === 0 ? (
        <p className="text-sm text-gray-400">Esta campaña aún no tiene publicaciones publicadas.</p>
      ) : (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
            {items.map(([label, value]) => (
              <div key={label} className="rounded-xl bg-gray-50 px-3 py-2">
                <p className="text-xs text-gray-500">{label}</p>
                <p className="text-lg font-semibold text-gray-900 tabular-nums">{value}</p>
              </div>
            ))}
          </div>
          <p className="text-xs text-gray-400 mt-3">
            {data.published} {data.published === 1 ? 'pieza publicada' : 'piezas publicadas'} en los últimos 12 meses · {data.withMetrics} con métricas.
          </p>
        </>
      )}
    </section>
  )
}
