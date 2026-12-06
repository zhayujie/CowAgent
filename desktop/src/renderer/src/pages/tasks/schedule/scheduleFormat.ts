// Shared helpers for the scheduled-task views. Mirrors the web console's
// tasks.js / tasks-modal.js.
import { getLang, t, tf } from '../../../i18n'
import type { TaskAction, TaskRecipient, TaskSchedule } from '../../../types'

// The "channel" for a task whose result stays in the console (board, run
// history, notification); stored as a Web action with no receiver.
export const CONSOLE_TARGET = '__console__'

export const isConsoleOnly = (action?: TaskAction | null): boolean =>
  !!action && (action.channel_type || 'web') === 'web' && !String(action.receiver || '').trim()

// Human-readable schedule summary, mirroring the web console.
export const scheduleSummary = (s: TaskSchedule): string => {
  if (s.type === 'cron') return s.expression || 'cron'
  if (s.type === 'interval') {
    const sec = s.seconds || 0
    const h = Math.floor(sec / 3600)
    const m = Math.floor((sec % 3600) / 60)
    const r = sec % 60
    const parts: string[] = []
    if (h) parts.push(`${h}h`)
    if (m) parts.push(`${m}m`)
    if (r || parts.length === 0) parts.push(`${r}s`)
    return parts.join(' ')
  }
  return s.type || 'once'
}

export const formatNextRun = (iso?: string): string => {
  if (!iso) return '--'
  const d = new Date(iso)
  return isNaN(d.getTime()) ? '--' : d.toLocaleString()
}

// Middle-truncate a long recipient id so a dropdown row's right-hand id stays on
// one line (e.g. "o9cq807...MYB0@im.wechat").
export const truncateId = (id: string, max = 22): string => {
  const s = String(id || '')
  if (s.length <= max) return s
  const head = Math.ceil((max - 1) / 2)
  const tail = Math.floor((max - 1) / 2)
  return s.slice(0, head) + '…' + s.slice(s.length - tail)
}

export const recipientKey = (r: TaskRecipient): string => `${r.instance_id || r.channel_type}:${r.receiver}`

export const formatRunTime = (sec?: number | null): string => {
  if (!sec) return '--'
  const d = new Date(sec * 1000)
  return isNaN(d.getTime()) ? '--' : d.toLocaleString()
}

// Compact elapsed time between start and end (blank while still running).
export const formatDuration = (start?: number, end?: number | null): string => {
  if (!start || !end || end < start) return ''
  const s = end - start
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  const r = s % 60
  return r ? `${m}m ${r}s` : `${m}m`
}

export const dateLocale = (): string => (getLang() === 'en' ? 'en-US' : 'zh-CN')

type DateParts = Record<'year' | 'month' | 'day' | 'hour' | 'minute' | 'second', string>

const zoneParts = (instant: Date, timeZone: string): DateParts =>
  new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  })
    .formatToParts(instant)
    .reduce((acc, p) => ({ ...acc, [p.type]: p.value }), {} as DateParts)

/** An ISO timestamp as the datetime-local value for the task's zone. */
export function toDateTimeLocal(value?: string, timeZone?: string): string {
  if (!value) return ''
  if (!timeZone) {
    // Legacy tasks store a naive server-local wall clock; keep its digits.
    const m = String(value).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/)
    return m ? `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6] || '00'}` : ''
  }
  const instant = new Date(value)
  if (isNaN(instant.getTime())) return ''
  const p = zoneParts(instant, timeZone)
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}`
}

/** A datetime-local wall clock in an IANA zone (or the local one) as UTC ISO. */
export function localTimeToUTC(value: string, timeZone?: string): string | null {
  const wallAsUTC = Date.parse(`${value}Z`)
  if (isNaN(wallAsUTC)) return null
  if (!timeZone) {
    const d = new Date(value)
    return isNaN(d.getTime()) ? null : d.toISOString()
  }
  let instant = wallAsUTC
  for (let i = 0; i < 2; i += 1) {
    const p = zoneParts(new Date(instant), timeZone)
    const asUTC = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second)
    instant = wallAsUTC - (asUTC - instant)
  }
  return new Date(instant).toISOString()
}

/** A cron expression in words when it has a common shape; '' otherwise. */
export function describeCron(expr: string): string {
  const f = String(expr || '').trim().split(/\s+/)
  if (f.length !== 5) return ''
  const [min, hour, dom, mon, dow] = f
  if (!/^\d{1,2}$/.test(min) || !/^\d{1,2}(,\d{1,2})*$/.test(hour) || mon !== '*') return ''
  const m = Number(min)
  const hours = hour.split(',').map(Number)
  if (m > 59 || hours.some((h) => h > 23)) return ''
  const sep = t('cron_list_sep')
  const time = hours.map((h) => `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`).join(sep)
  // 2026-01-04 is a Sunday; cron counts Sunday as 0 or 7.
  const dayName = (d: number) =>
    new Date(2026, 0, 4 + (d % 7)).toLocaleDateString(dateLocale(), {
      weekday: getLang() === 'en' ? 'long' : 'short',
    })
  if (dom === '*' && dow === '*') return tf('cron_desc_daily', { time })
  if (dom === '*' && /^[0-7](,[0-7])*$/.test(dow)) {
    const days = [...new Set(dow.split(',').map((d) => Number(d) % 7))].sort(
      (a, b) => ((a + 6) % 7) - ((b + 6) % 7)
    )
    return tf('cron_desc_weekly', { days: days.map(dayName).join(sep), time })
  }
  const range = /^([0-7])-([0-7])$/.exec(dow)
  if (dom === '*' && range && Number(range[1]) < Number(range[2])) {
    if (range[1] === '1' && range[2] === '5') return tf('cron_desc_weekdays', { time })
    return tf('cron_desc_range', { from: dayName(Number(range[1])), to: dayName(Number(range[2])), time })
  }
  if (/^\d{1,2}$/.test(dom) && Number(dom) >= 1 && Number(dom) <= 31 && dow === '*') {
    return tf('cron_desc_monthly', { day: dom, time })
  }
  return ''
}
