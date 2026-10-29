/**
 * CampaignFormModal — create / edit a campaign (name, status, dates, channels,
 * objectives and milestones). Lists are sent whole: the API replaces them.
 */
import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import toast from 'react-hot-toast'
import { Plus, Trash2 } from 'lucide-react'

import { campaignsApi, getErrorMessage } from '@/api/axios'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import TagInput from '@/components/ui/TagInput'
import {
  STATUS, STATUS_KEYS, SUGGESTED_CHANNELS, MAX_OBJECTIVES, MAX_MILESTONES,
  emptyForm, formFromCampaign, validateForm, buildPayload,
} from './campaignUtils'
import { inputCls } from './CampaignBits'

const Label = ({ children, hint }) => (
  <label className="block text-sm font-medium text-gray-700 mb-1">
    {children}
    {hint && <span className="ml-1 text-gray-400 font-normal">{hint}</span>}
  </label>
)

export default function CampaignFormModal({ open, onClose, campaign, onSaved }) {
  const qc = useQueryClient()
  const isEditing = Boolean(campaign)
  const [form, setForm] = useState(() => (campaign ? formFromCampaign(campaign) : emptyForm()))
  const [errors, setErrors] = useState([])

  const set = (field) => (e) => setForm((f) => ({ ...f, [field]: e.target.value }))
  const patchRow = (list, index, patch) =>
    setForm((f) => ({ ...f, [list]: f[list].map((row, i) => (i === index ? { ...row, ...patch } : row)) }))
  const removeRow = (list, index) =>
    setForm((f) => ({ ...f, [list]: f[list].filter((_, i) => i !== index) }))

  const saveMut = useMutation({
    mutationFn: (payload) => (isEditing ? campaignsApi.update(campaign.id, payload) : campaignsApi.create(payload)),
    onSuccess: ({ data }) => {
      toast.success(isEditing ? 'Campaña actualizada' : 'Campaña creada')
      qc.invalidateQueries({ queryKey: ['campaigns'] })
      qc.setQueryData(['campaign', data.id], data)
      onSaved?.(data)
      onClose()
    },
    onError: (err) => setErrors([getErrorMessage(err, 'No se pudo guardar la campaña.')]),
  })

  const submit = () => {
    const problems = validateForm(form)
    setErrors(problems)
    if (problems.length === 0) saveMut.mutate(buildPayload(form))
  }

  return (
    <Modal open={open} onClose={onClose} title={isEditing ? 'Editar campaña' : 'Nueva campaña'} maxWidth="2xl">
      <div className="space-y-5">
        {/* Basics */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div className="sm:col-span-2">
            <Label>Nombre *</Label>
            <input className={inputCls} value={form.name} onChange={set('name')} maxLength={200}
              placeholder="Lanzamiento Q4 — fintech grandes" autoFocus />
          </div>
          <div>
            <Label>Estado</Label>
            <select className={inputCls} value={form.status} onChange={set('status')}>
              {STATUS_KEYS.map((k) => <option key={k} value={k}>{STATUS[k].label}</option>)}
            </select>
          </div>
        </div>

        <div>
          <Label>Descripción</Label>
          <textarea rows={3} className={`${inputCls} resize-y`} value={form.description}
            onChange={set('description')} maxLength={2000}
            placeholder="Qué busca la campaña, a quién va dirigida…" />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <Label>Inicio</Label>
            <input type="date" className={inputCls} value={form.startDate} onChange={set('startDate')} />
          </div>
          <div>
            <Label>Término</Label>
            <input type="date" className={inputCls} value={form.endDate} min={form.startDate || undefined}
              onChange={set('endDate')} />
          </div>
        </div>

        <div>
          <Label hint="(Enter para agregar)">Canales</Label>
          <TagInput value={form.channels} onChange={(channels) => setForm((f) => ({ ...f, channels }))}
            maxTags={10} placeholder="LinkedIn, Email…" />
          <div className="flex flex-wrap gap-1.5 mt-2">
            {SUGGESTED_CHANNELS.filter((c) => !form.channels.includes(c)).map((c) => (
              <button key={c} type="button"
                disabled={form.channels.length >= 10}
                onClick={() => setForm((f) => ({ ...f, channels: [...f.channels, c] }))}
                className="text-xs px-2 py-0.5 rounded-full border border-dashed border-gray-300 text-gray-500 hover:border-primary-400 hover:text-primary-600 disabled:opacity-40">
                + {c}
              </button>
            ))}
          </div>
        </div>

        {/* Objectives */}
        <section>
          <div className="flex items-center justify-between mb-2">
            <Label hint={`(${form.objectives.length}/${MAX_OBJECTIVES})`}>Objetivos</Label>
            <Button variant="ghost" size="sm" icon={<Plus size={14} />}
              disabled={form.objectives.length >= MAX_OBJECTIVES}
              onClick={() => setForm((f) => ({
                ...f, objectives: [...f.objectives, { title: '', metric: '', targetValue: '', currentValue: '' }],
              }))}>
              Agregar
            </Button>
          </div>
          {form.objectives.length === 0 && (
            <p className="text-xs text-gray-400">Ej.: “Leads calificados — meta 120”. Puedes dejarlo vacío y completarlo después.
              Si la métrica es leads, impresiones, alcance, clics o interacciones, el valor actual se calcula solo
              con la analítica de las publicaciones de la campaña.</p>
          )}
          <div className="space-y-2">
            {form.objectives.map((o, i) => (
              <div key={o.id || `new-${i}`} className="grid grid-cols-12 gap-2 items-center">
                <input className={`${inputCls} col-span-12 sm:col-span-4`} placeholder="Objetivo" value={o.title}
                  onChange={(e) => patchRow('objectives', i, { title: e.target.value })} maxLength={200} />
                <input className={`${inputCls} col-span-5 sm:col-span-3`} placeholder="Métrica" value={o.metric}
                  onChange={(e) => patchRow('objectives', i, { metric: e.target.value })} maxLength={80} />
                <input type="number" min="0" step="any" className={`${inputCls} col-span-3 sm:col-span-2`} placeholder="Meta"
                  value={o.targetValue} onChange={(e) => patchRow('objectives', i, { targetValue: e.target.value })} />
                <input type="number" min="0" step="any" className={`${inputCls} col-span-3 sm:col-span-2`} placeholder="Actual"
                  title="Valor actual" value={o.currentValue}
                  onChange={(e) => patchRow('objectives', i, { currentValue: e.target.value })} />
                <button type="button" onClick={() => removeRow('objectives', i)} aria-label="Quitar objetivo"
                  className="col-span-1 p-1.5 rounded text-gray-400 hover:text-red-600 hover:bg-red-50">
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>
        </section>

        {/* Milestones */}
        <section>
          <div className="flex items-center justify-between mb-2">
            <Label hint={`(${form.milestones.length}/${MAX_MILESTONES})`}>Cronograma (hitos)</Label>
            <Button variant="ghost" size="sm" icon={<Plus size={14} />}
              disabled={form.milestones.length >= MAX_MILESTONES}
              onClick={() => setForm((f) => ({
                ...f, milestones: [...f.milestones, { title: '', dueDate: '', done: false }],
              }))}>
              Agregar
            </Button>
          </div>
          {form.milestones.length === 0 && (
            <p className="text-xs text-gray-400">Ej.: “Publicar capítulo 1 — 20 oct”. Cada hito debe caer dentro de las fechas de la campaña.</p>
          )}
          <div className="space-y-2">
            {form.milestones.map((m, i) => (
              <div key={m.id || `new-${i}`} className="grid grid-cols-12 gap-2 items-center">
                <input className={`${inputCls} col-span-12 sm:col-span-7`} placeholder="Hito" value={m.title}
                  onChange={(e) => patchRow('milestones', i, { title: e.target.value })} maxLength={200} />
                <input type="date" className={`${inputCls} col-span-11 sm:col-span-4`} value={m.dueDate}
                  min={form.startDate || undefined} max={form.endDate || undefined}
                  onChange={(e) => patchRow('milestones', i, { dueDate: e.target.value })} />
                <button type="button" onClick={() => removeRow('milestones', i)} aria-label="Quitar hito"
                  className="col-span-1 p-1.5 rounded text-gray-400 hover:text-red-600 hover:bg-red-50">
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>
        </section>

        {errors.length > 0 && (
          <ul role="alert" className="rounded-lg bg-red-50 border border-red-100 px-3 py-2 text-xs text-red-700 space-y-0.5">
            {errors.map((e, i) => <li key={i}>• {e}</li>)}
          </ul>
        )}

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="secondary" size="sm" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" size="sm" isLoading={saveMut.isPending} onClick={submit}>
            {isEditing ? 'Guardar cambios' : 'Crear campaña'}
          </Button>
        </div>
      </div>
    </Modal>
  )
}
