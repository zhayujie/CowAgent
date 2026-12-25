// Task page: one background task as a ticket. Its description sits under the
// title; below it, what happened (each round's reply with its trace folded
// under it, the user's follow-ups and every approval, in order), a composer to
// add to it, and the task's properties alongside. Mirrors the web console's
// views/task-detail.js.
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft, Ban, Hand, Loader2, PanelRight, RotateCw, SlidersHorizontal, Square, Trash2, XCircle,
} from 'lucide-react'
import { getLang, t, tf } from '../../i18n'
import apiClient from '../../api/client'
import Markdown from '../../components/Markdown'
import Tooltip from '../../components/Tooltip'
import { useAgentStore } from '../../store/agentStore'
import { useTaskStore } from '../../store/taskStore'
import { useWorkspaceStore } from '../../store/workspaceStore'
import { askConfirm } from '../../store/confirmStore'
import { isActiveStatus, relTime } from './taskFormat'
import { buildTranscript, userText, type SentReply, type Transcript } from './detail/history'
import { applyStreamEvent, followTaskStream, isVisibleEvent, type TaskStream } from './detail/stream'
import { STATUS_META, StatusPill, taskStopped } from './detail/status'
import {
  AgentItem, ApprovalItem, EventItem, PendingItem, UserItem, type Speaker,
} from './detail/TranscriptItems'
import TaskDescription from './detail/TaskDescription'
import TaskSidebar from './detail/TaskSidebar'
import TaskComposer from './detail/TaskComposer'
import { CONFIG_FIELD_MAX_STEPS, focusConfigField } from '../../lib/configFocus'
import type { Attachment, ChatMessage, StreamEvent } from '../../types'
import type { BoardApproval, BoardTask, BoardTaskDetail } from '../../taskTypes'

interface TaskDetailPageProps {
  baseUrl: string
}

/** Where Back leads: the Tasks tab the page was opened from (router state `returnTab`). */
type ReturnTab = 'board' | 'tasks' | 'records'

const POLL_MS = 3000
// Queued and stopping both end within seconds.
const QUICK_POLL_MS = 1000
const HISTORY_PAGE = 100
const WIDE_PX = 900
// Shared with the web console's task page.
const SIDE_HIDDEN_KEY = 'cow_task_side_hidden'

const BACK_LABEL: Record<string, string> = { tasks: 'task_page_back_schedules', records: 'task_page_back_records' }

// Opening a finished task reads its result, once per finish.
const readMarked = new Set<string>()

function markResultRead(task: BoardTaskDetail) {
  if (document.hidden) return
  if (task.status !== 'done' && task.status !== 'failed') return
  if ((task.read_at || 0) >= (task.finished_at || 0)) return
  const key = `${task.id}:${task.finished_at}`
  if (readMarked.has(key)) return
  readMarked.add(key)
  apiClient
    .readBoardTask(task.id)
    .then(() => useTaskStore.getState().bump())
    .catch(() => readMarked.delete(key))
}

const approvalsSig = (list: BoardApproval[]) => list.map((a) => `${a.id}:${a.status}`).join(',')

// Events that open the reply's entry when the stream has none yet.
const OPENS_ENTRY = new Set(['reasoning', 'delta', 'tool_start', 'image', 'file', 'artifact', 'cancelled'])
// Events that come one token or line at a time, committed once per frame.
const BURSTY = new Set(['delta', 'reasoning', 'tool_progress'])

/** The reply a stream renders into: an entry of the transcript, or one of its own after it. */
interface LiveReply {
  msg: ChatMessage | null
  entryKey: string | null
  roundNo: number
}

/** Shown after the transcript until it is next read: what was just sent, and the live reply. */
type Appended =
  | { type: 'user'; key: string; text: string; at: number; files?: Attachment[] }
  | { type: 'pending'; key: string }
  | { type: 'live'; key: string }

const HEAD_BTN =
  'inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-default text-[13px] font-medium text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors'

