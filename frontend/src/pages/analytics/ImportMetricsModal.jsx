/**
 * ImportMetricsModal — RF-MKT-11: load figures for many publications at once
 * from a CSV (the template of this app, or the export of LinkedIn / Meta / X /
 * the email tool with a column for the post URL).
 *
 * Two steps: "Revisar" validates without saving (dryRun) and shows each row;
 * "Importar" saves the valid rows.
 */
import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { Download, Upload, CheckCircle2, AlertTriangle, Minus } from 'lucide-react'

import { analyticsApi, getBlobErrorMessage, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import { filenameFrom } from '@/pages/publications/publicationUtils'
import { METRIC_LABEL } from './analyticsUtils'

const ROW_STATUS = {
  imported: { icon: CheckCircle2,  cls: 'text-green-600', label: 'OK' },
  skipped:  { icon: Minus,   cls: 'text-gray-400',  label: 'Omitida' },
  error:    { icon: AlertTriangle, cls: 'text-red-600',   label: 'Error' },
}
const FIELD_LABEL = { ...METRIC_LABEL, publicationId: 'ID publicación', url: 'URL', measuredAt: 'Fecha', note: 'Nota' }

export default function ImportMetricsModal({ open, onClose }) {
  const qc = useQueryClient()
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(null)        // 'template' | 'check' | 'import'

  const reset = () => { setFile(null); setPreview(null); setBusy(null) }
  const close = () => { reset(); onClose() }

  const downloadTemplate = async () => {
    setBusy('template')
    try {
      const res = await analyticsApi.template()
      const url = URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }))
      const a = document.createElement('a')
      a.href = url
      a.download = filenameFrom(res.headers['content-disposition'], 'metricas_publicaciones.csv')
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      toast.error(await getBlobErrorMessage(err, 'No se pudo descargar la plantilla.'))
    } finally {
      setBusy(null)
    }
  }

  const send = async (dryRun) => {
    if (!file) return
    setBusy(dryRun ? 'check' : 'import')
    const fd = new FormData()
    fd.append('file', file)
    try {
      const { data } = await analyticsApi.importCsv(fd, dryRun)
      if (dryRun) {
        setPreview(data)
      } else {
        qc.invalidateQueries({ queryKey: ['analytics-overview'] })
        qc.invalidateQueries({ queryKey: ['publication-metrics'] })
        qc.invalidateQueries({ queryKey: ['campaign'] })
        toast.success(`${data.imported} ${data.imported === 1 ? 'fila importada' : 'filas importadas'}`)
        close()
      }
    } catch (err) {
      toast.error(getErrorMessage(err, 'No se pudo leer el archivo.'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <Modal open={open} onClose={close} title="Importar métricas desde CSV" maxWidth="2xl">
      <div className="space-y-4 text-sm">
        <ol className="list-decimal pl-5 space-y-1 text-gray-600">
          <li>
            Descarga la plantilla con tus publicaciones publicadas, o usa el CSV que exporta la red social.
            <Button variant="ghost" size="sm" className="ml-1" icon={<Download size={13} />}
              isLoading={busy === 'template'} onClick={downloadTemplate}>Plantilla</Button>
          </li>
          <li>
            Completa las columnas que tengas: impresiones, alcance, clics, me gusta, comentarios, compartidos, leads
            y, si quieres, la fecha de medición (AAAA-MM-DD o DD/MM/AAAA).
          </li>
          <li>Cada fila se asocia a su publicación por la columna <code>publicationId</code> o por la <code>url</code> donde quedó publicada.</li>
        </ol>

        <label className="flex items-center gap-3 rounded-xl border border-dashed border-gray-300 px-4 py-3 cursor-pointer hover:bg-gray-50">
          <Upload size={16} className="text-gray-400" />
          <span className="flex-1 truncate text-gray-700">{file ? file.name : 'Elegir archivo .csv'}</span>
          <input type="file" accept=".csv,text/csv" className="hidden"
            onChange={(e) => { setFile(e.target.files?.[0] || null); setPreview(null) }} />
        </label>

        {preview && (
          <div className="space-y-2">
            <p className="text-gray-700">
              <strong>{preview.imported}</strong> listas para importar · <strong>{preview.errors}</strong> con errores
              · <strong>{preview.skipped}</strong> omitidas
            </p>
            <p className="text-xs text-gray-500">
              Columnas reconocidas: {Object.entries(preview.columns).map(([h, f]) => `${h} → ${FIELD_LABEL[f] || f}`).join(' · ') || 'ninguna'}
            </p>
            <div className="max-h-64 overflow-y-auto rounded-lg border border-gray-100">
              <table className="w-full text-xs">
                <thead className="bg-gray-50 text-gray-500 sticky top-0">
                  <tr><th className="px-2 py-1 text-left">Fila</th><th className="px-2 py-1 text-left">Estado</th>
                    <th className="px-2 py-1 text-left">Publicación</th><th className="px-2 py-1 text-left">Detalle</th></tr>
                </thead>
                <tbody>
                  {preview.rows.map((r) => {
                    const cfg = ROW_STATUS[r.status] || ROW_STATUS.error
                    const Icon = cfg.icon
                    return (
                      <tr key={r.row} className="border-t border-gray-100">
                        <td className="px-2 py-1 tabular-nums text-gray-500">{r.row}</td>
                        <td className={clsx('px-2 py-1 whitespace-nowrap', cfg.cls)}>
                          <span className="inline-flex items-center gap-1"><Icon size={12} /> {cfg.label}</span>
                        </td>
                        <td className="px-2 py-1 text-gray-700">{r.title || r.publicationId || '—'}</td>
                        <td className="px-2 py-1 text-gray-500">{r.message || ''}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={close}>Cancelar</Button>
          {!preview ? (
            <Button variant="primary" size="sm" disabled={!file} isLoading={busy === 'check'} onClick={() => send(true)}>
              Revisar
            </Button>
          ) : (
            <Button variant="primary" size="sm" disabled={!preview.imported} isLoading={busy === 'import'} onClick={() => send(false)}>
              Importar {preview.imported} {preview.imported === 1 ? 'fila' : 'filas'}
            </Button>
          )}
        </div>
      </div>
    </Modal>
  )
}
