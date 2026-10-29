/**
 * PublicationMetrics — RF-MKT-11: performance of one published piece.
 * Shown in the publication page once it is published: current figures, rates,
 * a form to record a new measurement and the history of measurements.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import { BarChart2, Plus, Trash2, Upload } from 'lucide-react'

import { analyticsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { inputCls } from '@/pages/publications/PublicationBits'
import { formatDateTime, fromLocalInput, toLocalInput } from '@/pages/publications/publicationUtils'
import { METRICS, emptyMetricsForm, fmtInt, fmtPct, metricsBody } from './analyticsUtils'

function Stat({ label, value }) {
  return (
    <div className="rounded-lg bg-gray-50 px-2.5 py-2">
      <p className="text-[11px] text-gray-500">{label}</p>
      <p className="text-sm font-semibold text-gray-900 tabular-nums">{value}</p>
    </div>
  )
}

export default function PublicationMetrics({ publicationId }) {
  const qc = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState(emptyMetricsForm)
  const [measuredAt, setMeasuredAt] = useState('')
  const [note, setNote] = useState('')

  const { data, isLoading, isError } = useQuery({
    queryKey: ['publication-metrics', publicationId],
    queryFn: () => analyticsApi.publication(publicationId).then((r) => r.data),
  })

  const applyServer = (fresh) => {
    qc.setQueryData(['publication-metrics', publicationId], fresh)
    qc.invalidateQueries({ queryKey: ['analytics-overview'] })
    qc.invalidateQueries({ queryKey: ['publication', publicationId] })
    qc.invalidateQueries({ queryKey: ['campaign'] })
  }

  const startAdding = () => {
    // Prefill with the current figures: platforms report cumulative totals,
    // so the next measurement usually updates a few of them.
    const current = data?.current || {}
    setForm(Object.fromEntries(METRICS.map(({ key }) => [key, current[key] ?? ''])))
    setMeasuredAt(toLocalInput(new Date().toISOString()))
    setNote('')
    setAdding(true)
  }

  const recordMut = useMutation({
    mutationFn: (body) => analyticsApi.record(publicationId, body),
    onSuccess: ({ data: fresh }) => { applyServer(fresh); setAdding(false); toast.success('Métricas registradas') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudieron registrar las métricas.')),
  })

  const deleteMut = useMutation({
    mutationFn: (snapshotId) => analyticsApi.deleteSnapshot(publicationId, snapshotId),
    onSuccess: ({ data: fresh }) => { applyServer(fresh); toast.success('Medición eliminada') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo eliminar la medición.')),
  })

  const submit = (e) => {
    e.preventDefault()
    const { body, error } = metricsBody(form)
    if (error) { toast.error(error); return }
    if (measuredAt) body.measuredAt = fromLocalInput(measuredAt)
    if (note.trim()) body.note = note.trim()
    recordMut.mutate(body)
  }

  const current = data?.current

  return (
    <section className="bg-white rounded-2xl border border-gray-100 shadow-card p-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-800">
          <BarChart2 size={15} className="text-gray-400" /> Desempeño
        </h2>
        {!adding && !isLoading && (
          <Button variant="secondary" size="sm" icon={<Plus size={13} />} onClick={startAdding}>
            {current ? 'Actualizar' : 'Registrar'}
          </Button>
        )}
      </div>

      {isLoading && <div className="flex justify-center py-4"><Spinner /></div>}
      {isError && <p className="text-xs text-red-500">No se pudieron cargar las métricas.</p>}

      {!isLoading && !isError && !current && !adding && (
        <p className="text-xs text-gray-500">
          Aún no hay métricas. Regístralas desde las estadísticas de la red o del correo,
          o impórtalas en lote desde <span className="inline-flex items-center gap-0.5"><Upload size={11} /> Analítica</span>.
        </p>
      )}

      {current && !adding && (
        <>
          <div className="grid grid-cols-3 gap-1.5">
            <Stat label="Impresiones" value={fmtInt(current.impressions)} />
            <Stat label="Alcance" value={fmtInt(current.reach)} />
            <Stat label="Interacciones" value={fmtInt(data.interactions)} />
            <Stat label="Clics" value={fmtInt(current.clicks)} />
            <Stat label="Leads" value={fmtInt(current.leads)} />
            <Stat label="Tasa interacción" value={fmtPct(data.engagementRate)} />
          </div>
          <p className="text-[11px] text-gray-400">
            Me gusta {fmtInt(current.likes)} · Comentarios {fmtInt(current.comments)} · Compartidos {fmtInt(current.shares)}
            {' · '}CTR {fmtPct(data.clickThroughRate)} · Leads/clic {fmtPct(data.leadRate)}
          </p>
          <p className="text-[11px] text-gray-400">Medido {formatDateTime(current.measuredAt)}</p>
        </>
      )}

      {adding && (
        <form onSubmit={submit} className="space-y-2">
          <div className="grid grid-cols-2 gap-2">
            {METRICS.map((m) => (
              <label key={m.key} className="block">
                <span className="block text-[11px] font-medium text-gray-600" title={m.hint}>{m.label}</span>
                <input type="number" min="0" step="1" inputMode="numeric" className={inputCls}
                  value={form[m.key]} onChange={(e) => setForm((f) => ({ ...f, [m.key]: e.target.value }))} />
              </label>
            ))}
            <label className="block">
              <span className="block text-[11px] font-medium text-gray-600">Fecha de medición</span>
              <input type="datetime-local" className={inputCls} value={measuredAt} onChange={(e) => setMeasuredAt(e.target.value)} />
            </label>
          </div>
          <input className={inputCls} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)}
            placeholder="Nota (opcional), ej.: datos de LinkedIn a 7 días" />
          <p className="text-[11px] text-gray-400">Ingresa los totales acumulados que muestra la plataforma. Deja vacío lo que no mide.</p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" size="sm" onClick={() => setAdding(false)}>Cancelar</Button>
            <Button type="submit" variant="primary" size="sm" isLoading={recordMut.isPending}>Guardar</Button>
          </div>
        </form>
      )}

      {data?.history?.length > 0 && !adding && (
        <details className="text-xs">
          <summary className="cursor-pointer text-gray-500 hover:text-gray-700">
            Mediciones ({data.history.length})
          </summary>
          <ul className="mt-2 space-y-1.5 max-h-48 overflow-y-auto">
            {data.history.map((s) => (
              <li key={s.id} className="flex items-start justify-between gap-2 text-gray-600">
                <span>
                  {formatDateTime(s.measuredAt, 'd MMM yyyy, HH:mm')}
                  <span className="text-gray-400"> · {s.source === 'csv' ? 'CSV' : 'manual'}</span>
                  <span className="block text-gray-400">
                    {fmtInt(s.impressions)} impr. · {fmtInt(s.clicks)} clics · {fmtInt(s.leads)} leads
                    {s.note ? ` · ${s.note}` : ''}
                  </span>
                </span>
                <button type="button" aria-label="Eliminar medición" disabled={deleteMut.isPending}
                  onClick={() => window.confirm('¿Eliminar esta medición?') && deleteMut.mutate(s.id)}
                  className="p-1 rounded text-gray-300 hover:text-red-600 hover:bg-red-50 flex-shrink-0">
                  <Trash2 size={12} />
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}
