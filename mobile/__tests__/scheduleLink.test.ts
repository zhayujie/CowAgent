import type {StreamEvent} from '../src/protocol/events';
import {fromHistoryMessage, type Step} from '../src/store/chatStore';
import {applyLiveEvent, startLive} from '../src/utils/liveReply';
import {scheduleLinkOf, scheduleLinksOf} from '../src/utils/scheduleLink';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));

const tool = (display: string, extra: Partial<Step> = {}): Step =>
  ({kind: 'tool', id: display, name: 'scheduler', status: 'success', display, ...extra}) as Step;

describe('scheduleLink', () => {
  it('reads the task a scheduler call created or changed', () => {
    expect(scheduleLinkOf('scheduler', '已创建定时任务：[每日简报](#schedule-a1B2)')).toEqual({id: 'a1B2', name: '每日简报'});
    expect(scheduleLinkOf('scheduler', 'Scheduled task updated: [Brief](#schedule-x9)')).toEqual({id: 'x9', name: 'Brief'});
    expect(scheduleLinkOf('scheduler', 'plain')).toBeNull();
    expect(scheduleLinkOf('bash', '[x](#schedule-a1)')).toBeNull();
  });

  it('gives one card per task, the sending task last, and none for a failed call', () => {
    const steps = [tool('[A](#schedule-a1)'), tool('[A2](#schedule-a1)'), tool('[E](#schedule-e5)', {status: 'error'}), tool('[B](#schedule-b2)')];
    expect(scheduleLinksOf(steps, 'c3').map(l => l.id)).toEqual(['a1', 'b2', 'c3']);
    expect(scheduleLinksOf(steps, 'b2').map(l => l.id)).toEqual(['a1', 'b2']);
    expect(scheduleLinksOf(undefined, 'c3')).toEqual([{id: 'c3', name: '', sent: true}]);
    expect(scheduleLinksOf(steps, 'c3')[0].sent).toBeUndefined();
  });

  it('keeps a live scheduler step shut, since the card shows it', () => {
    const events: StreamEvent[] = [
      {type: 'tool_start', tool: 'scheduler', tool_call_id: 't1'},
      {type: 'tool_end', tool: 'scheduler', tool_call_id: 't1', status: 'success', result: 'ok', display: '[A](#schedule-a1)'},
    ];
    const live = events.reduce((l, e) => applyLiveEvent(l, e), startLive(null));
    expect(live.message.steps?.[0]).toMatchObject({display: '[A](#schedule-a1)', keepOpen: false});
  });

  it('carries the sending task from history', () => {
    const [reply] = fromHistoryMessage({role: 'assistant', content: 'Morning brief', created_at: 1, schedule_task_id: 'c3'}, 0);
    expect(reply.scheduleTaskId).toBe('c3');
  });
});
