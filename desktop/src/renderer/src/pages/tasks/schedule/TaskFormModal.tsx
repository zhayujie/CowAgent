import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Loader2, Play, RefreshCw, Check, ChevronDown } from 'lucide-react'
import { t } from '../../../i18n'
import apiClient from '../../../api/client'
import type {
  SchedulerTask,
  TaskAction,
  TaskSchedule,
  SchedulerInstance,
  TaskRecipient,
  AgentProfile,
} from '../../../types'
import { Modal, Btn, Toggle, TextInput, Dropdown, Field } from '../../settings/primitives'
import type { DropdownOption } from '../../settings/primitives'
import AgentAvatar from '../../../components/AgentAvatar'
import { useAgentStore, selectMultiAgent, findAgent, enabledDefaultFirst } from '../../../store/agentStore'
import { useTaskStore } from '../../../store/taskStore'
import { askConfirm } from '../../../store/confirmStore'
import ModelPicker, { type TaskModelChoice } from '../shared/ModelPicker'
import {
  CONSOLE_TARGET,
  isConsoleOnly,
  recipientKey,
  truncateId,
  describeCron,
  toDateTimeLocal,
  localTimeToUTC,
} from './scheduleFormat'

// A visible error banner pinned to the top of a modal body, so a validation or
// save failure is never buried below a scrolled-past field.
const FormError: React.FC<{ message: string }> = ({ message }) =>
  message ? (
    <div className="rounded-btn border border-danger-border bg-danger-soft px-3 py-2 text-sm text-danger">
      {message}
    </div>
  ) : null

/** Ask before running a task now; the wording follows where its result goes. */
export const confirmRunNow = (task: SchedulerTask): Promise<boolean> =>
  askConfirm({
    titleKey: 'task_run_confirm_title',
    msgKey: isConsoleOnly(task.action) ? 'task_run_confirm_console_msg' : 'task_run_confirm',
    okKey: 'task_run_now',
    tone: 'primary',
  })

// ------------------------------------------------------------------
// Two-step recipient picker (channel instance -> recipient), shared by the
// create modal and the IM branch of the edit modal. "Console only" comes first
// and needs no recipient.
// ------------------------------------------------------------------

interface PickerValue {
  instanceId: string
  recipient: TaskRecipient | null
}

