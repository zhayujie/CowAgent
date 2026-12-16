import {tr, trf} from '../i18n';
import type {MessageKey} from '../i18n/messages';
import type {BoardSource, BoardStatus, BoardTask, CalendarStatus} from '../protocol/resources';
import type {Palette} from '../theme/palette';
import {formatDuration, fullTime, shortTime, toDate} from './format';

const ACTIVE_STATUSES: BoardStatus[] = ['queued', 'running', 'stopping', 'waiting'];

export const isActive = (status: BoardStatus) => ACTIVE_STATUSES.includes(status);

/** Waiting on the user to carry on a reply they stopped, not on an approval. A server that does not
 * say is judged by the pending approvals given, and without them the task waits on an approval. */
export function isStopped(task: Pick<BoardTask, 'status' | 'awaiting_approval'>, pendingApprovals?: number): boolean {
  if (task.status !== 'waiting') {
    return false;
  }
  if (typeof task.awaiting_approval === 'boolean') {
    return !task.awaiting_approval;
  }
  return pendingApprovals === 0;
}

/** `tr` of a key built from a server value, or the value itself when the app has no copy for it. */
function known(key: string, fallback: string): string {
  const text = tr(key as MessageKey);
  return text === key ? fallback : text;
}

export const statusLabel = (status: string) => known(`board_status_${status}`, status);

export const sourceLabel = (source: BoardSource | string) => known(`board_source_${source}`, source);

export const calStatusLabel = (status: string) => known(`cal_status_${status}`, status);

export const viaLabel = (via: string | null | undefined) => (via ? known(`approval_via_${via}`, via) : '');

/** The one place a status gets color: small dots and icons, never fills. */
export function statusColor(t: Palette, status: BoardStatus | CalendarStatus | (string & {})): string {
  switch (status) {
    case 'running':
    case 'stopping':
      return t.run;
    case 'waiting':
      return t.warn;
    case 'done':
      return t.accent;
    case 'failed':
      return t.danger;
    default:
      return t.t4;
  }
}

export interface SlotTone {
  /** The pill behind the status. */
  bg: string;
  /** The edge of a card and the dot. */
  bar: string;
  /** The status in words. */
  ink: string;
}

/** The console calendar's status colours, for what a schedule did: the week view and run history. */
export function slotTone(t: Palette, status: CalendarStatus | (string & {})): SlotTone {
  const d = t.isDark;
  switch (status) {
    case 'scheduled':
      return {bg: d ? 'rgba(51,112,255,0.16)' : 'rgba(51,112,255,0.08)', bar: '#3370FF', ink: d ? '#7EA6FF' : '#245BDB'};
    case 'running':
    case 'stopping':
      return {bg: d ? 'rgba(51,112,255,0.24)' : 'rgba(51,112,255,0.16)', bar: '#3370FF', ink: d ? '#7EA6FF' : '#245BDB'};
    case 'waiting':
      return {bg: d ? 'rgba(245,158,11,0.18)' : 'rgba(245,158,11,0.12)', bar: '#F59E0B', ink: d ? '#F5B544' : '#B26A00'};
    case 'done':
      return {bg: d ? 'rgba(34,160,107,0.18)' : 'rgba(34,160,107,0.10)', bar: '#22A06B', ink: d ? '#4CC38A' : '#1F845A'};
    case 'failed':
      return {bg: d ? 'rgba(245,74,69,0.16)' : 'rgba(245,74,69,0.10)', bar: '#F54A45', ink: d ? '#F98E8B' : '#D83931'};
    case 'missed':
      return {
        bg: d ? 'rgba(245,74,69,0.10)' : 'rgba(245,74,69,0.06)',
        bar: d ? 'rgba(245,74,69,0.55)' : '#F7A09D',
        ink: d ? '#F98E8B' : '#D83931',
      };
    default:
      return {bg: t.bg2, bar: t.line2, ink: t.t3};
  }
}

export const taskTitle = (task: Pick<BoardTask, 'id' | 'title' | 'prompt'>) =>
  task.title?.trim() || task.prompt?.trim().split('\n')[0] || trf('board_detail_fallback', {id: task.id});

/** Minutes and hours for the last day, then the list stamp. */
export function relTime(seconds: number | null | undefined, now = Date.now()): string {
  const d = toDate(seconds ?? null);
  if (!d) {
    return '';
  }
  const diff = Math.max(0, (now - d.getTime()) / 1000);
  if (diff < 60) {
    return tr('board_time_now');
  }
  if (diff < 3600) {
    return trf('board_time_min', {n: Math.floor(diff / 60)});
  }
  if (diff < 86400) {
    return trf('board_time_hour', {n: Math.floor(diff / 3600)});
  }
  return shortTime(d.getTime());
}

export const stamp = (seconds: number | null | undefined) => fullTime(seconds ?? null);

export function taskDuration(task: Pick<BoardTask, 'started_at' | 'finished_at' | 'status'>, now = Date.now()) {
  if (!task.started_at) {
    return '';
  }
  const end = task.finished_at || (isActive(task.status) ? now / 1000 : 0);
  return end > task.started_at ? formatDuration((end - task.started_at) * 1000) : '';
}

/** "已通过 #3" / "Approved #3", with the "审批" of earlier versions; the approval entry already says it. */
const DECISION_LINE = /^(?:(?:\u5df2\u901a\u8fc7|\u5df2\u9a73\u56de)(?:\u5ba1\u6279)? ?|(?:Approved|Rejected) )#\d+/;

/** What the user wrote, without the paragraphs that only record a decision. */
export const userText = (text: string | null | undefined) =>
  String(text || '')
    .split(/\n{2,}/)
    .filter(p => !DECISION_LINE.test(p.trim()))
    .join('\n\n')
    .trim();

/** Local midnights from `start` on, `count` of them, in epoch seconds. */
export function dayBounds(start: Date, count: number): number[] {
  return Array.from({length: count}, (_, i) =>
    Math.floor(new Date(start.getFullYear(), start.getMonth(), start.getDate() + i).getTime() / 1000),
  );
}

/** Monday of the week `offset` weeks from this one. */
export function weekStart(offset: number, now = new Date()): Date {
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7) + 7 * offset);
  return d;
}
