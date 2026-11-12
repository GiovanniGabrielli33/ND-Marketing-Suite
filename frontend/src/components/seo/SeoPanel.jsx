/**
 * SeoPanel — RF-MKT-06: "Evaluar el contenido según criterios SEO (densidad de
 * palabras clave, extensión, meta descripción) y sugerir mejoras."
 *
 * Collapsible card shown under the review bar of a chapter, an AI article /
 * newsletter / one-pager / whitepaper and a blog publication:
 *   - score 0–100 and checklist (pass / warn / fail) with a suggestion per item
 *   - focus keyword, SEO title, meta description and slug (saved on the piece)
 *   - Google result preview
 *   - AI suggestions the user picks from (nothing is applied by itself)
 * The evaluation runs on the saved content: `version` (e.g. updatedAt) refetches it.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import {
  CheckCircle2, AlertTriangle, XCircle, MinusCircle, ChevronDown, ChevronUp, Search, Sparkles, Save, Loader2,
} from 'lucide-react'

import { seoApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'

const GRADE = {
  good: { label: 'Bueno',    ring: 'text-emerald-600 border-emerald-300 bg-emerald-50' },
  ok:   { label: 'Mejorable', ring: 'text-amber-600 border-amber-300 bg-amber-50' },
  poor: { label: 'Débil',    ring: 'text-red-600 border-red-300 bg-red-50' },
}
const STATUS = {
  fail: { icon: XCircle,       cls: 'text-red-500' },
  warn: { icon: AlertTriangle, cls: 'text-amber-500' },
  pass: { icon: CheckCircle2,  cls: 'text-emerald-500' },
  na:   { icon: MinusCircle,   cls: 'text-gray-300' },
}
const ORDER = { fail: 0, warn: 1, pass: 2, na: 3 }
const LIMITS = { metaTitle: [30, 60], metaDescription: [120, 155] }
const EMPTY = { focusKeyword: '', metaTitle: '', metaDescription: '', slug: '' }

const pick = (seo) => ({
  focusKeyword: seo?.focusKeyword ?? '', metaTitle: seo?.metaTitle ?? '',
  metaDescription: seo?.metaDescription ?? '', slug: seo?.slug ?? '',
})

function Counter({ value, field }) {
  const [min, max] = LIMITS[field]
  const n = value.length
  const cls = n === 0 ? 'text-gray-400' : n > max ? 'text-red-600' : n < min ? 'text-amber-600' : 'text-emerald-600'
  return <span className={clsx('text-[11px] tabular-nums', cls)}>{n}/{max}</span>
}

function Field({ label, hint, children, extra }) {
  return (
    <label className="block space-y-1">
      <span className="flex items-center justify-between text-xs font-medium text-gray-600">
        <span>{label}{hint && <span className="font-normal text-gray-400"> · {hint}</span>}</span>
        {extra}
      </span>
      {children}
    </label>
  )
}

const inputCls = 'w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary-500'

function GooglePreview({ title, slug, description }) {
  return (
    <div className="rounded-lg border border-gray-100 bg-white p-3">
      <p className="text-[11px] text-gray-400 mb-1 flex items-center gap-1"><Search size={11} /> Vista previa en Google</p>
      <p className="text-xs text-gray-600 truncate">noondalton.com › blog › {slug || 'url-de-la-pagina'}</p>
      <p className="text-[17px] leading-snug text-[#1a0dab] truncate">{title || 'Título de la página'}</p>
      <p className="text-[13px] text-gray-600 line-clamp-2">
        {description || 'Sin meta descripción: Google mostrará un fragmento del texto elegido por él.'}
      </p>
    </div>
  )
}

function Suggestions({ data, onUse, onClose }) {
  const Row = ({ label, value, field }) => (
    <div className="flex items-start gap-2">
      <div className="flex-1 min-w-0">
        <p className="text-[11px] font-medium text-gray-500">{label}</p>
        <p className="text-sm text-gray-800 break-words">{value}</p>
      </div>
      <Button size="sm" variant="ghost" onClick={() => onUse({ [field]: value })}>Usar</Button>
    </div>
  )
  return (
    <div className="rounded-lg border border-violet-200 bg-violet-50/60 p-3 space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold text-violet-800 flex items-center gap-1"><Sparkles size={13} /> Sugerencias de la IA</p>
        <div className="flex gap-1">
          <Button size="sm" variant="secondary" onClick={() => onUse({
            focusKeyword: data.keywords[0]?.keyword, metaTitle: data.metaTitle,
            metaDescription: data.metaDescription, slug: data.slug,
          })}>Usar todo</Button>
          <Button size="sm" variant="ghost" onClick={onClose}>Cerrar</Button>
        </div>
      </div>
      {data.keywords.length > 0 && (
        <div>
          <p className="text-[11px] font-medium text-gray-500 mb-1">Palabras clave (clic para elegir)</p>
          <div className="flex flex-wrap gap-1.5">
            {data.keywords.map((k) => (
              <button key={k.keyword} type="button" title={k.reason || undefined}
                onClick={() => onUse({ focusKeyword: k.keyword })}
                className="px-2 py-0.5 rounded-full bg-white border border-violet-200 text-xs text-violet-800 hover:bg-violet-100">
                {k.keyword}
              </button>
            ))}
          </div>
        </div>
      )}
      <Row label={`Título SEO (${data.metaTitle.length})`} value={data.metaTitle} field="metaTitle" />
      <Row label={`Meta descripción (${data.metaDescription.length})`} value={data.metaDescription} field="metaDescription" />
      <Row label="Slug" value={data.slug} field="slug" />
      {data.warnings?.map((w) => <p key={w} className="text-xs text-amber-700">{w}</p>)}
      <p className="text-[11px] text-gray-400">Revisa el texto antes de guardarlo: la IA puede equivocarse.</p>
    </div>
  )
}

/**
 * Props: kind, id, bookId (chapters), version (refetch when the content changes),
 *        unsaved (the editor has changes that are not evaluated yet), defaultOpen,
 *        compact (one column, for narrow places like a modal)
 */
