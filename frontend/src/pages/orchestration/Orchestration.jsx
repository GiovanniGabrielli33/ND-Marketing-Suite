/**
 * Orchestration — RF-MKT-03: "Coordinar múltiples agentes especializados
 * (investigación, redacción, revisión SEO, diseño) que colaboren en una misma
 * pieza de contenido, con traspaso claro entre etapas."
 *
 * Brief form to start a run + the list of past runs. Each run opens in RunDetail
 * (the timeline of the four agents and what each one handed to the next).
 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { Workflow, Play, Plus, X, ChevronRight, Info } from 'lucide-react'

import { booksApi, orchestrationApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import { AGENT_ICON, RUN_STATUS, ACTIVE, LANGUAGES, TONES, fmtWhen } from './orchestrationUtils'

const inputCls = 'w-full px-3 py-2 text-sm border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary-500'
const EMPTY = { topic: '', audience: '', focusKeyword: '', keywords: '', instructions: '', urls: [''], bookId: '',
  language: 'Español', tone: 'professional', pauseAfterResearch: false }

function Field({ label, hint, children }) {
  return (
    <label className="block space-y-1">
      <span className="text-xs font-medium text-gray-600">{label}{hint && <span className="font-normal text-gray-400"> · {hint}</span>}</span>
      {children}
    </label>
  )
}

function Pipeline({ stages = [], small }) {
  return (
    <div className="flex items-center gap-1">
      {stages.map((s, i) => {
        const Icon = AGENT_ICON[s.key]
        return (
          <span key={s.key} className="flex items-center gap-1">
            <span title={`${s.agent}: ${s.status}`} className={clsx('rounded-full flex items-center justify-center',
              small ? 'w-6 h-6' : 'w-8 h-8',
              s.status === 'done' && 'bg-emerald-100 text-emerald-700',
              s.status === 'running' && 'bg-sky-100 text-sky-700 animate-pulse',
              s.status === 'failed' && 'bg-red-100 text-red-700',
              (s.status === 'pending' || s.status === 'skipped') && 'bg-gray-100 text-gray-400')}>
              <Icon size={small ? 12 : 15} />
            </span>
            {i < stages.length - 1 && <ChevronRight size={12} className="text-gray-300" />}
          </span>
        )
      })}
    </div>
  )
}
export { Pipeline }

function NewRunForm({ onCreated }) {
  const [f, setF] = useState(EMPTY)
  const set = (patch) => setF((v) => ({ ...v, ...patch }))
  const { data: books = [] } = useQuery({
    queryKey: ['books', 'for-orchestration'],
    queryFn: () => booksApi.list({ limit: 100 }).then((r) => r.data?.data ?? r.data?.items ?? []),
  })
  const create = useMutation({
    mutationFn: () => orchestrationApi.create({
      topic: f.topic.trim(), audience: f.audience.trim(), focusKeyword: f.focusKeyword.trim(),
      keywords: f.keywords.split(',').map((k) => k.trim()).filter(Boolean),
      instructions: f.instructions.trim(), urls: f.urls.map((u) => u.trim()).filter(Boolean),
      bookId: f.bookId || null, language: f.language, tone: f.tone, pauseAfterResearch: f.pauseAfterResearch,
    }).then((r) => r.data),
    onSuccess: (run) => { toast.success('Los agentes empezaron a trabajar.'); setF(EMPTY); onCreated(run) },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo iniciar la corrida.')),
  })
  const urlsOk = f.urls.every((u) => !u.trim() || /^https?:\/\/\S+\.\S+/.test(u.trim()))

  return (
    <form className="bg-white rounded-xl border border-gray-100 shadow-card p-5 space-y-4"
      onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
      <div>
        <h2 className="text-base font-semibold text-gray-900">Nuevo artículo con el equipo de agentes</h2>
        <p className="text-xs text-gray-500 mt-0.5">Investigador → Redactor → Revisor SEO → Diseñador. Tarda unos minutos.</p>
      </div>
      <Field label="Tema *">
        <input className={inputCls} value={f.topic} maxLength={300} required
          placeholder="Ej.: Cómo calificar leads B2B con IA en pymes" onChange={(e) => set({ topic: e.target.value })} />
      </Field>
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Audiencia">
          <input className={inputCls} value={f.audience} maxLength={300}
            placeholder="Ej.: gerentes comerciales de pymes" onChange={(e) => set({ audience: e.target.value })} />
        </Field>
        <Field label="Palabra clave principal" hint="si la dejas vacía la propone el investigador">
          <input className={inputCls} value={f.focusKeyword} maxLength={100}
            placeholder="Ej.: calificar leads" onChange={(e) => set({ focusKeyword: e.target.value })} />
        </Field>
      </div>
      <Field label="Palabras clave secundarias" hint="separadas por coma">
        <input className={inputCls} value={f.keywords} onChange={(e) => set({ keywords: e.target.value })} />
      </Field>
      <Field label="Indicaciones para los agentes">
        <textarea className={inputCls} rows={2} maxLength={2000} value={f.instructions}
          placeholder="Ej.: enfocado en equipos de 5 a 20 vendedores; cerrar invitando a una demo."
          onChange={(e) => set({ instructions: e.target.value })} />
      </Field>

      <div className="rounded-lg bg-slate-50 p-3 space-y-3">
        <p className="text-xs font-semibold text-slate-700">Fuentes del investigador</p>
        <Field label="Libro de la biblioteca" hint="opcional">
          <select className={inputCls} value={f.bookId} onChange={(e) => set({ bookId: e.target.value })}>
            <option value="">— Ninguno —</option>
            {books.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
          </select>
        </Field>
        <div className="space-y-1.5">
          <span className="text-xs font-medium text-gray-600">Páginas de referencia <span className="font-normal text-gray-400">· hasta 3 URLs públicas</span></span>
          {f.urls.map((u, i) => (
            <div key={i} className="flex gap-2">
              <input className={inputCls} value={u} placeholder="https://…"
                onChange={(e) => set({ urls: f.urls.map((x, j) => (j === i ? e.target.value : x)) })} />
              {f.urls.length > 1 && (
                <button type="button" aria-label="Quitar URL" className="p-2 text-gray-400 hover:text-gray-600"
                  onClick={() => set({ urls: f.urls.filter((_, j) => j !== i) })}><X size={14} /></button>
              )}
            </div>
          ))}
          {f.urls.length < 3 && (
            <button type="button" className="inline-flex items-center gap-1 text-xs text-primary-600 hover:underline"
              onClick={() => set({ urls: [...f.urls, ''] })}><Plus size={12} /> Agregar URL</button>
          )}
        </div>
        <p className="flex gap-1.5 text-[11px] text-slate-500">
          <Info size={12} className="flex-shrink-0 mt-0.5" />
          El investigador solo usa estas fuentes y el brief: no busca en internet por su cuenta, así cada dato tiene de dónde salió.
        </p>
      </div>

      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Idioma">
          <select className={inputCls} value={f.language} onChange={(e) => set({ language: e.target.value })}>
            {LANGUAGES.map((l) => <option key={l}>{l}</option>)}
          </select>
        </Field>
        <Field label="Tono">
          <select className={inputCls} value={f.tone} onChange={(e) => set({ tone: e.target.value })}>
            {TONES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
          </select>
        </Field>
      </div>
      <label className="flex items-start gap-2 text-sm text-gray-700">
        <input type="checkbox" className="mt-0.5" checked={f.pauseAfterResearch}
          onChange={(e) => set({ pauseAfterResearch: e.target.checked })} />
        <span>Pausar después de la investigación para revisar el dossier antes de redactar</span>
      </label>
      <div className="flex justify-end">
        <Button type="submit" variant="primary" icon={<Play size={14} />} loading={create.isPending}
          disabled={f.topic.trim().length < 3 || !urlsOk}>
          Iniciar agentes
        </Button>
      </div>
    </form>
  )
}

export default function Orchestration() {
  const navigate = useNavigate()
  const { data, isLoading } = useQuery({
    queryKey: ['orchestration', 'runs'],
    queryFn: () => orchestrationApi.list().then((r) => r.data),
    refetchInterval: (q) => (q.state.data?.items?.some((r) => ACTIVE.includes(r.status)) ? 4000 : false),
  })
  const runs = data?.items ?? []

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="mb-5">
        <h1 className="text-xl font-bold text-gray-900 flex items-center gap-2"><Workflow size={20} /> Orquestación de agentes</h1>
        <p className="text-sm text-gray-500 mt-0.5">
          Cuatro agentes especializados trabajan sobre la misma pieza y cada uno le pasa su entregable al siguiente.
        </p>
      </div>
      <div className="grid lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] gap-5 items-start">
        <NewRunForm onCreated={(run) => navigate(`/orchestration/${run.id}`)} />
        <div className="bg-white rounded-xl border border-gray-100 shadow-card">
          <p className="px-4 py-3 text-sm font-semibold text-gray-800 border-b border-gray-50">Corridas</p>
          {isLoading ? <p className="p-4 text-sm text-gray-400">Cargando…</p>
            : runs.length === 0 ? <p className="p-6 text-sm text-gray-400 text-center">Todavía no hay corridas.</p>
              : (
                <ul className="divide-y divide-gray-50">
                  {runs.map((r) => {
                    const st = RUN_STATUS[r.status] ?? RUN_STATUS.queued
                    return (
                      <li key={r.id}>
                        <button type="button" onClick={() => navigate(`/orchestration/${r.id}`)}
                          className="w-full text-left px-4 py-3 hover:bg-gray-50 space-y-1.5">
                          <span className="flex items-center justify-between gap-2">
                            <span className="text-sm font-medium text-gray-900 truncate">{r.brief?.topic}</span>
                            <span className={clsx('px-2 py-0.5 rounded-full text-[11px] font-medium whitespace-nowrap', st.cls)}>{st.label}</span>
                          </span>
                          <span className="flex items-center justify-between gap-2">
                            <Pipeline stages={r.stages} small />
                            <span className="text-[11px] text-gray-400">{fmtWhen(r.createdAt)}</span>
                          </span>
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
        </div>
      </div>
    </div>
  )
}
