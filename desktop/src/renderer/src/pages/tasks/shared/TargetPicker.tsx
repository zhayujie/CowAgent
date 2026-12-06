import React, { useEffect, useMemo, useState } from 'react'
import { CircleAlert, Info, RotateCw, TriangleAlert } from 'lucide-react'
import apiClient from '../../../api/client'
import { t, tf } from '../../../i18n'
import { relTime } from '../taskFormat'
import type { TaskTargetBot, TaskTargetChat, TaskTargetRef } from '../../../taskTypes'
import RichSelect, { type RichOption } from './RichSelect'

// One directory for every open picker: a refresh in one redraws the others.
let targetsCache: TaskTargetBot[] | null = null
let targetsInflight: Promise<TaskTargetBot[]> | null = null
const targetListeners = new Set<(bots: TaskTargetBot[]) => void>()

export function loadTaskTargets(force = false): Promise<TaskTargetBot[]> {
  if (targetsInflight) return targetsInflight
  if (targetsCache && !force) return Promise.resolve(targetsCache)
  targetsInflight = apiClient
    .getTaskTargets()
    .then((bots) => {
      targetsCache = bots
      targetListeners.forEach((fn) => fn(bots))
      return bots
    })
    .finally(() => {
      targetsInflight = null
    })
  return targetsInflight
}

/** "<instance_id>\n<receiver>", the form the last pick is remembered in; '' is the console. */
export const targetKey = (target: Pick<TaskTargetRef, 'instance_id' | 'receiver'> | null | undefined): string =>
  target && target.receiver ? `${target.instance_id || ''}\n${target.receiver}` : ''

const targetFromKey = (key: string): TaskTargetRef | null => {
  if (!key) return null
  const [instance_id, receiver] = key.split('\n')
  return { instance_id, receiver }
}

// Chats come most recent first; a direct chat is the safer default than a group.
const defaultChat = (bot: TaskTargetBot | undefined): TaskTargetChat | null => {
  const chats = bot?.chats || []
  return chats.find((c) => !c.is_group) || chats[0] || null
}

const chatLabel = (chat: TaskTargetChat): string => {
  const kind = t(chat.is_group ? 'board_target_group' : 'board_target_direct')
  return chat.name ? `${kind} · ${chat.name}` : kind
}

interface TargetPickerProps {
  /** null is the console only. */
  value: TaskTargetRef | null
  onChange: (value: TaskTargetRef | null) => void
  disabled?: boolean
  /** The saved target's label, shown while its bot or chat is no longer listed. */
  currentLabel?: string
}

/** Where a task reports, picked in two steps: which bot, then which of the chats it has had. */
const TargetPicker: React.FC<TargetPickerProps> = ({ value, onChange, disabled, currentLabel }) => {
  const [bots, setBots] = useState<TaskTargetBot[] | null>(targetsCache)
  const [failed, setFailed] = useState(false)
  const [loading, setLoading] = useState(false)
  // Kept apart from `value`: a bot nobody has chatted with yet is picked
  // while the target stays the console.
  const [botId, setBotId] = useState(value?.receiver ? value.instance_id || '' : '')
  const key = targetKey(value)

  const load = (force: boolean) => {
    setLoading(true)
    loadTaskTargets(force)
      .then((list) => {
        setBots(list)
        setFailed(false)
      })
      .catch(() => setFailed(true))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    targetListeners.add(setBots)
    load(false)
    return () => {
      targetListeners.delete(setBots)
    }
  }, [])

  useEffect(() => {
    if (value?.receiver) setBotId(value.instance_id || '')
  }, [value?.instance_id, value?.receiver])

  const bot = bots?.find((b) => b.instance_id === botId)

  // A bot with chats always reports to one of them.
  useEffect(() => {
    if (!bot || key || disabled) return
    const chat = defaultChat(bot)
    if (chat) onChange({ instance_id: chat.instance_id, receiver: chat.receiver })
  }, [bot, key, disabled])

  const botOptions = useMemo<RichOption[]>(() => {
    const options: RichOption[] = [
      { value: '', label: t('board_target_console'), hint: failed ? '' : t('board_target_console_hint') },
    ]
    if (!bots) return options
    for (const b of bots) {
      options.push({ value: b.instance_id, label: b.label, hint: tf('board_target_bot_hint', { n: b.chats.length }) })
    }
    if (botId && !bots.some((b) => b.instance_id === botId)) {
      options.push({ value: botId, label: currentLabel || botId, hint: t('board_target_bot_off_short') })
    }
    return options
  }, [bots, botId, failed, currentLabel])

  const chatOptions = useMemo<RichOption[]>(() => {
    if (!bot) return []
    const options: RichOption[] = bot.chats.map((c) => ({
      value: targetKey(c),
      label: chatLabel(c),
      hint: c.last_seen_at ? tf('board_target_seen', { t: relTime(c.last_seen_at) }) : '',
    }))
    // A chat the directory has since forgotten stays selectable as saved.
    if (key && !options.some((o) => o.value === key)) {
      options.unshift({ value: key, label: currentLabel || t('board_target_direct') })
    }
    return options
  }, [bot, key, currentLabel])

  const pickBot = (id: string) => {
    if (id === botId) return
    setBotId(id)
    const chat = id ? defaultChat(bots?.find((b) => b.instance_id === id)) : null
    onChange(chat ? { instance_id: chat.instance_id, receiver: chat.receiver } : null)
  }

  let hint: { icon: React.ReactNode; text: string; warn: boolean } | null = null
  if (failed) {
    hint = { icon: <CircleAlert size={11} />, text: t('board_load_failed'), warn: true }
  } else if (bots && !botId && bots.length === 0) {
    hint = { icon: <Info size={11} />, text: t('board_target_no_bots'), warn: false }
  } else if (bots && botId && !bot) {
    hint = { icon: <TriangleAlert size={11} />, text: t('board_target_bot_off'), warn: true }
  } else if (bot && chatOptions.length === 0) {
    hint = { icon: <Info size={11} />, text: tf('board_target_no_chat', { bot: bot.label }), warn: true }
  }

  return (
    <div>
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center gap-1.5">
          <div className="flex-1 min-w-0">
            <RichSelect value={botId} options={botOptions} onChange={pickBot} disabled={disabled} />
          </div>
          <button
            type="button"
            onClick={() => load(true)}
            disabled={loading}
            title={t('board_target_refresh')}
            className="flex-shrink-0 p-2 rounded-btn text-content-tertiary hover:text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors disabled:cursor-default"
          >
            <RotateCw size={13} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
        {bot && chatOptions.length > 0 && (
          <div className="pr-[34px]">
            <RichSelect
              value={key}
              options={chatOptions}
              onChange={(k) => k !== key && onChange(targetFromKey(k))}
              disabled={disabled}
            />
          </div>
        )}
      </div>
      {hint && (
        <p
          className={`flex items-start gap-1.5 mt-1.5 text-[11.5px] leading-normal ${
            hint.warn ? 'text-warning' : 'text-content-tertiary'
          }`}
        >
          <span className="mt-[3px] flex-shrink-0">{hint.icon}</span>
          <span>{hint.text}</span>
        </p>
      )}
    </div>
  )
}

export default TargetPicker
