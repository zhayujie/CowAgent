import type {Step} from '../store/chatStore';

// What the task tool shows for a task it started (created_display in
// agent/tools/task/task.py).
const TASK_CREATED = /^(?:已转到后台执行：|Running in the background: )\[#(\d+) ?([^\]]*)\]\(#task-\1\)\s*$/;

export interface TaskLink {
  id: number;
  name: string;
}

/** The background task a `task` call started, when it shows as a card under the reply. */
export function taskLinkOf(tool: string | undefined, display: string | undefined): TaskLink | null {
  if (tool !== 'task') {
    return null;
  }
  const m = TASK_CREATED.exec(display ?? '');
  return m ? {id: Number(m[1]), name: m[2]} : null;
}

/** One card per task a reply's steps started. */
export function taskLinksOf(steps: Step[] | undefined): TaskLink[] {
  const seen = new Set<number>();
  return (steps ?? [])
    .map(s => (s.kind === 'tool' && s.status !== 'error' ? taskLinkOf(s.name, s.display) : null))
    .filter((link): link is TaskLink => {
      if (!link || seen.has(link.id)) {
        return false;
      }
      seen.add(link.id);
      return true;
    });
}
