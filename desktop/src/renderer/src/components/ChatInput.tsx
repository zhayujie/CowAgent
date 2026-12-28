import React, { useState, useRef, useEffect, useLayoutEffect, useMemo, forwardRef, useImperativeHandle } from 'react'
import {
  Plus,
  Paperclip,
  Square,
  X,
  File as FileIcon,
  Loader2,
  AtSign,
  Folder,
  Mic
} from 'lucide-react'
import { flushSync } from 'react-dom'
import { t, tf, getLang } from '../i18n'
import { product } from '@product'
import type { Attachment, WorkspaceEntry, AgentBadge } from '../types'
import AgentAvatar from './AgentAvatar'
import { getDraft, setDraft, PREFILL_EVENT } from '../store/draftStore'
import { sessionOwner } from '../store/sessionStore'
import apiClient from '../api/client'
import { PaperPlaneIcon } from './icons'
import { WORKSPACE_DRAG_TYPE } from './FileTree'
import { iconFor, colorFor } from '../lib/fileKind'
import { Dictation, createSpokenText, type DictationHooks, type DictationState, type SpokenText } from '../lib/dictation'
import { LiveDictation, dropLiveSession, openLiveSession, type LivePost } from '../lib/liveDictation'
import WorkspaceSelector from './WorkspaceSelector'
import PermissionSelector from './PermissionSelector'
import ModelSelector from './ModelSelector'
import AgentSelector from './AgentSelector'
import { useAgentStore, selectMultiAgent } from '../store/agentStore'
import Tooltip from './Tooltip'
import ContextUsagePopover from './ContextUsagePopover'
import { useSessionSettingsStore, selectSharedConversation } from '../store/sessionSettingsStore'
import MessageQueue from './MessageQueue'
import { useMessageQueueStore, MESSAGE_QUEUE_MAX, type QueuedMessage } from '../store/messageQueueStore'

export type ChatInputHandle = (text: string, attachments: Attachment[]) => void

// Voice input needs MediaRecorder + getUserMedia; hide the mic when absent.
const micSupported =
  typeof navigator !== 'undefined' &&
  !!navigator.mediaDevices?.getUserMedia &&
  typeof window.MediaRecorder !== 'undefined'

// Dispatched on window to start or stop voice input from outside the input.
export const VOICE_TOGGLE_EVENT = 'cow:toggle-voice'

interface SlashCommand {
  cmd: string
  desc: string
  // 'new'/'clear' run a local action; 'send' (default) is a completion that
  // gets sent to the backend as a normal message (handled by command plugins).
  action?: 'new' | 'clear'
}

/** A dictation, from the click that starts it until its last sentence is written. */
interface DictationSession {
  sid: string
  text: SpokenText
  run: Dictation | LiveDictation | null
  stopped: boolean
  sendAfter: boolean
}

interface ChatInputProps {
  /** `spoken`: the message was dictated, so the reply may be read out. */
  onSend: (message: string, attachments: Attachment[], spoken?: boolean) => void
  onNewChat: () => void
  onStop: () => void
  onClearContext: () => void
  isStreaming: boolean
  sessionId: string
  // Navigate to the Agent config (used by the context pie's "Config" action).
  onAdjustContext: () => void
  // Transient toast surface owned by the page.
  onToast?: (msg: string) => void
  // Optional line above the composer card (e.g. no chat model set up yet).
  notice?: React.ReactNode
}

