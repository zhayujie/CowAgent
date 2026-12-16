import {fileFromEvent, fileFromSendResult, mergeFile, sameFile} from '../files/chatFile';
import type {StreamEvent} from '../protocol/events';
import type {ChatMessage, Step, ToolStep} from '../store/chatStore';
import {scheduleLinkOf} from './scheduleLink';
import {taskLinkOf} from './taskLink';

/** One reply followed live outside a chat session, read the way the chat store reads its turns. */
export interface LiveReply {
  message: ChatMessage;
  /** When the open thinking step began; it is always the last step. */
  thinkingSince: number | null;
}

let localId = 0;
const nextId = (prefix: string) => `${prefix}-live-${Date.now()}-${++localId}`;

/** Picks up where the stored copy stopped, or opens an empty reply. */
export function startLive(seed: ChatMessage | null, agentId?: string): LiveReply {
  const message: ChatMessage = seed
    ? {...seed, runState: undefined, streaming: true}
    : {
        id: nextId('a'),
        role: 'assistant',
        content: '',
        createdAt: Date.now() / 1000,
        streaming: true,
        speaker: agentId ? {id: agentId} : undefined,
      };
  return {message, thinkingSince: null};
}

const closeThinking = (live: LiveReply, now: number): LiveReply => {
  if (live.thinkingSince === null) {
    return live;
  }
  const seconds = Math.max(0.1, (now - live.thinkingSince) / 1000);
  const m = live.message;
  const steps = m.steps ?? [];
  const last = steps[steps.length - 1];
  return {
    thinkingSince: null,
    message: {
      ...m,
      thinkingSeconds: (m.thinkingSeconds ?? 0) + seconds,
      steps: last?.kind === 'thinking' ? [...steps.slice(0, -1), {...last, seconds}] : steps,
    },
  };
};

/** What was written before a tool call or a hand-off is narration, not the answer. */
const settleText = (m: ChatMessage): ChatMessage => {
  if (!m.content.trim()) {
    return {...m, content: ''};
  }
  return {...m, content: '', steps: [...(m.steps ?? []), {kind: 'text', id: nextId('txt'), text: m.content.trim()}]};
};

const patchTool = (m: ChatMessage, toolId: string | undefined, fn: (s: ToolStep) => ToolStep): ChatMessage =>
  !toolId || !m.steps?.some(s => s.kind === 'tool' && s.id === toolId)
    ? m
    : {...m, steps: m.steps.map(s => (s.kind === 'tool' && s.id === toolId ? fn(s) : s))};

export function applyLiveEvent(prev: LiveReply, event: StreamEvent, now = Date.now()): LiveReply {
  if (event.type === 'reasoning') {
    const m = prev.message;
    const steps = m.steps ?? [];
    const last = steps[steps.length - 1];
    if (prev.thinkingSince !== null && last?.kind === 'thinking') {
      return {...prev, message: {...m, steps: [...steps.slice(0, -1), {...last, text: last.text + (event.content ?? '')}]}};
    }
    const step: Step = {kind: 'thinking', id: nextId('think'), text: event.content ?? ''};
    return {thinkingSince: now, message: {...m, steps: [...steps, step]}};
  }

  const live = closeThinking(prev, now);
  const m = live.message;
  const next = (message: ChatMessage): LiveReply => ({...live, message});
  switch (event.type) {
    case 'delta':
      return next({...m, content: m.content + (event.content ?? '')});
    case 'tool_start': {
      const settled = settleText(m);
      const tool: ToolStep = {
        kind: 'tool',
        id: event.tool_call_id ?? nextId('tool'),
        name: event.tool ?? 'tool',
        args: event.arguments,
        status: 'running',
      };
      return next({...settled, steps: [...(settled.steps ?? []), tool]});
    }
    case 'tool_progress':
      return next(patchTool(m, event.tool_call_id, s => ({...s, progress: event.content || s.progress})));
    case 'tool_end':
      return next(
        patchTool(m, event.tool_call_id, s => ({
          ...s,
          status: event.status && event.status !== 'success' ? 'error' : 'success',
          seconds: event.execution_time,
          result: event.result || undefined,
          display: event.display || undefined,
          progress: undefined,
          keepOpen:
            !!event.display &&
            s.name !== 'agent_delegate' &&
            !scheduleLinkOf(s.name, event.display) &&
            !taskLinkOf(s.name, event.display),
          file: s.name === 'send' && event.status === 'success' ? fileFromSendResult(event.result) ?? undefined : undefined,
        })),
      );
    case 'subagent_step':
      return next(
        patchTool(m, event.card_id, s => {
          const subs = s.substeps ?? [];
          const id = event.step_id;
          if (!id) {
            return s;
          }
          if (event.phase === 'start') {
            return subs.some(x => x.id === id)
              ? s
              : {...s, substeps: [...subs, {id, name: event.tool ?? 'tool', args: event.arguments, status: 'running'}]};
          }
          return {
            ...s,
            substeps: subs.map(x =>
              x.id === id
                ? {
                    ...x,
                    status: event.status && event.status !== 'success' ? 'error' : 'success',
                    seconds: event.execution_time || undefined,
                    error: event.error || undefined,
                  }
                : x,
            ),
          };
        }),
      );
    case 'peer_start':
    case 'peer_end':
      return next(settleText(m));
    case 'image':
    case 'video':
    case 'file':
    case 'artifact': {
      const file = fileFromEvent(event);
      if (!file) {
        return live;
      }
      const media = file.kind === 'image' || file.kind === 'video';
      // A picture a `send` call delivered already shows under that call.
      if (media && m.steps?.some(s => s.kind === 'tool' && !!s.file && sameFile(s.file, file))) {
        return live;
      }
      const files = m.files ?? [];
      const at = files.findIndex(f => sameFile(f, file));
      return next({...m, files: at < 0 ? [...files, file] : files.map((f, i) => (i === at ? mergeFile(f, file) : f))});
    }
    case 'done':
      return next({
        ...m,
        content: m.cancelled ? m.content : event.content || m.content,
        usage: event.usage ?? m.usage,
        streaming: false,
      });
    case 'cancelled':
      return next({...m, cancelled: true});
    case 'error':
      return next({...m, streaming: false, error: event.message ?? event.content ?? m.error});
    default:
      return live;
  }
}

/** The stream ended without its `done`: nothing is left running on screen. */
export function settleLive(live: LiveReply): ChatMessage {
  const m = closeThinking(live, Date.now()).message;
  return {
    ...m,
    streaming: false,
    steps: m.steps?.map(s => (s.kind === 'tool' && s.status === 'running' ? {...s, status: 'stopped'} : s)),
  };
}
