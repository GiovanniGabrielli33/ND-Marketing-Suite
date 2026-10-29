/**
 * CampaignDetail — RF-MKT-12: one campaign with its objectives, schedule
 * (milestones) and associated content.
 */
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import {
  ArrowLeft, Pencil, Trash2, Plus, CalendarDays, Target, Flag, Layers,
  BookOpen, FileText, Image, X, ExternalLink,
} from 'lucide-react'

import { campaignsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import { Spinner } from '@/components/ui/Spinner'
import CampaignFormModal from './CampaignFormModal'
import AddContentModal from './AddContentModal'
import { StatusBadge, ProgressBar, inputCls } from './CampaignBits'
import {
  STATUS, STATUS_KEYS, ITEM_TYPE_LABEL,
  formatDate, formatRange, sortMilestones, milestoneState, milestoneCounts,
  objectiveProgress, pct,
} from './campaignUtils'

const ITEM_ICON = { book: BookOpen, chapter: FileText, asset: Image }

const MILESTONE_BADGE = {
  overdue: { label: 'Atrasado', cls: 'bg-red-100 text-red-700' },
  soon:    { label: 'Próximo',  cls: 'bg-yellow-100 text-yellow-700' },
}

function Section({ icon: Icon, title, actions, children }) {
  return (
    <section className="bg-white rounded-2xl border border-gray-100 shadow-card p-5">
      <div className="flex items-center justify-between mb-4 gap-2">
        <h2 className="flex items-center gap-2 text-base font-semibold text-gray-900">
          <Icon size={16} className="text-gray-400" /> {title}
        </h2>
        {actions}
      </div>
      {children}
    </section>
  )
}

// ── Objective row: "valor actual" is editable in place ────────────────────────
function ObjectiveRow({ objective, campaignId, saving, onSaveCurrent }) {
  const [draft, setDraft] = useState(objective.currentValue ?? '')
  const ratio = objectiveProgress(objective)
  const hasTarget = objective.targetValue !== null && objective.targetValue !== undefined

  const commit = () => {
    const next = draft === '' ? null : Number(draft)
    if (next !== null && (!Number.isFinite(next) || next < 0)) {
      toast.error('El valor actual debe ser un número igual o mayor que 0.')
      setDraft(objective.currentValue ?? '')
      return
    }
    if (next === (objective.currentValue ?? null)) return
    onSaveCurrent(objective.id, next)
  }

  return (
    <li className="space-y-1.5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm text-gray-800">{objective.title}</p>
          {objective.metric && <p className="text-xs text-gray-400">{objective.metric}</p>}
          {/* RF-MKT-11: the value comes from the analytics of the campaign's publications */}
          {objective.autoTracked && (
            <Link to={`/analytics?campaign=${campaignId}`} className="text-[11px] text-teal-600 hover:underline">
              Automático desde la analítica
            </Link>
          )}
        </div>
        <div className="flex items-center gap-1.5 text-sm text-gray-500 flex-shrink-0">
          {objective.autoTracked ? (
            <span className="font-semibold text-gray-800 tabular-nums">{Number(objective.currentValue).toLocaleString('es-CL')}</span>
          ) : (
          <input
            type="number" min="0" step="any" value={draft} disabled={saving}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
            aria-label={`Valor actual de ${objective.title}`}
            className="w-20 border border-gray-200 rounded-md px-2 py-1 text-sm text-right focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
          )}
          {hasTarget && <span>/ {objective.targetValue}</span>}
        </div>
      </div>
      {ratio !== null && (
        <div className="flex items-center gap-2">
          <ProgressBar ratio={ratio} label={`Avance de ${objective.title}`} />
          <span className="text-xs text-gray-400 w-9 text-right">{pct(ratio)}</span>
        </div>
      )}
    </li>
  )
}

export default function CampaignDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [adding, setAdding] = useState(false)
  const [deleting, setDeleting] = useState(false)

  const { data: campaign, isLoading, isError, error } = useQuery({
    queryKey: ['campaign', id],
    queryFn: () => campaignsApi.get(id).then((r) => r.data),
  })

  // Every mutation returns the full updated campaign → drop it straight in the cache.
  const onUpdated = ({ data }) => {
    qc.setQueryData(['campaign', id], data)
    qc.invalidateQueries({ queryKey: ['campaigns'] })
  }
  const onFail = (fallback) => (err) => toast.error(getErrorMessage(err, fallback))

  const statusMut = useMutation({
    mutationFn: (status) => campaignsApi.update(id, { status }),
    onSuccess: onUpdated, onError: onFail('No se pudo cambiar el estado.'),
  })
  // Optimistic: the checkbox flips at once; rolled back if the request fails.
  const toggleMut = useMutation({
    mutationFn: ({ mid, done }) => campaignsApi.toggleMilestone(id, mid, done),
    onMutate: async ({ mid, done }) => {
      await qc.cancelQueries({ queryKey: ['campaign', id] })
      const previous = qc.getQueryData(['campaign', id])
      if (previous) {
        qc.setQueryData(['campaign', id], {
          ...previous,
          milestones: previous.milestones.map((m) => (m.id === mid ? { ...m, done } : m)),
        })
      }
      return { previous }
    },
    onSuccess: onUpdated,
    onError: (err, _vars, ctx) => {
      if (ctx?.previous) qc.setQueryData(['campaign', id], ctx.previous)
      toast.error(getErrorMessage(err, 'No se pudo actualizar el hito.'))
    },
  })
  const objectiveMut = useMutation({
    mutationFn: ({ oid, value }) => campaignsApi.update(id, {
      // Lists replace on the server, so send all of them with the one change.
      objectives: campaign.objectives.map((o) => (o.id === oid ? { ...o, currentValue: value } : o)),
    }),
    onSuccess: onUpdated, onError: onFail('No se pudo guardar el valor actual.'),
  })
  const removeItemMut = useMutation({
    mutationFn: (itemId) => campaignsApi.removeItem(id, itemId),
    onSuccess: (res) => { toast.success('Contenido quitado de la campaña'); onUpdated(res) },
    onError: onFail('No se pudo quitar el contenido.'),
  })
  const deleteMut = useMutation({
    mutationFn: () => campaignsApi.delete(id),
    onSuccess: () => {
      toast.success('Campaña eliminada')
      qc.removeQueries({ queryKey: ['campaign', id] })
      // Drop it from any cached list right away so it doesn't flash back in on the list page.
      qc.setQueriesData({ queryKey: ['campaigns'] }, (old) => (
        old?.items ? { ...old, items: old.items.filter((c) => c.id !== id), total: Math.max(0, (old.total ?? 1) - 1) } : old
      ))
      qc.invalidateQueries({ queryKey: ['campaigns'] })
      navigate('/campaigns', { replace: true })
    },
    onError: onFail('No se pudo eliminar la campaña.'),
  })

  if (isLoading) return <div className="flex justify-center py-24"><Spinner /></div>

  if (isError || !campaign) {
    const notFound = error?.response?.status === 404
    return (
      <div className="p-8 text-center text-gray-400">
        <p className="mb-3 text-sm">{notFound ? 'La campaña no existe o fue eliminada.' : 'No se pudo cargar la campaña.'}</p>
        <Link to="/campaigns" className="text-sm text-primary-600 hover:underline">Volver a campañas</Link>
      </div>
    )
  }

  const milestones = sortMilestones(campaign.milestones)
  const counts = milestoneCounts(milestones)
  const objectives = campaign.objectives || []
  const items = campaign.items || []

  return (
    <div className="p-6 max-w-5xl mx-auto space-y-5">
      <Link to="/campaigns" className="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-700">
        <ArrowLeft size={14} /> Campañas
      </Link>

      {/* Header */}
      <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-5 space-y-3">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div className="min-w-0">
            <h1 className="text-2xl font-bold text-gray-900 break-words">{campaign.name}</h1>
            <p className="flex items-center gap-1.5 text-sm text-gray-500 mt-1">
              <CalendarDays size={14} className="text-gray-400" /> {formatRange(campaign.startDate, campaign.endDate)}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" icon={<Pencil size={13} />} onClick={() => setEditing(true)}>Editar</Button>
            <Button variant="ghost" size="sm" icon={<Trash2 size={13} />} className="text-red-600 hover:bg-red-50"
              onClick={() => setDeleting(true)}>Eliminar</Button>
          </div>
        </div>

        <div className="flex items-center gap-3 flex-wrap">
          <StatusBadge status={campaign.status} />
          <select
            aria-label="Cambiar estado"
            className={clsx(inputCls, '!w-auto !py-1 text-xs')}
            value={campaign.status}
            disabled={statusMut.isPending}
            onChange={(e) => statusMut.mutate(e.target.value)}
          >
            {STATUS_KEYS.map((k) => <option key={k} value={k}>{STATUS[k].label}</option>)}
          </select>
          {campaign.channels?.map((ch) => (
            <span key={ch} className="text-xs px-2 py-0.5 rounded-full bg-gray-100 text-gray-500">{ch}</span>
          ))}
        </div>

        {campaign.description && <p className="text-sm text-gray-600 whitespace-pre-line">{campaign.description}</p>}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        {/* Schedule */}
        <Section icon={Flag} title="Cronograma">
          {milestones.length === 0 ? (
            <p className="text-sm text-gray-400">Sin hitos. Agrégalos desde “Editar”.</p>
          ) : (
            <>
              <div className="flex items-center gap-2 mb-4">
                <ProgressBar ratio={counts.ratio} label={`Hitos completados ${pct(counts.ratio)}`} />
                <span className="text-xs text-gray-500 whitespace-nowrap">{counts.done}/{counts.total}</span>
              </div>
              <ul className="space-y-2">
                {milestones.map((m) => {
                  const state = milestoneState(m)
                  const badge = MILESTONE_BADGE[state]
                  return (
                    <li key={m.id} className="flex items-center gap-3">
                      <input
                        type="checkbox" checked={m.done}
                        onChange={(e) => toggleMut.mutate({ mid: m.id, done: e.target.checked })}
                        aria-label={`Marcar “${m.title}” como ${m.done ? 'pendiente' : 'hecho'}`}
                        className="rounded border-gray-300 text-primary-600 focus:ring-primary-500"
                      />
                      <div className="min-w-0 flex-1">
                        <p className={clsx('text-sm', m.done ? 'text-gray-400 line-through' : 'text-gray-800')}>{m.title}</p>
                        <p className="text-xs text-gray-400">{formatDate(m.dueDate, "EEE d MMM yyyy")}</p>
                      </div>
                      {badge && (
                        <span className={clsx('text-xs px-2 py-0.5 rounded-full flex-shrink-0', badge.cls)}>{badge.label}</span>
                      )}
                    </li>
                  )
                })}
              </ul>
            </>
          )}
        </Section>

        {/* Objectives */}
        <Section icon={Target} title="Objetivos">
          {objectives.length === 0 ? (
            <p className="text-sm text-gray-400">Sin objetivos. Agrégalos desde “Editar”.</p>
          ) : (
            <ul className="space-y-4">
              {objectives.map((o) => (
                <ObjectiveRow
                  // Remount when the server value changes so the input shows it.
                  key={`${o.id}-${o.currentValue ?? ''}`}
                  objective={o}
                  campaignId={id}
                  saving={objectiveMut.isPending}
                  onSaveCurrent={(oid, value) => objectiveMut.mutate({ oid, value })}
                />
              ))}
            </ul>
          )}
        </Section>
      </div>

      {/* Content */}
      <Section
        icon={Layers}
        title={`Contenido asociado (${items.length})`}
        actions={<Button variant="primary" size="sm" icon={<Plus size={14} />} onClick={() => setAdding(true)}>Agregar contenido</Button>}
      >
        {items.length === 0 ? (
          <p className="text-sm text-gray-400">
            Aún no hay piezas. Asocia libros, capítulos (incluidas traducciones y variantes por segmento) o assets.
          </p>
        ) : (
          <ul className="divide-y divide-gray-50">
            {items.map((it) => {
              const Icon = ITEM_ICON[it.type] || FileText
              const bookRef = it.type === 'book' ? it.refId : it.bookId
              // Deep links: open the exact asset / chapter (translation or segment variant), not just the module
              const href = it.type === 'asset'
                ? `/assets?open=${encodeURIComponent(it.refId)}`
                : it.type === 'chapter' && bookRef
                  ? `/books/${bookRef}/editor?chapter=${encodeURIComponent(it.refId)}`
                  : bookRef ? `/books/${bookRef}/editor` : null
              return (
                <li key={it.id} className="py-2.5 flex items-center gap-3">
                  <Icon size={16} className="text-gray-400 flex-shrink-0" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm text-gray-800 truncate">{it.title || '(sin título)'}</p>
                    <p className="text-xs text-gray-400 flex flex-wrap gap-x-2">
                      <span>{ITEM_TYPE_LABEL[it.type] || it.type}</span>
                      {it.channel && <span>· {it.channel}</span>}
                      {it.scheduledDate && <span>· {formatDate(it.scheduledDate)}</span>}
                    </p>
                  </div>
                  {href && (
                    <Link to={href} className="p-1.5 rounded text-gray-400 hover:text-primary-600 hover:bg-primary-50" title="Abrir">
                      <ExternalLink size={14} />
                    </Link>
                  )}
                  <button
                    onClick={() => removeItemMut.mutate(it.id)}
                    disabled={removeItemMut.isPending}
                    className="p-1.5 rounded text-gray-400 hover:text-red-600 hover:bg-red-50"
                    title="Quitar de la campaña" aria-label={`Quitar ${it.title || 'contenido'} de la campaña`}
                  >
                    <X size={14} />
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </Section>

      {editing && <CampaignFormModal open={editing} onClose={() => setEditing(false)} campaign={campaign} />}
      {adding && <AddContentModal open={adding} onClose={() => setAdding(false)} campaign={campaign} />}

      <Modal open={deleting} onClose={() => setDeleting(false)} title="Eliminar campaña">
        <p className="text-sm text-gray-600 mb-5">
          ¿Eliminar la campaña <strong>{campaign.name}</strong>? Los libros, capítulos y assets asociados
          no se borran; solo se pierde la planificación. Esta acción no se puede deshacer.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={() => setDeleting(false)}>Cancelar</Button>
          <Button variant="destructive" size="sm" isLoading={deleteMut.isPending} onClick={() => deleteMut.mutate()}>
            Eliminar
          </Button>
        </div>
      </Modal>
    </div>
  )
}
