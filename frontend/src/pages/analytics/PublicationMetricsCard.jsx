/**
 * PublicationMetricsCard — RF-MKT-11 panel inside a published publication:
 * current totals and rates, a form to record a measurement by hand, the list
 * of measurements (deletable) and a per-publication CSV import.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import { BarChart3, Plus, Trash2, Upload } from 'lucide-react'

import { analyticsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { inputCls } from '@/pages/publications/PublicationBits'
import { formatDateTime } from '@/pages/publications/publicationUtils'
import ImportMetricsModal from './ImportMetricsModal'
import { METRICS, emptyMetricForm, fmtInt, fmtRate, toDateInput, toMetricBody } from './analyticsUtils'

export default function PublicationMetricsCard({ publication }) {
  const qc = useQueryClient()
  const id = publication.id
  const [formOpen, setFormOpen] = useState(false)
  const [importing, setImporting] = useState(false)
  const [form, setForm] = useState(() => emptyMetricForm())

  const { data, isLoading } = useQuery({
    queryKey: ['publication-metrics', id],
    queryFn: () => analyticsApi.getMetrics(id).then((r) => r.data),
  })

  const refresh = (next) => {
    qc.setQueryData(['publication-metrics', id], next)
    qc.invalidateQueries({ queryKey: ['analytics-summary'] })
  }

  const addMut = useMutation({
    mutationFn: (body) => analyticsApi.addMetrics(id, body).then((r) => r.data),
    onSuccess: (next) => { refresh(next); setForm(emptyMetricForm()); setFormOpen(false); toast.success('Medición registrada.') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo registrar la medición.')),
  })

  const delMut = useMutation({
    mutationFn: (metricId) => analyticsApi.deleteMetric(id, metricId).then((r) => r.data),
    onSuccess: refresh,
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo eliminar la medición.')),
  })

  const submit = (e) => {
    e.preventDefault()
    const { body, error } = toMetricBody(form)
    if (error) return toast.error(error)
    addMut.mutate(body)
  }

  const latest = data?.latest
  const snapshots = [...(data?.snapshots || [])].reverse()     // newest first

  return (
    <section className="bg-white rounded-2xl border border-gray-100 shadow-card p-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-800">
          <BarChart3 size={15} className="text-gray-400" /> Métricas
        </h2>
        <button type="button" onClick={() => setImporting(true)}
          className="inline-flex items-center gap-1 text-xs text-primary-600 hover:underline">
          <Upload size={12} /> Importar CSV
        </button>
      </div>

      {isLoading ? <div className="flex justify-center py-4"><Spinner /></div> : (
        <>
          {latest ? (
            <>
              <div className="grid grid-cols-3 gap-2">
                {METRICS.map((m) => (
                  <div key={m.key} className="rounded-lg bg-gray-50 px-2 py-1.5" title={m.hint}>
                    <p className="text-[11px] text-gray-500">{m.label}</p>
                    <p className="text-sm font-semibold text-gray-900 tabular-nums">{fmtInt(latest[m.key])}</p>
                  </div>
                ))}
              </div>
              <dl className="grid grid-cols-3 gap-2 text-center">
                {[['Interacción', latest.engagementRate], ['CTR', latest.ctr], ['A lead', latest.leadRate]].map(([label, v]) => (
                  <div key={label}>
                    <dt className="text-[11px] text-gray-500">{label}</dt>
                    <dd className="text-sm font-semibold text-primary-700 tabular-nums">{fmtRate(v)}</dd>
                  </div>
                ))}
              </dl>
            </>
          ) : (
            <p className="text-xs text-gray-500">
              Aún no hay métricas. Regístralas a mano o importa el CSV que exporta {publication.channel === 'email' ? 'tu herramienta de email' : 'la red'}.
            </p>
          )}

          {formOpen ? (
            <form onSubmit={submit} className="space-y-2 border-t border-gray-100 pt-3">
              <label className="block text-xs text-gray-500">
                Fecha de la medición
                <input type="date" className={inputCls} value={form.date} max={toDateInput(new Date())}
                  min={publication.publishedAt ? String(publication.publishedAt).slice(0, 10) : undefined}
                  onChange={(e) => setForm({ ...form, date: e.target.value })} />
              </label>
              <div className="grid grid-cols-2 gap-2">
                {METRICS.map((m) => (
                  <label key={m.key} className="block text-xs text-gray-500" title={m.hint}>
                    {m.label}
                    <input inputMode="numeric" className={inputCls} value={form[m.key]} placeholder="—"
                      onChange={(e) => setForm({ ...form, [m.key]: e.target.value })} />
                  </label>
                ))}
              </div>
              <input className={inputCls} maxLength={300} value={form.note} placeholder="Nota (opcional)"
                onChange={(e) => setForm({ ...form, note: e.target.value })} />
              <p className="text-[11px] text-gray-400">Valores acumulados a esa fecha. Deja vacío lo que no midas: se mantiene el último valor.</p>
              <div className="flex gap-2">
                <Button type="submit" variant="primary" size="sm" className="flex-1" isLoading={addMut.isPending}>Guardar</Button>
                <Button type="button" variant="secondary" size="sm" onClick={() => setFormOpen(false)}>Cancelar</Button>
              </div>
            </form>
          ) : (
            <Button variant="secondary" size="sm" className="w-full" icon={<Plus size={14} />} onClick={() => setFormOpen(true)}>
              Registrar medición
            </Button>
          )}

          {snapshots.length > 0 && (
            <ul className="space-y-1.5 max-h-48 overflow-y-auto border-t border-gray-100 pt-2">
              {snapshots.map((s) => (
                <li key={s.id} className="flex items-start justify-between gap-2 text-xs text-gray-600">
                  <span>
                    <span className="text-gray-400">{formatDateTime(s.measuredAt, 'd MMM yyyy')}</span>
                    {' · '}
                    {METRICS.filter((m) => s[m.key] !== null && s[m.key] !== undefined)
                      .map((m) => `${m.label.toLowerCase()} ${fmtInt(s[m.key])}`).join(', ')}
                    {s.source === 'csv' && <span className="ml-1 px-1.5 rounded bg-gray-100 text-gray-500">CSV</span>}
                    {s.note && <span className="block text-gray-400">{s.note}</span>}
                  </span>
                  <button type="button" aria-label="Eliminar medición" className="text-gray-300 hover:text-red-600 flex-shrink-0"
                    disabled={delMut.isPending}
                    onClick={() => { if (window.confirm('¿Eliminar esta medición?')) delMut.mutate(s.id) }}>
                    <Trash2 size={13} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}

      <ImportMetricsModal open={importing} onClose={() => setImporting(false)} publicationId={id} />
    </section>
  )
}
