/**
 * ReviewBar — RF-MKT-05: status of a piece of generated content and the
 * Approve / Reject / Reopen decision. Used in the book editor (chapters), the AI
 * content viewer (assets) and the publication detail.
 *
 * An approval applies to one version: the API sends status "pending" with
 * changedSinceDecision=true when the content was edited after the decision.
 */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { CheckCircle2, XCircle, Clock, RotateCcw, History, ChevronDown, ChevronUp } from 'lucide-react'

import { reviewsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'

export const REVIEW_STATUS = {
  pending:  { label: 'Por revisar', icon: Clock,        badge: 'bg-amber-50 text-amber-700 border-amber-200',     dot: 'bg-amber-400' },
  approved: { label: 'Aprobado',    icon: CheckCircle2, badge: 'bg-emerald-50 text-emerald-700 border-emerald-200', dot: 'bg-emerald-500' },
  rejected: { label: 'Rechazado',   icon: XCircle,      badge: 'bg-red-50 text-red-700 border-red-200',           dot: 'bg-red-500' },
}

const ACTION_LABEL = { approve: 'Aprobó', reject: 'Rechazó', reopen: 'Reabrió' }

const fmt = (iso) => (iso
  ? new Date(iso).toLocaleString('es-CL', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
  : '')

export function ReviewBadge({ review, className }) {
  const cfg = REVIEW_STATUS[review?.status ?? 'pending']
  const Icon = cfg.icon
  return (
    <span className={clsx('inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-medium', cfg.badge, className)}>
      <Icon size={11} /> {cfg.label}
    </span>
  )
}

export function ReviewDot({ review }) {
  const cfg = REVIEW_STATUS[review?.status ?? 'pending']
  return <span className={clsx('inline-block w-2 h-2 rounded-full flex-shrink-0', cfg.dot)} title={cfg.label} />
}

function RejectModal({ onClose, onConfirm, loading }) {
  const [note, setNote] = useState('')
  return (
    <Modal open onClose={onClose} title="Rechazar contenido" maxWidth="lg">
      <div className="p-5 space-y-2">
        <label htmlFor="reject-note" className="block text-sm font-medium text-gray-700">¿Qué hay que corregir?</label>
        <textarea id="reject-note" rows={4} maxLength={1000} value={note} autoFocus
          onChange={(e) => setNote(e.target.value)}
          placeholder="Ej.: el segundo párrafo cita una cifra que no está en la fuente; falta el llamado a la acción."
          className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500" />
        <p className="text-xs text-gray-400">El motivo queda visible sobre el editor para quien corrija el contenido.</p>
      </div>
      <div className="flex justify-end gap-2 p-5 border-t border-gray-100">
        <Button variant="secondary" onClick={onClose}>Cancelar</Button>
        <Button variant="destructive" loading={loading} disabled={!note.trim()} onClick={() => onConfirm(note.trim())}>
          Rechazar
        </Button>
      </div>
    </Modal>
  )
}

/**
 * Props:
 *  kind, id, bookId (chapters), review — from the API
 *  onChanged(review) — called with the new review after a decision
 *  beforeDecide() — optional async hook (e.g. save unsaved edits first)
 *  disabled — e.g. while there is no content yet
 */
export default function ReviewBar({ kind, id, bookId, review, onChanged, beforeDecide, disabled, className }) {
  const [rejecting, setRejecting] = useState(false)
  const [showHistory, setShowHistory] = useState(false)
  const status = review?.status ?? 'pending'
  const cfg = REVIEW_STATUS[status]
  const history = review?.history ?? []

  const decide = useMutation({
    mutationFn: async ({ decision, note }) => {
      if (beforeDecide) await beforeDecide()
      return reviewsApi.decide(kind, id, { decision, note, bookId }).then((r) => r.data)
    },
    onSuccess: (data, { decision }) => {
      toast.success({ approve: 'Contenido aprobado.', reject: 'Contenido rechazado.', reopen: 'Revisión reabierta.' }[decision])
      setRejecting(false)
      onChanged?.(data)
    },
    onError: (err) => toast.error(getErrorMessage(err, 'No se pudo registrar la decisión.')),
  })

  const lastNote = review?.note
  const showNote = lastNote && (status === 'rejected' || review?.lastDecision === 'rejected')

  return (
    <div className={clsx('rounded-xl border bg-white', cfg.badge.split(' ').find((c) => c.startsWith('border-')), className)}>
      <div className="flex items-center gap-3 px-4 py-2.5 flex-wrap">
        <ReviewBadge review={review} />
        <span className="text-xs text-gray-500 flex-1 min-w-[160px]">
          {review?.changedSinceDecision
            ? `Editado después de ${review.lastDecision === 'approved' ? 'aprobarse' : 'rechazarse'}: revísalo de nuevo.`
            : status === 'pending'
              ? 'Revisa el contenido antes de publicarlo.'
              : `${status === 'approved' ? 'Aprobado' : 'Rechazado'} por ${review?.decidedByName ?? '—'} · ${fmt(review?.decidedAt)}`}
        </span>
        <div className="flex items-center gap-1.5">
          {history.length > 0 && (
            <button type="button" onClick={() => setShowHistory((v) => !v)}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-gray-500 hover:bg-gray-100">
              <History size={13} /> Historial {showHistory ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
            </button>
          )}
          {status !== 'pending' && (
            <Button size="sm" variant="ghost" icon={<RotateCcw size={13} />} disabled={disabled || decide.isPending}
              onClick={() => decide.mutate({ decision: 'reopen' })}>
              Reabrir
            </Button>
          )}
          {status !== 'rejected' && (
            <Button size="sm" variant="secondary" icon={<XCircle size={13} />} disabled={disabled || decide.isPending}
              onClick={() => setRejecting(true)}>
              Rechazar
            </Button>
          )}
          {status !== 'approved' && (
            <Button size="sm" variant="teal" icon={<CheckCircle2 size={13} />} disabled={disabled}
              loading={decide.isPending && decide.variables?.decision === 'approve'}
              onClick={() => decide.mutate({ decision: 'approve' })}>
              Aprobar
            </Button>
          )}
        </div>
      </div>

      {showNote && (
        <div className="px-4 pb-3 -mt-1">
          <p className="text-xs text-red-700 bg-red-50 rounded-lg px-3 py-2">
            <span className="font-semibold">Motivo del rechazo:</span> {lastNote}
          </p>
        </div>
      )}

      {showHistory && (
        <ul className="px-4 pb-3 space-y-1 border-t border-gray-100 pt-2 max-h-40 overflow-y-auto">
          {[...history].reverse().map((e, i) => (
            <li key={i} className="text-xs text-gray-600">
              <span className="text-gray-400">{fmt(e.at)}</span> · {e.by ?? '—'} <span className="font-medium">{ACTION_LABEL[e.action] ?? e.action}</span>
              {e.note && <span className="text-gray-500"> — “{e.note}”</span>}
            </li>
          ))}
        </ul>
      )}

      {rejecting && (
        <RejectModal onClose={() => setRejecting(false)} loading={decide.isPending}
          onConfirm={(note) => decide.mutate({ decision: 'reject', note })} />
      )}
    </div>
  )
}