export default function SeoPanel({ kind, id, bookId, version, unsaved, defaultOpen = false, compact = false, className }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(defaultOpen)
  const [form, setForm] = useState(EMPTY)
  const [dirty, setDirty] = useState(false)
  const [suggestions, setSuggestions] = useState(null)
  const key = ['seo', kind, id, bookId ?? null, version ?? null]

  const { data, isLoading, error } = useQuery({
    queryKey: key,
    queryFn: () => seoApi.get(kind, id, bookId).then((r) => r.data),
    enabled: !!id,
    staleTime: 30_000,
  })
  useEffect(() => { if (data && !dirty) setForm(pick(data.seo)) }, [data]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setDirty(false); setSuggestions(null) }, [kind, id])

  const save = useMutation({
    mutationFn: (values) => seoApi.save(kind, id, { ...values, bookId }).then((r) => r.data),
    onSuccess: (res) => {
      qc.setQueryData(key, res)
      setForm(pick(res.seo))
      setDirty(false)
      toast.success(`SEO guardado: ${res.report.score}/100`)
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo guardar el SEO.')),
  })
  const suggest = useMutation({
    mutationFn: () => seoApi.suggest(kind, id, { focusKeyword: form.focusKeyword, bookId }).then((r) => r.data),
    onSuccess: setSuggestions,
    onError: (err) => toast.error(getErrorMessage(err, 'La IA no pudo sugerir metadatos.')),
  })

  const set = (patch) => { setForm((f) => ({ ...f, ...patch })); setDirty(true) }
  if (error) return null                                      // SEO does not apply to this piece

  const report = data?.report
  const grade = GRADE[report?.grade] ?? GRADE.poor
  const checks = [...(report?.checks ?? [])].sort((a, b) => ORDER[a.status] - ORDER[b.status] || b.weight - a.weight)
  const todo = checks.filter((c) => c.status === 'fail' || c.status === 'warn').length

  return (
    <div className={clsx('rounded-xl border border-gray-200 bg-white', className)}>
      <button type="button" onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center gap-3 px-4 py-2.5 text-left">
        {isLoading || !report
          ? <Loader2 size={18} className="animate-spin text-gray-300" />
          : <span className={clsx('w-10 h-10 rounded-full border-2 flex items-center justify-center text-sm font-bold flex-shrink-0', grade.ring)}>
              {report.score}
            </span>}
        <span className="flex-1 min-w-0">
          <span className="block text-sm font-semibold text-gray-800">SEO {report && <span className="font-normal text-gray-500">· {grade.label}</span>}</span>
          <span className="block text-xs text-gray-500 truncate">
            {form.focusKeyword ? `Palabra clave: ${form.focusKeyword}` : 'Sin palabra clave'}
            {report && ` · ${report.stats.words} palabras`}
            {todo > 0 && ` · ${todo} mejora${todo === 1 ? '' : 's'} sugerida${todo === 1 ? '' : 's'}`}
          </span>
        </span>
        {open ? <ChevronUp size={16} className="text-gray-400" /> : <ChevronDown size={16} className="text-gray-400" />}
      </button>

      {open && report && (
        <div className={clsx('border-t border-gray-100 p-4 grid gap-4', !compact && 'lg:grid-cols-2')}>
          <div className="space-y-3">
            {unsaved && (
              <p className="text-xs text-amber-700 bg-amber-50 rounded-lg px-3 py-2">
                Hay cambios en el texto sin guardar: el puntaje se actualiza al guardarlos.
              </p>
            )}
            <Field label="Palabra clave principal" hint="la búsqueda por la que quieres aparecer">
              <input className={inputCls} value={form.focusKeyword} maxLength={100}
                placeholder="Ej.: ventas B2B con IA" onChange={(e) => set({ focusKeyword: e.target.value })} />
            </Field>
            <Field label="Título SEO" hint="si lo dejas vacío se usa el título" extra={<Counter value={form.metaTitle} field="metaTitle" />}>
              <input className={inputCls} value={form.metaTitle} maxLength={120}
                placeholder={data.title} onChange={(e) => set({ metaTitle: e.target.value })} />
            </Field>
            <Field label="Meta descripción" extra={<Counter value={form.metaDescription} field="metaDescription" />}>
              <textarea className={inputCls} rows={3} value={form.metaDescription} maxLength={300}
                placeholder="Resumen de 120–155 caracteres con la palabra clave y una invitación a leer."
                onChange={(e) => set({ metaDescription: e.target.value })} />
            </Field>
            <Field label="Slug (URL)">
              <input className={inputCls} value={form.slug} maxLength={200}
                placeholder="ventas-b2b-con-ia" onChange={(e) => set({ slug: e.target.value })} />
            </Field>
            <GooglePreview title={form.metaTitle || data.title} slug={form.slug} description={form.metaDescription} />
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <Button size="sm" variant="secondary" icon={<Sparkles size={13} />} loading={suggest.isPending}
                onClick={() => suggest.mutate()}>
                Sugerir con IA
              </Button>
              <span className="flex items-center gap-2">
                {dirty && <span className="text-xs text-amber-600">Sin guardar</span>}
                <Button size="sm" variant="teal" icon={<Save size={13} />} loading={save.isPending}
                  disabled={!dirty} onClick={() => save.mutate(form)}>
                  Guardar y evaluar
                </Button>
              </span>
            </div>
            {suggestions && (
              <Suggestions data={suggestions} onClose={() => setSuggestions(null)}
                onUse={(patch) => set(Object.fromEntries(Object.entries(patch).filter(([, v]) => v)))} />
            )}
          </div>

          <div className="space-y-3">
            <div className="grid grid-cols-4 gap-2 text-center">
              {[
                ['Palabras', report.stats.words],
                ['Densidad', `${report.stats.keywordDensity.toFixed(1)} %`],
                ['Legibilidad', report.stats.readability ?? '—'],
                ['Lectura', `${report.stats.readingMinutes} min`],
              ].map(([label, value]) => (
                <div key={label} className="rounded-lg bg-gray-50 py-2">
                  <p className="text-sm font-semibold text-gray-800">{value}</p>
                  <p className="text-[11px] text-gray-500">{label}</p>
                </div>
              ))}
            </div>
            <ul className="space-y-1.5 max-h-[420px] overflow-y-auto pr-1">
              {checks.map((c) => {
                const st = STATUS[c.status]
                const Icon = st.icon
                return (
                  <li key={c.id} className="flex gap-2">
                    <Icon size={15} className={clsx('mt-0.5 flex-shrink-0', st.cls)} />
                    <div className="min-w-0">
                      <p className="text-xs text-gray-800"><span className="font-medium">{c.label}:</span> {c.message}</p>
                      {c.suggestion && c.status !== 'pass' && <p className="text-xs text-gray-500">{c.suggestion}</p>}
                    </div>
                  </li>
                )
              })}
            </ul>
          </div>
        </div>
      )}
    </div>
  )
}
