/**
 * Review and approval of generated content — RF-MKT-05 + RF-MKT-10.
 *
 * ReviewBar shows the stage of one piece (chapter, AI asset, publication) to its
 * author, with the actions the API allows for the current user:
 *   - individual mode (user without workflow roles): Aprobar / Rechazar / Reabrir (RF-05)
 *   - roles mode: the author sends the piece to review, can withdraw it, and sees
 *     the reviewer's / approver's comments. Reviewing and approving happen in the
 *     "Revisiones" page (ReviewQueue), never on one's own content.
 *
 * A decision applies to one version: when the content was edited after the last
 * action, the API sends status "pending" with changedSinceDecision=true.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import {
  CheckCircle2, XCircle, Clock, RotateCcw, History, ChevronDown, ChevronUp,
  Send, Eye, MessageSquareWarning, FileCheck2,
} from 'lucide-react'

import { reviewsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'

export const REVIEW_STATUS = {
  pending:           { label: 'Borrador',            icon: Clock,                badge: 'bg-amber-50 text-amber-700 border-amber-200',       dot: 'bg-amber-400' },
  in_review:         { label: 'En revisión',         icon: Eye,                  badge: 'bg-sky-50 text-sky-700 border-sky-200',             dot: 'bg-sky-500' },
  reviewed:          { label: 'Revisado',            icon: FileCheck2,           badge: 'bg-indigo-50 text-indigo-700 border-indigo-200',    dot: 'bg-indigo-500' },
  changes_requested: { label: 'Cambios solicitados', icon: MessageSquareWarning, badge: 'bg-orange-50 text-orange-700 border-orange-200',    dot: 'bg-orange-500' },
  approved:          { label: 'Aprobado',            icon: CheckCircle2,         badge: 'bg-emerald-50 text-emerald-700 border-emerald-200', dot: 'bg-emerald-500' },
  rejected:          { label: 'Rechazado',           icon: XCircle,              badge: 'bg-red-50 text-red-700 border-red-200',             dot: 'bg-red-500' },
}

export const ROLE_LABEL = { redactor: 'Redactor', revisor: 'Revisor', aprobador: 'Aprobador' }

const ACTION = {
  submit:          { label: 'Enviar a revisión', done: 'Enviado a revisión.',          icon: Send,                 variant: 'teal' },
  review:          { label: 'Marcar revisado',   done: 'Marcado como revisado.',       icon: FileCheck2,           variant: 'teal' },
  request_changes: { label: 'Pedir cambios',     done: 'Cambios solicitados al autor.', icon: MessageSquareWarning, variant: 'secondary' },
  approve:         { label: 'Aprobar',           done: 'Contenido aprobado.',          icon: CheckCircle2,         variant: 'teal' },
  reject:          { label: 'Rechazar',          done: 'Contenido rechazado.',         icon: XCircle,              variant: 'secondary' },
  reopen:          { label: 'Reabrir',           done: 'Revisión reabierta.',          icon: RotateCcw,            variant: 'ghost' },
}
// Buttons are shown in this order (the main action last, at the right).
const ACTION_ORDER = ['reopen', 'request_changes', 'reject', 'submit', 'review', 'approve']
const INDIVIDUAL_ACTIONS = ['approve', 'reject', 'reopen']

const HISTORY_LABEL = {
  submit: 'envió a revisión', review: 'marcó como revisado', request_changes: 'pidió cambios',
  approve: 'aprobó', reject: 'rechazó', reopen: 'reabrió',
}

export const fmtWhen = (iso) => (iso
  ? new Date(iso).toLocaleString('es-CL', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
  : '')

/** Roles of the current user: { mode: 'individual' | 'roles', roles, queueStatuses }. */
export function useReviewerProfile() {
  return useQuery({
    queryKey: ['reviews', 'me'],
    queryFn: () => reviewsApi.me().then((r) => r.data),
    staleTime: 5 * 60_000,
  })
}

export function ReviewBadge({ review, className }) {
  const cfg = REVIEW_STATUS[review?.status] ?? REVIEW_STATUS.pending
  const Icon = cfg.icon
  return (
    <span className={clsx('inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-medium whitespace-nowrap', cfg.badge, className)}>
      <Icon size={11} /> {cfg.label}
    </span>
  )
}

