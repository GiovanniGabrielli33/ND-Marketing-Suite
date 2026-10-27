/**
 * LibraryPage — RF-MKT-04: one place to find, organize and reuse everything the
 * user has created (books, chapters, AI content, templates, publications) and
 * the brand assets they upload (logos, images, PDFs).
 */
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { Library, Search, Upload, X } from 'lucide-react'

import { libraryApi } from '@/api/axios'
import Button from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import NewPublicationModal from '@/pages/publications/NewPublicationModal'
import LibraryCard from './LibraryCard'
import { EditLabelsModal, UploadBrandAssetModal } from './LibraryModals'
import { TYPES, TYPE_KEYS } from './libraryUtils'

const PAGE = 24

function useDebounced(value, ms = 300) {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms)
    return () => clearTimeout(t)
  }, [value, ms])
  return v
}

function Chip({ active, onClick, children }) {
  return (
    <button type="button" onClick={onClick}
      className={clsx('px-3 py-1.5 rounded-full text-xs font-medium border transition-colors whitespace-nowrap',
        active ? 'bg-primary-600 border-primary-600 text-white' : 'bg-white border-gray-200 text-gray-600 hover:border-primary-300')}>
      {children}
    </button>
  )
}

export default function LibraryPage() {
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const q = useDebounced(text.trim())
  const [type, setType] = useState('')
  const [category, setCategory] = useState('')
  const [tag, setTag] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const [showUpload, setShowUpload] = useState(false)
  const [editing, setEditing] = useState(null)
  const [publishing, setPublishing] = useState(null)

  useEffect(() => { setLimit(PAGE) }, [q, type, category, tag])

  const { data, isLoading, isError, isFetching } = useQuery({
    queryKey: ['library', q, type, category, tag, limit],
    queryFn: () => libraryApi.search({
      q: q || undefined, type: type || undefined,
      category: category || undefined, tag: tag || undefined, limit,
    }).then((r) => r.data),
    placeholderData: keepPreviousData,
  })

  const items = data?.items ?? []
  const facets = data?.facets
  const typeCounts = useMemo(
    () => Object.fromEntries((facets?.types ?? []).map((f) => [f.value, f.count])), [facets])
  const allCount = useMemo(() => Object.values(typeCounts).reduce((a, b) => a + b, 0), [typeCounts])
  const categories = (facets?.categories ?? []).map((f) => f.value)
  const filtering = Boolean(q || type || category || tag)

  const clear = () => { setText(''); setType(''); setCategory(''); setTag('') }

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex items-center justify-between mb-6 gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Biblioteca</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            Busca, organiza y reutiliza tu contenido y tus activos de marca
          </p>
        </div>
        <Button icon={<Upload size={16} />} onClick={() => setShowUpload(true)}>Subir activo de marca</Button>
      </div>

      <div className="relative mb-4">
        <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
        <input
          type="search" value={text} onChange={(e) => setText(e.target.value)} maxLength={200}
          placeholder="Buscar por título, etiqueta o texto (ej.: campaña fintech)"
          aria-label="Buscar en la biblioteca"
          className="w-full pl-9 pr-10 py-2.5 border border-gray-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
        />
        {isFetching && !isLoading && <Spinner size="sm" className="absolute right-3 top-1/2 -translate-y-1/2" />}
      </div>

      <div className="flex gap-2 mb-3 overflow-x-auto pb-1">
        <Chip active={!type} onClick={() => setType('')}>Todo {facets && `(${allCount})`}</Chip>
        {TYPE_KEYS.map((k) => (
          <Chip key={k} active={type === k} onClick={() => setType(type === k ? '' : k)}>
            {TYPES[k].label}{typeCounts[k] ? ` (${typeCounts[k]})` : ''}
          </Chip>
        ))}
      </div>

      <div className="flex gap-3 mb-5 flex-wrap items-center">
        <select
          className="border border-gray-200 rounded-xl px-3 py-2 text-sm text-gray-600 focus:outline-none focus:ring-2 focus:ring-primary-500"
          value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Filtrar por categoría"
        >
          <option value="">Todas las categorías</option>
          {(facets?.categories ?? []).map((f) => <option key={f.value} value={f.value}>{f.value} ({f.count})</option>)}
        </select>
        {tag ? (
          <span className="inline-flex items-center gap-1 px-3 py-1.5 rounded-full bg-primary-100 text-primary-700 text-xs font-medium">
            #{tag}
            <button type="button" onClick={() => setTag('')} aria-label="Quitar etiqueta"><X size={12} /></button>
          </span>
        ) : (
          (facets?.tags ?? []).slice(0, 12).map((f) => (
            <button key={f.value} type="button" onClick={() => setTag(f.value)}
              className="px-2 py-1 rounded-full bg-gray-100 text-gray-600 text-xs hover:bg-primary-50 hover:text-primary-700">
              #{f.value} <span className="text-gray-400">{f.count}</span>
            </button>
          ))
        )}
        {filtering && (
          <button type="button" onClick={clear} className="text-xs text-gray-500 hover:text-gray-700 underline">
            Limpiar filtros
          </button>
        )}
      </div>

      {data?.truncated && (
        <p className="mb-4 text-xs text-amber-700 bg-amber-50 border border-amber-100 rounded-lg px-3 py-2">
          Tienes mucho contenido: la búsqueda revisó solo los elementos más recientes de cada tipo.
        </p>
      )}

      {isLoading ? (
        <div className="flex justify-center py-16"><Spinner /></div>
      ) : isError ? (
        <div className="py-16 text-center text-sm text-red-500">No se pudo cargar la biblioteca.</div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center py-20 text-gray-400">
          <Library size={40} className="mb-3 opacity-40" />
          <p className="text-sm text-center">
            {filtering
              ? 'Nada coincide con la búsqueda. Prueba con otras palabras o quita filtros.'
              : 'Tu biblioteca está vacía. Genera contenido o sube tu primer logo.'}
          </p>
        </div>
      ) : (
        <>
          <p className="text-xs text-gray-400 mb-3">
            {data.total} {data.total === 1 ? 'resultado' : 'resultados'}
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {items.map((item) => (
              <LibraryCard
                key={`${item.type}-${item.id}`} item={item}
                onEditLabels={setEditing} onPublish={setPublishing} onTagClick={setTag}
              />
            ))}
          </div>
          {items.length < data.total && (
            <div className="flex justify-center mt-6">
              <Button variant="secondary" loading={isFetching} onClick={() => setLimit((l) => Math.min(l + PAGE, 100))}
                disabled={limit >= 100}>
                {limit >= 100 ? 'Afina la búsqueda para ver más' : 'Cargar más'}
              </Button>
            </div>
          )}
        </>
      )}

      {showUpload && (
        <UploadBrandAssetModal open={showUpload} onClose={() => setShowUpload(false)} categories={categories} />
      )}
      {editing && <EditLabelsModal item={editing} onClose={() => setEditing(null)} categories={categories} />}
      {publishing && (
        <NewPublicationModal
          open
          onClose={() => setPublishing(null)}
          initialSource={{ type: publishing.type, refId: publishing.id, bookId: publishing.bookId }}
          onCreated={(pub, adaptJobId) => navigate(`/publications/${pub.id}`, { state: { adaptJobId } })}
        />
      )}
    </div>
  )
}