const useRecipientPicker = (initial: { instanceId?: string; receiver?: string }) => {
  const [instances, setInstances] = useState<SchedulerInstance[]>([])
  const [recipients, setRecipients] = useState<TaskRecipient[]>([])
  const [instanceId, setInstanceId] = useState(initial.instanceId || CONSOLE_TARGET)
  const [recipientId, setRecipientId] = useState('') // key form instance:receiver
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [justRefreshed, setJustRefreshed] = useState(false)

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      setLoading(true)
      const [insts, recs] = await Promise.all([
        apiClient.getSchedulerInstances().catch(() => []),
        apiClient.getSchedulerRecipients().catch(() => []),
      ])
      if (cancelled) return
      setInstances(insts)
      setRecipients(recs)
      // Only keep a preselected instance we actually offer.
      const wanted = !initial.instanceId
        ? CONSOLE_TARGET
        : insts.some((i) => i.instance_id === initial.instanceId)
          ? initial.instanceId
          : ''
      setInstanceId((current) => (current !== (initial.instanceId || CONSOLE_TARGET) ? current : wanted))
      if (wanted && initial.receiver) {
        const match = recs.find((r) => (r.instance_id || r.channel_type) === wanted && r.receiver === initial.receiver)
        if (match) setRecipientId(recipientKey(match))
      }
      setLoading(false)
    })()
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const scoped = useMemo(
    () =>
      instanceId === CONSOLE_TARGET ? [] : recipients.filter((r) => (r.instance_id || r.channel_type) === instanceId),
    [recipients, instanceId]
  )

  // Default to the first recipient once an instance is chosen, so the common
  // case needs no extra click; keep a valid preselection otherwise.
  useEffect(() => {
    if (!instanceId || instanceId === CONSOLE_TARGET) {
      setRecipientId('')
      return
    }
    const keys = scoped.map(recipientKey)
    if (!keys.includes(recipientId)) setRecipientId(keys[0] || '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instanceId, scoped])

  const refresh = async () => {
    setRefreshing(true)
    try {
      setRecipients(await apiClient.getSchedulerRecipients().catch(() => recipients))
      // Flash a check so the click has visible feedback even when the directory
      // is unchanged (the common case right after messaging the bot).
      setJustRefreshed(true)
      setTimeout(() => setJustRefreshed(false), 1200)
    } finally {
      setRefreshing(false)
    }
  }

  const selectedInstance = instances.find((i) => i.instance_id === instanceId) || null
  const selectedRecipient = scoped.find((r) => recipientKey(r) === recipientId) || null
  const value: PickerValue = { instanceId, recipient: selectedRecipient }

  return {
    instances,
    scoped,
    instanceId,
    setInstanceId,
    recipientId,
    setRecipientId,
    selectedInstance,
    loading,
    refreshing,
    justRefreshed,
    refresh,
    value,
    consoleOnly: instanceId === CONSOLE_TARGET,
  }
}

type Picker = ReturnType<typeof useRecipientPicker>

// The channel dropdown (step 1): "Console only" first, then each instance with
// its channel type as a dim right-aligned hint.
const InstanceField: React.FC<{ picker: Picker }> = ({ picker }) => {
  const { instances, instanceId, setInstanceId, loading } = picker
  const instanceOptions: DropdownOption[] = [
    { value: CONSOLE_TARGET, label: t('task_console_only') },
    ...instances.map((i) => ({
      value: i.instance_id,
      label: i.name || i.instance_id,
      hint: i.channel_label || i.channel_type || '',
    })),
  ]
  return (
    <Field label={t('task_instance_label')} labelTip={t('task_channel_tip')}>
      <Dropdown
        value={instanceId}
        options={instanceOptions}
        hintAlign="inline"
        placeholder={loading ? t('tasks_loading') : t('task_instance_placeholder')}
        onChange={setInstanceId}
      />
    </Field>
  )
}

// The recipient dropdown (step 2), shown once a channel instance is chosen.
const RecipientField: React.FC<{ picker: Picker }> = ({ picker }) => {
  const { scoped, instanceId, recipientId, setRecipientId, refresh, refreshing, justRefreshed } = picker
  if (!instanceId || instanceId === CONSOLE_TARGET) return null
  const recipientOptions: DropdownOption[] = scoped.map((r) => ({
    value: recipientKey(r),
    label: r.name || r.receiver,
    hint: truncateId(r.receiver),
  }))
  return (
    <Field
      label={t('task_recipient_label')}
      labelAction={
        <button
          onClick={() => void refresh()}
          disabled={refreshing}
          className="inline-flex items-center gap-1 text-content-tertiary hover:text-content-secondary cursor-pointer disabled:cursor-default"
          title={t('task_recipient_refresh')}
        >
          {justRefreshed ? (
            <Check size={12} className="text-success" />
          ) : (
            <RefreshCw size={12} className={refreshing ? 'animate-spin' : ''} />
          )}
        </button>
      }
    >
      <Dropdown
        value={recipientId}
        options={recipientOptions}
        hintAlign="inline"
        placeholder={recipientOptions.length ? t('task_recipient_placeholder') : t('task_recipient_empty_hint')}
        disabled={recipientOptions.length === 0}
        onChange={setRecipientId}
      />
    </Field>
  )
}

// The Agent a console-only task runs on: the one picked, else the task's own
// when editing one, else the Agent in view, else the default.
const useConsoleAgent = (ownId: string) => {
  const agents = useAgentStore((s) => s.agents)
  const defaultAgentId = useAgentStore((s) => s.defaultAgentId)
  const activeAgentId = useAgentStore((s) => s.activeAgentId)
  const multiAgent = useAgentStore(selectMultiAgent)
  const enabled = useMemo(() => enabledDefaultFirst(agents, defaultAgentId), [agents, defaultAgentId])
  const [picked, setPicked] = useState('')
  const has = (id: string) => !!id && enabled.some((a) => a.id === id)
  const agentId = [picked, ownId, activeAgentId, defaultAgentId].find(has) || enabled[0]?.id || ''
  return { agents: enabled, agentId, setAgentId: setPicked, pickable: multiAgent && enabled.length >= 2 }
}

// A dropdown of Agents with their avatars. Portaled so the modal's scroll
// container never clips the menu.
const AgentDropdown: React.FC<{ agents: AgentProfile[]; value: string; onChange: (id: string) => void }> = ({
  agents,
  value,
  onChange,
}) => {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const [rect, setRect] = useState<{ left: number; top: number; width: number } | null>(null)

  const place = () => {
    const r = ref.current?.getBoundingClientRect()
    if (r) setRect({ left: r.left, top: r.bottom + 4, width: r.width })
  }
  useLayoutEffect(() => {
    if (open) place()
  }, [open])
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (ref.current?.contains(target) || menuRef.current?.contains(target)) return
      setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    window.addEventListener('resize', place, true)
    window.addEventListener('scroll', place, true)
    return () => {
      document.removeEventListener('mousedown', onDown)
      window.removeEventListener('resize', place, true)
      window.removeEventListener('scroll', place, true)
    }
  }, [open])

  const current = agents.find((a) => a.id === value) || null
  return (
    <>
      <button
        ref={ref}
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center gap-2 px-3 py-2 rounded-btn border border-strong bg-inset text-sm text-content cursor-pointer hover:border-accent transition-colors"
      >
        {current && <AgentAvatar agent={current} size={18} />}
        <span className="flex-1 min-w-0 truncate text-left">{current ? current.name || current.id : '--'}</span>
        <ChevronDown size={15} className={`text-content-tertiary transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open &&
        rect &&
        createPortal(
          <div
            ref={menuRef}
            style={{ position: 'fixed', left: rect.left, top: rect.top, width: rect.width }}
            className="z-[100] max-h-64 overflow-y-auto rounded-btn border border-default bg-elevated shadow-lg py-1"
          >
            {agents.map((a) => (
              <div
                key={a.id}
                onMouseDown={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  onChange(a.id)
                  setOpen(false)
                }}
                className={`flex items-center gap-2 px-3 py-2 text-sm cursor-pointer transition-colors ${
                  a.id === value ? 'bg-accent-soft text-accent' : 'text-content-secondary hover:bg-surface-2'
                }`}
              >
                <AgentAvatar agent={a} size={18} />
                <span className="truncate">{a.name || a.id}</span>
              </div>
            ))}
          </div>,
          document.body
        )}
    </>
  )
}

// Which Agent will own the task, as a compact pill in the modal header.
// Hidden on a single-Agent install, and when there is no owner to show.
const OwnerChip: React.FC<{ agentId: string }> = ({ agentId }) => {
  const multiAgent = useAgentStore(selectMultiAgent)
  const owner = agentId ? findAgent(agentId) : null
  if (!multiAgent || !owner) return null
  return (
    <div
      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border border-default bg-inset text-content-secondary min-w-0"
      title={owner.name || owner.id}
    >
      <AgentAvatar agent={owner} size={16} />
      <span className="text-xs max-w-[140px] truncate">{owner.name || owner.id}</span>
    </div>
  )
}

// The header chip's Agent: a picked console Agent is already on screen; an IM
// task follows its instance's binding (falling back to the default Agent).
const useOwnerId = (picker: Picker, consoleAgent: ReturnType<typeof useConsoleAgent>, fallback = ''): string => {
  const defaultAgentId = useAgentStore((s) => s.defaultAgentId)
  if (picker.consoleOnly) return consoleAgent.pickable ? '' : consoleAgent.agentId
  if (picker.selectedInstance) return picker.selectedInstance.agent_id || defaultAgentId
  return fallback
}

// ------------------------------------------------------------------
// Shared schedule + action form fields, so create and edit stay in lockstep.
// ------------------------------------------------------------------

interface FormState {
  name: string
  enabled: boolean
  schedType: TaskSchedule['type']
  cron: string
  interval: string
  runAt: string
  actionType: TaskAction['type']
  content: string
  model: TaskModelChoice
}

type SetField = <K extends keyof FormState>(k: K, v: FormState[K]) => void

// `timezone` is the task's own zone when editing one that declares it.
const buildSchedule = (f: FormState, timezone = ''): TaskSchedule => {
  if (f.schedType === 'cron') {
    return timezone
      ? { type: 'cron', expression: f.cron.trim(), timezone }
      : { type: 'cron', expression: f.cron.trim() }
  }
  if (f.schedType === 'interval') return { type: 'interval', seconds: Number(f.interval) || 0 }
  if (timezone) return { type: 'once', run_at: localTimeToUTC(f.runAt, timezone) || f.runAt, timezone }
  return { type: 'once', run_at: f.runAt }
}

// Client-side required-field check so we never hand the backend an empty cron
// (which comes back as an opaque "cannot calculate next run time" error).
const validateForm = (f: FormState): string => {
  if (!f.name.trim()) return t('task_name_required')
  if (f.schedType === 'cron' && !f.cron.trim()) return t('task_cron_required')
  if (f.schedType === 'interval' && (!f.interval.trim() || Number(f.interval) < 60)) return t('task_interval_required')
  if (f.schedType === 'once' && !f.runAt) return t('task_once_required')
  if (!f.content.trim()) return t('task_content_required')
  return ''
}

// An agent task carries its model; an empty one clears it on save.
const applyModel = (a: TaskAction, f: FormState): void => {
  if (f.actionType !== 'agent_task') return
  a.model = f.model.model
  a.provider = f.model.model ? f.model.provider : ''
}

const TaskScheduleFields: React.FC<{ form: FormState; set: SetField }> = ({ form, set }) => {
  const cronDesc = form.schedType === 'cron' ? describeCron(form.cron) : ''
  return (
    <>
      <div className="flex gap-4 items-end">
        <div className="flex-1">
          <Field label={t('task_name')} required>
            <TextInput value={form.name} onChange={(e) => set('name', e.target.value)} placeholder={t('task_name')} />
          </Field>
        </div>
        <div className="flex items-center gap-2 pb-2.5">
          <span className="text-xs font-medium text-content-secondary">{t('task_enabled')}</span>
          <Toggle checked={form.enabled} onChange={(v) => set('enabled', v)} />
        </div>
      </div>

      <div className="grid grid-cols-2 gap-4">
        <Field label={t('task_schedule_type')}>
          <Dropdown
            value={form.schedType}
            onChange={(v) => set('schedType', v as FormState['schedType'])}
            options={[
              { value: 'cron', label: t('task_type_cron') },
              { value: 'interval', label: t('task_type_interval') },
              { value: 'once', label: t('task_type_once') },
            ]}
          />
        </Field>
        {form.schedType === 'cron' && (
          <Field label={t('task_cron_expr')} labelTip={t('task_cron_hint')} required>
            <TextInput
              value={form.cron}
              onChange={(e) => set('cron', e.target.value)}
              placeholder="0 9 * * *"
              className="font-mono"
            />
            {cronDesc && <p className="mt-1.5 text-xs font-medium text-accent">{cronDesc}</p>}
          </Field>
        )}
        {form.schedType === 'interval' && (
          <Field label={t('task_interval_seconds')} labelTip={t('task_interval_hint')} required>
            <TextInput
              type="number"
              min={60}
              value={form.interval}
              onChange={(e) => set('interval', e.target.value)}
              placeholder="3600"
            />
          </Field>
        )}
        {form.schedType === 'once' && (
          <Field label={t('task_once_time')} required>
            <TextInput
              type="datetime-local"
              step={1}
              value={form.runAt}
              onChange={(e) => set('runAt', e.target.value)}
            />
          </Field>
        )}
      </div>
    </>
  )
}

const TaskTypeField: React.FC<{ form: FormState; set: SetField }> = ({ form, set }) => (
  <Field label={t('task_action_type')}>
    <Dropdown
      value={form.actionType}
      onChange={(v) => set('actionType', v as TaskAction['type'])}
      options={[
        { value: 'send_message', label: t('task_action_send') },
        { value: 'agent_task', label: t('task_action_agent') },
      ]}
    />
  </Field>
)

// The content textarea; its label follows the task type.
const TaskContentField: React.FC<{ form: FormState; set: SetField }> = ({ form, set }) => {
  const label = form.actionType === 'send_message' ? t('task_fixed_content') : t('task_task_description')
  return (
    <Field label={label}>
      <textarea
        value={form.content}
        onChange={(e) => set('content', e.target.value)}
        rows={3}
        placeholder={label}
        className="w-full px-3 py-2 rounded-btn border border-strong bg-inset text-sm text-content placeholder:text-content-tertiary focus:outline-none focus:border-accent transition-colors resize-none"
      />
    </Field>
  )
}

// The model an agent task runs on, hinting the model of the Agent that runs it.
const TaskModelField: React.FC<{ form: FormState; set: SetField; agentId: string }> = ({ form, set, agentId }) => (
  <Field label={t('board_field_model')} labelTip={t('board_model_tip')}>
    <ModelPicker
      value={form.model}
      onChange={(v) => set('model', v)}
      agentModel={(agentId && findAgent(agentId)?.model) || ''}
    />
  </Field>
)

// Channel + recipient, then the executing Agent (console-only) and the model
// (agent tasks) side by side.
const TargetFields: React.FC<{
  form: FormState
  set: SetField
  picker: Picker
  consoleAgent: ReturnType<typeof useConsoleAgent>
  runAgentId: string
}> = ({ form, set, picker, consoleAgent, runAgentId }) => {
  const showAgent = picker.consoleOnly && consoleAgent.pickable
  const showModel = form.actionType === 'agent_task'
  return (
    <>
      <div className="grid grid-cols-2 gap-4">
        <TaskTypeField form={form} set={set} />
        <InstanceField picker={picker} />
      </div>
      <RecipientField picker={picker} />
      {(showAgent || showModel) && (
        <div className="grid grid-cols-2 gap-4">
          {showAgent && (
            <Field label={t('board_field_agent')}>
              <AgentDropdown
                agents={consoleAgent.agents}
                value={consoleAgent.agentId}
                onChange={consoleAgent.setAgentId}
              />
            </Field>
          )}
          {showModel && <TaskModelField form={form} set={set} agentId={runAgentId} />}
        </div>
      )}
    </>
  )
}

// ------------------------------------------------------------------
// Create modal. `presetCron` seeds the schedule (the week view opens it from
// a time slot).
// ------------------------------------------------------------------

export const TaskCreateModal: React.FC<{ presetCron?: string; onClose: () => void; onCreated: () => void }> = ({
  presetCron,
  onClose,
  onCreated,
}) => {
  const [form, setForm] = useState<FormState>({
    name: '',
    enabled: true,
    schedType: 'cron',
    cron: presetCron || '',
    interval: '',
    runAt: '',
    actionType: 'agent_task',
    content: '',
    model: { provider: '', model: '' },
  })
  const set: SetField = (k, v) => setForm((p) => ({ ...p, [k]: v }))
  const picker = useRecipientPicker({})
  const consoleAgent = useConsoleAgent('')
  const ownerId = useOwnerId(picker, consoleAgent)
  const runAgentId = picker.consoleOnly ? consoleAgent.agentId : ownerId
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const submit = async () => {
    const invalid = validateForm(form)
    if (invalid) return setError(invalid)
    if (!picker.value.instanceId) return setError(t('task_instance_required'))
    const recipient = picker.value.recipient
    if (!picker.consoleOnly && !recipient) return setError(t('task_recipient_required'))

    // The owning Agent of a channel task is derived server-side from its
    // instance; a console-only task names the Agent that runs it.
    const action: TaskAction =
      picker.consoleOnly || !recipient
        ? { type: form.actionType, channel_type: 'web', receiver: '' }
        : {
            type: form.actionType,
            channel_type: recipient.channel_type,
            instance_id: recipient.instance_id || recipient.channel_type,
            receiver: recipient.receiver,
          }
    if (form.actionType === 'send_message') action.content = form.content.trim()
    else action.task_description = form.content.trim()
    applyModel(action, form)

    setSaving(true)
    setError('')
    try {
      const res = await apiClient.createTask({
        name: form.name.trim(),
        enabled: form.enabled,
        schedule: buildSchedule(form),
        action,
        agent_id: picker.consoleOnly ? consoleAgent.agentId : '',
      })
      if (res.status !== 'success') throw new Error(res.message || t('task_create_error'))
      onCreated()
    } catch (e) {
      setError(e instanceof Error ? e.message : t('task_create_error'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open
      size="lg"
      title={t('task_add_title')}
      headerRight={<OwnerChip agentId={ownerId} />}
      onClose={onClose}
      footer={
        <>
          <Btn variant="ghost" onClick={onClose} disabled={saving}>
            {t('task_cancel')}
          </Btn>
          <Btn variant="primary" onClick={submit} disabled={saving}>
            {t('task_save')}
          </Btn>
        </>
      }
    >
      <FormError message={error} />
      <TaskScheduleFields form={form} set={set} />
      <TargetFields form={form} set={set} picker={picker} consoleAgent={consoleAgent} runAgentId={runAgentId} />
      <TaskContentField form={form} set={set} />
    </Modal>
  )
}

// ------------------------------------------------------------------
// Edit modal: console-only and IM tasks reuse the create picker, preselected to
// the current target; a task made in a Web chat keeps its channel read-only.
// ------------------------------------------------------------------

export const TaskEditModal: React.FC<{
  task: SchedulerTask
  onClose: () => void
  onSaved: () => void
  onDeleted: () => void
}> = ({ task, onClose, onSaved, onDeleted }) => {
  const origAction: TaskAction = task.action || { type: 'send_message' }
  const wasConsole = isConsoleOnly(origAction)
  const isWeb = (origAction.channel_type || 'web') === 'web' && !wasConsole
  const schedule = (task.schedule || { type: 'cron' }) as TaskSchedule
  const timezone = schedule.timezone || ''

  const [form, setForm] = useState<FormState>({
    name: task.name || '',
    enabled: task.enabled !== false,
    schedType: schedule.type || 'cron',
    cron: schedule.type === 'cron' ? schedule.expression || '' : '',
    interval: schedule.type === 'interval' && schedule.seconds ? String(schedule.seconds) : '',
    runAt: schedule.type === 'once' ? toDateTimeLocal(schedule.run_at, timezone) : '',
    actionType: origAction.type || 'send_message',
    content: origAction.content || origAction.task_description || '',
    model: { provider: origAction.model ? origAction.provider || '' : '', model: origAction.model || '' },
  })
  const set: SetField = (k, v) => setForm((p) => ({ ...p, [k]: v }))

  const picker = useRecipientPicker(
    isWeb || wasConsole
      ? {}
      : { instanceId: origAction.instance_id || origAction.channel_type, receiver: origAction.receiver }
  )
  const consoleAgent = useConsoleAgent(wasConsole ? task.agent_id || '' : '')
  const pickerOwnerId = useOwnerId(picker, consoleAgent, task.agent_id || '')
  const ownerId = isWeb ? task.agent_id || '' : pickerOwnerId
  const consoleOnly = !isWeb && picker.consoleOnly
  const runAgentId = isWeb ? task.agent_id || '' : consoleOnly ? consoleAgent.agentId : pickerOwnerId
  const bump = useTaskStore((s) => s.bump)

  const [saving, setSaving] = useState(false)
  const [running, setRunning] = useState(false)
  const [runStatus, setRunStatus] = useState('')
  const [error, setError] = useState('')

  const buildAction = (): TaskAction | null => {
    const a: TaskAction = {
      type: form.actionType,
      channel_type: 'web',
      receiver: '',
      receiver_name: '',
      is_group: false,
      notify_session_id: '',
    }
    if (form.actionType === 'send_message') a.content = form.content.trim()
    else a.task_description = form.content.trim()
    applyModel(a, form)
    if (isWeb) {
      // A chat session isn't a switchable target: keep it as stored.
      a.channel_type = origAction.channel_type || 'web'
      a.receiver = origAction.receiver || ''
      a.receiver_name = origAction.receiver_name || ''
      a.is_group = origAction.is_group || false
      a.notify_session_id = origAction.notify_session_id || ''
    } else if (!consoleOnly) {
      const r = picker.value.recipient
      if (!r) return null
      a.channel_type = r.channel_type
      a.instance_id = r.instance_id || r.channel_type
      a.receiver = r.receiver
      a.receiver_name = r.name || r.receiver
      a.is_group = r.is_group || false
      a.notify_session_id = r.session_id || r.receiver
      // Channel-specific ids only hold for the same target.
      if (
        a.channel_type === (origAction.channel_type || '') &&
        a.receiver === (origAction.receiver || '') &&
        origAction.dingtalk_sender_staff_id
      ) {
        a.dingtalk_sender_staff_id = origAction.dingtalk_sender_staff_id
      }
    }
    return a
  }

  const save = async () => {
    const invalid = validateForm(form)
    if (invalid) return setError(invalid)
    if (!isWeb && !consoleOnly && !picker.value.instanceId) return setError(t('task_instance_required'))
    const action = buildAction()
    if (!action) return setError(t('task_recipient_required'))
    setSaving(true)
    setError('')
    try {
      const res = await apiClient.updateTask(
        task.id,
        {
          name: form.name.trim(),
          enabled: form.enabled,
          schedule: buildSchedule(form, timezone),
          action,
        },
        consoleOnly ? consoleAgent.agentId : task.agent_id || ''
      )
      const failed = res as { status?: string; message?: string }
      if (failed.status && failed.status !== 'success') throw new Error(failed.message || t('task_save_error'))
      onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : t('task_save_error'))
    } finally {
      setSaving(false)
    }
  }

  const del = async () => {
    const ok = await askConfirm({ titleKey: 'task_delete', msgKey: 'task_delete_confirm', okKey: 'task_delete' })
    if (!ok) return
    setSaving(true)
    try {
      await apiClient.deleteTask(task.id, task.agent_id || '')
      onDeleted()
    } catch {
      setSaving(false)
    }
  }

  const runNow = async () => {
    if (!(await confirmRunNow(task))) return
    setRunning(true)
    setRunStatus('')
    setError('')
    try {
      const result = await apiClient.runTask(task.id, task.agent_id || '')
      if (result.status !== 'success') throw new Error(result.message || t('task_run_error'))
      setRunStatus(t('task_run_started'))
      bump()
    } catch (e) {
      setError(e instanceof Error ? e.message : t('task_run_error'))
    } finally {
      setRunning(false)
    }
  }

  return (
    <Modal
      open
      size="lg"
      title={t('task_edit_title')}
      headerRight={<OwnerChip agentId={ownerId} />}
      onClose={onClose}
      footer={
        <>
          <Btn variant="danger" onClick={del} disabled={saving} className="mr-auto">
            {t('task_delete')}
          </Btn>
          <Btn variant="ghost" onClick={runNow} disabled={saving || running}>
            {running ? (
              <Loader2 size={14} className="inline animate-spin mr-1" />
            ) : (
              <Play size={14} className="inline mr-1" />
            )}
            {t('task_run_now')}
          </Btn>
          <Btn variant="ghost" onClick={onClose} disabled={saving}>
            {t('task_cancel')}
          </Btn>
          <Btn variant="primary" onClick={save} disabled={saving}>
            {t('task_save')}
          </Btn>
        </>
      }
    >
      <FormError message={error} />
      <TaskScheduleFields form={form} set={set} />

      {isWeb ? (
        <>
          <div className="grid grid-cols-2 gap-4">
            <TaskTypeField form={form} set={set} />
            <Field label={t('task_channel')}>
              <TextInput value={origAction.channel_type || 'web'} disabled />
            </Field>
          </div>
          <Field label={t('task_receiver')}>
            <TextInput value={origAction.receiver_name || origAction.receiver || '--'} disabled />
          </Field>
          <p className="text-xs text-content-tertiary">{t('task_channel_locked')}</p>
          {form.actionType === 'agent_task' && (
            <div className="grid grid-cols-2 gap-4">
              <TaskModelField form={form} set={set} agentId={runAgentId} />
            </div>
          )}
        </>
      ) : (
        <TargetFields form={form} set={set} picker={picker} consoleAgent={consoleAgent} runAgentId={runAgentId} />
      )}

      <TaskContentField form={form} set={set} />

      {runStatus && <p className="text-xs text-success">{runStatus}</p>}
    </Modal>
  )
}
