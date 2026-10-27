/**
 * Modals of the content library (RF-MKT-04): upload a brand asset, and edit the
 * category / tags (plus name and kind, for brand assets) of any item.
 */
import { useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import { UploadCloud, X } from 'lucide-react'

import { libraryApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import TagInput from '@/components/ui/TagInput'
import {
  ACCEPTED_FILES, BRAND_KINDS, MAX_CATEGORY_LEN, MAX_TAGS, MAX_UPLOAD_MB, TYPES, formatBytes, normalizeTags,
} from './libraryUtils'

export const inputCls =
  'w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500'

function Field({ label, hint, children }) {
  return (
    <label className="block">
      <span className="block text-sm font-medium text-gray-700 mb-1">{label}</span>
      {children}
      {hint && <span className="block text-xs text-gray-400 mt-1">{hint}</span>}
    </label>
  )
}

function CategoryInput({ value, onChange, categories }) {
  return (
    <>
      <input className={inputCls} value={value} maxLength={MAX_CATEGORY_LEN} list="library-categories"
        placeholder="Ej.: Marca, Ventas, Blog" onChange={(e) => onChange(e.target.value)} />
      <datalist id="library-categories">
        {categories.map((c) => <option key={c} value={c} />)}
      </datalist>
    </>
  )
}

function guessKind(file) {
  if (file.type === 'application/pdf') return 'document'
  return /logo/i.test(file.name) ? 'logo' : 'image'
}

// ── Upload ────────────────────────────────────────────────────────────────────
export function UploadBrandAssetModal({ open, onClose, categories = [] }) {
  const qc = useQueryClient()
  const inputRef = useRef(null)
  const [file, setFile] = useState(null)
  const [name, setName] = useState('')
  const [kind, setKind] = useState('image')
  const [category, setCategory] = useState('')
  const [tags, setTags] = useState([])
  const [description, setDescription] = useState('')
  const [dragging, setDragging] = useState(false)

  const pick = (f) => {
    if (!f) return
    if (f.size > MAX_UPLOAD_MB * 1024 * 1024) {
      toast.error(`El archivo supera el máximo de ${MAX_UPLOAD_MB} MB.`)
      return
    }
    setFile(f)
    setKind(guessKind(f))
    if (!name) setName(f.name.replace(/\.[^.]+$/, ''))
  }

  const upload = useMutation({
    mutationFn: () => {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('name', name.trim())
      fd.append('kind', kind)
      if (category.trim()) fd.append('category', category.trim())
      const clean = normalizeTags(tags)
      if (clean.length) fd.append('tags', clean.join(','))
      if (description.trim()) fd.append('description', description.trim())
      return libraryApi.uploadBrand(fd)
    },
    onSuccess: () => {
      toast.success('Archivo guardado en la biblioteca.')
      qc.invalidateQueries({ queryKey: ['library'] })
      onClose()
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo subir el archivo.')),
  })

  return (
    <Modal open={open} onClose={onClose} title="Subir activo de marca" maxWidth="lg">
      <div className="p-5 space-y-4">
        <div
          role="button" tabIndex={0}
          onClick={() => inputRef.current?.click()}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') inputRef.current?.click() }}
          onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => { e.preventDefault(); setDragging(false); pick(e.dataTransfer.files?.[0]) }}
          className={`flex flex-col items-center justify-center gap-2 p-6 rounded-xl border-2 border-dashed cursor-pointer transition-colors ${
            dragging ? 'border-primary-500 bg-primary-50' : 'border-gray-200 hover:border-primary-300'}`}
        >
          <UploadCloud size={28} className="text-gray-400" />
          {file ? (
            <p className="text-sm text-gray-700 text-center">
              <span className="font-medium">{file.name}</span> · {formatBytes(file.size)}
            </p>
          ) : (
            <p className="text-sm text-gray-500 text-center">
              Arrastra un archivo o haz clic para elegirlo<br />
              <span className="text-xs text-gray-400">PNG, JPG, WEBP, SVG o PDF · máximo {MAX_UPLOAD_MB} MB</span>
            </p>
          )}
          <input ref={inputRef} type="file" accept={ACCEPTED_FILES} className="hidden"
            onChange={(e) => pick(e.target.files?.[0])} />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <Field label="Nombre">
            <input className={inputCls} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Tipo">
            <select className={inputCls} value={kind} onChange={(e) => setKind(e.target.value)}>
              {Object.entries(BRAND_KINDS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
          </Field>
        </div>
        <Field label="Categoría">
          <CategoryInput value={category} onChange={setCategory} categories={categories} />
        </Field>
        <Field label="Etiquetas" hint={`Enter o coma para agregar · máximo ${MAX_TAGS}`}>
          <TagInput value={tags} onChange={setTags} maxTags={MAX_TAGS} placeholder="logo, azul, horizontal…" />
        </Field>
        <Field label="Descripción (opcional)">
          <textarea className={inputCls} rows={2} maxLength={500} value={description}
            placeholder="Ej.: versión para fondos oscuros" onChange={(e) => setDescription(e.target.value)} />
        </Field>
      </div>
      <div className="flex justify-end gap-2 p-5 border-t border-gray-100">
        <Button variant="secondary" onClick={onClose}>Cancelar</Button>
        <Button onClick={() => upload.mutate()} loading={upload.isPending} disabled={!file || !name.trim()}>
          Subir
        </Button>
      </div>
    </Modal>
  )
}

// ── Edit labels ───────────────────────────────────────────────────────────────
export function EditLabelsModal({ item, onClose, categories = [] }) {
  const qc = useQueryClient()
  const isBrand = item.type === 'brand_asset'
  const [name, setName] = useState(item.title)
  const [kind, setKind] = useState(item.subtitle || 'image')
  const [category, setCategory] = useState(item.category || '')
  const [tags, setTags] = useState(item.tags || [])

  const save = useMutation({
    mutationFn: () => {
      const labels = { category: category.trim(), tags: normalizeTags(tags) }
      return isBrand
        ? libraryApi.updateBrand(item.id, { ...labels, name: name.trim(), kind })
        : libraryApi.setLabels(item.type, item.id, labels)
    },
    onSuccess: () => {
      toast.success('Cambios guardados.')
      qc.invalidateQueries({ queryKey: ['library'] })
      onClose()
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudieron guardar los cambios.')),
  })

  return (
    <Modal open onClose={onClose} title={`Organizar · ${TYPES[item.type]?.one ?? ''}`} maxWidth="lg">
      <div className="p-5 space-y-4">
        {isBrand ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Field label="Nombre">
              <input className={inputCls} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
            </Field>
            <Field label="Tipo">
              <select className={inputCls} value={kind} onChange={(e) => setKind(e.target.value)}>
                {Object.entries(BRAND_KINDS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
              </select>
            </Field>
          </div>
        ) : (
          <p className="text-sm text-gray-600 truncate"><span className="font-medium">{item.title}</span></p>
        )}
        <Field label="Categoría">
          <div className="flex gap-2">
            <CategoryInput value={category} onChange={setCategory} categories={categories} />
            {category && (
              <button type="button" onClick={() => setCategory('')} aria-label="Quitar categoría"
                className="px-2 text-gray-400 hover:text-gray-600"><X size={16} /></button>
            )}
          </div>
        </Field>
        <Field label="Etiquetas" hint={`Enter o coma para agregar · máximo ${MAX_TAGS}`}>
          <TagInput value={tags} onChange={setTags} maxTags={MAX_TAGS} placeholder="Agrega etiquetas…" />
        </Field>
      </div>
      <div className="flex justify-end gap-2 p-5 border-t border-gray-100">
        <Button variant="secondary" onClick={onClose}>Cancelar</Button>
        <Button onClick={() => save.mutate()} loading={save.isPending} disabled={isBrand && !name.trim()}>
          Guardar
        </Button>
      </div>
    </Modal>
  )
}
