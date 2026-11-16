/**
 * RunDetail — RF-MKT-03: one run of the agent team as a timeline.
 * Each stage shows its agent, status, time, the hand-off note to the next agent
 * and its deliverable (dossier, draft, SEO review, visuals). While the run waits
 * after the research stage the dossier can be edited before writing starts.
 */
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import {
  ArrowLeft, CheckCircle2, XCircle, Loader2, Clock, ArrowDown, ExternalLink, RotateCcw, Play, Save, Trash2,
  AlertTriangle, Image as ImageIcon,
} from 'lucide-react'

import { orchestrationApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import { AGENT_ICON, RUN_STATUS, ACTIVE, duration, fmtWhen } from './orchestrationUtils'

const inputCls = 'w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary-500'
const lines = (text) => text.split('\n').map((l) => l.trim()).filter(Boolean)

function List({ title, items }) {
  if (!items?.length) return null
  return (
    <div>
      <p className="text-[11px] font-semibold uppercase tracking-wide text-gray-400 mb-1">{title}</p>
      <ul className="list-disc pl-5 space-y-0.5 text-sm text-gray-700">{items.map((i, k) => <li key={k}>{i}</li>)}</ul>
    </div>
  )
}

function DossierView({ d }) {
  const src = Object.fromEntries((d.sources ?? []).map((s) => [s.id, s]))
  return (
    <div className="space-y-3">
      <div className="grid sm:grid-cols-2 gap-3 text-sm">
        <p><span className="text-gray-500">Palabra clave:</span> <b>{d.focusKeyword || '—'}</b></p>
        {d.secondaryKeywords?.length > 0 && <p><span className="text-gray-500">Secundarias:</span> {d.secondaryKeywords.join(', ')}</p>}
        {d.audience && <p className="sm:col-span-2"><span className="text-gray-500">Audiencia:</span> {d.audience}</p>}
      </div>
      <p className="text-sm text-gray-800 bg-indigo-50/60 rounded-lg px-3 py-2"><span className="font-semibold">Ángulo:</span> {d.angle}</p>
      <div className="grid sm:grid-cols-2 gap-4">
        <List title="Puntos clave" items={d.keyPoints} />
        <List title="Estructura propuesta" items={d.outline} />
        <List title="Dolores de la audiencia" items={d.audiencePains} />
      </div>
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-wide text-gray-400 mb-1">Datos con fuente</p>
        {d.facts?.length ? (
          <ul className="space-y-1">
            {d.facts.map((f, i) => (
              <li key={i} className="text-sm text-gray-700">
                {f.fact} <span className="text-xs text-indigo-600">[{src[f.source]?.title ?? f.source}]</span>
              </li>
            ))}
          </ul>
        ) : <p className="text-sm text-gray-500">Sin datos con cifras: el artículo no usará estadísticas.</p>}
      </div>
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-wide text-gray-400 mb-1">Fuentes</p>
        <ul className="text-xs text-gray-600 space-y-0.5">
          {(d.sources ?? []).map((s) => (
            <li key={s.id}>
              <b>{s.id}</b> · {s.url ? <a href={s.url} target="_blank" rel="noreferrer noopener" className="text-primary-600 hover:underline">{s.title}</a> : s.title}
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}

function DossierEditor({ run }) {
  const qc = useQueryClient()
  const d = run.stages[0].output
  const [f, setF] = useState(null)
  useEffect(() => {
    setF({ focusKeyword: d.focusKeyword ?? '', angle: d.angle ?? '', keyPoints: (d.keyPoints ?? []).join('\n'),
      outline: (d.outline ?? []).join('\n'), audiencePains: (d.audiencePains ?? []).join('\n'), facts: d.facts ?? [] })
  }, [run.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const save = useMutation({
    mutationFn: () => orchestrationApi.editDossier(run.id, {
      focusKeyword: f.focusKeyword, angle: f.angle, keyPoints: lines(f.keyPoints), outline: lines(f.outline),
      audiencePains: lines(f.audiencePains), facts: f.facts,
    }).then((r) => r.data),
    onSuccess: (data) => { qc.setQueryData(['orchestration', 'run', run.id], data); toast.success('Dossier actualizado.') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo guardar el dossier.')),
  })
  const go = useMutation({
    mutationFn: async () => { await save.mutateAsync(); return orchestrationApi.continue(run.id).then((r) => r.data) },
    onSuccess: (data) => { qc.setQueryData(['orchestration', 'run', run.id], data); toast.success('El redactor empezó a escribir.') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo continuar.')),
  })
  if (!f) return null
  const set = (patch) => setF((v) => ({ ...v, ...patch }))
  const src = Object.fromEntries((d.sources ?? []).map((s) => [s.id, s.title]))
  const okLists = lines(f.keyPoints).length >= 2 && lines(f.outline).length >= 3 && f.angle.trim().length >= 10
  return (
    <div className="space-y-3">
      <p className="text-xs text-amber-800 bg-amber-50 rounded-lg px-3 py-2">
        La corrida está pausada. Ajusta lo que quieras: el redactor usará este dossier tal como quede.
      </p>
      <label className="block space-y-1"><span className="text-xs font-medium text-gray-600">Palabra clave</span>
        <input className={inputCls} value={f.focusKeyword} maxLength={100} onChange={(e) => set({ focusKeyword: e.target.value })} /></label>
      <label className="block space-y-1"><span className="text-xs font-medium text-gray-600">Ángulo</span>
        <textarea className={inputCls} rows={2} maxLength={600} value={f.angle} onChange={(e) => set({ angle: e.target.value })} /></label>
      <div className="grid sm:grid-cols-3 gap-3">
        {[['keyPoints', 'Puntos clave (uno por línea, mín. 2)'], ['outline', 'Estructura (una sección por línea, mín. 3)'],
          ['audiencePains', 'Dolores de la audiencia']].map(([k, label]) => (
          <label key={k} className="block space-y-1"><span className="text-xs font-medium text-gray-600">{label}</span>
            <textarea className={inputCls} rows={6} value={f[k]} onChange={(e) => set({ [k]: e.target.value })} /></label>
        ))}
      </div>
      <div>
        <p className="text-xs font-medium text-gray-600 mb-1">Datos con fuente (puedes quitar los que no quieras usar)</p>
        {f.facts.length === 0 && <p className="text-xs text-gray-400">Sin datos.</p>}
        <ul className="space-y-1">
          {f.facts.map((fact, i) => (
            <li key={i} className="flex items-start gap-2 text-sm text-gray-700">
              <span className="flex-1">{fact.fact} <span className="text-xs text-indigo-600">[{src[fact.source] ?? fact.source}]</span></span>
              <button type="button" aria-label="Quitar dato" className="p-1 text-gray-400 hover:text-red-600"
                onClick={() => set({ facts: f.facts.filter((_, j) => j !== i) })}><Trash2 size={13} /></button>
            </li>
          ))}
        </ul>
      </div>
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="secondary" icon={<Save size={13} />} loading={save.isPending && !go.isPending}
          disabled={!okLists} onClick={() => save.mutate()}>Guardar cambios</Button>
        <Button size="sm" variant="teal" icon={<Play size={13} />} loading={go.isPending}
          disabled={!okLists} onClick={() => go.mutate()}>Continuar con la redacción</Button>
      </div>
    </div>
  )
}

function StageOutput({ stage, run }) {
  const o = stage.output
  if (!o) return null
  if (stage.key === 'research') {
    return run.status === 'waiting_review' ? <DossierEditor run={run} /> : <DossierView d={o} />
  }
  if (stage.key === 'writing') {
    return (
      <div className="space-y-2 text-sm text-gray-700">
        <p><span className="text-gray-500">Título:</span> <b>{o.title}</b> · {o.words} palabras</p>
        {o.unsupportedFigures?.length > 0 && (
          <p className="flex gap-1.5 text-xs text-amber-800 bg-amber-50 rounded-lg px-3 py-2">
            <AlertTriangle size={13} className="flex-shrink-0 mt-0.5" />
            Cifras sin respaldo en las fuentes, revísalas: {o.unsupportedFigures.join(', ')}
          </p>
        )}
      </div>
    )
  }
  if (stage.key === 'seo') {
    const up = o.scoreAfter - o.scoreBefore
    return (
      <div className="space-y-3 text-sm text-gray-700">
        <div className="flex items-center gap-3">
          <span className="text-2xl font-bold text-gray-400">{o.scoreBefore}</span>
          <span className="text-gray-300">→</span>
          <span className={clsx('text-2xl font-bold', o.scoreAfter >= 80 ? 'text-emerald-600' : o.scoreAfter >= 50 ? 'text-amber-600' : 'text-red-600')}>{o.scoreAfter}</span>
          <span className="text-xs text-gray-500">
            {up > 0 ? `+${up} puntos` : 'sin cambio'} ·{' '}
            {o.rewritten ? `texto corregido (${o.scoreText ?? '—'} solo por el texto)`
              : o.rounds ? `${o.rounds} reescritura${o.rounds === 1 ? '' : 's'} descartada${o.rounds === 1 ? '' : 's'}`
                : 'el texto no necesitó corrección'}
            {' '}· metadatos incluidos
          </span>
        </div>
        {o.seo?.metaTitle && (
          <div className="rounded-lg border border-gray-100 p-3">
            <p className="text-xs text-gray-500">noondalton.com › blog › {o.seo.slug}</p>
            <p className="text-[16px] text-[#1a0dab]">{o.seo.metaTitle}</p>
            <p className="text-[13px] text-gray-600">{o.seo.metaDescription}</p>
          </div>
        )}
        {o.metaError && <p className="text-xs text-amber-700">Sin metadatos: {o.metaError}</p>}
        {o.pending?.length > 0 && <List title="Quedó por mejorar (revísalo en el panel SEO del artículo)" items={o.pending} />}
      </div>
    )
  }
  return (
    <div className="space-y-3 text-sm text-gray-700">
      <p>Infografía de <b>{o.infographicSections}</b> secciones.</p>
      {o.featuredImage?.concept && (
        <div className="flex gap-2 rounded-lg bg-gray-50 p-3">
          <ImageIcon size={16} className="text-gray-400 flex-shrink-0 mt-0.5" />
          <div><p className="font-medium text-gray-800">Imagen destacada</p><p>{o.featuredImage.concept}</p>
            {o.featuredImage.alt && <p className="text-xs text-gray-500">alt: «{o.featuredImage.alt}»</p>}</div>
        </div>
      )}
      {o.imageSuggestions?.map((s, i) => (
        <div key={i} className="flex gap-2 rounded-lg bg-gray-50 p-3">
          <ImageIcon size={16} className="text-gray-400 flex-shrink-0 mt-0.5" />
          <div><p className="font-medium text-gray-800">Después de «{s.afterHeading}»</p><p>{s.description}</p>
            {s.alt && <p className="text-xs text-gray-500">alt: «{s.alt}»</p>}</div>
        </div>
      ))}
    </div>
  )
}

function StageCard({ stage, run, next, defaultOpen }) {
  const [open, setOpen] = useState(defaultOpen)
  useEffect(() => { if (defaultOpen) setOpen(true) }, [defaultOpen])
  const Icon = AGENT_ICON[stage.key]
  const status = {
    pending: { icon: Clock, cls: 'text-gray-400', label: 'En espera' },
    running: { icon: Loader2, cls: 'text-sky-600 animate-spin', label: 'Trabajando…' },
    done:    { icon: CheckCircle2, cls: 'text-emerald-600', label: 'Listo' },
    failed:  { icon: XCircle, cls: 'text-red-600', label: 'Falló' },
    skipped: { icon: Clock, cls: 'text-gray-300', label: 'Omitido' },
  }[stage.status] ?? { icon: Clock, cls: 'text-gray-400', label: stage.status }
  const SIcon = status.icon
  return (
    <div className={clsx('rounded-xl border bg-white', stage.status === 'running' ? 'border-sky-200 shadow-card' : 'border-gray-100')}>
      <button type="button" disabled={!stage.output} onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center gap-3 px-4 py-3 text-left disabled:cursor-default">
        <span className={clsx('w-9 h-9 rounded-lg flex items-center justify-center flex-shrink-0',
          stage.status === 'done' ? 'bg-emerald-50 text-emerald-700' : stage.status === 'failed' ? 'bg-red-50 text-red-700'
            : stage.status === 'running' ? 'bg-sky-50 text-sky-700' : 'bg-gray-50 text-gray-400')}>
          <Icon size={17} />
        </span>
        <span className="flex-1 min-w-0">
          <span className="block text-sm font-semibold text-gray-900">{stage.agent} <span className="font-normal text-gray-400">· {stage.label}</span></span>
          <span className="flex items-center gap-1 text-xs text-gray-500">
            <SIcon size={12} className={status.cls} /> {status.label}{duration(stage) && ` · ${duration(stage)}`}
          </span>
        </span>
        {stage.output && <span className="text-xs text-primary-600">{open ? 'Ocultar' : 'Ver entregable'}</span>}
      </button>
      {stage.error && <p className="mx-4 mb-3 text-xs text-red-700 bg-red-50 rounded-lg px-3 py-2">{stage.error}</p>}
      {open && stage.output && <div className="border-t border-gray-100 p-4"><StageOutput stage={stage} run={run} /></div>}
      {stage.summary && (
        <div className="border-t border-dashed border-gray-200 px-4 py-2.5 bg-gray-50/60 rounded-b-xl">
          <p className="text-xs text-gray-600">
            <span className="font-semibold text-gray-700">{next ? `Traspaso → ${next.agent}:` : 'Entrega final:'}</span> {stage.summary}
          </p>
        </div>
      )}
    </div>
  )
}

export default function RunDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { data: run, isLoading, isError } = useQuery({
    queryKey: ['orchestration', 'run', id],
    queryFn: () => orchestrationApi.get(id).then((r) => r.data),
    refetchInterval: (q) => (ACTIVE.includes(q.state.data?.status) ? 3000 : false),
  })
  const retry = useMutation({
    mutationFn: () => orchestrationApi.retry(id).then((r) => r.data),
    onSuccess: (data) => qc.setQueryData(['orchestration', 'run', id], data),
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo reintentar.')),
  })
  const remove = useMutation({
    mutationFn: () => orchestrationApi.remove(id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['orchestration', 'runs'] }); navigate('/orchestration') },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo eliminar.')),
  })

  if (isLoading) return <p className="p-6 text-sm text-gray-400">Cargando…</p>
  if (isError || !run) return <p className="p-6 text-sm text-red-600">No se encontró la corrida.</p>
  const st = RUN_STATUS[run.status] ?? RUN_STATUS.queued
  const failed = run.stages.find((s) => s.status === 'failed')

  return (
    <div className="p-6 max-w-4xl mx-auto">
      <Link to="/orchestration" className="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-700 mb-3">
        <ArrowLeft size={14} /> Orquestación
      </Link>
      <div className="flex items-start justify-between gap-3 mb-5 flex-wrap">
        <div className="min-w-0">
          <h1 className="text-xl font-bold text-gray-900">{run.brief.topic}</h1>
          <p className="text-xs text-gray-500 mt-1">
            {[fmtWhen(run.createdAt), run.brief.language].filter(Boolean).join(' · ')}
            {run.brief.audience && ` · ${run.brief.audience}`}
            {run.brief.bookTitle && ` · Libro: ${run.brief.bookTitle}`}
            {run.brief.urls?.length > 0 && ` · ${run.brief.urls.length} URL${run.brief.urls.length > 1 ? 's' : ''}`}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className={clsx('px-2.5 py-1 rounded-full text-xs font-medium', st.cls)}>{st.label}</span>
          {!ACTIVE.includes(run.status) && (
            <Button size="sm" variant="ghost" icon={<Trash2 size={13} />} loading={remove.isPending}
              onClick={() => { if (window.confirm('¿Eliminar el registro de esta corrida? El artículo y la infografía se conservan.')) remove.mutate() }}>
              Eliminar
            </Button>
          )}
        </div>
      </div>

      {run.status === 'done' && (
        <div className="mb-4 rounded-xl bg-emerald-50 border border-emerald-100 px-4 py-3 flex items-center justify-between gap-3 flex-wrap">
          <p className="text-sm text-emerald-800">
            <b>Pieza lista.</b> El artículo quedó en Contenido IA <b>pendiente de revisión</b>: revísalo y apruébalo antes de publicarlo.
          </p>
          <span className="flex gap-2">
            {run.assetId && <Link to={`/assets?open=${run.assetId}`} className="inline-flex items-center gap-1 text-sm font-medium text-emerald-800 hover:underline"><ExternalLink size={13} /> Artículo</Link>}
            {run.infographicAssetId && <Link to={`/assets?open=${run.infographicAssetId}`} className="inline-flex items-center gap-1 text-sm font-medium text-emerald-800 hover:underline"><ExternalLink size={13} /> Infografía</Link>}
          </span>
        </div>
      )}
      {failed && run.status === 'failed' && (
        <div className="mb-4 rounded-xl bg-red-50 border border-red-100 px-4 py-3 flex items-center justify-between gap-3 flex-wrap">
          <p className="text-sm text-red-800">{run.error}. El trabajo de las etapas anteriores está guardado.</p>
          <Button size="sm" variant="secondary" icon={<RotateCcw size={13} />} loading={retry.isPending} onClick={() => retry.mutate()}>
            Reintentar desde {failed.agent}
          </Button>
        </div>
      )}

      <div className="space-y-1">
        {run.stages.map((s, i) => (
          <div key={s.key}>
            <StageCard stage={s} run={run} next={run.stages[i + 1]}
              defaultOpen={s.key === 'research' && run.status === 'waiting_review'} />
            {i < run.stages.length - 1 && <div className="flex justify-center py-1"><ArrowDown size={16} className="text-gray-300" /></div>}
          </div>
        ))}
      </div>
    </div>
  )
}
