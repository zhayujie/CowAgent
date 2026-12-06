import { useEffect } from 'react'
import apiClient from '../api/client'
import { useTaskStore } from '../store/taskStore'
import { notifyTaskEvent } from '../components/inbox/taskEventNotify'
import type { TaskSummary } from '../taskTypes'

// Watch the background-task summary (approvals waiting, unread results, lane
// counts) the way the web console's pollTaskSummary does, but as a long poll:
// with the last etag the backend holds the request until something changes.
const WAIT_SECONDS = 25
// A backend that answers without an etag cannot hold the request.
const PLAIN_POLL_MS = 10000
// While the window is hidden, ask without holding and less often.
const HIDDEN_POLL_MS = 30000
// Never start requests closer together than this, whatever the backend does.
const MIN_GAP_MS = 1000
// No background tasks on this backend: look again now and then.
const DISABLED_RETRY_MS = 5 * 60 * 1000
const BACKOFF_BASE_MS = 5000
const BACKOFF_MAX_MS = 60000

// Only one loop process-wide (StrictMode mounts effects twice in dev).
let loopActive = false

const signature = (s: TaskSummary): string =>
  s.etag ||
  `${s.pending_approvals}|${s.unread_results}|` +
    Object.keys(s.counts || {})
      .sort()
      .map((k) => `${k}:${s.counts[k as keyof typeof s.counts]}`)
      .join(',')

export function useTaskSummaryPoll(enabled: boolean): void {
  useEffect(() => {
    if (!enabled || loopActive) return
    loopActive = true
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null
    let inFlight = false
    // 0 asks for no events: nothing that happened before this client came up
    // is replayed as a notification.
    let since = 0
    let etag = ''
    let lastSig = ''
    let failures = 0

    const schedule = (ms: number) => {
      if (timer) clearTimeout(timer)
      timer = cancelled ? null : setTimeout(tick, ms)
    }

    async function tick() {
      timer = null
      if (cancelled || inFlight) return
      inFlight = true
      const started = Date.now()
      let next = PLAIN_POLL_MS
      try {
        const hold = !document.hidden && !!etag
        const data = await apiClient.getTaskSummary({ since, wait: hold ? WAIT_SECONDS : 0, etag })
        if (cancelled) return
        failures = 0
        const store = useTaskStore.getState()
        if (!data.enabled) {
          if (store.enabled) store.setEnabled(false)
          since = data.now || 0
          etag = lastSig = ''
          next = DISABLED_RETRY_MS
        } else {
          if (!store.enabled) store.setEnabled(true)
          const events = since ? data.events || [] : []
          events.forEach(notifyTaskEvent)
          const sig = signature(data)
          if (sig !== lastSig || events.length) {
            lastSig = sig
            store.applySummary({
              pending_approvals: data.pending_approvals,
              unread_results: data.unread_results,
              counts: data.counts,
              events,
            })
          }
          since = data.now || since
          etag = data.etag || ''
          if (document.hidden) next = HIDDEN_POLL_MS
          else next = etag ? Math.max(0, MIN_GAP_MS - (Date.now() - started)) : PLAIN_POLL_MS
        }
      } catch (e) {
        if (cancelled) return
        etag = ''
        if (e instanceof Error && /^HTTP 404\b/.test(e.message)) {
          // A backend without background tasks has no such route.
          useTaskStore.getState().setEnabled(false)
          since = 0
          lastSig = ''
          next = DISABLED_RETRY_MS
        } else {
          failures += 1
          next = Math.min(BACKOFF_MAX_MS, BACKOFF_BASE_MS * 2 ** (failures - 1))
        }
      } finally {
        inFlight = false
      }
      schedule(next)
    }

    // Coming back to the window asks at once instead of waiting out the
    // slower hidden interval.
    const onVisible = () => {
      if (document.hidden || inFlight || cancelled) return
      if (!useTaskStore.getState().enabled) return
      schedule(0)
    }
    document.addEventListener('visibilitychange', onVisible)

    tick()
    return () => {
      cancelled = true
      loopActive = false
      if (timer) clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [enabled])
}