const ChatInput = forwardRef<ChatInputHandle, ChatInputProps>(function ChatInput(
  { onSend, onNewChat, onStop, onClearContext, isStreaming, sessionId, onAdjustContext, onToast, notice },
  ref
) {
  // Restore this session's draft on mount (lazy init: the very first render
  // must already show it, otherwise the write-through effect below would
  // overwrite the saved draft with the initial empty state).
  const [text, setText] = useState(() => getDraft(sessionId).text)
  const [attachments, setAttachments] = useState(() => getDraft(sessionId).attachments)
  // Session the input currently holds the draft of. Lags `sessionId` by one
  // effect on a switch, so the write-through never files text under the wrong
  // conversation.
  const draftSidRef = useRef(sessionId)
  // Show the Agent picker only when the install runs a team. Single-Agent
  // clients never see it, keeping the composer row identical to before.
  const multiAgent = useAgentStore(selectMultiAgent)
  // A group conversation has several Agents, each answering on its own model, so
  // there's no single per-session model to pin — hide the chip, like the web.
  const sharedConversation = useSessionSettingsStore(
    (s) => (s.sessionId === sessionId ? selectSharedConversation(s) : false)
  )
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState('')
  // Locks the composer while a synchronous context compaction runs.
  const [compacting, setCompacting] = useState(false)
  // Bumped when a turn finishes so the context pie refetches fresh usage.
  const [ctxRefreshKey, setCtxRefreshKey] = useState(0)
  const wasStreamingRef = useRef(isStreaming)
  const [dragOver, setDragOver] = useState(false)
  const [slashOpen, setSlashOpen] = useState(false)
  const [slashIndex, setSlashIndex] = useState(0)
  // `@` picker: Agent mentions (group chats only) come first, then workspace
  // files. Agents are matched locally against the session roster; files are
  // fetched from the backend as the user types.
  const [mentionItems, setMentionItems] = useState<WorkspaceEntry[]>([])
  const [mentionAgents, setMentionAgents] = useState<AgentBadge[]>([])
  const [mentionIndex, setMentionIndex] = useState(0)
  const mentionStartRef = useRef(-1)
  const mentionTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // Everyone addressable with @ in the current group chat, the owner included:
  // there it is one voice among several, and @ is how the user picks it back
  // out after a teammate has been speaking.
  const team = useSessionSettingsStore((s) => (s.sessionId === sessionId ? s.cfg?.team : undefined))
  const mentionRoster = useMemo<AgentBadge[]>(() => {
    if (!sharedConversation) return []
    const roster: AgentBadge[] = []
    for (const m of [team?.owner, ...(team?.members || [])]) {
      if (m && !roster.some((a) => a.id === m.id)) roster.push(m)
    }
    return roster
  }, [sharedConversation, team])
  const composingRef = useRef(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  // Voice input: what is said is written into the input while the user talks,
  // to be edited or sent together with attachments. Never sent by itself.
  const [micState, setMicState] = useState<DictationState>('idle')
  const [micError, setMicError] = useState('')
  const micErrorTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const dictationRef = useRef<DictationSession | null>(null)
  // Whether the input holds dictated text, which decides if the reply is spoken
  // under "reply with voice to voice".
  const spokenRef = useRef(false)

  const flashMicError = (msg: string) => {
    setMicError(msg)
    if (micErrorTimerRef.current) clearTimeout(micErrorTimerRef.current)
    micErrorTimerRef.current = setTimeout(() => setMicError(''), 2500)
  }

  const transcribe = async (audio: Blob) => {
    const res = await apiClient.voiceAsr(audio)
    if (res.status !== 'success') throw new Error(res.message || t('mic_error'))
    return (res.text || '').trim()
  }

  // Write a result for one sentence, over the one before it.
  const writeSpoken = async (session: DictationSession, id: number, spoken: string, final: boolean) => {
    // Changing the text in the middle of an IME composition breaks it. An
    // interim result can be skipped, a final one has to wait.
    while (composingRef.current) {
      if (!final) return
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    const el = textareaRef.current
    if (!el || draftSidRef.current !== session.sid) {
      const draft = getDraft(session.sid)
      session.text.sync(draft.text)
      const change = session.text.put(id, spoken, final)
      if (change) setDraft(session.sid, { ...draft, text: change.value })
      return
    }
    session.text.sync(el.value)
    const change = session.text.put(id, spoken, final)
    if (!change) return
    const start = change.move(el.selectionStart)
    const end = change.move(el.selectionEnd)
    spokenRef.current = true
    // Flushed so the caret can be put back.
    flushSync(() => setText(change.value))
    el.setSelectionRange(start, end)
    if (start === el.value.length) el.scrollTop = el.scrollHeight
  }

  const startDictation = async () => {
    const el = textareaRef.current
    const sid = draftSidRef.current
    const session: DictationSession = {
      sid,
      text: createSpokenText(el?.value ?? '', el?.selectionEnd ?? 0),
      run: null,
      stopped: false,
      sendAfter: false,
    }
    dictationRef.current = session
    const since = performance.now()
    setMicState('starting')
    const post: LivePost = (path, body, timeoutMs) => apiClient.voiceLive(path, body, timeoutMs)
    const opening = openLiveSession(post)
    let stream: MediaStream
    try {
      const granted = await window.electronAPI?.requestMicAccess?.()
      if (granted === false) {
        dictationRef.current = null
        setMicState('idle')
        void dropLiveSession(opening, post)
        flashMicError(t('mic_permission_denied'))
        return
      }
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (e) {
      // Surface the concrete failure name so a denied/missing-device/insecure
      // context can be told apart instead of always blaming permissions.
      dictationRef.current = null
      setMicState('idle')
      void dropLiveSession(opening, post)
      flashMicError(`${t('mic_permission_denied')} (${(e as Error).name || 'Error'})`)
      return
    }
    // Sent, or left the conversation, while the permission prompt was open.
    if (session.stopped) {
      stream.getTracks().forEach((track) => track.stop())
      dictationRef.current = null
      setMicState('idle')
      void dropLiveSession(opening, post)
      if (session.sendAfter && draftSidRef.current === sid && textareaRef.current) handleSubmitRef.current()
      return
    }
    try {
      const hooks: DictationHooks = {
        transcribe,
        onText: (id, spoken, final) => writeSpoken(session, id, spoken, final),
        onState: setMicState,
        onError: (e) => flashMicError(e.message || t('mic_error')),
      }
      session.run = (await LiveDictation.open(stream, opening, post, hooks, since)) || new Dictation(stream, hooks)
      // Stopped while the microphone was being connected.
      if (session.stopped) void finishDictation(session)
    } catch (e) {
      stream.getTracks().forEach((track) => track.stop())
      dictationRef.current = null
      setMicState('idle')
      flashMicError(`${t('mic_error')}: ${(e as Error).message}`)
    }
  }

  const stopDictation = async () => {
    const session = dictationRef.current
    if (!session || session.stopped) return
    session.stopped = true
    if (session.run) await finishDictation(session)
  }

  const finishDictation = async (session: DictationSession) => {
    if (!session.run) return
    const { heard, wrote, failed } = await session.run.finish()
    dictationRef.current = null
    if (!heard) flashMicError(t('mic_too_short'))
    else if (!wrote && !failed) flashMicError(t('mic_no_speech'))
    // Switched away or unmounted meanwhile: the text is in that session's draft.
    if (draftSidRef.current !== session.sid || !textareaRef.current) return
    if (session.sendAfter && !failed) handleSubmitRef.current()
    // Leave the focus alone if the user has moved on to another field.
    else if (!document.activeElement?.matches('input, textarea, [contenteditable="true"]')) textareaRef.current?.focus()
  }

  const toggleMic = () => {
    if (dictationRef.current) void stopDictation()
    else void startDictation()
  }
  // A mouse opens the microphone as the button goes down, not up: every bit
  // counts for the first word. The click that follows is part of that press.
  const micPressedRef = useRef(false)
  const pressMic = (e: React.PointerEvent) => {
    micPressedRef.current = e.pointerType === 'mouse' && e.button === 0 && !dictationRef.current
    if (micPressedRef.current) toggleMic()
  }
  const clickMic = () => {
    if (!micPressedRef.current) toggleMic()
    micPressedRef.current = false
  }
  const toggleMicRef = useRef(toggleMic)
  toggleMicRef.current = toggleMic

  // The app menu's Voice Input shortcut.
  useEffect(() => {
    if (!micSupported) return
    const onToggle = () => toggleMicRef.current()
    window.addEventListener(VOICE_TOGGLE_EVENT, onToggle)
    return () => window.removeEventListener(VOICE_TOGGLE_EVENT, onToggle)
  }, [])

  // Release the mic and timers when the chat page unmounts.
  useEffect(() => {
    return () => {
      // What was said last still goes into the session's draft.
      void stopDictation()
      if (micErrorTimerRef.current) clearTimeout(micErrorTimerRef.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Per-session model / permission chips follow the active conversation.
  useEffect(() => {
    useSessionSettingsStore.getState().refresh(sessionId)
    useSessionSettingsStore.getState().setOpenMenu(null)
  }, [sessionId])

  // Refresh the context pie when a turn finishes (streaming true -> false) so
  // the indicator tracks usage in real time, matching the web console.
  useEffect(() => {
    if (wasStreamingRef.current && !isStreaming) setCtxRefreshKey((k) => k + 1)
    wasStreamingRef.current = isStreaming
  }, [isStreaming])

  // Also refresh when switching conversations.
  useEffect(() => {
    setCtxRefreshKey((k) => k + 1)
  }, [sessionId])

  // Local actions ('new'/'clear') plus completion commands handled by backend
  // command plugins (cow_cli/godcmd). Commands ending with a space expect an
  // argument, so selecting them keeps focus in the input instead of sending.
  const slashCommands: SlashCommand[] = [
    { cmd: '/new', desc: t('slash_new'), action: 'new' },
    { cmd: '/clear', desc: t('slash_clear'), action: 'clear' },
    { cmd: '/help', desc: t('slash_help') },
    { cmd: '/status', desc: t('slash_status') },
    { cmd: '/context', desc: t('slash_context') },
    { cmd: '/compact', desc: t('slash_compact') },
    { cmd: '/skill list', desc: t('slash_skill_list') },
    // An upload-only product still searches and installs from its own catalogue.
    ...(product.skills?.uploadOnly && !product.skills?.Market
      ? []
      : [
          { cmd: '/skill search ', desc: t('slash_skill_search') },
          { cmd: '/skill install ', desc: t('slash_skill_install') },
        ]),
    { cmd: '/memory dream ', desc: t('slash_memory_dream') },
    { cmd: '/knowledge', desc: t('slash_knowledge') },
    { cmd: '/knowledge list', desc: t('slash_knowledge_list') },
    { cmd: '/install-browser', desc: t('slash_install_browser') },
    { cmd: '/config', desc: t('slash_config') },
    { cmd: '/cancel', desc: t('slash_cancel') },
    { cmd: '/logs', desc: t('slash_logs') },
    { cmd: '/version', desc: t('slash_version') },
  ]
  const filtered = slashCommands.filter((c) => c.cmd.startsWith(text.trim().toLowerCase()))

  // Resize the textarea to fit its content (single line = 42px, capped at
  // 180px). Keep overflow hidden until we hit the cap, so an empty/short input
  // never shows a scrollbar (matches the web console behavior).
  const autoSize = (el: HTMLTextAreaElement | null) => {
    // A hidden textarea has no width, so its scrollHeight would be meaningless.
    if (!el || el.clientWidth === 0) return
    el.style.height = '48px'
    const h = Math.min(el.scrollHeight, 200)
    el.style.height = h + 'px'
    el.style.overflowY = el.scrollHeight > 200 ? 'auto' : 'hidden'
  }

  const resetHeight = () => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = '48px'
    el.style.overflowY = 'hidden'
  }

  // Fit the height to the content before paint whenever the text changes, so
  // a draft swapped in on session switch never shows at a stale height.
  useLayoutEffect(() => {
    autoSize(textareaRef.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text])

  // Line wrapping depends on the width, which changes when side panels open or
  // close or the composer becomes visible again.
  useEffect(() => {
    const el = textareaRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let width = el.clientWidth
    const ro = new ResizeObserver(() => {
      if (el.clientWidth === width) return
      width = el.clientWidth
      autoSize(el)
    })
    ro.observe(el)
    return () => ro.disconnect()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Switching conversations swaps in the draft of the one being opened; what
  // was typed in the previous one is already saved under its id.
  useEffect(() => {
    if (draftSidRef.current === sessionId) return
    void stopDictation()
    spokenRef.current = false
    draftSidRef.current = sessionId
    const draft = getDraft(sessionId)
    setText(draft.text)
    setAttachments(draft.attachments)
    setSlashOpen(false)
    closeMention()
    requestAnimationFrame(() => autoSize(textareaRef.current))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId])

  // Write the input through to the session's draft on every change so it
  // survives switching sessions, navigating to another page (the chat route
  // unmounts ChatPage) and restarting. Sending clears the input, which
  // therefore also clears the saved draft.
  useEffect(() => {
    setDraft(draftSidRef.current, { text, attachments })
  }, [text, attachments])

  // Text handed over by another surface (e.g. "create a theme with the Agent").
  // A prefill for another session is already in its draft and loads on switch.
  useEffect(() => {
    const onPrefill = (e: Event) => {
      const { sid, text: prefill } = (e as CustomEvent<{ sid: string; text: string }>).detail
      if (sid !== draftSidRef.current) return
      setText(prefill)
      setAttachments([])
      requestAnimationFrame(() => {
        const el = textareaRef.current
        if (el) {
          el.focus()
          autoSize(el)
        }
      })
    }
    window.addEventListener(PREFILL_EVENT, onPrefill)
    return () => window.removeEventListener(PREFILL_EVENT, onPrefill)
  }, [])

  // Allow the parent to load a draft (e.g. when editing a past user message).
  useImperativeHandle(ref, () => (draft: string, atts: Attachment[]) => {
    setText(draft)
    setAttachments(atts)
    requestAnimationFrame(() => {
      const el = textareaRef.current
      if (el) {
        el.focus()
        autoSize(el)
      }
    })
  })

  const runSlash = (c: SlashCommand) => {
    setSlashOpen(false)
    if (c.action === 'new') {
      setText('')
      resetHeight()
      onNewChat()
      return
    }
    if (c.action === 'clear') {
      setText('')
      resetHeight()
      onClearContext()
      return
    }
    // Completion command. If it expects an argument (trailing space), keep it
    // in the input so the user can type the argument; otherwise send it now.
    const needsArg = c.cmd.endsWith(' ')
    if (needsArg) {
      setText(c.cmd)
      requestAnimationFrame(() => textareaRef.current?.focus())
    } else {
      if (!submitOrQueue(c.cmd.trim(), [])) return
      setText('')
      resetHeight()
    }
  }

  // The server answers a steer at once and feeds it to the running reply. Posted
  // directly: going through the chat store would end that reply on screen.
  const steerRunning = (message: string) => {
    apiClient
      .sendMessage(sessionId, message, {
        stream: false,
        agentId: sessionOwner(sessionId) || undefined,
        lang: getLang(),
      })
      .then((res) => {
        if (res.inline_reply) flashMicError(res.inline_reply)
      })
      .catch((e) => flashMicError(tf('steer_failed', { error: (e as Error).message })))
  }

  // While a reply runs a message waits in the list instead of being posted.
  // "/cancel" and "/steer" act on the running reply, so they never wait.
  // False when nothing was taken, leaving the composer as it is.
  const submitOrQueue = (message: string, atts: Attachment[], spoken = false): boolean => {
    if (!isStreaming) {
      onSend(message, atts, spoken)
      return true
    }
    if (/^\/cancel$/i.test(message) && atts.length === 0) {
      onStop()
      return true
    }
    if (/^\/steer(\s|$)/i.test(message) && atts.length === 0) {
      steerRunning(message)
      return true
    }
    // An upload still in flight lands in the composer after the message left.
    if (uploading) {
      flashMicError(t('queue_uploading'))
      return false
    }
    if (!useMessageQueueStore.getState().enqueue(sessionId, message, atts, spoken)) {
      flashMicError(tf('queue_full', { count: MESSAGE_QUEUE_MAX }))
      return false
    }
    return true
  }

  const handleSubmit = () => {
    // Sending mid-dictation waits for the words still being recognised.
    const dictation = dictationRef.current
    if (dictation && dictation.sid === draftSidRef.current) {
      dictation.sendAfter = true
      void stopDictation()
      return
    }
    const trimmed = text.trim()
    if (compacting || (!trimmed && attachments.length === 0)) return
    // Sent now, the message would miss a file that is still uploading.
    if (uploading && !isStreaming) {
      flashMicError(t('queue_uploading'))
      return
    }
    if (!submitOrQueue(trimmed, attachments, spokenRef.current)) return
    spokenRef.current = false
    setText('')
    setAttachments([])
    setSlashOpen(false)
    resetHeight()
  }

  const handleSubmitRef = useRef(handleSubmit)
  handleSubmitRef.current = handleSubmit

  const editQueued = (item: QueuedMessage) => {
    if (text.trim() || attachments.length) {
      flashMicError(t('queue_edit_busy'))
      return
    }
    if (!useMessageQueueStore.getState().take(sessionId, item.id)) return
    setText(item.text)
    setAttachments(item.attachments)
    requestAnimationFrame(() => {
      const el = textareaRef.current
      if (el) {
        el.focus()
        autoSize(el)
      }
    })
  }

  // The picker shows agents (group chats) then files; either being non-empty
  // keeps it open. `mentionCount` is the combined length for keyboard nav.
  const mentionCount = mentionAgents.length + mentionItems.length
  const mentionOpen = mentionStartRef.current >= 0 && mentionCount > 0

  const closeMention = () => {
    mentionStartRef.current = -1
    setMentionItems([])
    setMentionAgents([])
    setMentionIndex(0)
  }

  // Insert "@name " where the mention was typed, so the backend's leading-@
  // rule routes the turn to that Agent (matches the web console).
  const acceptAgentMention = (index: number) => {
    const agent = mentionAgents[index]
    const el = textareaRef.current
    if (!agent || !el) return
    const caret = el.selectionStart
    const insert = `@${agent.name || agent.id} `
    const next = text.slice(0, mentionStartRef.current) + insert + text.slice(caret)
    const caretAfter = mentionStartRef.current + insert.length
    setText(next)
    closeMention()
    requestAnimationFrame(() => {
      el.focus()
      el.selectionStart = el.selectionEnd = caretAfter
      autoSize(el)
    })
  }

  // One list, agents first. Accept whichever row the combined index lands on.
  const acceptMentionAt = (index: number) => {
    if (index < mentionAgents.length) acceptAgentMention(index)
    else acceptMention(index - mentionAgents.length)
  }

  /** Reference an existing workspace file or folder in place, not as an upload. */
  const addWorkspaceRef = (entry: WorkspaceEntry) => {
    setAttachments((prev) =>
      prev.some((a) => a.file_type === 'workspace_ref' && a.file_path === entry.path)
        ? prev
        : [
            ...prev,
            {
              file_path: entry.path,
              file_name: entry.name,
              file_type: 'workspace_ref',
              is_dir: entry.is_dir,
            },
          ]
    )
  }

  const acceptMention = (index: number) => {
    const item = mentionItems[index]
    const el = textareaRef.current
    if (!item || !el) return
    addWorkspaceRef(item)
    // Drop the "@query" fragment: the file rides along as an attachment.
    const caret = el.selectionStart
    const next = text.slice(0, mentionStartRef.current) + text.slice(caret)
    const caretAfter = mentionStartRef.current
    setText(next)
    closeMention()
    requestAnimationFrame(() => {
      el.focus()
      el.selectionStart = el.selectionEnd = caretAfter
      autoSize(el)
    })
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // Mention menu takes precedence: it's only open while typing "@…".
    if (mentionOpen) {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setMentionIndex((i) => (i + 1) % mentionCount)
        return
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault()
        setMentionIndex((i) => (i - 1 + mentionCount) % mentionCount)
        return
      }
      if ((e.key === 'Enter' && !e.shiftKey) || e.key === 'Tab') {
        e.preventDefault()
        acceptMentionAt(mentionIndex)
        return
      }
      if (e.key === 'Escape') {
        e.preventDefault()
        closeMention()
        return
      }
    }
    // Slash menu navigation
    if (slashOpen && filtered.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setSlashIndex((i) => (i + 1) % filtered.length)
        return
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault()
        setSlashIndex((i) => (i - 1 + filtered.length) % filtered.length)
        return
      }
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault()
        runSlash(filtered[slashIndex])
        return
      }
      if (e.key === 'Escape') {
        setSlashOpen(false)
        return
      }
    }
    // Don't submit while IME is composing (Chinese input)
    if (e.key === 'Enter' && !e.shiftKey && !composingRef.current) {
      e.preventDefault()
      handleSubmit()
    }
  }

  const handleTextChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const v = e.target.value
    setText(v)
    if (!v) spokenRef.current = false
    const dictation = dictationRef.current
    if (dictation?.run && dictation.sid === draftSidRef.current) {
      dictation.text.sync(v)
      // The user took over the sentence being spoken: go on in a new one.
      if (dictation.text.isFrozen(dictation.run.currentId)) dictation.run.split()
    }
    autoSize(e.target)
    // open slash menu when the input starts with "/" and has no space
    setSlashOpen(v.startsWith('/') && !v.includes(' '))
    setSlashIndex(0)

    // Trigger the file picker on "@" at the start or after whitespace.
    const match = v.slice(0, e.target.selectionStart).match(/(?:^|\s)@([^\s@]*)$/)
    if (mentionTimerRef.current) clearTimeout(mentionTimerRef.current)
    if (!match) {
      closeMention()
      return
    }
    mentionStartRef.current = e.target.selectionStart - match[1].length - 1
    const query = match[1]
    // Agents match locally and update instantly (no request), so the group
    // roster shows the moment "@" is typed.
    const q = query.toLowerCase()
    const matchedAgents = mentionRoster.filter(
      (a) => !q || (a.name || a.id).toLowerCase().includes(q) || a.id.toLowerCase().includes(q)
    )
    setMentionAgents(matchedAgents)
    setMentionIndex(0)
    mentionTimerRef.current = setTimeout(async () => {
      try {
        const res = await apiClient.workspaceSearch(query, 12, sessionId)
        if (mentionStartRef.current < 0) return
        setMentionItems(res.results || [])
      } catch {
        setMentionItems([])
      }
    }, 160)
  }

  const uploadFiles = async (files: File[]) => {
    if (!files.length) return
    setUploading(true)
    setUploadError('')
    // Report per-file outcomes: a silent failure here is indistinguishable from
    // the file picker never opening, which makes the feature look broken.
    const failed: string[] = []
    const sid = draftSidRef.current
    try {
      for (const file of files) {
        try {
          const result = await apiClient.uploadFile(file, sid)
          if (result.status === 'success') {
            const att: Attachment = {
              file_path: result.file_path,
              file_name: result.file_name,
              file_type: result.file_type as Attachment['file_type'],
              preview_url: result.preview_url,
            }
            // The user may have switched conversations while this uploaded.
            if (draftSidRef.current === sid) {
              setAttachments((prev) => [...prev, att])
            } else {
              const draft = getDraft(sid)
              setDraft(sid, { text: draft.text, attachments: [...draft.attachments, att] })
            }
          } else {
            failed.push(`${file.name}: ${result.message || 'unknown error'}`)
          }
        } catch (err) {
          failed.push(`${file.name}: ${(err as Error).message}`)
        }
      }
    } finally {
      setUploading(false)
      if (failed.length) {
        console.error('Upload failed:', failed)
        setUploadError(`${t('upload_failed')} — ${failed.join('; ')}`)
      }
    }
  }

  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files
    if (files) await uploadFiles(Array.from(files))
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const handleDropData = (dt: DataTransfer) => {
    // A file dragged from the workspace panel is already on disk in the
    // workspace — reference it instead of uploading a duplicate.
    const wsPayload = dt.getData(WORKSPACE_DRAG_TYPE)
    if (wsPayload) {
      try {
        addWorkspaceRef(JSON.parse(wsPayload) as WorkspaceEntry)
      } catch {
        /* malformed drag payload */
      }
      return
    }
    const files = Array.from(dt.files || [])
    if (files.length) uploadFiles(files)
  }

  // Read through a ref so the window listeners below can stay bound once
  // instead of re-subscribing whenever the input's state changes.
  const dropHandlerRef = useRef(handleDropData)
  dropHandlerRef.current = handleDropData

  const handlePaste = (e: React.ClipboardEvent) => {
    const items = e.clipboardData?.items
    if (!items) return
    const files: File[] = []
    for (const item of Array.from(items)) {
      if (item.kind === 'file') {
        const f = item.getAsFile()
        if (f) files.push(f)
      }
    }
    if (files.length) {
      e.preventDefault()
      uploadFiles(files)
    }
  }

  const removeAttachment = (index: number) => {
    setAttachments((prev) => prev.filter((_, i) => i !== index))
  }

  // keep slash index in range
  useEffect(() => {
    if (slashIndex >= filtered.length) setSlashIndex(0)
  }, [filtered.length, slashIndex])

  // Accept drops anywhere in the window rather than only over the input box:
  // users aim at the conversation area, and a drop that no element handles makes
  // Chromium navigate to the dropped file, replacing the whole UI.
  useEffect(() => {
    const carriesFiles = (dt: DataTransfer | null) =>
      !!dt && (dt.types.includes('Files') || dt.types.includes(WORKSPACE_DRAG_TYPE))

    // dragenter/dragleave also fire when moving between descendants, so track
    // nesting depth and only drop the highlight once the drag really left.
    let depth = 0
    const onDragEnter = (e: DragEvent) => {
      if (!carriesFiles(e.dataTransfer)) return
      e.preventDefault()
      depth += 1
      setDragOver(true)
    }
    const onDragOver = (e: DragEvent) => {
      if (!carriesFiles(e.dataTransfer)) return
      e.preventDefault()
    }
    const onDragLeave = (e: DragEvent) => {
      if (!carriesFiles(e.dataTransfer)) return
      depth = Math.max(0, depth - 1)
      if (depth === 0) setDragOver(false)
    }
    const onDrop = (e: DragEvent) => {
      depth = 0
      setDragOver(false)
      if (!carriesFiles(e.dataTransfer)) return
      e.preventDefault()
      dropHandlerRef.current(e.dataTransfer!)
    }
    // A drag can end without ever dropping (Esc, or released outside the window).
    const onDragEnd = () => {
      depth = 0
      setDragOver(false)
    }

    window.addEventListener('dragenter', onDragEnter)
    window.addEventListener('dragover', onDragOver)
    window.addEventListener('dragleave', onDragLeave)
    window.addEventListener('drop', onDrop)
    window.addEventListener('dragend', onDragEnd)
    return () => {
      window.removeEventListener('dragenter', onDragEnter)
      window.removeEventListener('dragover', onDragOver)
      window.removeEventListener('dragleave', onDragLeave)
      window.removeEventListener('drop', onDrop)
      window.removeEventListener('dragend', onDragEnd)
    }
  }, [])

  const hasContent = !!text.trim() || attachments.length > 0
  // While a reply runs, a non-empty composer sends into the waiting list and an
  // empty one stops the reply, so one button covers send, queue and stop.
  const showStop = isStreaming && !hasContent
  const canSend = hasContent && !compacting && !uploading

  return (
    <div className="composer-bar flex-shrink-0 border-t border-default bg-surface px-4 py-3">
      {notice}
      {/* One tall rounded card holds the textarea on top and a toolbar row
          (chips + actions) at the bottom, matching the web console composer.
          Kept at max-w-3xl: the transcript can use the wide pane, the input
          stays a comfortable writing width. */}
      <div
        className={`composer-card max-w-3xl mx-auto relative rounded-2xl border bg-inset transition-colors ${
          dragOver ? 'border-accent ring-2 ring-accent/30' : 'border-strong focus-within:border-accent'
        }`}
      >
        <MessageQueue sessionId={sessionId} onEdit={editQueued} />

        {dragOver && (
          // accent-soft is a 12%-alpha tint, so it needs an opaque layer under
          // it — otherwise the textarea placeholder shows through the hint.
          <div className="absolute inset-0 z-20 rounded-2xl bg-surface pointer-events-none">
            <div className="flex h-full w-full items-center justify-center rounded-2xl bg-accent-soft text-accent text-sm font-medium">
              {t('drop_to_attach')}
            </div>
          </div>
        )}

        {uploadError && (
          <div className="mb-2 flex items-start gap-2 rounded-lg border border-danger-border bg-danger-soft px-3 py-2 text-xs text-danger">
            <span className="flex-1 break-all">{uploadError}</span>
            <button
              onClick={() => setUploadError('')}
              className="flex-shrink-0 cursor-pointer hover:opacity-70"
              title={t('ws_close')}
            >
              <X size={12} />
            </button>
          </div>
        )}

        {/* Slash command menu */}
        {slashOpen && filtered.length > 0 && (
          <div className="absolute bottom-full left-0 right-0 mb-1.5 max-h-80 overflow-y-auto rounded-xl border border-default bg-elevated shadow-xl z-30 p-1.5">
            <div className="px-2.5 pt-1 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-content-tertiary">
              {t('slash_menu_title')}
            </div>
            {filtered.map((c, i) => (
              <button
                key={c.cmd}
                onMouseEnter={() => setSlashIndex(i)}
                onClick={() => runSlash(c)}
                className={`w-full flex items-center justify-between gap-3 px-2.5 py-2 rounded-lg text-left cursor-pointer transition-colors ${
                  i === slashIndex ? 'bg-accent-soft' : 'hover:bg-surface-2'
                }`}
              >
                <span
                  className={`text-[13px] font-medium font-mono whitespace-nowrap ${
                    i === slashIndex ? 'text-accent' : 'text-content-secondary'
                  }`}
                >
                  {c.cmd}
                </span>
                <span className="text-xs text-content-tertiary whitespace-nowrap truncate">{c.desc}</span>
              </button>
            ))}
          </div>
        )}

        {/* @ picker: group-chat Agents first, then workspace files — one flat
            list so an Agent reads like any other pick. */}
        {mentionOpen && (
          <div className="absolute bottom-full left-0 right-0 mb-1.5 max-h-72 overflow-y-auto rounded-xl border border-default bg-elevated shadow-xl z-30 p-1.5">
            {mentionAgents.map((a, i) => (
              <button
                key={`agent:${a.id}`}
                onMouseEnter={() => setMentionIndex(i)}
                onMouseDown={(e) => {
                  e.preventDefault()
                  acceptAgentMention(i)
                }}
                className={`w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-left cursor-pointer transition-colors ${
                  i === mentionIndex ? 'bg-accent-soft' : 'hover:bg-surface-2'
                }`}
              >
                <AgentAvatar agent={a} size={20} />
                <span className="text-[13px] text-content shrink-0 max-w-[55%] truncate">{a.name || a.id}</span>
                <span className="flex-1 min-w-0 text-[11px] text-content-tertiary text-right truncate">{a.id}</span>
              </button>
            ))}
            {mentionItems.map((item, j) => {
              const i = mentionAgents.length + j
              const Icon = iconFor(item.kind)
              return (
                <button
                  key={item.path}
                  onMouseEnter={() => setMentionIndex(i)}
                  onMouseDown={(e) => {
                    e.preventDefault()
                    acceptMention(j)
                  }}
                  className={`w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-left cursor-pointer transition-colors ${
                    i === mentionIndex ? 'bg-accent-soft' : 'hover:bg-surface-2'
                  }`}
                >
                  <Icon size={13} className={`shrink-0 ${colorFor(item.kind)}`} />
                  <span className="text-[13px] text-content shrink-0 max-w-[45%] truncate">{item.name}</span>
                  <span className="flex-1 min-w-0 text-[11px] text-content-tertiary text-right truncate">
                    {item.path}
                  </span>
                </button>
              )
            })}
          </div>
        )}

        {/* Attachment previews sit at the top of the card, above the textarea. */}
        {attachments.length > 0 && (
          <div className="flex items-center gap-2 relative px-3 pt-2.5">
            <div className="flex-1 min-w-0 flex items-center gap-2 overflow-x-auto overflow-y-visible">
              {attachments.map((att, i) => (
                <div key={i} className="relative shrink-0">
                  {att.file_type === 'image' && att.preview_url ? (
                    <div className="relative">
                      <img
                        src={apiClient.getFileUrl(att.preview_url)}
                        alt={att.file_name}
                        className="w-8 h-8 rounded-lg object-cover border border-default"
                      />
                      <button
                        onClick={() => removeAttachment(i)}
                        className="absolute top-0 right-0 w-3.5 h-3.5 rounded-full bg-danger text-white flex items-center justify-center cursor-pointer ring-1 ring-surface leading-none"
                      >
                        <X size={8} strokeWidth={2.5} />
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1.5 pl-2 pr-1 py-1 bg-surface border border-default rounded-lg text-[11px] text-content-secondary max-w-[160px]">
                      {att.file_type === 'workspace_ref' ? (
                        att.is_dir ? (
                          <Folder size={11} className="text-accent shrink-0" />
                        ) : (
                          <AtSign size={11} className="text-accent shrink-0" />
                        )
                      ) : (
                        <FileIcon size={11} className="shrink-0" />
                      )}
                      <span className="truncate" title={att.file_path}>
                        {att.file_name}
                      </span>
                      <button
                        onClick={() => removeAttachment(i)}
                        className="shrink-0 w-4 h-4 rounded flex items-center justify-center text-content-tertiary hover:text-danger hover:bg-danger-soft cursor-pointer"
                      >
                        <X size={11} strokeWidth={2.5} />
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        <input
          ref={fileInputRef}
          type="file"
          className="hidden"
          multiple
          onChange={handleFileSelect}
        />

        {/* Textarea sits at the top of the card, borderless (the card owns the
            border) and taller than a single line so the composer reads tall. */}
        <div className="relative">
          <textarea
            ref={textareaRef}
            id="chat-input"
            value={text}
            onChange={handleTextChange}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            onCompositionStart={() => (composingRef.current = true)}
            onCompositionEnd={() => (composingRef.current = false)}
            placeholder={
              compacting
                ? t('ctx_compacting')
                : t(sharedConversation ? 'input_placeholder_team' : 'input_placeholder')
            }
            rows={1}
            disabled={compacting}
            className="w-full px-4 pt-3 pb-0 bg-transparent text-content placeholder:text-content-tertiary focus:outline-none text-sm leading-relaxed resize-none overflow-y-hidden disabled:opacity-60 disabled:cursor-not-allowed"
          />
          {micError && (
            // Transient error tip above the input, mirroring the web console.
            <div className="absolute right-3 bottom-full mb-2 px-2 py-1 rounded-md text-xs text-white bg-black/80 dark:bg-white/20 shadow-md pointer-events-none whitespace-nowrap z-10">
              {micError}
            </div>
          )}
        </div>

        {/* Toolbar row inside the card: chips on the left, actions on the right.
            This is what makes the composer read as one tall card like the web
            console, instead of a short input with controls floating around it.
            The middle chip group shrinks/truncates so a narrow composer (right
            panel open) never overflows the card. */}
        <div className="composer-toolbar flex items-center gap-1 px-2 pb-1 pt-2 min-w-0">
          {/* The composer's "+" is a quick new chat: it opens a fresh
              conversation owned by the current Agent right away, no picker
              (matches the web console). Choosing a different Agent or starting a
              group lives in the session-list "+" menu instead. */}
          <Tooltip label={t('session_new')}>
            <button
              onClick={onNewChat}
              className="shrink-0 w-8 h-8 flex items-center justify-center rounded-btn cursor-pointer transition-colors text-content-secondary hover:text-accent hover:bg-accent-soft"
            >
              <Plus size={18} />
          </button>
        </Tooltip>
          {/* Context pie sits second (mirrors the web console), always visible
              as a mini donut; hover/click opens the usage card with actions. */}
          <ContextUsagePopover
            sessionId={sessionId}
            isStreaming={isStreaming}
            refreshKey={ctxRefreshKey}
            onClearContext={onClearContext}
            onAdjust={onAdjustContext}
            onCompactingChange={setCompacting}
            onToast={onToast}
          />
          <Tooltip label={t('chat_attach')}>
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              className="shrink-0 w-8 h-8 flex items-center justify-center rounded-btn text-content-secondary hover:text-accent hover:bg-accent-soft cursor-pointer transition-colors disabled:opacity-50"
            >
              {uploading ? <Loader2 size={16} className="animate-spin" /> : <Paperclip size={16} />}
            </button>
          </Tooltip>

          <div className="mx-1 h-4 w-px bg-default shrink-0" />

          {/* Chips share the flexible middle; each may shrink and truncate. */}
          <div className="flex items-center gap-1 min-w-0 flex-1">
            <WorkspaceSelector sessionId={sessionId} />
            <PermissionSelector sessionId={sessionId} />
          </div>

          <div className="flex items-center gap-1 shrink-0 pl-1">
            {!sharedConversation && (
              <div className="max-w-[200px] min-w-0">
                <ModelSelector sessionId={sessionId} />
              </div>
            )}
            {/* Agent picker sits on the far right, avatar-only, as the identity
                the reply comes from. Only in multi-Agent mode. */}
            {multiAgent && <AgentSelector sessionId={sessionId} />}
            {micSupported && (
              <Tooltip
                label={
                  micState === 'recording'
                    ? t('mic_recording_title')
                    : micState === 'busy'
                      ? t('mic_busy_title')
                      : micState === 'starting'
                        ? t('mic_starting_title')
                        : t('mic_idle_title')
                }
              >
                <button
                  onPointerDown={pressMic}
                  onClick={clickMic}
                  disabled={micState === 'busy'}
                  className={`w-8 h-8 flex items-center justify-center rounded-btn cursor-pointer transition-colors disabled:cursor-not-allowed ${
                    micState === 'recording'
                      ? 'text-red-500 animate-pulse hover:text-red-600'
                      : micState !== 'idle'
                        ? 'text-accent'
                        : 'text-content-tertiary hover:text-accent hover:bg-accent-soft'
                  }`}
                >
                  {micState === 'recording' ? (
                    <Square size={12} className="fill-current" />
                  ) : micState !== 'idle' ? (
                    <Loader2 size={16} className="animate-spin" />
                  ) : (
                    <Mic size={16} />
                  )}
                </button>
              </Tooltip>
            )}
            {showStop ? (
              <Tooltip label={t('msg_stop')}>
                <button
                  onClick={onStop}
                  className="flex-shrink-0 w-9 h-9 flex items-center justify-center rounded-btn bg-surface-2 text-content hover:bg-inset-2 cursor-pointer transition-colors relative -top-px"
                >
                  <Square size={14} className="fill-current" />
                </button>
              </Tooltip>
            ) : (
              <Tooltip label={isStreaming ? t('queue_add') : t('chat_send')}>
                <button
                  onClick={handleSubmit}
                  disabled={!canSend}
                  aria-label={isStreaming ? t('queue_add') : t('chat_send')}
                  className="flex-shrink-0 w-9 h-9 flex items-center justify-center rounded-btn bg-accent text-white hover:bg-accent-hover disabled:bg-surface-2 disabled:text-content-disabled disabled:cursor-not-allowed cursor-pointer transition-none [&_*]:transition-none relative -top-px"
                >
                  <PaperPlaneIcon size={14} />
                </button>
              </Tooltip>
            )}
          </div>
        </div>
      </div>
    </div>
  )
})

export default ChatInput
