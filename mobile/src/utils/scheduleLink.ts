import type {Step} from '../store/chatStore';

// The link the scheduler tool's display carries (schedule_display in
// agent/tools/scheduler/scheduler_tool.py).
const SCHEDULE_LINK = /\[([^\]]*)\]\(#schedule-([A-Za-z0-9]+)\)/;

export interface ScheduleLink {
  id: string;
  name: string;
  /** The task sent the message, rather than being created or changed by it. */
  sent?: boolean;
}

/** The task a scheduler call created or changed, when it shows as a card under the reply. */
export function scheduleLinkOf(tool: string | undefined, display: string | undefined): ScheduleLink | null {
  if (tool !== 'scheduler') {
    return null;
  }
  const m = SCHEDULE_LINK.exec(display ?? '');
  return m ? {id: m[2], name: m[1]} : null;
}

/** One card per task: the ones a reply's steps created or changed, then the one that sent it. */
export function scheduleLinksOf(steps: Step[] | undefined, sentBy?: string): ScheduleLink[] {
  const found = (steps ?? []).map(s => (s.kind === 'tool' && s.status !== 'error' ? scheduleLinkOf(s.name, s.display) : null));
  const seen = new Set<string>();
  return [...found, sentBy ? {id: sentBy, name: '', sent: true} : null].filter((link): link is ScheduleLink => {
    if (!link || seen.has(link.id)) {
      return false;
    }
    seen.add(link.id);
    return true;
  });
}