export function ReviewDot({ review }) {
  const cfg = REVIEW_STATUS[review?.status] ?? REVIEW_STATUS.pending
  return <span className={clsx('inline-block w-2 h-2 rounded-full flex-shrink-0', cfg.dot)} title={cfg.label} />
}

function NoteModal({ decision, onClose, onConfirm, loading }) {
  const [note, setNote] = useState('')
  const reject = decision === 'reject'
  return (
    <Modal open onClose={onClose} title={reject ? 'Rechazar contenido' : 'Pedir cambios'} maxWidth="lg">
      <div className="p-5 space-y-2">
        <label htmlFor="review-note" className="block text-sm font-medium text-gray-700">
          {reject ? '¿Por qué no se puede publicar?' : '¿Qué hay que corregir?'}
        </label>
        <textarea id="review-note" rows={4} maxLength={1000} value={note} autoFocus
          onChange={(e) => setNote(e.target.value)}
          placeholder="Ej.: el segundo párrafo cita una cifra que no está en la fuente; falta el llamado a la acción."
          className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500" />
        <p className="text-xs text-gray-400">El comentario queda visible sobre el editor para quien corrija el contenido.</p>
      </div>
      <div className="flex justify-end gap-2 p-5 border-t border-gray-100">
        <Button variant="secondary" onClick={onClose}>Cancelar</Button>
        <Button variant={reject ? 'destructive' : 'primary'} loading={loading} disabled={!note.trim()}
          onClick={() => onConfirm(note.trim())}>
          {reject ? 'Rechazar' : 'Pedir cambios'}
        </Button>
      </div>
    </Modal>
  )
}

