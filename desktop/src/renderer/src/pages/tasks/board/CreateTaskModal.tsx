import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Loader2, Paperclip } from 'lucide-react'
import apiClient from '../../../api/client'
import { t } from '../../../i18n'
import AgentAvatar from '../../../components/AgentAvatar'
import { Btn, Field, Modal, TextInput } from '../../settings/primitives'
import { enabledDefaultFirst, findAgent, selectMultiAgent, useAgentStore } from '../../../store/agentStore'
import type { BoardTask, TaskTargetRef } from '../../../taskTypes'
import TargetPicker, { loadTaskTargets, targetKey } from '../shared/TargetPicker'
import CheckpointEditor from '../shared/CheckpointEditor'
import ModelPicker, { type TaskModelChoice } from '../shared/ModelPicker'
import RichSelect from '../shared/RichSelect'
import AttachmentChips, { useAttachments } from '../shared/attachments'

// A new task reports where the last one did, while that chat is still there.
const TARGET_STORE = 'cow_task_target'

const rememberedTarget = (): string => {
  try {
    return localStorage.getItem(TARGET_STORE) || ''
  } catch {
    return ''
  }
}

interface CreateTaskModalProps {
  open: boolean
  onClose: () => void
  onCreated: (task: BoardTask) => void
  prefill?: { prompt?: string; title?: string }
}

const CreateTaskModal: React.FC<CreateTaskModalProps> = ({ open, onClose, onCreated, prefill }) => {
  const multiAgent = useAgentStore(selectMultiAgent)
  const allAgents = useAgentStore((s) => s.agents)
  const defaultAgentId = useAgentStore((s) => s.defaultAgentId)
  const activeAgentId = useAgentStore((s) => s.activeAgentId)
  const agents = useMemo(() => enabledDefaultFirst(allAgents, defaultAgentId), [allAgents, defaultAgentId])
  const showAgent = multiAgent && agents.length > 1

  const [prompt, setPrompt] = useState('')
  const [title, setTitle] = useState('')
  const [agentId, setAgentId] = useState('')
  const [target, setTarget] = useState<TaskTargetRef | null>(null)
  const [checkpoints, setCheckpoints] = useState<string[]>([])
  const [model, setModel] = useState<TaskModelChoice>({ provider: '', model: '' })
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const promptRef = useRef<HTMLTextAreaElement>(null)
  const targetTouched = useRef(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const { files, setFiles, uploading, uploadError, setUploadError, upload, onPaste } = useAttachments()

  useEffect(() => {
    if (!open) return
    setPrompt(prefill?.prompt || '')
    setFiles([])
    setUploadError('')
    setTitle(prefill?.title || '')
    setAgentId(
      agents.some((a) => a.id === activeAgentId)
        ? activeAgentId
        : agents.some((a) => a.id === defaultAgentId)
          ? defaultAgentId
          : agents[0]?.id || ''
    )
    setTarget(null)
    setCheckpoints([])
    setModel({ provider: '', model: '' })
    setError('')
    targetTouched.current = false
    const remembered = rememberedTarget()
    loadTaskTargets(true)
      .then((bots) => {
        if (targetTouched.current || !remembered) return
        const chat = bots.flatMap((b) => b.chats).find((c) => targetKey(c) === remembered)
        if (chat) setTarget({ instance_id: chat.instance_id, receiver: chat.receiver })
      })
      .catch(() => {})
    const timer = setTimeout(() => promptRef.current?.focus(), 30)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const effectiveAgentId = (showAgent && agentId) || activeAgentId || defaultAgentId || ''
  const agentModel = findAgent(effectiveAgentId)?.model || ''

  const submit = async () => {
    if (submitting || uploading) return
    const text = prompt.trim()
    if (!text) {
      setError(t('board_prompt_required'))
      promptRef.current?.focus()
      return
    }
    setError('')
    setSubmitting(true)
    try {
      const task = await apiClient.createBoardTask({
        prompt: text,
        attachments: files,
        title: title.trim(),
        target,
        checkpoints,
        agent_id: effectiveAgentId,
        model: model.model,
        provider: model.model ? model.provider : '',
      })
      try {
        localStorage.setItem(TARGET_STORE, targetKey(target))
      } catch {
        /* storage unavailable */
      }
      onCreated(task)
    } catch (err) {
      setError((err instanceof Error && err.message) || t('board_action_failed'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      open={open}
      title={t('board_create_title')}
      onClose={onClose}
      size="lg"
      footer={
        <>
          <Btn onClick={onClose}>{t('cancel')}</Btn>
          <Btn variant="primary" onClick={() => void submit()} disabled={submitting || !!uploading} className="inline-flex items-center gap-1.5">
            {submitting && <Loader2 size={13} className="animate-spin" />}
            {t('board_submit')}
          </Btn>
        </>
      }
    >
      {(error || uploadError) && (
        <div className="rounded-btn border border-danger-border bg-danger-soft px-3 py-2 text-sm text-danger">{error || uploadError}</div>
      )}
      <p className="text-xs text-content-tertiary -mt-1">{t('board_create_desc')}</p>
      <Field label={t('board_field_prompt')} labelTip={t('board_prompt_hint')} required>
        <textarea
          ref={promptRef}
          rows={5}
          value={prompt}
          onChange={(e) => {
            setPrompt(e.target.value)
            if (error) setError('')
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault()
              void submit()
            }
          }}
          placeholder={t('board_prompt_placeholder')}
          onPaste={onPaste}
          className="w-full px-3 py-2 rounded-btn border border-strong bg-inset text-sm text-content placeholder:text-content-tertiary placeholder:opacity-60 focus:outline-none focus:border-accent transition-colors resize-y"
        />
        <AttachmentChips files={files} onRemove={(i) => setFiles((prev) => prev.filter((_, j) => j !== i))} />
        <input
          ref={fileInputRef}
          type="file"
          className="hidden"
          multiple
          onChange={(e) => {
            void upload(Array.from(e.target.files || []))
            e.target.value = ''
          }}
        />
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          disabled={!!uploading}
          className="mt-1 flex items-center gap-1.5 text-xs text-content-secondary hover:text-accent cursor-pointer transition-colors disabled:opacity-50"
        >
          {uploading ? <Loader2 size={13} className="animate-spin" /> : <Paperclip size={13} />}
          {t('board_attach')}
        </button>
      </Field>
      <Field label={t('board_field_title')}>
        <TextInput
          value={title}
          maxLength={60}
          onChange={(e) => setTitle(e.target.value)}
          placeholder={t('board_title_placeholder')}
        />
      </Field>
      {showAgent && (
        <Field label={t('board_field_agent')}>
          <RichSelect
            value={agentId}
            onChange={setAgentId}
            options={agents.map((a) => ({
              value: a.id,
              label: a.name || a.id,
              icon: <AgentAvatar agent={a} size={18} />,
            }))}
          />
        </Field>
      )}
      <Field label={t('board_field_model')} labelTip={t('board_model_tip')}>
        <ModelPicker value={model} onChange={setModel} agentModel={agentModel} />
      </Field>
      <Field label={t('board_field_target')} labelTip={t('board_target_tip')}>
        <TargetPicker
          value={target}
          onChange={(next) => {
            targetTouched.current = true
            setTarget(next)
          }}
        />
      </Field>
      <Field label={t('board_field_checkpoints')} labelTip={t('board_checkpoints_tip')}>
        <CheckpointEditor value={checkpoints} onChange={setCheckpoints} />
      </Field>
    </Modal>
  )
}

export default CreateTaskModal
