import type { Attachment } from './types'
// Background tasks, approvals and the scheduler calendar, as the
// /api/tasks*, /api/approvals* and /api/scheduler/calendar endpoints return them
// (channel/web/api/tasks.py, channel/web/api/scheduler.py).

// 'stopping': the user stopped the run and it is winding down.
export type BoardTaskStatus = 'queued' | 'running' | 'waiting' | 'done' | 'failed' | 'cancelled' | 'stopping'
export type BoardTaskSource = 'manual' | 'chat' | 'schedule' | 'task'
export type NotifyLevel = 'all' | 'action_only' | 'silent'

/** Where a task reports: the console, or one chat of a running bot. */
export interface TaskTargetView {
  console: boolean
  label: string
  channel_type?: string
  instance_id?: string
  receiver?: string
  is_group?: boolean
  name?: string
}

/** A chat a bot can report to (an entry of the trusted directory). */
export interface TaskTargetChat {
  channel_type: string
  channel_label: string
  instance_id: string
  bot_name: string
  receiver: string
  name: string
  is_group: boolean
  session_id: string
  last_seen_at: number
}

export interface TaskTargetBot {
  instance_id: string
  channel_type: string
  name?: string
  label: string
  chats: TaskTargetChat[]
}

/** What a create or update request names as ``target``; null is the console. */
export interface TaskTargetRef {
  instance_id: string
  receiver: string
}

export interface BoardTask {
  /** False when the caller is not one of the approvers. */
  can_approve?: boolean
  id: number
  agent_id: string
  title: string
  prompt: string
  status: BoardTaskStatus
  source: BoardTaskSource
  schedule_id: string
  session_id: string
  checkpoints: string[]
  notify_level: NotifyLevel
  error: string
  /** Set when the console can point somewhere about the failure: 'step_limit'. */
  error_kind: string
  run_count: number
  created_at: number
  updated_at: number
  started_at: number
  finished_at: number
  read_at: number
  dedupe_key: string
  parent_id: number
  model: string
  provider: string
  origin_channel: string
  target: TaskTargetView
  result_preview: string
  /** Set on a waiting task: false means the user stopped its reply, not an approval. */
  awaiting_approval?: boolean
}

export interface BoardTaskRef {
  id: number
  title: string
  status: BoardTaskStatus
}

/** The detail endpoint adds the full result, the input waiting for a round and its relations. */
export interface TaskPerson {
  id?: string
  name?: string
  avatar?: string
}

export interface TaskReply {
  text: string
  created_at: number
  by: TaskPerson
}

export interface BoardTaskDetail extends BoardTask {
  result: string
  pending_display: string
  /** Whoever is looking, and who sent the follow-ups; absent while the instance has a single user. */
  me?: TaskPerson
  replies?: TaskReply[]
  origin: Record<string, unknown>
  parent: BoardTaskRef | null
  children: BoardTaskRef[]
}

export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'expired'

export interface BoardApproval {
  id: number
  task_id: number
  agent_id: string
  session_id: string
  label: string
  summary: string
  status: ApprovalStatus
  decision_note: string
  decided_via: string
  created_at: number
  decided_at: number
  /** Ways to approve instead of a plain yes, recommended first. */
  options: string[]
  note_hint: string
  /** The option picked, when one was. */
  choice: string
  origin_channel: string
  origin_session_id: string
  task_title?: string
  /** False when the caller is not one of the approvers; absent without members. */
  can_decide?: boolean
  approvers?: { id: string; name: string }[]
  /** What asked when not a task's run, e.g. 'asset_conflict'; empty for an Agent's request. */
  kind?: string
  /** What `kind` needs to settle the decision. */
  payload?: Record<string, unknown>
}

export interface TaskListResponse {
  enabled: boolean
  tasks: BoardTask[]
  cursor: string | null
  total: number
  counts: Partial<Record<BoardTaskStatus, number>>
  pending_approvals: number
}

export interface TaskListQuery {
  limit?: number
  status?: string
  source?: string
  before?: string
  offset?: number
  finished_after?: number
}

export interface TaskCreateInput {
  prompt: string
  attachments?: Attachment[]
  title?: string
  agent_id?: string
  target?: TaskTargetRef | null
  checkpoints?: string[]
  notify_level?: NotifyLevel
  model?: string
  provider?: string
}

export interface TaskSettings {
  chat_create: boolean
  max_concurrency: number
  notify_webhook?: string
}

/** A provider with a credential on file and its models, as the chat's model switcher lists them. */
export interface TaskModelGroup {
  id: string
  label?: string | { zh: string; en: string }
  labels?: Record<string, string>
  models: string[]
}

export type TaskSummaryEvent =
  | {
      type: 'approval'
      id: number
      task_id: number
      label: string
      summary: string
      options: string[]
      note_hint: string
    }
  | {
      type: 'task_done' | 'task_failed'
      id: number
      title: string
      source: BoardTaskSource
      notify_level: NotifyLevel
      origin_channel: string
    }

export interface TaskSummary {
  enabled: boolean
  pending_approvals: number
  unread_results: number
  counts: Partial<Record<BoardTaskStatus, number>>
  events: TaskSummaryEvent[]
  now: number
  etag: string
}

export interface InboxResult {
  id: number
  title: string
  status: BoardTaskStatus
  source: BoardTaskSource
  finished_at: number
  agent_id: string
  preview: string
}

export interface InboxPage {
  results: InboxResult[]
  cursor: string | null
  unread: number
}

export type ReplyMode = 'steer' | 'queued' | 'reopened'

export type CalendarStatus =
  | 'scheduled'
  | 'missed'
  | 'skipped'
  | 'running'
  | 'queued'
  | 'waiting'
  | 'done'
  | 'success'
  | 'failed'
  | 'error'
  | 'cancelled'
  | string

/** One slot of a schedule on the calendar and what became of it. */
export interface CalendarItem {
  schedule_id: string | null
  name: string
  agent_id: string
  action_type: string
  /** Epoch seconds. */
  at: number
  status: CalendarStatus
  trigger: string
  board_task_id: number | null
  run: Record<string, unknown> | null
  /** Index into the requested days. */
  day: number
  made_up_at?: number
  blocked_by?: number
}

/** A schedule firing more often than a day can show, folded to one line per day. */
export interface CalendarSummary {
  schedule_id: string | null
  name: string
  agent_id: string
  day: number
  count: number
  counts: Partial<Record<CalendarStatus, number>>
  first_at: number
  every_seconds?: number | null
}

export interface CalendarResponse {
  schedules: Record<string, unknown>[]
  now: number
  items: CalendarItem[]
  summaries: CalendarSummary[]
}
