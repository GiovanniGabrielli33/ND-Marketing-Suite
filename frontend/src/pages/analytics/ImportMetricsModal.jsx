/**
 * ImportMetricsModal — RF-MKT-11: import metrics from a CSV.
 *   1. pick the file (our template or the export of LinkedIn, X, Meta or the email tool)
 *   2. preview: the backend parses and matches every row without saving (dryRun)
 *   3. confirm: the same file is applied; a re-import of the same day updates instead of duplicating
 * With `publicationId` every row goes to that publication (time series of one piece).
 */
import { useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { Download, FileUp, Upload } from 'lucide-react'

import { analyticsApi, getErrorMessage, getBlobErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import { filenameFrom } from '@/pages/publications/publicationUtils'
import { BROWSER_TZ, IMPORT_FORMAT, ROW_STATUS } from './analyticsUtils'

export async function downloadTemplate() {
  try {
    const res = await analyticsApi.template()
    const url = URL.createObjectURL(res.data)
    const a = document.createElement('a')
    a.href = url
    a.download = filenameFrom(res.headers?.['content-disposition'], 'plantilla_metricas.csv')
    a.click()
    URL.revokeObjectURL(url)
  } catch (err) {
    toast.error(await getBlobErrorMessage(err, 'No se pudo descargar la plantilla.'))
  }
}

function Report({ report }) {
  const counts = [
    ['Nuevas', report.imported, 'text-green-700'],
    ['Actualizan', report.updated, 'text-blue-700'],
    ['Se omiten', report.skipped, 'text-amber-700'],
  ]
  return (
    <div className="space-y-3">
      <p className="text-xs text-gray-500">
        Formato detectado: <span className="font-medium text-gray-700">{IMPORT_FORMAT[report.format] || report.format}</span>
        {' · '}{report.totalRows} {report.totalRows === 1 ? 'fila' : 'filas'}
      </p>
      <div className="grid grid-cols-3 gap-2">
        {counts.map(([label, n, cls]) => (
          <div key={label} className="rounded-xl bg-gray-50 p-3 text-center">
            <p className={clsx('text-xl font-bold', cls)}>{n}</p>
            <p className="text-xs text-gray-500">{label}</p>
          </div>
        ))}
      </div>
      {report.rows.length > 0 && (
        <div className="max-h-56 overflow-y-auto rounded-xl border border-gray-100">
          <table className="w-full text-xs">
            <thead className="bg-gray-50 text-gray-500 sticky top-0">
              <tr><th className="text-left px-3 py-2 font-medium">Fila</th><th className="text-left px-3 py-2 font-medium">Estado</th><th className="text-left px-3 py-2 font-medium">Detalle</th></tr>
            </thead>
            <tbody className="divide-y divide-gray-50">
              {report.rows.map((r) => (
                <tr key={`${r.row}-${r.status}`}>
                  <td className="px-3 py-1.5 text-gray-500 tabular-nums">{r.row}</td>
                  <td className="px-3 py-1.5">
                    <span className={clsx('px-2 py-0.5 rounded-full font-medium', ROW_STATUS[r.status]?.cls)}>{ROW_STATUS[r.status]?.label}</span>
                  </td>
                  <td className="px-3 py-1.5 text-gray-600 break-all">{r.reason || r.title || r.publicationId}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export default function ImportMetricsModal({ open, onClose, publicationId }) {
  const qc = useQueryClient()
  const inputRef = useRef(null)
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)

  const reset = () => { setFile(null); setPreview(null); if (inputRef.current) inputRef.current.value = '' }
  const close = () => { reset(); onClose() }

  const send = (dryRun) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('dryRun', String(dryRun))
    fd.append('tz', BROWSER_TZ)
    if (publicationId) fd.append('publicationId', publicationId)
    return analyticsApi.importCsv(fd).then((r) => r.data)
  }

  const previewMut = useMutation({
    mutationFn: () => send(true),
    onSuccess: setPreview,
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo leer el archivo.')),
  })

  const applyMut = useMutation({
    mutationFn: () => send(false),
    onSuccess: (rep) => {
      toast.success(`Métricas importadas: ${rep.imported} nuevas, ${rep.updated} actualizadas.`)
      qc.invalidateQueries({ queryKey: ['analytics-summary'] })
      qc.invalidateQueries({ queryKey: ['publication-metrics'] })
      close()
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo importar el archivo.')),
  })

  const applicable = preview ? preview.imported + preview.updated : 0

  return (
    <Modal open={open} onClose={close} title="Importar métricas desde CSV" maxWidth="xl">
      <div className="space-y-4">
        <p className="text-sm text-gray-600">
          {publicationId
            ? 'Cada fila se registra en esta publicación. Usa una columna de fecha de medición para cargar varios días.'
            : 'Usa la plantilla (trae tus publicaciones publicadas) o sube la exportación de LinkedIn, X, Meta o tu herramienta de email: las filas se asocian por ID o por el link publicado.'}
        </p>

        <div className="flex flex-wrap items-center gap-2">
          <input ref={inputRef} type="file" accept=".csv,text/csv" className="hidden"
            onChange={(e) => { setFile(e.target.files?.[0] || null); setPreview(null) }} />
          <Button variant="secondary" size="sm" icon={<FileUp size={14} />} onClick={() => inputRef.current?.click()}>
            {file ? 'Cambiar archivo' : 'Elegir archivo CSV'}
          </Button>
          {file && <span className="text-xs text-gray-600 truncate max-w-[16rem]" title={file.name}>{file.name}</span>}
          {!publicationId && (
            <Button variant="ghost" size="sm" icon={<Download size={14} />} className="ml-auto" onClick={downloadTemplate}>
              Descargar plantilla
            </Button>
          )}
        </div>

        {preview && <Report report={preview} />}

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="secondary" size="sm" onClick={close}>Cancelar</Button>
          {!preview ? (
            <Button variant="primary" size="sm" disabled={!file} isLoading={previewMut.isPending}
              onClick={() => previewMut.mutate()}>Revisar archivo</Button>
          ) : (
            <Button variant="primary" size="sm" icon={<Upload size={14} />} disabled={applicable === 0}
              isLoading={applyMut.isPending} onClick={() => applyMut.mutate()}>
              {applicable === 0 ? 'Nada que importar' : `Importar ${applicable} ${applicable === 1 ? 'fila' : 'filas'}`}
            </Button>
          )}
        </div>
      </div>
    </Modal>
  )
}