const TaskDetailPage: React.FC<TaskDetailPageProps> = () => {
  const { id } = useParams()
  const taskId = Number(id) || 0
  const navigate = useNavigate()
  const location = useLocation()
  const returnTab = ((location.state as { returnTab?: ReturnTab } | null)?.returnTab || '') as ReturnTab | ''
  const version = useTaskStore((s) => s.version)
  const agents = useAgentStore((s) => s.agents)
  const defaultAgentId = useAgentStore((s) => s.defaultAgentId)

  const [task, setTask] = useState<BoardTaskDetail | null>(null)
  const [loadError, setLoadError] = useState('')
  const [transcript, setTranscript] = useState<Transcript | null>(null)
  const [transcriptFailed, setTranscriptFailed] = useState(false)
  const [live, setLive] = useState<LiveReply | null>(null)
  const [appended, setAppended] = useState<Appended[]>([])
  const [traces, setTraces] = useState<Record<string, boolean>>({})
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState('')
  const [actionError, setActionError] = useState('')
  const [wide, setWide] = useState(true)
  const [sideHidden, setSideHidden] = useState(() => localStorage.getItem(SIDE_HIDDEN_KEY) === '1')
  // A file previewed from this page; the properties column gives it the room.
  const [previewing, setPreviewing] = useState(false)
  const workspaceOpen = useWorkspaceStore((s) => s.open)
  const previewOpen = previewing && workspaceOpen

  const taskIdRef = useRef(taskId)
  taskIdRef.current = taskId
  const taskRef = useRef<BoardTaskDetail | null>(null)
  const transcriptRef = useRef<Transcript | null>(null)
  transcriptRef.current = transcript
  const appendedRef = useRef<Appended[]>([])
  appendedRef.current = appended
  const loadRef = useRef(0)
  const prevRef = useRef<{ task: BoardTaskDetail; sig: string } | null>(null)
  // The next read redraws the transcript whether or not the task moved.
  const forceRef = useRef(true)
  const streamRef = useRef<TaskStream | null>(null)
  // Ends the followed reply on the page at once, shown as stopped.
  const haltRef = useRef<(() => string) | null>(null)
  // Runs the user stopped (request id -> task id): not followed again, even
  // while the backend still reports them active.
  const haltedRef = useRef(new Map<string, number>())
  // A stopped run is still active: keep reading until it ends.
  const haltWaitRef = useRef(false)
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const liveMsgRef = useRef<ChatMessage | null>(null)
  const frameRef = useRef<number | null>(null)
  // The follow-up just sent, until the transcript has it: a scheduled task's
  // round stores its message only with the first step, after the run took it
  // off the task, so neither source shows it in between.
  const sentRef = useRef<SentReply | null>(null)
  const sendingRef = useRef(false)
  const scrollerRef = useRef<HTMLDivElement>(null)
  const pageRef = useRef<HTMLDivElement>(null)
  const stickRef = useRef(false)
  const scrollEndRef = useRef(false)

  const nearBottom = () => {
    const el = scrollerRef.current
    return !!el && el.scrollHeight - el.scrollTop - el.clientHeight < 120
  }

  const stopLive = useCallback(() => {
    if (pollRef.current) clearTimeout(pollRef.current)
    pollRef.current = null
    if (frameRef.current !== null) cancelAnimationFrame(frameRef.current)
    frameRef.current = null
    streamRef.current?.stop()
    streamRef.current = null
    haltRef.current = null
  }, [])

  // ---- Load ---------------------------------------------------------------

  const refreshRef = useRef<(id: number) => Promise<void>>(async () => {})

  const schedulePoll = (current: BoardTaskDetail) => {
    if (pollRef.current) clearTimeout(pollRef.current)
    pollRef.current = null
    if (!['queued', 'running', 'waiting', 'stopping'].includes(current.status) && !haltWaitRef.current) return
    pollRef.current = setTimeout(
      () => {
        pollRef.current = null
        if (taskIdRef.current === current.id && !streamRef.current) void refreshRef.current(current.id)
      },
      current.status === 'queued' || current.status === 'stopping' ? QUICK_POLL_MS : POLL_MS
    )
  }

  const commitLive = () => {
    if (frameRef.current !== null) cancelAnimationFrame(frameRef.current)
    frameRef.current = null
    stickRef.current = stickRef.current || nearBottom()
    const msg = liveMsgRef.current
    setLive((prev) => (prev ? { ...prev, msg } : prev))
  }

  const startStream = (current: BoardTaskDetail, tr: Transcript, requestId: string, afterSeq: number) => {
    const resume = tr.liveKey ? tr.entries.find((e) => e.key === tr.liveKey) : undefined
    liveMsgRef.current =
      resume && resume.kind === 'agent' ? { ...resume.msg, runState: undefined, isStreaming: true } : null
    setLive({ msg: liveMsgRef.current, entryKey: tr.liveKey, roundNo: tr.rounds > 1 ? tr.rounds : 0 })

    const onEvent = (data: StreamEvent) => {
      if (!isVisibleEvent(data)) return
      let msg = liveMsgRef.current
      let opened = false
      if (!msg) {
        if (!OPENS_ENTRY.has(data.type) && !(data.type === 'done' && data.content)) return
        msg = { id: 'live', role: 'assistant', content: '', timestamp: Date.now() / 1000, steps: [], isStreaming: true }
        opened = true
      }
      liveMsgRef.current = applyStreamEvent(msg, data)
      if (data.type === 'tool_end' && data.tool === 'request_approval') {
        setTimeout(() => {
          if (taskIdRef.current === current.id) void refreshRef.current(current.id)
        }, 300)
      }
      if (opened) {
        stickRef.current = nearBottom()
        setTranscript((prev) => (prev ? { ...prev, pending: false } : prev))
        setAppended((prev) => [...prev.filter((a) => a.type !== 'pending'), { type: 'live', key: 'live' }])
      }
      if (BURSTY.has(data.type) && !opened) {
        if (frameRef.current === null) frameRef.current = requestAnimationFrame(commitLive)
      } else {
        commitLive()
      }
    }

    const settle = () => {
      streamRef.current = null
      haltRef.current = null
      if (liveMsgRef.current) liveMsgRef.current = { ...liveMsgRef.current, isStreaming: false }
      commitLive()
    }

    const onEnd = () => {
      if (streamRef.current !== stream) return
      settle()
      // The stored copy replaces the streamed one, and picks up the next round
      // when a reply queued another.
      setTimeout(() => {
        if (taskIdRef.current !== current.id) return
        forceRef.current = true
        void refreshRef.current(current.id)
      }, 400)
    }

    const stream = followTaskStream(requestId, afterSeq, onEvent, onEnd)
    streamRef.current = stream
    // The caller reads the task again once it knows whether the stop landed.
    haltRef.current = () => {
      if (streamRef.current !== stream) return ''
      haltedRef.current.set(requestId, current.id)
      onEvent({ type: 'cancelled' } as StreamEvent)
      stream.stop()
      settle()
      return requestId
    }
  }

  const loadTranscript = async (current: BoardTaskDetail, approvals: BoardApproval[], load: number) => {
    let page
    try {
      page = await apiClient.getHistory(
        current.session_id,
        1,
        HISTORY_PAGE,
        current.agent_id || useAgentStore.getState().defaultAgentId || undefined
      )
    } catch {
      if (load === loadRef.current) setTranscriptFailed(true)
      return
    }
    if (load !== loadRef.current) return
    const active = page.active_request
    // A stopped run of this task that has ended needs no remembering.
    haltedRef.current.forEach((owner, requestId) => {
      if (owner === current.id && (!active || active.request_id !== requestId)) haltedRef.current.delete(requestId)
    })
    // A run being stopped is not followed: what it still does is dropped.
    const halted =
      !!active?.request_id && (haltedRef.current.has(active.request_id) || current.status === 'stopping')
    haltWaitRef.current = halted
    const { transcript: tr, sentSeen } = buildTranscript(
      current,
      page.messages || [],
      approvals,
      sentRef.current,
      halted
    )
    if (sentSeen) sentRef.current = null
    forceRef.current = false
    liveMsgRef.current = null
    setTranscript(tr)
    setTranscriptFailed(false)
    setAppended([])
    setLive(null)
    if (active && active.request_id && !halted) startStream(current, tr, active.request_id, active.after_seq || 0)
    else schedulePoll(current)
  }

  // The task and, when its run moved on, the activity. A live stream owns the
  // activity while it runs, so only the properties are redrawn under it.
  const refresh = async (id: number) => {
    const load = ++loadRef.current
    let data
    try {
      data = await apiClient.getBoardTask(id)
    } catch (err) {
      if (load === loadRef.current) setLoadError((err as Error).message || t('board_load_failed'))
      return
    }
    if (load !== loadRef.current) return
    const current = data.task
    const approvals = data.approvals || []
    const prev = prevRef.current && prevRef.current.task.id === current.id ? prevRef.current : null
    const sig = approvalsSig(approvals)
    prevRef.current = { task: current, sig }
    taskRef.current = current
    setTask(current)
    setLoadError('')
    setSendError('')
    markResultRead(current)
    if (streamRef.current) return
    // A running task with no stream yet is about to have one, or runs without
    // the console; reading the stored transcript catches both.
    const moved =
      forceRef.current ||
      !prev ||
      prev.task.status !== current.status ||
      prev.task.run_count !== current.run_count ||
      (prev.task.pending_display || '') !== (current.pending_display || '') ||
      current.status === 'running' ||
      haltWaitRef.current ||
      prev.sig !== sig
    if (moved) await loadTranscript(current, approvals, load)
    else schedulePoll(current)
  }
  refreshRef.current = refresh

  // ---- Lifecycle ----------------------------------------------------------

  useEffect(() => {
    stopLive()
    loadRef.current += 1
    prevRef.current = null
    taskRef.current = null
    forceRef.current = true
    liveMsgRef.current = null
    haltWaitRef.current = false
    setTask(null)
    setLoadError('')
    setTranscript(null)
    setTranscriptFailed(false)
    setLive(null)
    setAppended([])
    setTraces({})
    setSendError('')
    setActionError('')
    if (scrollerRef.current) scrollerRef.current.scrollTop = 0
    if (!taskId) {
      navigate('/tasks', { replace: true })
      return
    }
    const roster = useAgentStore.getState()
    const ready = roster.loaded ? Promise.resolve() : roster.refresh()
    void ready.catch(() => {}).then(() => {
      if (taskIdRef.current === taskId) void refreshRef.current(taskId)
    })
    return () => {
      stopLive()
      loadRef.current += 1
    }
  }, [taskId, navigate, stopLive])

  // Something changed elsewhere (a summary event, an action in another view).
  const seenVersion = useRef(version)
  useEffect(() => {
    if (version === seenVersion.current) return
    seenVersion.current = version
    if (taskRef.current && taskRef.current.id === taskIdRef.current) void refreshRef.current(taskIdRef.current)
  }, [version])

  useLayoutEffect(() => {
    const el = scrollerRef.current
    if (!el) return
    if (scrollEndRef.current || stickRef.current) el.scrollTop = el.scrollHeight
    scrollEndRef.current = false
    stickRef.current = false
  }, [transcript, live, appended])

  // Same signal App uses to show the workspace panel on a task page.
  useEffect(() => {
    setPreviewing(false)
    return useWorkspaceStore.subscribe((s, prev) => {
      if (s.current && s.current !== prev.current) setPreviewing(true)
    })
  }, [taskId])

  // Sized by the page, not the window: the navigation takes its share.
  useLayoutEffect(() => {
    const el = pageRef.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => setWide(entry.contentRect.width > WIDE_PX))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // ---- Actions ------------------------------------------------------------

  const goBack = () => navigate(`/tasks?tab=${returnTab || 'board'}`)
  const openTask = (other: number) => navigate(`/task/${other}`, { state: { returnTab } })

  const runAction = async (action: 'cancel' | 'retry' | 'delete') => {
    const current = taskRef.current
    if (!current) return
    if (action !== 'retry') {
      const ok = await askConfirm({
        titleKey: action === 'delete' ? 'board_delete_confirm_title' : 'board_cancel_confirm_title',
        msgKey: action === 'delete' ? 'board_delete_confirm_msg' : 'board_cancel_confirm_msg',
        okKey: action === 'delete' ? 'board_delete' : 'board_cancel_task',
      })
      if (!ok) return
    }
    setActionError('')
    try {
      if (action === 'cancel') await apiClient.cancelBoardTask(current.id)
      else if (action === 'retry') await apiClient.retryBoardTask(current.id)
      else await apiClient.deleteBoardTask(current.id)
      useTaskStore.getState().bump()
      if (action === 'delete') {
        if (taskIdRef.current === current.id) navigate(`/tasks?tab=${returnTab || 'board'}`)
        return
      }
      if (taskIdRef.current === current.id) void refreshRef.current(current.id)
    } catch (err) {
      setActionError((err as Error).message || t('board_action_failed'))
    }
  }

  // The properties column and a file preview never share the page: the toggle
  // closes a preview and brings the column back.
  const toggleSide = () => {
    const show = previewOpen || sideHidden
    if (show) localStorage.removeItem(SIDE_HIDDEN_KEY)
    else localStorage.setItem(SIDE_HIDDEN_KEY, '1')
    setSideHidden(!show)
    if (previewOpen) void useWorkspaceStore.getState().closePanel(true)
  }

  // Stop ends this reply, not the task, which takes follow-ups as before.
  const stopReply = async () => {
    const current = taskRef.current
    const requestId = haltRef.current?.() || ''
    if (!current || !requestId) return
    let cancelled = false
    try {
      const res = await apiClient.cancel({
        requestId,
        sessionId: current.session_id,
        agentId: current.agent_id || undefined,
        lang: getLang(),
      })
      cancelled = res.status === 'success' && !!res.cancelled
    } catch {
      cancelled = false
    }
    // Not stopped after all: follow the run again, and say so.
    if (!cancelled) haltedRef.current.delete(requestId)
    if (taskIdRef.current !== current.id) return
    forceRef.current = true
    await refreshRef.current(current.id)
    if (!cancelled && taskIdRef.current === current.id) setSendError(t('board_stop_missed'))
  }

  const lastShownUserText = (): string => {
    const users = appendedRef.current.filter((a) => a.type === 'user')
    if (users.length) return userText((users[users.length - 1] as { text: string }).text)
    const entries = transcriptRef.current?.entries || []
    for (let i = entries.length - 1; i >= 0; i--) {
      const e = entries[i]
      if (e.kind === 'user') return userText(e.text)
    }
    return ''
  }

  const sendReply = async (message: string, files: Attachment[] = []): Promise<boolean> => {
    const current = taskRef.current
    if (!current || sendingRef.current) return false
    sendingRef.current = true
    setSending(true)
    setSendError('')
    // A reply that starts a round shows at once with the Agent's dots under
    // it, as in a chat; the refresh after the send redraws both for real.
    const stamp = Date.now()
    const shown = [`sent-${stamp}`, `dots-${stamp}`]
    if (current.status !== 'running') {
      setTranscript((prev) => (prev ? { ...prev, pending: false } : prev))
      setAppended((prev) => [
        ...prev.filter((a) => a.type !== 'pending'),
        { type: 'user', key: shown[0], text: message, at: stamp / 1000, files },
        { type: 'pending', key: shown[1] },
      ])
      scrollEndRef.current = true
    }
    try {
      const mode = await apiClient.replyBoardTask(current.id, message, files)
      if (mode === 'steer') {
        // The round may already show this follow-up above the live reply
        // (queued just as the run took it); don't add a second copy below.
        const duplicate = !files.length && lastShownUserText() === userText(message)
        setTranscript((prev) => (prev ? { ...prev, pending: false } : prev))
        setAppended((prev) => {
          const rest = prev.filter((a) => a.type !== 'pending')
          return duplicate ? rest : [...rest, { type: 'user', key: shown[0], text: message, at: stamp / 1000, files }]
        })
        scrollEndRef.current = true
        return true
      }
      sentRef.current = { taskId: current.id, text: userText(message), at: stamp / 1000 }
      forceRef.current = true
      scrollEndRef.current = true
      void refreshRef.current(current.id)
      useTaskStore.getState().bump()
      return true
    } catch (err) {
      setAppended((prev) => prev.filter((a) => !shown.includes(a.key)))
      setSendError((err as Error).message || t('board_action_failed'))
      return false
    } finally {
      sendingRef.current = false
      setSending(false)
    }
  }

  const onSaved = (updated: BoardTask) => {
    setTask((prev) => (prev && prev.id === updated.id ? { ...prev, ...updated } : prev))
    if (taskRef.current && taskRef.current.id === updated.id) taskRef.current = { ...taskRef.current, ...updated }
  }

  const onApprovalDecided = () => {
    useTaskStore.getState().bump()
    if (taskRef.current) void refreshRef.current(taskRef.current.id)
  }

  // ---- Render -------------------------------------------------------------

  const findSpeaker = (agentId: string): Speaker => agents.find((a) => a.id === agentId) || null
  const taskAgent: Speaker = task ? findSpeaker(task.agent_id) || findSpeaker(defaultAgentId) : null
  const toggleTrace = (key: string) => (open: boolean) => setTraces((prev) => ({ ...prev, [key]: open }))

  const renderTranscript = () => {
    if (loadError) {
      return (
        <div className="px-3 py-2.5 rounded-[10px] border border-danger-border bg-danger-soft text-[13px] text-danger break-words">
          {loadError}
        </div>
      )
    }
    if (!transcript) {
      return (
        <div className="flex items-center gap-2 pl-11 pt-1.5 pb-[18px] text-[13px] text-content-tertiary">
          {transcriptFailed ? (
            t('board_load_failed')
          ) : (
            <>
              <Loader2 size={13} className="animate-spin" />
              {t('board_loading')}
            </>
          )}
        </div>
      )
    }
    const shownTask = transcript.task
    const agent: Speaker = findSpeaker(shownTask.agent_id) || findSpeaker(defaultAgentId)
    const going = isActiveStatus(shownTask.status)
    const liveMsg = live?.msg || null
    const streaming = !!liveMsg?.isStreaming
    const items: React.ReactNode[] = []

    for (const entry of transcript.entries) {
      if (entry.kind === 'user') {
        items.push(
          <UserItem
            key={entry.key} text={entry.text} at={entry.at} queued={entry.queued} by={entry.by} shared={!!shownTask.me}
          />
        )
      } else if (entry.kind === 'approval') {
        items.push(
          <ApprovalItem key={entry.key} approval={entry.approval} agent={agent} onDecided={onApprovalDecided} />
        )
      } else {
        const followed = !!live && live.entryKey === entry.key && !!liveMsg
        const speaker = entry.peer
          ? findSpeaker(entry.peer.id) || { id: entry.peer.id, name: entry.peer.name }
          : agent
        items.push(
          <AgentItem
            key={entry.key}
            msg={followed ? liveMsg! : entry.msg}
            speaker={speaker}
            roundNo={entry.roundNo}
            result={entry.result}
            streaming={followed && streaming}
            dots={!!entry.live && going && !followed}
            traceOpen={traces[entry.key]}
            onToggleTrace={toggleTrace(entry.key)}
          />
        )
      }
    }
    if (transcript.pending) items.push(<PendingItem key="pending" agent={agent} />)

    // How the run ended, or that it is stopping, after the last entry.
    if (shownTask.status === 'stopping') {
      items.push(
        <EventItem
          key="stopping"
          icon={<Loader2 size={11} className="animate-spin" />}
          tone="running"
          line={t('board_status_stopping')}
          when={shownTask.updated_at}
        />
      )
    } else if (taskStopped(shownTask)) {
      items.push(
        <EventItem
          key="stopped"
          icon={<Hand size={11} />}
          tone="pending"
          line={t('task_event_stopped')}
          when={shownTask.updated_at}
        />
      )
    } else if (shownTask.status === 'failed') {
      items.push(
        <EventItem
          key="failed"
          icon={<XCircle size={11} />}
          tone="rejected"
          line={t('task_event_failed')}
          when={shownTask.finished_at || shownTask.updated_at}
        >
          {shownTask.error && (
            <div className="mt-1.5 px-3 py-2.5 rounded-[10px] border border-danger-border bg-danger-soft break-words [&_.msg-content]:text-[13px] [&_.msg-content]:text-danger">
              <Markdown content={shownTask.error} />
            </div>
          )}
          {shownTask.error_kind === 'step_limit' && (
            <button
              type="button"
              onClick={() => focusConfigField(navigate, CONFIG_FIELD_MAX_STEPS)}
              className="inline-flex items-center gap-1.5 mt-2 text-[12.5px] font-medium text-accent hover:underline cursor-pointer"
            >
              <SlidersHorizontal size={11} />
              {t('board_adjust_max_steps')}
            </button>
          )}
        </EventItem>
      )
    } else if (shownTask.status === 'cancelled') {
      items.push(
        <EventItem
          key="cancelled"
          icon={<Ban size={11} />}
          tone="expired"
          line={t('task_event_cancelled')}
          when={shownTask.finished_at || shownTask.updated_at}
        />
      )
    }

    for (const extra of appended) {
      if (extra.type === 'user') {
        items.push(<UserItem key={extra.key} text={extra.text} at={extra.at} files={extra.files} by={shownTask.me} shared={!!shownTask.me} />)
      } else if (extra.type === 'pending') {
        items.push(<PendingItem key={extra.key} agent={agent} />)
      } else if (liveMsg && live && !live.entryKey) {
        items.push(
          <AgentItem
            key={extra.key}
            msg={liveMsg}
            speaker={agent}
            roundNo={live.roundNo}
            streaming={streaming}
            traceOpen={traces[extra.key]}
            onToggleTrace={toggleTrace(extra.key)}
          />
        )
      }
    }

    if (!items.length) {
      return (
        <div className="flex items-center gap-2 pl-11 pt-1.5 pb-[18px] text-[13px] text-content-tertiary">
          {t('board_no_transcript')}
        </div>
      )
    }
    return items
  }

  const meta = task ? STATUS_META[task.status] || STATUS_META.queued : null
  const HeadIcon = meta ? meta.Icon : Loader2
  const active = !!task && ['queued', 'running', 'waiting', 'stopping'].includes(task.status)
  const sideShown = !!task && !sideHidden && !previewOpen
  // Wide: the properties take a column of their own beside everything. Narrow:
  // they sit above the activity. Either way only the activity scrolls, and the
  // composer stays at the bottom.
  const twoCol = wide && sideShown
  const gridClass = twoCol
    ? 'grid-cols-[minmax(0,1fr)_320px] grid-rows-[auto_auto_minmax(0,1fr)]'
    : sideShown
      ? 'grid-cols-[minmax(0,1fr)] grid-rows-[auto_auto_auto_minmax(0,1fr)]'
      : 'grid-cols-[minmax(0,1fr)] grid-rows-[auto_auto_minmax(0,1fr)]'

  return (
    <div className="flex-1 min-w-0 min-h-0 flex flex-col px-6 pt-6">
      <div ref={pageRef} className={`grid ${gridClass} gap-x-6 flex-1 min-h-0 w-full max-w-7xl mx-auto`}>
        <div className="col-start-1 row-start-1 flex items-center justify-between gap-3 mb-3.5">
          <button
            type="button"
            onClick={goBack}
            className="inline-flex items-center gap-1.5 text-[13px] text-content-secondary hover:text-accent cursor-pointer transition-colors"
          >
            <ArrowLeft size={13} />
            <span>{t(BACK_LABEL[returnTab] || 'task_page_back')}</span>
          </button>
          {task && (
            <button
              type="button"
              onClick={toggleSide}
              className={`inline-flex items-center gap-1.5 h-7 px-2.5 rounded-lg text-[12.5px] cursor-pointer transition-colors ${
                sideShown ? 'text-accent bg-accent-soft' : 'text-content-secondary hover:bg-surface-2'
              }`}
            >
              <PanelRight size={12} />
              <span>{t('task_props')}</span>
            </button>
          )}
        </div>

        <header className="col-start-1 row-start-2 flex items-start gap-3 pb-3.5 mb-3.5 border-b border-subtle">
          <div
            className={`w-10 h-10 rounded-xl flex items-center justify-center shrink-0 ${meta ? meta.tile : 'bg-surface-2'}`}
          >
            <HeadIcon
              size={18}
              className={`${meta ? meta.color : 'text-content-tertiary'} ${!meta || meta.spin ? 'animate-spin' : ''}`}
            />
          </div>
          <div className="min-w-0 flex-1">
            <h1 className="text-xl font-semibold leading-snug text-content break-words">
              {task ? task.title || `#${task.id}` : `#${taskId}`}
            </h1>
            {task && (
              <div className="flex items-center flex-wrap gap-1.5 mt-1 text-xs text-content-tertiary">
                <StatusPill task={task} />
                <span className="opacity-60">·</span>
                <span className="font-mono">#{task.id}</span>
                <span className="opacity-60">·</span>
                <span>{tf('task_updated', { t: relTime(task.updated_at) })}</span>
              </div>
            )}
            {actionError && <div className="mt-1.5 text-xs text-danger break-words">{actionError}</div>}
          </div>
          {task && (
            <div className="flex items-center gap-1.5 shrink-0">
              {active ? (
                task.status !== 'stopping' && (
                  <button type="button" onClick={() => void runAction('cancel')} className={HEAD_BTN}>
                    <Square size={11} className="fill-current" />
                    {t('board_cancel_task')}
                  </button>
                )
              ) : (
                <button type="button" onClick={() => void runAction('retry')} className={HEAD_BTN}>
                  <RotateCw size={12} />
                  {t('board_retry')}
                </button>
              )}
              <Tooltip label={t('board_delete')}>
                <button
                  type="button"
                  onClick={() => void runAction('delete')}
                  className="w-8 h-8 flex items-center justify-center rounded-lg text-content-tertiary hover:bg-danger-soft hover:text-danger cursor-pointer transition-colors"
                >
                  <Trash2 size={13} />
                </button>
              </Tooltip>
            </div>
          )}
        </header>

        {task && sideShown && (
          <TaskSidebar
            task={task}
            agent={taskAgent}
            onOpenTask={openTask}
            onSaved={onSaved}
            className={
              twoCol
                ? 'col-start-2 row-start-1 row-span-3 self-start max-h-[calc(100%-24px)] overflow-y-auto'
                : 'col-start-1 row-start-3 max-h-[45vh] overflow-y-auto mb-3'
            }
          />
        )}

        <main className={`col-start-1 ${sideShown && !twoCol ? 'row-start-4' : 'row-start-3'} flex flex-col min-w-0 min-h-0`}>
          <div ref={scrollerRef} className="flex-1 min-h-0 overflow-y-auto pr-1.5">
            {task && <TaskDescription task={task} agent={taskAgent} />}
            <div className="relative">{renderTranscript()}</div>
          </div>
          {task && !loadError && (
            <TaskComposer
              key={task.id}
              task={task}
              sending={sending}
              error={sendError}
              onSend={sendReply}
              canStop={!!streamRef.current && !!live}
              onStop={() => void stopReply()}
            />
          )}
        </main>
      </div>
    </div>
  )
}

export default TaskDetailPage
