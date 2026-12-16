// Scheduled tasks laid out over a week: one row per hour that has something in
// it, an entry for each slot with what became of it, and the empty stretches
// folded into a line that opens on click. Mirrors the web console's
// tasks-calendar.js.
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ChevronDown, Loader2, Plus } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { getLang, t, tf } from '../../../i18n'
import apiClient from '../../../api/client'
import type { SchedulerRun, SchedulerTask } from '../../../types'
import type { CalendarItem, CalendarResponse, CalendarSummary } from '../../../taskTypes'
import AgentAvatar from '../../../components/AgentAvatar'
import { useAgentStore, selectMultiAgent, findAgent } from '../../../store/agentStore'
import { useTaskStore } from '../../../store/taskStore'
import { confirmRunNow } from './TaskFormModal'
import { dateLocale } from './scheduleFormat'

const POLL_MS = 30000
const LEGEND = ['scheduled', 'running', 'waiting', 'done', 'failed', 'skipped', 'missed']
// Hours shown when the week has nothing scheduled at all.
const IDLE_HOURS = [9, 10, 11, 12, 13, 14, 15, 16, 17, 18]
// Below this width seven columns get unreadable; the week becomes a list of days.
const MIN_GRID_WIDTH = 760

/** Local midnight of this week's Monday, shifted by whole weeks. */
export function weekStart(offset: number): Date {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7) + 7 * offset)
  return d
}

/** Eight local midnights bounding the seven days (built by date, so DST-safe). */
export function weekDays(start: Date): Date[] {
  return Array.from({ length: 8 }, (_, i) => {
    const d = new Date(start)
    d.setDate(start.getDate() + i)
    return d
  })
}

export function weekRangeLabel(days: Date[]): string {
  const first = days[0]
  const last = new Date(days[7].getTime() - 1)
  const fmt: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'short', day: 'numeric' }
  const tail: Intl.DateTimeFormatOptions =
    last.getFullYear() === first.getFullYear() ? { month: 'short', day: 'numeric' } : fmt
  return `${first.toLocaleDateString(dateLocale(), fmt)} – ${last.toLocaleDateString(dateLocale(), tail)}`
}

const clock = (sec: number) =>
  new Date(sec * 1000).toLocaleTimeString(dateLocale(), { hour: '2-digit', minute: '2-digit', hour12: false })

const hourLabel = (h: number) => `${String(h).padStart(2, '0')}:00`

function zoneLabel(): string {
  const off = -new Date().getTimezoneOffset()
  const h = Math.trunc(Math.abs(off) / 60)
  const m = Math.abs(off) % 60
  return `GMT${off < 0 ? '-' : '+'}${h}${m ? ':' + String(m).padStart(2, '0') : ''}`
}

const normStatus = (s: string): string =>
  s === 'queued' ? 'running' : s === 'success' ? 'done' : s === 'error' ? 'failed' : s

const mix = (v: string, pct: number) => `color-mix(in srgb, var(${v}) ${pct}%, transparent)`

interface Tone {
  bg: string
  bar: string
  ink: string
}

// A tinted entry with a bar down its left edge; built on theme variables so
// dark themes read right.
function tone(status: string): Tone {
  switch (normStatus(status)) {
    case 'scheduled':
      return { bg: mix('--info', 8), bar: 'var(--info)', ink: 'var(--info)' }
    case 'running':
      return { bg: mix('--info', 16), bar: 'var(--info)', ink: 'var(--info)' }
    case 'waiting':
      return { bg: mix('--warning', 12), bar: 'var(--warning)', ink: 'var(--warning)' }
    case 'done':
      return { bg: mix('--success', 10), bar: 'var(--success)', ink: 'var(--success)' }
    case 'failed':
      return { bg: mix('--danger', 10), bar: 'var(--danger)', ink: 'var(--danger)' }
    case 'missed':
      return { bg: 'var(--bg-inset)', bar: mix('--danger', 55), ink: 'var(--danger)' }
    default:
      return { bg: 'var(--bg-inset-2)', bar: 'var(--text-disabled)', ink: 'var(--text-tertiary)' }
  }
}

