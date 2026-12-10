import type {StreamEvent} from '../src/protocol/events';
import type {ChatMessage} from '../src/store/chatStore';
import {applyLiveEvent, settleLive, startLive} from '../src/utils/liveReply';

const run = (events: StreamEvent[], seed: ChatMessage | null = null) =>
  events.reduce((live, e, i) => applyLiveEvent(live, e, 1000 * (i + 1)), startLive(seed, 'agent-1'));

describe('liveReply', () => {
  it('streams text into a fresh reply for the task agent', () => {
    const live = run([
      {type: 'delta', content: 'Hel'},
      {type: 'delta', content: 'lo'},
    ]);
    expect(live.message.content).toBe('Hello');
    expect(live.message.streaming).toBe(true);
    expect(live.message.speaker).toEqual({id: 'agent-1'});
  });

  it('continues the stored copy in place', () => {
    const seed: ChatMessage = {id: 'h-3-10', role: 'assistant', content: 'Part', runState: 'running'};
    const live = run([{type: 'delta', content: ' two'}], seed);
    expect(live.message.id).toBe('h-3-10');
    expect(live.message.content).toBe('Part two');
    expect(live.message.runState).toBeUndefined();
  });

  it('closes thinking when the answer starts and times it', () => {
    const live = run([
      {type: 'reasoning', content: 'hmm'},
      {type: 'reasoning', content: '...'},
      {type: 'delta', content: 'ok'},
    ]);
    const [step] = live.message.steps ?? [];
    expect(step).toMatchObject({kind: 'thinking', text: 'hmm...', seconds: 2});
    expect(live.thinkingSince).toBeNull();
  });

  it('turns narration before a tool into a step and settles the tool', () => {
    const live = run([
      {type: 'delta', content: 'Let me check'},
      {type: 'tool_start', tool: 'read', tool_call_id: 't1'},
      {type: 'tool_end', tool: 'read', tool_call_id: 't1', status: 'success', result: 'x'},
      {type: 'done', content: 'Done'},
    ]);
    expect(live.message.steps?.map(s => s.kind)).toEqual(['text', 'tool']);
    expect(live.message.steps?.[1]).toMatchObject({status: 'success', result: 'x'});
    expect(live.message.content).toBe('Done');
    expect(live.message.streaming).toBe(false);
  });

  it('stops tools left running when the stream drops', () => {
    const live = run([{type: 'tool_start', tool: 'bash', tool_call_id: 't1'}]);
    const settled = settleLive(live);
    expect(settled.streaming).toBe(false);
    expect(settled.steps?.[0]).toMatchObject({status: 'stopped'});
  });
});
