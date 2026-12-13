import type { MessageStep } from '../types'

// The link the scheduler tool's display carries (schedule_display in
// agent/tools/scheduler/scheduler_tool.py).
const SCHEDULE_LINK = /\[([^\]]*)\]\(#schedule-([A-Za-z0-9]+)\)/

export interface ScheduleLink {
  id: string
  name: string
  /** The task sent the message, rather than being created or changed by it. */
  sent?: boolean
}

/** The task a scheduler step created or changed, when it shows as a card. */
export function scheduleLinkOf(step: MessageStep): ScheduleLink | null {
  if (step.type !== 'tool' || step.name !== 'scheduler' || step.is_error) return null
  const m = SCHEDULE_LINK.exec(step.display || '')
  return m ? { id: m[2], name: m[1] } : null
}

/** One card per task: the ones a reply's steps created or changed, then the one that sent it. */
export function scheduleLinksOf(steps?: MessageStep[], sentBy?: string): ScheduleLink[] {
  const seen = new Set<string>()
  const links: ScheduleLink[] = []
  for (const link of [...(steps || []).map(scheduleLinkOf), sentBy ? { id: sentBy, name: '', sent: true } : null]) {
    if (link && !seen.has(link.id)) {
      seen.add(link.id)
      links.push(link)
    }
  }
  return links
}