const isStruck = (s: string) => s === 'skipped' || s === 'cancelled'
const statusLabel = (s: string) => t(`cal_status_${normStatus(s)}`)

const Swatch: React.FC<{ status: string }> = ({ status }) => {
  const c = tone(status)
  return (
    <span
      className="inline-block w-3 h-2.5 rounded-[2px] flex-shrink-0"
      style={{ background: c.bg, borderLeft: `3px solid ${c.bar}` }}
    />
  )
}

type Row = { hour: number } | { fold: [number, number] }

// Every hour with a slot or opened by the user; one fold for each run of two
// or more hours with neither.
function hourRows(busy: Set<number>, opened: Set<number>): Row[] {
  const shown = new Set([...busy, ...opened])
  if (!busy.size) IDLE_HOURS.forEach((h) => shown.add(h))
  const rows: Row[] = []
  let h = 0
  while (h < 24) {
    if (shown.has(h)) {
      rows.push({ hour: h })
      h += 1
      continue
    }
    let end = h
    while (end < 24 && !shown.has(end)) end += 1
    if (end - h === 1) rows.push({ hour: h })
    else rows.push({ fold: [h, end] })
    h = end
  }
  return rows
}

type Pop =
  | { kind: 'item'; rect: DOMRect; item: CalendarItem; schedule?: SchedulerTask }
  | { kind: 'new'; rect: DOMRect; day: Date; hour: number }

export interface WeekCalendarProps {
  weekOffset: number
  cards: boolean
  registerReload: (fn: () => void) => void
  onLoadingChange: (loading: boolean) => void
  onEdit: (task: SchedulerTask) => void
  onCreate: (cron: string) => void
  onOpenRun: (run: SchedulerRun) => void
  onShowRecords: () => void
  /** The backend has no calendar endpoint. */
  onUnsupported: () => void
}

