import type { MessageStep } from '../types'

// What the task tool shows for a task it started (created_display in
// agent/tools/task/task.py).
const TASK_CREATED = /^(?:已转到后台执行：|Running in the background: )\[#(\d+) ?([^\]]*)\]\(#task-\1\)\s*$/

export interface TaskLink {
  id: number
  name: string
}

/** The background task a `task` step started, when it shows as a card. */
export function taskLinkOf(step: MessageStep): TaskLink | null {
  if (step.type !== 'tool' || step.name !== 'task' || step.is_error) return null
  const m = TASK_CREATED.exec(step.display || '')
  return m ? { id: Number(m[1]), name: m[2] } : null
}

/** One card per task a reply's steps started. */
export function taskLinksOf(steps?: MessageStep[]): TaskLink[] {
  const seen = new Set<number>()
  const links: TaskLink[] = []
  for (const link of (steps || []).map(taskLinkOf)) {
    if (link && !seen.has(link.id)) {
      seen.add(link.id)
      links.push(link)
    }
  }
  return links
}
