/**
 * LibraryCard — one item of the content library with its "reuse" actions.
 * Brand assets show a preview fetched with the user's token (the file is private).
 */
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { Download, ExternalLink, Send, Tag, Trash2, Copy, FileText } from 'lucide-react'

import { libraryApi, templatesApi, getErrorMessage, getBlobErrorMessage } from '@/api/axios'
import { BRAND_KINDS, PUBLISHABLE, TYPES, formatBytes, formatDate, openPath, subtitleLabel } from './libraryUtils'

/** Object URL of a private brand file; revoked when the card unmounts. */
function useBrandPreview(item) {
  const [url, setUrl] = useState(null)
  const isImage = item.type === 'brand_asset' && item.extra?.mimeType?.startsWith('image/')
  useEffect(() => {
    if (!isImage) return undefined
    let objectUrl = null
    let cancelled = false
    libraryApi.brandFile(item.id)
      .then((r) => {
        if (cancelled) return
        objectUrl = URL.createObjectURL(r.data)
        setUrl(objectUrl)
      })
      .catch(() => {})          // the card falls back to the icon
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [item.id, item.updatedAt, isImage])
  return url
}

async function downloadBrand(item) {
  try {
    const { data } = await libraryApi.brandFile(item.id, true)
    const url = URL.createObjectURL(data)
    const a = document.createElement('a')
    a.href = url
    a.download = item.extra?.fileName || item.title
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (err) {
    toast.error(await getBlobErrorMessage(err, 'No se pudo descargar el archivo.'))
  }
}

async function copyTemplate(item) {
  try {
    const { data } = await templatesApi.get(item.id)
    await navigator.clipboard.writeText(data.content || '')
    toast.success('Contenido de la plantilla copiado.')
  } catch (err) {
    toast.error(getErrorMessage(err, 'No se pudo copiar la plantilla.'))
  }
}

function Action({ icon: Icon, label, onClick, danger }) {
  return (
    <button type="button" onClick={onClick} title={label} aria-label={label}
      className={clsx('p-1.5 rounded-md transition-colors',
        danger ? 'text-gray-400 hover:text-red-600 hover:bg-red-50' : 'text-gray-400 hover:text-primary-600 hover:bg-primary-50')}>
      <Icon size={15} />
    </button>
  )
}

export default function LibraryCard({ item, onEditLabels, onPublish, onTagClick }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const type = TYPES[item.type]
  const Icon = type?.icon ?? FileText
  const preview = useBrandPreview(item)
  const [confirming, setConfirming] = useState(false)

  const remove = useMutation({
    mutationFn: () => libraryApi.deleteBrand(item.id),
    onSuccess: () => { toast.success('Archivo eliminado.'); qc.invalidateQueries({ queryKey: ['library'] }) },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo eliminar.')),
  })

  const isBrand = item.type === 'brand_asset'
  const path = openPath(item)
  const sub = isBrand ? BRAND_KINDS[item.subtitle] ?? item.subtitle : subtitleLabel(item.subtitle)
  const meta = [
    type?.one,
    sub && sub !== type?.one ? sub : null,
    item.type === 'chapter' ? item.extra?.bookTitle : null,
    isBrand ? formatBytes(item.extra?.sizeBytes) : null,
    isBrand && item.extra?.width ? `${item.extra.width}×${item.extra.height}` : null,
  ].filter(Boolean).join(' · ')

  return (
    <div className="group flex flex-col bg-white border border-gray-100 rounded-xl overflow-hidden hover:border-primary-200 transition-colors">
      {isBrand && (
        <div className="h-32 flex items-center justify-center bg-[repeating-conic-gradient(#f3f4f6_0_25%,#fff_0_50%)] bg-[length:16px_16px]">
          {preview
            ? <img src={preview} alt={item.title} className="max-h-28 max-w-[90%] object-contain" />
            : <Icon size={32} className="text-gray-300" />}
        </div>
      )}

      <div className="flex-1 p-4 flex flex-col gap-2">
        <div className="flex items-start gap-3">
          {!isBrand && (
            <span className={clsx('flex-shrink-0 w-8 h-8 rounded-lg flex items-center justify-center', type?.color)}>
              <Icon size={16} />
            </span>
          )}
          <div className="min-w-0 flex-1">
            {path ? (
              <button type="button" onClick={() => navigate(path)}
                className="block w-full text-left text-sm font-medium text-gray-900 truncate hover:text-primary-700">
                {item.title}
              </button>
            ) : (
              <p className="text-sm font-medium text-gray-900 truncate">{item.title}</p>
            )}
            <p className="text-xs text-gray-400 truncate">{meta}</p>
          </div>
        </div>

        {item.excerpt && <p className="text-xs text-gray-500 line-clamp-3">{item.excerpt}</p>}

        {(item.category || item.tags?.length > 0) && (
          <div className="flex flex-wrap gap-1">
            {item.category && (
              <span className="px-2 py-0.5 rounded-full bg-gray-100 text-gray-600 text-[11px] font-medium">{item.category}</span>
            )}
            {item.tags?.map((t) => (
              <button key={t} type="button" onClick={() => onTagClick(t)}
                className="px-2 py-0.5 rounded-full bg-primary-50 text-primary-700 text-[11px] hover:bg-primary-100">
                #{t}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="flex items-center justify-between px-3 py-2 border-t border-gray-50">
        <span className="text-[11px] text-gray-400">{formatDate(item.updatedAt)}</span>
        {confirming ? (
          <span className="flex items-center gap-2 text-xs">
            <span className="text-gray-600">¿Eliminar?</span>
            <button type="button" className="text-red-600 font-medium" onClick={() => remove.mutate()}>Sí</button>
            <button type="button" className="text-gray-500" onClick={() => setConfirming(false)}>No</button>
          </span>
        ) : (
          <div className="flex items-center gap-0.5">
            {path && <Action icon={ExternalLink} label="Abrir" onClick={() => navigate(path)} />}
            {PUBLISHABLE.has(item.type) && <Action icon={Send} label="Crear publicación" onClick={() => onPublish(item)} />}
            {item.type === 'template' && <Action icon={Copy} label="Copiar contenido" onClick={() => copyTemplate(item)} />}
            {isBrand && <Action icon={Download} label="Descargar" onClick={() => downloadBrand(item)} />}
            {item.editable && item.type !== 'chapter' && (
              <Action icon={Tag} label="Categoría y etiquetas" onClick={() => onEditLabels(item)} />
            )}
            {isBrand && <Action icon={Trash2} label="Eliminar" danger onClick={() => setConfirming(true)} />}
          </div>
        )}
      </div>
    </div>
  )
}