const WeekCalendar: React.FC<WeekCalendarProps> = ({
  weekOffset,
  cards,
  registerReload,
  onLoadingChange,
  onEdit,
  onCreate,
  onOpenRun,
  onShowRecords,
  onUnsupported,
}) => {
  const navigate = useNavigate()
  const multiAgent = useAgentStore(selectMultiAgent)
  const boardEnabled = useTaskStore((s) => s.enabled)
  const version = useTaskStore((s) => s.version)
  const [data, setData] = useState<{ days: Date[]; res: CalendarResponse } | null>(null)
  const [error, setError] = useState(false)
  const [opened, setOpened] = useState<Set<number>>(new Set())
  const [pop, setPop] = useState<Pop | null>(null)
  const [narrow, setNarrow] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const seqRef = useRef(0)
  const popRef = useRef<Pop | null>(null)
  popRef.current = pop

  const load = useCallback(
    async (quiet = false) => {
      const days = weekDays(weekStart(weekOffset))
      const seq = ++seqRef.current
      if (!quiet) onLoadingChange(true)
      try {
        const res = await apiClient.getSchedulerCalendar(days.map((d) => Math.floor(d.getTime() / 1000)))
        if (seq !== seqRef.current) return
        setData({ days, res })
        setError(false)
      } catch (err) {
        if (err instanceof Error && /^HTTP 404\b/.test(err.message)) onUnsupported()
        else if (seq === seqRef.current && !quiet) setError(true)
      } finally {
        if (!quiet && seq === seqRef.current) onLoadingChange(false)
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [weekOffset]
  )

  useEffect(() => {
    registerReload(() => void load())
  }, [load, registerReload])

  useEffect(() => {
    setPop(null)
    void load()
  }, [load])

  // Background tasks moving on change what the slots show.
  const firstVersion = useRef(version)
  useEffect(() => {
    if (version !== firstVersion.current) void load(true)
  }, [version, load])

  useEffect(() => {
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible' && !popRef.current) void load(true)
    }, POLL_MS)
    return () => clearInterval(timer)
  }, [load])

  useLayoutEffect(() => {
    const el = rootRef.current
    if (!el) return
    const measure = () => setNarrow(el.clientWidth < MIN_GRID_WIDTH)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useEffect(() => setPop(null), [cards, narrow])

  const view = useMemo(() => {
    if (!data) return null
    const { days, res } = data
    const week = days.slice(0, 7)
    const schedules: Record<string, SchedulerTask> = {}
    for (const s of res.schedules || []) schedules[String(s.id)] = s as unknown as SchedulerTask
    const cells: Record<number, CalendarItem[]>[] = week.map(() => ({}))
    const byDay: CalendarItem[][] = week.map(() => [])
    const busy = new Set<number>()
    for (const it of res.items || []) {
      if (!cells[it.day]) continue
      const h = new Date(it.at * 1000).getHours()
      busy.add(h)
      ;(cells[it.day][h] = cells[it.day][h] || []).push(it)
      byDay[it.day].push(it)
    }
    const frequent: CalendarSummary[][] = week.map(() => [])
    for (const s of res.summaries || []) frequent[s.day]?.push(s)
    byDay.forEach((list) => list.sort((a, b) => a.at - b.at))
    return { week, schedules, cells, byDay, busy, frequent }
  }, [data])

  const closePop = useCallback(() => setPop(null), [])
  const bump = useTaskStore((s) => s.bump)

  const runMissed = async (task: SchedulerTask) => {
    if (!(await confirmRunNow(task))) return
    try {
      const res = await apiClient.runTask(task.id, task.agent_id || '')
      if (res.status !== 'success') return
      bump()
      setTimeout(() => void load(true), 1500)
    } catch (err) {
      console.error('Failed to run task:', err)
    }
  }

  const openItem = (el: HTMLElement, item: CalendarItem, schedule?: SchedulerTask) => {
    if (item.board_task_id && boardEnabled) navigate(`/task/${item.board_task_id}`, { state: { returnTab: 'tasks' } })
    else if (item.run) onOpenRun(item.run as unknown as SchedulerRun)
    else setPop({ kind: 'item', rect: el.getBoundingClientRect(), item, schedule })
  }

  const itemTitle = (item: CalendarItem, withAgent: boolean): string => {
    const parts = [`${clock(item.at)} ${item.name || ''}`, statusLabel(item.status)]
    const agent = withAgent && multiAgent && item.agent_id ? findAgent(item.agent_id) : null
    if (agent) parts.push(agent.name || agent.id)
    if (item.trigger === 'manual' && !item.made_up_at) parts.push(t('records_trigger_manual'))
    if (item.made_up_at) parts.push(`${t('cal_made_up')} ${clock(item.made_up_at)}`)
    if (item.status === 'skipped') parts.push(t('cal_skipped_tip'))
    if (item.status === 'missed') parts.push(t('cal_missed_tip'))
    return parts.join('\n')
  }

  const itemKey = (item: CalendarItem) => `${item.schedule_id}-${item.at}-${item.board_task_id || ''}`
  const activeKey = pop?.kind === 'item' ? itemKey(pop.item) : ''

  const renderItem = (item: CalendarItem, schedule: SchedulerTask | undefined, asCard: boolean) => {
    const status = normStatus(item.status)
    const c = tone(status)
    const key = itemKey(item)
    const active = key === activeKey
    const props = {
      role: 'button',
      tabIndex: 0,
      onClick: (e: React.MouseEvent<HTMLDivElement>) => {
        e.stopPropagation()
        openItem(e.currentTarget, item, schedule)
      },
      onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
        if (e.key === 'Enter') openItem(e.currentTarget, item, schedule)
      },
    }
    const name = item.name || item.schedule_id || '--'
    if (!asCard) {
      return (
        <div
          key={key}
          {...props}
          title={itemTitle(item, true)}
          className={`relative z-[1] flex items-center gap-1.5 min-w-0 h-[22px] px-1.5 rounded text-xs whitespace-nowrap cursor-pointer hover:bg-surface-2 focus-visible:bg-surface-2 outline-none ${
            active ? 'bg-surface-2 ring-1 ring-accent' : ''
          }`}
        >
          <span className="w-1.5 h-1.5 rounded-full flex-shrink-0" style={{ background: c.bar }} />
          <span className="flex-shrink-0 text-[11px] text-content-tertiary tabular-nums">{clock(item.at)}</span>
          <span
            className={`min-w-0 truncate ${isStruck(status) ? 'line-through text-content-tertiary' : 'text-content'}`}
            style={status === 'failed' || status === 'missed' ? { color: c.ink } : undefined}
          >
            {name}
          </span>
        </div>
      )
    }
    const agent = multiAgent && item.agent_id ? findAgent(item.agent_id) : null
    const note = item.made_up_at
      ? `${t('cal_made_up')} ${clock(item.made_up_at)}`
      : item.trigger === 'manual'
        ? t('records_trigger_manual')
        : ''
    return (
      <div
        key={key}
        {...props}
        title={itemTitle(item, false)}
        className={`relative z-[1] min-w-0 px-2 pt-[5px] pb-1.5 rounded cursor-pointer hover:shadow-md focus-visible:shadow-md outline-none transition-shadow ${
          active ? 'shadow-md ring-1 ring-accent' : ''
        }`}
        style={{ background: c.bg, borderLeft: `3px solid ${c.bar}` }}
      >
        <div className="flex items-center justify-between gap-1.5">
          <span className="text-[11px] text-content-tertiary tabular-nums">{clock(item.at)}</span>
          <span className="text-[11px] whitespace-nowrap" style={{ color: c.ink }}>
            {statusLabel(status)}
          </span>
        </div>
        <div
          className={`mt-0.5 text-[12.5px] font-medium leading-snug line-clamp-2 break-words ${
            isStruck(status)
              ? 'line-through text-content-tertiary'
              : status === 'missed'
                ? 'text-content-secondary'
                : 'text-content'
          }`}
        >
          {name}
        </div>
        {(agent || note) && (
          <div className="mt-[3px] flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-content-tertiary">
            {agent && (
              <span className="inline-flex items-center gap-1 min-w-0">
                <AgentAvatar agent={agent} size={15} />
                <span className="truncate">{agent.name || agent.id}</span>
              </span>
            )}
            {note && <span>{note}</span>}
          </div>
        )}
      </div>
    )
  }

  const renderSummary = (s: CalendarSummary) => {
    const counts = s.counts || {}
    return (
      <div
        key={`${s.schedule_id}-${s.day}`}
        role="button"
        tabIndex={0}
        onClick={onShowRecords}
        onKeyDown={(e) => e.key === 'Enter' && onShowRecords()}
        title={[s.name || '', ...LEGEND.filter((k) => counts[k]).map((k) => `${statusLabel(k)} ${counts[k]}`)].join(
          '\n'
        )}
        className="flex items-center gap-1.5 min-w-0 px-1.5 py-0.5 rounded bg-inset-2 text-xs whitespace-nowrap cursor-pointer hover:brightness-95"
        style={{ borderLeft: `3px solid ${counts.failed ? 'var(--danger)' : 'var(--text-tertiary)'}` }}
      >
        <span className="min-w-0 truncate font-medium text-content">{s.name || s.schedule_id || '--'}</span>
        <span className="flex-shrink-0 text-[11px] text-content-tertiary">{tf('cal_times', { n: s.count })}</span>
      </div>
    )
  }

  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const now = new Date()
  const isToday = (d: Date) => d.getTime() === today.getTime()
  const weekdayShort = (d: Date) => d.toLocaleDateString(dateLocale(), { weekday: 'short' })
  const dayHeadClass = (d: Date) =>
    isToday(d) ? 'text-accent' : d < today ? 'text-content-tertiary' : 'text-content'

  const grid = 'grid grid-cols-[56px_repeat(7,minmax(0,1fr))]'
  const opensAny = view ? [...opened].some((h) => !view.busy.has(h)) : false

  let body: React.ReactNode
  if (!view) {
    body = (
      <div className="flex items-center justify-center py-20 text-content-tertiary text-sm">
        {error ? (
          t('cal_load_failed')
        ) : (
          <>
            <Loader2 size={16} className="animate-spin mr-2" />
            {t('cal_loading')}
          </>
        )}
      </div>
    )
  } else if (narrow) {
    body = (
      <div className="flex-1 min-h-0 overflow-y-auto space-y-3 pb-2">
        {view.week.map((day, i) => {
          const list = view.byDay[i]
          const freq = view.frequent[i]
          return (
            <div key={day.getTime()} className="rounded-card border border-default bg-surface">
              <div className="flex items-baseline gap-2 px-3 py-2 border-b border-default">
                <span className={`text-lg font-medium tabular-nums ${dayHeadClass(day)}`}>{day.getDate()}</span>
                <span className={`text-xs ${isToday(day) ? 'text-accent' : 'text-content-tertiary'}`}>
                  {weekdayShort(day)}
                </span>
              </div>
              <div className="p-2 flex flex-col gap-1">
                {freq.map(renderSummary)}
                {list.map((it) => renderItem(it, it.schedule_id ? view.schedules[it.schedule_id] : undefined, cards))}
                {!list.length && !freq.length && (
                  <div className="px-1.5 py-1 text-xs text-content-tertiary">{t('cal_day_empty')}</div>
                )}
              </div>
            </div>
          )
        })}
      </div>
    )
  } else {
    body = (
      <div className="min-h-0 flex flex-col rounded-card border border-default bg-surface overflow-hidden">
        <div className="min-h-0 overflow-y-auto">
          <div className="sticky top-0 z-[4] bg-surface">
            <div className={`${grid} border-b border-default`}>
              <div className="self-end pr-2 pb-1.5 text-right text-[10px] text-content-tertiary">{zoneLabel()}</div>
              {view.week.map((day) => (
                <div key={day.getTime()} className="flex flex-col gap-0.5 px-2.5 pt-2 pb-1.5 border-l border-default">
                  <span className={`text-xs ${isToday(day) ? 'text-accent' : 'text-content-tertiary'}`}>
                    {weekdayShort(day)}
                  </span>
                  <span className={`text-lg font-medium leading-tight tabular-nums ${dayHeadClass(day)}`}>
                    {day.getDate()}
                  </span>
                </div>
              ))}
            </div>
            {view.frequent.some((l) => l.length) && (
              <div className={`${grid} border-b border-default`}>
                <div className="pt-1.5 pr-2 text-right text-[11px] text-content-tertiary">{t('cal_frequent')}</div>
                {view.frequent.map((list, i) => (
                  <div key={i} className="flex flex-col gap-[3px] min-w-0 p-1 border-l border-default">
                    {list.map(renderSummary)}
                  </div>
                ))}
              </div>
            )}
          </div>

          {hourRows(view.busy, opened).map((r, idx) => {
            const sep = idx > 0 ? 'border-t border-default' : ''
            if ('fold' in r) {
              const [from, to] = r.fold
              const tip = `${t('cal_fold_tip')} ${hourLabel(from)} – ${hourLabel(to)}`
              const open = () =>
                setOpened((prev) => {
                  const next = new Set(prev)
                  for (let h = from; h < to; h += 1) next.add(h)
                  return next
                })
              return (
                <div
                  key={`f${from}`}
                  role="button"
                  tabIndex={0}
                  aria-label={tip}
                  onClick={open}
                  onKeyDown={(e) => e.key === 'Enter' && open()}
                  className={`${grid} ${sep} group cursor-pointer`}
                >
                  <div className="pt-1 pr-2 text-right text-[11px] text-content-tertiary tabular-nums">
                    {hourLabel(from)}
                  </div>
                  <div
                    title={tip}
                    className="col-[2/-1] flex items-center h-6 px-3 border-l border-default bg-inset text-content-tertiary group-hover:text-content-secondary"
                  >
                    <ChevronDown size={12} />
                  </div>
                </div>
              )
            }
            const h = r.hour
            const empty = !view.busy.has(h)
            return (
              <div key={`h${h}`} className={`${grid} ${sep}`}>
                <div
                  className={`pr-2 text-right text-[11px] text-content-tertiary tabular-nums ${
                    cards ? 'pt-1.5' : 'pt-[7px]'
                  }`}
                >
                  {hourLabel(h)}
                </div>
                {view.week.map((day, i) => {
                  const list = (view.cells[i][h] || []).slice().sort((a, b) => a.at - b.at)
                  const minH = cards ? (empty ? 'min-h-[40px]' : 'min-h-[64px]') : empty ? 'min-h-[28px]' : 'min-h-[30px]'
                  return (
                    <div
                      key={day.getTime()}
                      className={`group relative flex flex-col min-w-0 border-l border-default ${
                        list.length ? '' : 'hover:bg-surface-2'
                      } ${minH} ${
                        cards ? 'gap-1 p-1' : 'gap-px px-1 py-[3px]'
                      }`}
                    >
                      {list.map((it) =>
                        renderItem(it, it.schedule_id ? view.schedules[it.schedule_id] : undefined, cards)
                      )}
                      {isToday(day) && now.getHours() === h && (
                        <div
                          className="absolute left-0 right-0 z-[3] pointer-events-none border-t-[1.5px] border-danger"
                          style={{ top: `${(now.getMinutes() / 60) * 100}%` }}
                        >
                          <span className="absolute -left-1 -top-[4.5px] w-[7px] h-[7px] rounded-full bg-danger" />
                        </div>
                      )}
                      {!list.length && (
                        <button
                          type="button"
                          title={t('cal_new_title')}
                          onClick={(e) => {
                            e.stopPropagation()
                            setPop({ kind: 'new', rect: e.currentTarget.getBoundingClientRect(), day, hour: h })
                          }}
                          className="absolute inset-0 flex items-center justify-center text-content-tertiary opacity-0 group-hover:opacity-100 focus-visible:opacity-100 outline-none cursor-pointer"
                        >
                          <Plus size={12} />
                        </button>
                      )}
                    </div>
                  )
                })}
              </div>
            )
          })}
        </div>
      </div>
    )
  }

  return (
    <div ref={rootRef} className="flex-1 min-h-0 flex flex-col">
      {body}
      {view && (
        <div className="flex-shrink-0 flex items-center justify-between gap-3 mt-2.5">
          <div className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-content-tertiary">
            {LEGEND.map((s) => (
              <span key={s} className="inline-flex items-center gap-1.5">
                <Swatch status={s} />
                {statusLabel(s)}
              </span>
            ))}
          </div>
          {opensAny && !narrow && (
            <button
              type="button"
              onClick={() => setOpened(new Set())}
              className="flex-shrink-0 text-xs text-content-tertiary hover:text-content cursor-pointer"
            >
              {t('cal_fold_empty')}
            </button>
          )}
        </div>
      )}
      {pop && <CalPopover pop={pop} onClose={closePop} onEdit={onEdit} onCreate={onCreate} onRun={runMissed} />}
    </div>
  )
}

// The popover for a slot with nothing to open yet (scheduled, missed, skipped),
// or for creating a task at an empty slot.
const CalPopover: React.FC<{
  pop: Pop
  onClose: () => void
  onEdit: (task: SchedulerTask) => void
  onCreate: (cron: string) => void
  onRun: (task: SchedulerTask) => void
}> = ({ pop, onClose, onEdit, onCreate, onRun }) => {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  const multiAgent = useAgentStore(selectMultiAgent)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const a = pop.rect
    const w = el.offsetWidth
    const h = el.offsetHeight
    let left = a.right + 8
    if (left + w > window.innerWidth - 8) left = Math.max(8, a.left - w - 8)
    const top = Math.min(Math.max(8, a.top), window.innerHeight - h - 8)
    setPos({ left, top })
  }, [pop])

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose()
    }
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    window.addEventListener('resize', onClose)
    document.addEventListener('scroll', onClose, true)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', onClose)
      document.removeEventListener('scroll', onClose, true)
    }
  }, [onClose])

  let content: React.ReactNode
  if (pop.kind === 'new') {
    const { day, hour } = pop
    const time = hourLabel(hour)
    const weekday = day.toLocaleDateString(dateLocale(), { weekday: getLang() === 'en' ? 'long' : 'short' })
    const options = [
      { label: tf('cal_new_weekly', { day: weekday, time }), cron: `0 ${hour} * * ${day.getDay()}` },
      { label: tf('cal_new_weekdays', { time }), cron: `0 ${hour} * * 1-5` },
      { label: tf('cal_new_daily', { time }), cron: `0 ${hour} * * *` },
    ]
    content = (
      <div className="w-60 px-1.5 pt-2.5 pb-1.5">
        <div className="px-2 pb-1.5 text-[13px] font-semibold text-content">{t('cal_new_title')}</div>
        <div className="flex flex-col">
          {options.map((o) => (
            <button
              key={o.cron}
              type="button"
              onClick={() => {
                onClose()
                onCreate(o.cron)
              }}
              className="px-2 py-[7px] rounded-btn text-left text-[13px] text-content-secondary hover:bg-surface-2 hover:text-content cursor-pointer"
            >
              {o.label}
            </button>
          ))}
        </div>
      </div>
    )
  } else {
    const { item, schedule } = pop
    const status = normStatus(item.status)
    const when = new Date(item.at * 1000).toLocaleDateString(dateLocale(), {
      month: 'short',
      day: 'numeric',
      weekday: 'short',
    })
    const tip = status === 'missed' ? t('cal_missed_tip') : status === 'skipped' ? t('cal_skipped_tip') : ''
    const agent = multiAgent && item.agent_id ? findAgent(item.agent_id) : null
    content = (
      <div className="w-[260px] px-3.5 py-3 text-[13px] text-content-secondary">
        <div className="flex items-center gap-2 text-sm font-semibold text-content min-w-0">
          <Swatch status={status} />
          <span className="min-w-0 truncate">{item.name || item.schedule_id || '--'}</span>
        </div>
        <div className="mt-1.5 text-content-tertiary tabular-nums">
          {when} {clock(item.at)} · {statusLabel(status)}
        </div>
        {tip && <div className="mt-1 text-xs text-content-tertiary">{tip}</div>}
        {agent && (
          <div className="mt-2 flex items-center gap-1.5 text-xs">
            <AgentAvatar agent={agent} size={16} />
            <span className="truncate">{agent.name || agent.id}</span>
          </div>
        )}
        {schedule && (
          <div className="mt-3 flex justify-end gap-2">
            <button
              type="button"
              onClick={() => {
                onClose()
                onEdit(schedule)
              }}
              className="px-3 py-1 rounded-btn border border-strong text-xs text-content-secondary hover:bg-surface-2 cursor-pointer"
            >
              {t('cal_edit')}
            </button>
            {status === 'missed' && (
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onRun(schedule)
                }}
                className="px-3 py-1 rounded-btn bg-accent text-accent-contrast hover:bg-accent-hover text-xs cursor-pointer"
              >
                {t('task_run_now')}
              </button>
            )}
          </div>
        )}
      </div>
    )
  }

  return createPortal(
    <div
      ref={ref}
      style={{ position: 'fixed', left: pos?.left ?? -9999, top: pos?.top ?? -9999 }}
      className="z-[60] rounded-card border border-default bg-elevated shadow-lg"
    >
      {content}
    </div>,
    document.body
  )
}

export default WeekCalendar