/** Buttons for the allowed actions; asks for a comment when the action needs one. */
export function ReviewActions({ kind, id, bookId, actions, onDone, beforeDecide, disabled }) {
  const qc = useQueryClient()
  const [asking, setAsking] = useState(null)
  const decide = useMutation({
    mutationFn: async ({ decision, note }) => {
      if (beforeDecide) await beforeDecide()
      return reviewsApi.decide(kind, id, { decision, note, bookId }).then((r) => r.data)
    },
    onSuccess: (data, { decision }) => {
      toast.success(ACTION[decision].done)
      setAsking(null)
      qc.invalidateQueries({ queryKey: ['reviews', 'queue'] })
      onDone?.(data)
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo registrar la acción.')),
  })

  const list = ACTION_ORDER.filter((a) => actions?.includes(a))
  if (!list.length) return null
  return (
    <div className="flex items-center gap-1.5 flex-wrap">
      {list.map((a) => {
        const cfg = ACTION[a]
        const Icon = cfg.icon
        const needsNote = a === 'reject' || a === 'request_changes'
        return (
          <Button key={a} size="sm" variant={cfg.variant} icon={<Icon size={13} />}
            disabled={disabled || (decide.isPending && decide.variables?.decision !== a)}
            loading={decide.isPending && decide.variables?.decision === a}
            onClick={() => (needsNote ? setAsking(a) : decide.mutate({ decision: a }))}>
            {cfg.label}
          </Button>
        )
      })}
      {asking && (
        <NoteModal decision={asking} onClose={() => setAsking(null)} loading={decide.isPending}
          onConfirm={(note) => decide.mutate({ decision: asking, note })} />
      )}
    </div>
  )
}

export function ReviewHistory({ history, className }) {
  if (!history?.length) return null
  return (
    <ul className={clsx('space-y-1 max-h-40 overflow-y-auto', className)}>
      {[...history].reverse().map((e, i) => (
        <li key={i} className="text-xs text-gray-600">
          <span className="text-gray-400">{fmtWhen(e.at)}</span> · {e.by ?? '—'}{' '}
          <span className="font-medium">{HISTORY_LABEL[e.action] ?? e.action}</span>
          {e.note && <span className="text-gray-500"> — “{e.note}”</span>}
        </li>
      ))}
    </ul>
  )
}

/** One line that explains where the piece is in the workflow. */
export function reviewSummary(review, individual) {
  const s = review?.status ?? 'pending'
  if (review?.changedSinceDecision) {
    return 'Editado después de la última revisión: ' + (individual ? 'revísalo de nuevo.' : 'envíalo otra vez a revisión.')
  }
  switch (s) {
    case 'pending':           return individual ? 'Revisa el contenido antes de publicarlo.' : 'Envíalo a revisión cuando esté listo.'
    case 'in_review':         return `Enviado por ${review.submittedByName ?? '—'} · ${fmtWhen(review.submittedAt)} — espera al revisor.`
    case 'reviewed':          return `Revisado por ${review.reviewedByName ?? '—'} · ${fmtWhen(review.reviewedAt)} — espera al aprobador.`
    case 'changes_requested': return `${review.decidedByName ?? 'El revisor'} pidió cambios · ${fmtWhen(review.decidedAt)} — corrige y vuelve a enviarlo.`
    case 'approved':          return `Aprobado por ${review.decidedByName ?? '—'} · ${fmtWhen(review.decidedAt)}`
    case 'rejected':          return `Rechazado por ${review.decidedByName ?? '—'} · ${fmtWhen(review.decidedAt)}`
    default:                  return ''
  }
}

/** Comment of the last action when it asks the author for something. */
export function ReviewNote({ review, className }) {
  const s = review?.changedSinceDecision ? review?.lastDecision : review?.status
  if (!review?.note || !['rejected', 'changes_requested'].includes(s)) return null
  const reject = s === 'rejected'
  return (
    <p className={clsx('text-xs rounded-lg px-3 py-2', reject ? 'text-red-700 bg-red-50' : 'text-orange-800 bg-orange-50', className)}>
      <span className="font-semibold">{reject ? 'Motivo del rechazo:' : 'Cambios pedidos:'}</span> {review.note}
    </p>
  )
}

/**
 * Props:
 *  kind, id, bookId (chapters), review — from the API
 *  onChanged(review) — called with the new review after an action
 *  beforeDecide() — optional async hook (e.g. save unsaved edits first)
 *  disabled — e.g. while there is no content yet
 */
export default function ReviewBar({ kind, id, bookId, review, onChanged, beforeDecide, disabled, className }) {
  const qc = useQueryClient()
  const [showHistory, setShowHistory] = useState(false)
  const status = review?.status ?? 'pending'
  const cfg = REVIEW_STATUS[status] ?? REVIEW_STATUS.pending
  const history = review?.history ?? []

  const { data: profile } = useReviewerProfile()
  const individual = profile?.mode !== 'roles'
  const actionsKey = ['reviews', 'item', kind, id, bookId ?? null, status, review?.decidedAt ?? null,
    !!review?.changedSinceDecision]
  const { data: item } = useQuery({
    queryKey: actionsKey,
    queryFn: () => reviewsApi.get(kind, id, bookId).then((r) => r.data),
    enabled: !!id && !!profile,
    staleTime: 60_000,
  })
  const actions = (item?.review?.actions ?? []).filter((a) => !individual || INDIVIDUAL_ACTIONS.includes(a))

  return (
    <div className={clsx('rounded-xl border bg-white', cfg.badge.split(' ').find((c) => c.startsWith('border-')), className)}>
      <div className="flex items-center gap-3 px-4 py-2.5 flex-wrap">
        <ReviewBadge review={review} />
        <span className="text-xs text-gray-500 flex-1 min-w-[160px]">{reviewSummary(review, individual)}</span>
        <div className="flex items-center gap-1.5 flex-wrap">
          {history.length > 0 && (
            <button type="button" onClick={() => setShowHistory((v) => !v)}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-gray-500 hover:bg-gray-100">
              <History size={13} /> Historial {showHistory ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
            </button>
          )}
          <ReviewActions kind={kind} id={id} bookId={bookId} actions={actions} disabled={disabled}
            beforeDecide={beforeDecide}
            onDone={(data) => {
              qc.setQueryData(['reviews', 'item', kind, id, bookId ?? null, data.status, data.decidedAt ?? null,
                !!data.changedSinceDecision], (old) => (old ? { ...old, review: data } : old))
              onChanged?.(data)
            }} />
        </div>
      </div>

      <ReviewNote review={review} className="mx-4 mb-3 -mt-1" />

      {showHistory && <ReviewHistory history={history} className="px-4 pb-3 border-t border-gray-100 pt-2" />}
    </div>
  )
}
