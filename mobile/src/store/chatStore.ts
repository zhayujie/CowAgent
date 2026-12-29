import {create} from 'zustand';
import {cancelRequest, deleteMessages, getHistory, sendMessage, serverFileUrl} from '../api/cowApi';
import {STREAM_FLUSH_INTERVAL_MS} from '../config/defaults';
import {
  type ChatFile,
  fileFromEvent,
  fileFromPayload,
  fileFromSendResult,
  mergeFile,
  sameFile,
} from '../files/chatFile';
import {tr} from '../i18n';
import type {
  HistoryMessage,
  Role,
  RunState,
  StreamEvent,
  Usage,
} from '../protocol/events';
import {subscribeChat} from '../realtime/chatStream';
import {scheduleLinkOf} from '../utils/scheduleLink';
import {taskLinkOf} from '../utils/taskLink';
import {agentParam, useAgentStore} from './agentStore';
import {resetOnSignOut} from './reset';
import {onServerEnvelope} from './serverStore';

/** `stopped`: the reply ended before the tool reported back. */
export type ToolStatus = 'running' | 'success' | 'error' | 'stopped';

/** A tool call a sub agent made inside the card of the call that spawned it. */
export interface SubStep {
  id: string;
  name: string;
  args?: Record<string, unknown>;
  status: ToolStatus;
  seconds?: number;
  error?: string;
}

export interface ToolStep {
  kind: 'tool';
  id: string;
  name: string;
  args?: Record<string, unknown>;
  status: ToolStatus;
  seconds?: number;
  /** What the model got back. The live stream cuts it at 2000 characters. */
  result?: string;
  /** The outcome written for a person, shown in place of `result`. */
  display?: string;
  /** Output so far while the tool is still running. */
  progress?: string;
  /** The teammate an `agent_delegate` call handed the work to. */
  handoff?: string;
  substeps?: SubStep[];
  /** Stays unfolded once it settles, as it was while streaming. */
  keepOpen?: boolean;
  /** What a `send` call delivered; pictures show right under the call. */
  file?: ChatFile;
}

export type Step =
  | {kind: 'text'; id: string; text: string}
  | {kind: 'thinking'; id: string; text: string; seconds?: number}
  | ToolStep;

export interface Speaker {
  id: string;
  name?: string;
}

export type AttachmentKind = 'image' | 'video' | 'directory' | 'file' | 'workspace_ref';

/** A file the user sent along with a message. */
export interface MessageAttachment {
  name: string;
  path: string;
  kind: AttachmentKind;
  /** What to show for an image: the local pick while sending, the server copy in history. */
  previewUri?: string;
}

export interface ChatMessage {
  id: string;
  role: Role;
  content: string;
  /** Unix seconds. */
  createdAt?: number;
  attachments?: MessageAttachment[];
  /** A voice message still being turned into text; it has no content yet. */
  transcribing?: boolean;
  /** Total across the turn's thinking steps, measured live only. */
  thinkingSeconds?: number;
  /** The Agent that answered; pushes and older replies don't say. */
  speaker?: Speaker;
  /** A teammate answering inside another Agent's turn. */
  peer?: boolean;
  /** Where a replayed hand-off's own steps are stored, until they are filled in. */
  delegate?: {sessionId: string; agentId: string};
  steps?: Step[];
  /** Files the reply wrote or sent, shown below its answer. */
  files?: ChatFile[];
  usage?: Usage;
  streaming?: boolean;
  cancelled?: boolean;
  /** A replayed reply that never reached its answer. */
  runState?: RunState;
  error?: string;
  /** A user message: its seq in the stored conversation, once the turn is saved. */
  seq?: number;
  /** A reply: the seq of the user message it answered, which retry and edit address. */
  userSeq?: number;
  /** The scheduled task that sent this message, shown as its card. */
  scheduleTaskId?: string;
  /** A reply: its own seq in the stored conversation, where speech made for it is kept. */
  botSeq?: number;
  /** The server-relative URL of its audio: a reply read aloud, or the recording a user message came from. */
  audioUrl?: string;
  /** The server may still be making speech for this reply: its stream stays open after the answer. */
  voicing?: boolean;
}

interface ActiveRequest {
  requestId: string | null;
  unsubscribe: (() => void) | null;
  /** Ends the turn on screen at once; the server stops it on its own time. */
  stop?: () => void;
}

/** One request's bubbles. A teammate taking the floor opens a bubble of its own. */
interface Turn {
  sessionId: string;
  ids: string[];
  /** The bubble events are written into. */
  current: string;
  /** Who holds the floor, innermost last; the first is the Agent addressed. */
  floor: Speaker[];
  /** The user bubble this request answers. */
  userId?: string;
  /** The stored seq of that question, which retry and edit address. */
  userSeq?: number;
}

const toolDone = new Set<(tool: string) => void>();

/** Told the name of each tool that finishes well in a reply, for what follows from it outside the chat. */
export function onToolDone(fn: (tool: string) => void): () => void {
  toolDone.add(fn);
  return () => toolDone.delete(fn);
}

/** How a reply left the screen: answered, stopped, or broken off by an error. */
export type TurnOutcome = 'done' | 'stopped' | 'failed';

const turnEnded = new Set<(sessionId: string, outcome: TurnOutcome) => void>();

/** Told once each time a session's reply ends and its slot is free again. */
export function onTurnEnd(fn: (sessionId: string, outcome: TurnOutcome) => void): () => void {
  turnEnded.add(fn);
  return () => turnEnded.delete(fn);
}

const replyVoiced = new Set<(sessionId: string, messageId: string, audioUrl: string) => void>();

/**
 * Told once a reply's stream is over after a whole answer the server's voice
 * reply mode made speech for.
 */
export function onReplyVoiced(fn: (sessionId: string, messageId: string, audioUrl: string) => void): () => void {
  replyVoiced.add(fn);
  return () => replyVoiced.delete(fn);
}

/** What retry and edit could do with a message, for the caller's toast. */
export type MessageActionResult = 'ok' | 'busy' | 'unavailable';

interface ChatState {
  currentSessionId: string | null;
  messages: Record<string, ChatMessage[]>;
  loading: Record<string, boolean>;
  /** Replies streaming right now, by session; at most `MAX_REPLYING` of them. */
  active: Record<string, ActiveRequest>;
  setCurrentSession: (sessionId: string) => void;
  loadHistory: (sessionId: string, agentId?: string | null) => Promise<void>;
  send: (
    sessionId: string,
    text: string,
    agentId?: string | null,
    opts?: {attachments?: MessageAttachment[]; voice?: boolean; voiceUrl?: string; replaceId?: string},
  ) => Promise<void>;
  /** Holds the place of a voice message until its text is known; returns the bubble's id. */
  addTranscribing: (sessionId: string) => string;
  removeMessage: (sessionId: string, id: string) => void;
  /** Keeps the audio a reply was read aloud with, so it plays again without new speech. */
  setAudio: (sessionId: string, id: string, audioUrl: string) => void;
  cancel: (sessionId: string) => Promise<void>;
  /** Drops the turn behind a reply and everything after it, then asks the question again. */
  retry: (sessionId: string, replyId: string, agentId?: string | null) => Promise<MessageActionResult>;
  /** Drops this message and everything after it, handing it back for the composer. */
  editMessage: (
    sessionId: string,
    messageId: string,
    agentId?: string | null,
  ) => Promise<{result: MessageActionResult; text?: string; attachments?: MessageAttachment[]}>;
}

/**
 * Each streaming reply holds one HTTP connection open for its whole run, and
 * the platform allows only a few per host (4 on iOS, 5 on Android). Beyond two,
 * history and list requests would queue behind the streams.
 */
export const MAX_REPLYING = 2;

const without = <T>(map: Record<string, T>, key: string): Record<string, T> => {
  const next = {...map};
  delete next[key];
  return next;
};

let localId = 0;
const nextId = (prefix: string) => `${prefix}-${Date.now()}-${++localId}`;

const CANCEL_MARKER = /^\s*_\(Cancelled(?: by user)?\)_\s*$/;

// Labels the server writes when it folds attachments into the prompt, in every UI language.
const MARKER_KINDS: Record<string, AttachmentKind> = {
  工作空间文件: 'workspace_ref',
  工作空间檔案: 'workspace_ref',
  'Workspace file': 'workspace_ref',
  工作空间目录: 'workspace_ref',
  工作空间目錄: 'workspace_ref',
  'Workspace directory': 'workspace_ref',
  图片: 'image',
  圖片: 'image',
  Image: 'image',
  视频: 'video',
  影片: 'video',
  Video: 'video',
  目录: 'directory',
  目錄: 'directory',
  Directory: 'directory',
  文件: 'file',
  檔案: 'file',
  File: 'file',
};
const MARKER_LINE = /^\[([^\]:]+):\s*(.+)\]$/;

/** History only keeps the prompt text, so attachments come back from its trailing `[label: path]` lines. */
export function splitAttachments(content: string): {text: string; attachments?: MessageAttachment[]} {
  const lines = content.split('\n');
  const found: MessageAttachment[] = [];
  while (lines.length) {
    const line = lines[lines.length - 1].trim();
    if (!line) {
      lines.pop();
      continue;
    }
    const match = MARKER_LINE.exec(line);
    const kind = match && MARKER_KINDS[match[1].trim()];
    if (!match || !kind) {
      break;
    }
    const path = match[2].trim();
    found.unshift({
      kind,
      path,
      name: path.split(/[\\/]/).filter(Boolean).pop() || path,
      previewUri: kind === 'image' ? serverFileUrl(path) : undefined,
    });
    lines.pop();
  }
  return found.length
    ? {text: lines.join('\n').trimEnd(), attachments: found}
    : {text: content};
}

const DELEGATE_TOOL = 'agent_delegate';
const SEND_TOOL = 'send';

/** The teammate reply an `agent_delegate` result carries, if it got one. */
function handoffOf(
  result: string | undefined,
): {speaker: Speaker; content: string; sessionId?: string} | null {
  if (!result) {
    return null;
  }
  try {
    const p = JSON.parse(result) as {
      content?: unknown;
      agent_id?: unknown;
      agent_name?: unknown;
      session_id?: unknown;
    };
    if (!p || typeof p.content !== 'string' || !p.content.trim()) {
      return null;
    }
    const id = typeof p.agent_id === 'string' ? p.agent_id : '';
    const name = typeof p.agent_name === 'string' && p.agent_name ? p.agent_name : undefined;
    // Only a teammate in this process has a session here; a remote one doesn't.
    const sessionId = typeof p.session_id === 'string' && p.session_id ? p.session_id : undefined;
    return {speaker: {id, name}, content: p.content, sessionId};
  } catch {
    return null;
  }
}

/**
 * One stored assistant turn as the bubbles it streamed as. A hand-off is stored
 * inside the delegating Agent's turn, but live it read as the teammate answering
 * in a bubble of its own; replay it the same way.
 */
export function fromHistoryMessage(m: HistoryMessage, index: number): ChatMessage[] {
  const id = `h-${m._seq ?? index}-${m.created_at}`;
  if (m.role === 'user') {
    const {text, attachments} = splitAttachments(m.content ?? '');
    return [{id, role: 'user', content: text, attachments, audioUrl: m.extras?.voice?.url || undefined}];
  }
  const raw = m.steps ?? [];
  const runState = m.run_state;
  let lastContent = -1;
  // A reply without its answer has no final text: every text it wrote stays a step.
  raw.forEach((s, i) => {
    if (s.type === 'content' && !runState) {
      lastContent = i;
    }
  });
  const speaker = m.extras?.agent_id ? {id: m.extras.agent_id} : undefined;
  const bubbles: ChatMessage[] = [];
  let steps: Step[] = [];
  if (m.reasoning?.trim() && !raw.some(s => s.type === 'thinking')) {
    steps.push({kind: 'thinking', id: `${id}-r`, text: m.reasoning.trim()});
  }
  raw.forEach((s, i) => {
    const sid = `${id}-s${i}`;
    if (s.type === 'thinking') {
      if (s.content.trim()) {
        steps.push({kind: 'thinking', id: sid, text: s.content.trim()});
      }
    } else if (s.type === 'content') {
      if (i !== lastContent && s.content.trim() && !CANCEL_MARKER.test(s.content)) {
        steps.push({kind: 'text', id: sid, text: s.content.trim()});
      }
    } else if (s.type === 'tool') {
      const handoff = s.name === DELEGATE_TOOL && !s.is_error ? handoffOf(s.result) : null;
      steps.push({
        kind: 'tool',
        id: s.id ?? sid,
        name: s.name ?? 'tool',
        args: s.arguments,
        status: s.is_error ? 'error' : 'success',
        result: s.result || undefined,
        display: s.display || undefined,
        handoff: handoff ? handoff.speaker.name || handoff.speaker.id : undefined,
        file: s.name === SEND_TOOL && !s.is_error ? fileFromSendResult(s.result) ?? undefined : undefined,
      });
      if (handoff) {
        bubbles.push({id: `${id}-b${i}`, role: 'assistant', content: '', steps, speaker});
        bubbles.push({
          id: `${id}-p${i}`,
          role: 'assistant',
          content: handoff.content,
          speaker: handoff.speaker,
          peer: true,
          delegate:
            handoff.sessionId && handoff.speaker.id
              ? {sessionId: handoff.sessionId, agentId: handoff.speaker.id}
              : undefined,
        });
        steps = [];
      }
    }
  });
  const cancelled = CANCEL_MARKER.test(m.content);
  const answer = m.content || (lastContent >= 0 ? (raw[lastContent] as {content: string}).content : '');
  const content = cancelled || runState ? '' : answer;
  const files = (m.artifacts ?? []).map(fileFromPayload).filter((f): f is ChatFile => !!f);
  if (!bubbles.length || steps.length || content.trim() || files.length || cancelled || runState) {
    bubbles.push({
      id,
      role: 'assistant',
      content,
      steps: steps.length ? steps : undefined,
      files: files.length ? files : undefined,
      usage: m.usage,
      cancelled,
      runState,
      speaker,
      scheduleTaskId: m.schedule_task_id || undefined,
      botSeq: m._seq,
      audioUrl: m.extras?.audio?.url || undefined,
    });
  }
  return bubbles;
}

/**
 * The server returns a page in conversation order. Not every turn has a `_seq`
 * (a run cut off before storing anything has none), so it can't be re-sorted.
 */
function fromHistory(items: HistoryMessage[]): ChatMessage[] {
  let userSeq: number | undefined;
  return items.flatMap((m, i): ChatMessage[] => {
    const bubbles = fromHistoryMessage(m, i).map(msg => ({...msg, createdAt: m.created_at}));
    if (m.role === 'user') {
      userSeq = m._seq;
      return bubbles.map(b => ({...b, seq: m._seq}));
    }
    // One question owns at most one assistant turn, even if it splits into bubbles.
    const parentSeq = m.standalone || m.schedule_task_id ? undefined : userSeq;
    userSeq = undefined;
    return bubbles.map(b => ({...b, userSeq: parentSeq}));
  });
}

const MAX_DELEGATE_DEPTH = 3;
const MAX_DELEGATE_PAGES = 5;

/** A reply's opening, compared loosely: a hand-off with files appends their links. */
const answerKey = (text: string) => text.replace(/\s+/g, ' ').trim().slice(0, 200);
const sameAnswer = (a: string, b: string) => !!a && !!b && (a.startsWith(b) || b.startsWith(a));

/**
 * The delegating Agent's history keeps only a hand-off's answer; what the
 * teammate did to get there is stored as a turn of its own delegated session.
 * Replay that turn in place of the bare answer, as it streamed live.
 */
async function expandDelegations(messages: ChatMessage[], depth = 0): Promise<ChatMessage[]> {
  const wanted = messages.filter(m => m.delegate);
  if (!wanted.length) {
    return messages;
  }
  const groups = new Map<string, {sessionId: string; agentId: string; peers: ChatMessage[]}>();
  for (const m of wanted) {
    const {sessionId, agentId} = m.delegate!;
    const key = `${agentId}\n${sessionId}`;
    const group = groups.get(key) ?? {sessionId, agentId, peers: []};
    group.peers.push(m);
    groups.set(key, group);
  }

  const replays = new Map<string, ChatMessage[]>();
  if (depth < MAX_DELEGATE_DEPTH) {
    await Promise.all(
      [...groups.values()].map(async ({sessionId, agentId, peers}) => {
        const left = new Map(peers.map(p => [p.id, answerKey(p.content)]));
        try {
          for (let page = 1; page <= MAX_DELEGATE_PAGES && left.size; page++) {
            const res = await getHistory(sessionId, agentParam(agentId), page);
            res.messages.forEach((h, i) => {
              const key = h.role === 'assistant' ? answerKey(h.content ?? '') : '';
              const match = [...left].find(([, want]) => sameAnswer(key, want));
              if (match) {
                left.delete(match[0]);
                replays.set(match[0], fromHistoryMessage(h, i));
              }
            });
            if (!res.has_more) {
              break;
            }
          }
        } catch {
          // The bare answer stays; the steps are a bonus.
        }
      }),
    );
  }

  const next = messages.flatMap(m => {
    if (!m.delegate) {
      return [m];
    }
    const replay = replays.get(m.id);
    if (!replay?.length) {
      return [{...m, delegate: undefined}];
    }
    const bubbles = replay.map((r, i): ChatMessage => ({
      ...r,
      id: `${m.id}-d${i}`,
      createdAt: m.createdAt,
      peer: true,
      speaker: r.speaker && r.speaker.id !== m.speaker?.id ? r.speaker : m.speaker,
      // Seqs of the teammate's own session, which mean nothing in this one.
      botSeq: undefined,
      audioUrl: undefined,
    }));
    const tail = bubbles[bubbles.length - 1];
    if (replay[replay.length - 1].peer) {
      bubbles.push({...m, id: `${m.id}-d${bubbles.length}`, delegate: undefined});
    } else {
      // What the delegating Agent was handed, files included; being an answer, the turn did finish.
      bubbles[bubbles.length - 1] = {
        ...tail,
        content: m.content,
        runState: undefined,
        botSeq: m.botSeq,
        audioUrl: m.audioUrl,
      };
    }
    return bubbles;
  });
  return expandDelegations(next, depth + 1);
}

const nowSeconds = () => Date.now() / 1000;

// A failed model call carries the provider's own reply; shown under the message, cut short.
const ERROR_DETAIL_CHARS = 300;
function withErrorDetail(content: string, detail?: string): string {
  if (!detail) {
    return content;
  }
  const cut = detail.length > ERROR_DETAIL_CHARS ? `${detail.slice(0, ERROR_DETAIL_CHARS)}…` : detail;
  return `${content}\n\n${tr('chat_error_detail')}\n\`\`\`\n${cut}\n\`\`\``;
}

const isBlank = (m: ChatMessage) =>
  !m.content.trim() && !m.steps?.length && !m.files?.length && !m.error && !m.cancelled;

/** Pending text per message, flushed to the store on a short interval. */
const pending = new Map<string, {sessionId: string; content: string; reasoning: string}>();
/** The thinking step each message is writing, and when that thinking began. */
const thinking = new Map<string, {stepId: string | null; startedAt: number}>();
let flushTimer: ReturnType<typeof setTimeout> | null = null;
/** Moves on whenever a turn starts or ends in a session; a history page fetched across that is stale. */
const turnEpoch = new Map<string, number>();
/** Requests the user stopped, never picked up again from history while the server winds them down. */
const stoppedRequests = new Set<string>();
/** How long a reply's stream must stay open after its answer before it shows speech on the way. */
const VOICING_DELAY_MS = 400;
/** The longest a reply shows speech on the way, past any server's speech timeout. */
const VOICING_MAX_MS = 120_000;

export const useChatStore = create<ChatState>((set, get) => {
  const patch = (
    sessionId: string,
    messageId: string,
    fn: (m: ChatMessage) => ChatMessage,
  ) =>
    set(state => ({
      messages: {
        ...state.messages,
        [sessionId]: (state.messages[sessionId] ?? []).map(m =>
          m.id === messageId ? fn(m) : m,
        ),
      },
    }));

  const flush = () => {
    if (flushTimer) {
      clearTimeout(flushTimer);
      flushTimer = null;
    }
    const {active} = get();
    pending.forEach((buf, messageId) => {
      // Signed out meanwhile: the session belongs to another server now.
      if (!active[buf.sessionId]) {
        return;
      }
      const open = thinking.get(messageId);
      patch(buf.sessionId, messageId, m => {
        let steps = m.steps ?? [];
        if (buf.reasoning) {
          const last = steps[steps.length - 1];
          if (open?.stepId && last?.kind === 'thinking' && last.id === open.stepId) {
            steps = [...steps.slice(0, -1), {...last, text: last.text + buf.reasoning}];
          } else {
            const step: Step = {kind: 'thinking', id: nextId('think'), text: buf.reasoning};
            if (open) {
              open.stepId = step.id;
            }
            steps = [...steps, step];
          }
        }
        return {...m, content: m.content + buf.content, steps: steps.length ? steps : undefined};
      });
    });
    pending.clear();
  };

  const buffer = (sessionId: string, messageId: string, field: 'content' | 'reasoning', text: string) => {
    const buf = pending.get(messageId) ?? {sessionId, content: '', reasoning: ''};
    buf[field] += text;
    pending.set(messageId, buf);
    if (!flushTimer) {
      flushTimer = setTimeout(flush, STREAM_FLUSH_INTERVAL_MS);
    }
  };

  /** Close the thinking step once the model moves on to answering or acting. */
  const stopThinking = (sessionId: string, messageId: string) => {
    const open = thinking.get(messageId);
    if (!open) {
      return;
    }
    flush();
    thinking.delete(messageId);
    const seconds = Math.max(0.1, (Date.now() - open.startedAt) / 1000);
    patch(sessionId, messageId, m => ({
      ...m,
      thinkingSeconds: (m.thinkingSeconds ?? 0) + seconds,
      steps: m.steps?.map(s => (s.kind === 'thinking' && s.id === open.stepId ? {...s, seconds} : s)),
    }));
  };

  /** Update a tool card wherever it is; a hand-off settles after its teammate's bubble. */
  const patchTool = (turn: Turn, toolId: string | undefined, fn: (s: ToolStep) => ToolStep) => {
    if (!toolId) {
      return;
    }
    set(state => ({
      messages: {
        ...state.messages,
        [turn.sessionId]: (state.messages[turn.sessionId] ?? []).map(m =>
          turn.ids.includes(m.id) && m.steps?.some(s => s.kind === 'tool' && s.id === toolId)
            ? {...m, steps: m.steps.map(s => (s.kind === 'tool' && s.id === toolId ? fn(s) : s))}
            : m,
        ),
      },
    }));
  };

  const openBubble = (turn: Turn) => {
    const msg: ChatMessage = {
      id: nextId('a'),
      role: 'assistant',
      content: '',
      createdAt: nowSeconds(),
      streaming: true,
      speaker: turn.floor[turn.floor.length - 1],
      peer: turn.floor.length > 1 || undefined,
      userSeq: turn.userSeq,
    };
    turn.ids.push(msg.id);
    turn.current = msg.id;
    set(s => ({
      messages: {...s.messages, [turn.sessionId]: [...(s.messages[turn.sessionId] ?? []), msg]},
    }));
  };

  const learnSeq = (turn: Turn, userSeq?: number | null) => {
    if (userSeq === undefined || userSeq === null) {
      return;
    }
    turn.userSeq = userSeq;
    if (turn.userId) {
      patch(turn.sessionId, turn.userId, m => ({...m, seq: userSeq}));
    }
    turn.ids.forEach(id => patch(turn.sessionId, id, m => ({...m, userSeq})));
  };

  const sealBubble = (turn: Turn) => {
    stopThinking(turn.sessionId, turn.current);
    flush();
    patch(turn.sessionId, turn.current, m => ({...m, streaming: false}));
  };

  const applyEvent = (turn: Turn, event: StreamEvent) => {
    const {sessionId} = turn;
    const messageId = turn.current;
    switch (event.type) {
      case 'reasoning':
        if (!thinking.has(messageId)) {
          thinking.set(messageId, {stepId: null, startedAt: Date.now()});
        }
        buffer(sessionId, messageId, 'reasoning', event.content ?? '');
        break;
      case 'delta':
        stopThinking(sessionId, messageId);
        buffer(sessionId, messageId, 'content', event.content ?? '');
        break;
      case 'tool_start':
        stopThinking(sessionId, messageId);
        flush();
        // Text streamed before a tool call is narration, not the answer.
        patch(sessionId, messageId, m => {
          const steps = [...(m.steps ?? [])];
          if (m.content.trim()) {
            steps.push({kind: 'text', id: nextId('txt'), text: m.content.trim()});
          }
          steps.push({
            kind: 'tool',
            id: event.tool_call_id ?? nextId('tool'),
            name: event.tool ?? 'tool',
            args: event.arguments,
            status: 'running',
          });
          return {...m, content: '', steps};
        });
        break;
      case 'tool_progress':
        patchTool(turn, event.tool_call_id, s => ({...s, progress: event.content || s.progress}));
        break;
      case 'tool_end':
        if (!event.status || event.status === 'success') {
          toolDone.forEach(fn => fn(event.tool ?? ''));
        }
        patchTool(turn, event.tool_call_id, s => ({
          ...s,
          status: event.status && event.status !== 'success' ? 'error' : 'success',
          seconds: event.execution_time,
          result: event.result || undefined,
          display: event.display || undefined,
          progress: undefined,
          // The reader just waited for an outcome written for them; a hand-off's is the bubble
          // below, a scheduled or background task's the card under the reply.
          keepOpen:
            !!event.display &&
            s.name !== DELEGATE_TOOL &&
            !scheduleLinkOf(s.name, event.display) &&
            !taskLinkOf(s.name, event.display),
          file:
            s.name === SEND_TOOL && event.status === 'success'
              ? fileFromSendResult(event.result) ?? undefined
              : undefined,
        }));
        break;
      case 'subagent_step':
        patchTool(turn, event.card_id, s => {
          const subs = s.substeps ?? [];
          const id = event.step_id;
          if (!id) {
            return s;
          }
          if (event.phase === 'start') {
            return subs.some(x => x.id === id)
              ? s
              : {
                  ...s,
                  substeps: [...subs, {id, name: event.tool ?? 'tool', args: event.arguments, status: 'running'}],
                };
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
        });
        break;
      case 'peer_start': {
        const speaker: Speaker = {id: event.agent_id ?? '', name: event.agent_name || undefined};
        patchTool(turn, event.card_id, s => ({...s, handoff: speaker.name || speaker.id}));
        sealBubble(turn);
        turn.floor.push(speaker);
        openBubble(turn);
        break;
      }
      case 'peer_end':
        sealBubble(turn);
        if (turn.floor.length > 1) {
          turn.floor.pop();
        }
        openBubble(turn);
        break;
      case 'image':
      case 'video':
      case 'file':
      case 'artifact': {
        const file = fileFromEvent(event);
        if (!file) {
          break;
        }
        const media = file.kind === 'image' || file.kind === 'video';
        const underCall = (get().messages[sessionId] ?? []).some(
          m =>
            turn.ids.includes(m.id) &&
            m.steps?.some(s => s.kind === 'tool' && !!s.file && sameFile(s.file, file)),
        );
        // A picture a `send` call delivered already shows under that call.
        if (media && underCall) {
          break;
        }
        patch(sessionId, messageId, m => {
          const files = m.files ?? [];
          const at = files.findIndex(f => sameFile(f, file));
          return {
            ...m,
            files: at < 0 ? [...files, file] : files.map((f, i) => (i === at ? mergeFile(f, file) : f)),
          };
        });
        break;
      }
      // Sent as soon as the question is stored, so a turn that is stopped or
      // fails before its `done` can still be retried and edited.
      case 'user_stored':
        learnSeq(turn, event.user_seq);
        break;
      case 'done':
        stopThinking(sessionId, messageId);
        flush();
        learnSeq(turn, event.user_seq);
        patch(sessionId, messageId, m => ({
          ...m,
          content: m.cancelled
            ? m.content
            : withErrorDetail(event.content || m.content, event.error_detail),
          usage: event.usage ?? m.usage,
          botSeq: event.bot_seq ?? m.botSeq,
          streaming: false,
        }));
        break;
      // The server's auto voice reply, made after `done`; it reads the last bubble.
      case 'voice_attach':
        if (event.url) {
          const url = event.url;
          patch(sessionId, messageId, m => ({...m, audioUrl: url, voicing: false}));
        }
        break;
      case 'cancelled':
        flush();
        patch(sessionId, messageId, m => ({...m, cancelled: true}));
        break;
      case 'error':
        flush();
        patch(sessionId, messageId, m => ({
          ...m,
          streaming: false,
          error: event.message ?? event.content ?? tr('chat_generate_failed'),
        }));
        break;
      default:
        break;
    }
  };

  const bumpEpoch = (sessionId: string) => turnEpoch.set(sessionId, (turnEpoch.get(sessionId) ?? 0) + 1);

  /** Ends a turn on screen; its first bubble stays even if nothing was written into it. */
  const control = (turn: Turn) => {
    const {sessionId} = turn;
    const ownId = turn.ids[0];
    const ctl = {
      settled: false,
      /** Stopped by the user: the turn is over on screen while the server winds down. */
      stopped: false,
      unsubscribe: null as (() => void) | null,
      finish: (outcome: TurnOutcome) => {
        if (ctl.settled) {
          return;
        }
        ctl.settled = true;
        bumpEpoch(sessionId);
        turn.ids.forEach(id => stopThinking(sessionId, id));
        flush();
        const owned = get().active[sessionId]?.stop === ctl.stop;
        set(state => ({
          // After a sign-out the session may already be streaming a newer turn.
          active: state.active[sessionId]?.stop === ctl.stop ? without(state.active, sessionId) : state.active,
          messages: {
            ...state.messages,
            [sessionId]: (state.messages[sessionId] ?? [])
              // A bubble opened for a speaker who then said nothing is noise.
              .filter(m => !turn.ids.includes(m.id) || m.id === ownId || !isBlank(m))
              .map(m =>
                turn.ids.includes(m.id)
                  ? {
                      ...m,
                      streaming: false,
                      steps: m.steps?.map(s =>
                        s.kind === 'tool' && s.status === 'running' ? {...s, status: 'stopped'} : s,
                      ),
                    }
                  : m,
              ),
          },
        }));
        if (owned) {
          turnEnded.forEach(fn => fn(sessionId, outcome));
        }
      },
      stop: () => {
        if (ctl.settled) {
          return;
        }
        ctl.stopped = true;
        // Left open, a late event would write into whatever server is signed in by then.
        ctl.unsubscribe?.();
        patch(sessionId, turn.current, m => ({...m, cancelled: true}));
        ctl.finish('stopped');
      },
    };
    return ctl;
  };

  const follow = (
    turn: Turn,
    ctl: ReturnType<typeof control>,
    requestId: string,
    agentId: string | null | undefined,
    afterSeq = 0,
  ) => {
    // Stopped elsewhere (another device, `/cancel`) or broken off before its answer.
    let cancelled = false;
    let errored = false;
    // The bubble holding the whole answer, and the speech the server made for it.
    let answered: string | null = null;
    let audioUrl: string | undefined;
    let voicingTimer: ReturnType<typeof setTimeout> | null = null;
    let voicingShown = false;
    ctl.unsubscribe = subscribeChat(
      requestId,
      {
        onEvent: event => {
          applyEvent(turn, event);
          if (event.type === 'cancelled') {
            cancelled = true;
          } else if (event.type === 'error') {
            errored = true;
          } else if (event.type === 'voice_attach' && event.url) {
            audioUrl = event.url;
          }
          // The answer is stored; with auto TTS on, `stream_end` waits up to a
          // minute for the audio. Free the composer now, as the web console does.
          if (event.type === 'done') {
            if (!errored && !cancelled && !ctl.stopped) {
              const messageId = turn.current;
              answered = messageId;
              // With no speech coming, `stream_end` follows `done` at once; only a
              // stream still open after a moment is waiting for audio.
              voicingTimer = setTimeout(() => {
                voicingTimer = null;
                if (audioUrl) {
                  return;
                }
                voicingShown = true;
                patch(turn.sessionId, messageId, m => ({...m, voicing: true}));
                // A stream that never ends must not leave the button spinning and unusable.
                voicingTimer = setTimeout(() => {
                  voicingTimer = null;
                  patch(turn.sessionId, messageId, m => ({...m, voicing: false}));
                }, VOICING_MAX_MS);
              }, VOICING_DELAY_MS);
            }
            ctl.finish(errored ? 'failed' : cancelled ? 'stopped' : 'done');
          }
        },
        onEnd: end => {
          if (voicingTimer) {
            clearTimeout(voicingTimer);
            voicingTimer = null;
          }
          // After `done` only the audio tail was left; the next message may
          // already be streaming, which a history reload would wipe.
          if (ctl.settled) {
            if (answered) {
              const messageId = answered;
              if (voicingShown) {
                patch(turn.sessionId, messageId, m => ({...m, voicing: false}));
              }
              if (audioUrl && end.kind === 'complete' && !ctl.stopped) {
                const url = audioUrl;
                replyVoiced.forEach(fn => fn(turn.sessionId, messageId, url));
              }
            }
            return;
          }
          if (end.kind === 'failed') {
            patch(turn.sessionId, turn.current, m => ({...m, error: end.error}));
          }
          // Ended without its `done`: whatever happened, the reply is not a whole answer.
          ctl.finish(cancelled ? 'stopped' : 'failed');
          if (end.kind === 'resync') {
            get().loadHistory(turn.sessionId, agentId).catch(() => undefined);
          }
        },
      },
      afterSeq,
    );
    set(s => {
      const own = s.active[turn.sessionId];
      return own?.stop === ctl.stop
        ? {active: {...s.active, [turn.sessionId]: {...own, requestId, unsubscribe: ctl.unsubscribe}}}
        : s;
    });
  };

  /**
   * Follows a reply the server is still streaming into a session just loaded
   * from history, as the web console does: the stored part is on screen, the
   * rest arrives after `afterSeq`. Without this a reply left mid-stream (by
   * switching sessions or a dropped stream) would stay cut off.
   */
  const resume = (
    sessionId: string,
    agentId: string | null | undefined,
    requestId: string,
    afterSeq: number,
  ) => {
    const list = get().messages[sessionId] ?? [];
    const last = list[list.length - 1];
    const stored = last?.role === 'assistant' && last.runState === 'running';
    const ownerId = agentId ?? useAgentStore.getState().currentId;
    const bubble: ChatMessage = stored
      ? {...last, runState: undefined, streaming: true}
      : {
          id: nextId('a'),
          role: 'assistant',
          content: '',
          createdAt: nowSeconds(),
          streaming: true,
          speaker: ownerId ? {id: ownerId} : undefined,
        };
    const turn: Turn = {
      sessionId,
      ids: [bubble.id],
      current: bubble.id,
      floor: bubble.speaker ? [bubble.speaker] : [],
    };
    const ctl = control(turn);
    bumpEpoch(sessionId);
    set(s => ({
      messages: {...s.messages, [sessionId]: stored ? [...list.slice(0, -1), bubble] : [...list, bubble]},
      active: {...s.active, [sessionId]: {requestId, unsubscribe: null, stop: ctl.stop}},
    }));
    follow(turn, ctl, requestId, agentId, afterSeq);
  };

  return {
    currentSessionId: null,
    messages: {},
    loading: {},
    active: {},

    setCurrentSession: sessionId => set({currentSessionId: sessionId}),

    loadHistory: async (sessionId, agentId) => {
      const epoch = turnEpoch.get(sessionId) ?? 0;
      // A reply streaming into this session is matched by its local ids, and
      // one that ended while the page was in flight is newer than it: the
      // server's copy would drop the rest of the answer.
      const stale = () => !!get().active[sessionId] || (turnEpoch.get(sessionId) ?? 0) !== epoch;
      set(s => ({loading: {...s.loading, [sessionId]: true}}));
      try {
        const page = await getHistory(sessionId, agentParam(agentId));
        if (stale()) {
          return;
        }
        const loaded = fromHistory(page.messages);
        set(s => ({messages: {...s.messages, [sessionId]: loaded}}));
        if (loaded.some(m => m.delegate)) {
          const expanded = await expandDelegations(loaded);
          // A message sent meanwhile owns the list now.
          set(s => (s.messages[sessionId] === loaded ? {messages: {...s.messages, [sessionId]: expanded}} : s));
        }
        const live = page.active_request;
        // With every slot taken the page stays as stored, like the web console before a reload.
        const full = Object.keys(get().active).length >= MAX_REPLYING;
        if (live?.request_id && !stoppedRequests.has(live.request_id) && !full && !stale()) {
          resume(sessionId, agentId, live.request_id, live.after_seq ?? 0);
        }
      } finally {
        set(s => ({loading: {...s.loading, [sessionId]: false}}));
      }
    },

    addTranscribing: sessionId => {
      const id = nextId('u');
      const msg: ChatMessage = {id, role: 'user', content: '', createdAt: nowSeconds(), transcribing: true};
      set(s => ({messages: {...s.messages, [sessionId]: [...(s.messages[sessionId] ?? []), msg]}}));
      return id;
    },

    removeMessage: (sessionId, id) =>
      set(s => ({messages: {...s.messages, [sessionId]: (s.messages[sessionId] ?? []).filter(m => m.id !== id)}})),

    setAudio: (sessionId, id, audioUrl) => patch(sessionId, id, m => ({...m, audioUrl})),

    send: async (sessionId, text, agentId, opts = {}) => {
      const {active} = get();
      if (active[sessionId] || Object.keys(active).length >= MAX_REPLYING) {
        if (opts.replaceId) {
          get().removeMessage(sessionId, opts.replaceId);
        }
        return;
      }
      const attachments = opts.attachments?.length ? opts.attachments : undefined;
      const userMsg: ChatMessage = {
        id: nextId('u'),
        role: 'user',
        content: text,
        createdAt: nowSeconds(),
        attachments,
        audioUrl: opts.voiceUrl,
      };
      const ownerId = agentId ?? useAgentStore.getState().currentId;
      const botMsg: ChatMessage = {
        id: nextId('a'),
        role: 'assistant',
        content: '',
        createdAt: nowSeconds(),
        streaming: true,
        speaker: ownerId ? {id: ownerId} : undefined,
      };
      const turn: Turn = {
        sessionId,
        ids: [botMsg.id],
        current: botMsg.id,
        floor: botMsg.speaker ? [botMsg.speaker] : [],
        userId: userMsg.id,
      };
      const ctl = control(turn);

      bumpEpoch(sessionId);
      set(s => ({
        messages: {
          ...s.messages,
          [sessionId]: [...(s.messages[sessionId] ?? []).filter(m => m.id !== opts.replaceId), userMsg, botMsg],
        },
        active: {...s.active, [sessionId]: {requestId: null, unsubscribe: null, stop: ctl.stop}},
      }));

      try {
        const res = await sendMessage(sessionId, text, agentParam(agentId), {
          attachments: attachments?.map(a => ({
            file_path: a.path,
            file_name: a.name,
            file_type: a.kind,
          })),
          isVoice: opts.voice,
          voiceUrl: opts.voiceUrl,
        });
        // Stopped before the server named the request: cancel it now, show nothing of it.
        if (ctl.stopped) {
          if (res.request_id) {
            stoppedRequests.add(res.request_id);
            cancelRequest(res.request_id, sessionId).catch(() => undefined);
          }
          return;
        }
        // Signed out while the message was posting: nothing is left to stream into.
        if (get().active[sessionId]?.stop !== ctl.stop) {
          return;
        }
        if (!res.request_id) {
          patch(sessionId, botMsg.id, m => ({...m, content: res.inline_reply ?? ''}));
          ctl.finish('done');
          return;
        }
        if (res.speaker) {
          turn.floor[0] = {id: res.speaker};
          patch(sessionId, botMsg.id, m => ({...m, speaker: turn.floor[0]}));
        }
        follow(turn, ctl, res.request_id, agentId);
      } catch (e) {
        // Stopped, or the server was left while the message was posting: its history has the outcome.
        if (ctl.stopped || get().active[sessionId]?.stop !== ctl.stop) {
          return;
        }
        patch(sessionId, botMsg.id, m => ({
          ...m,
          error: e instanceof Error ? e.message : String(e),
        }));
        ctl.finish('failed');
      }
    },

    cancel: async sessionId => {
      const active = get().active[sessionId];
      if (!active) {
        return;
      }
      active.stop?.();
      if (active.requestId) {
        stoppedRequests.add(active.requestId);
        await cancelRequest(active.requestId, sessionId);
      }
    },

    retry: async (sessionId, replyId, agentId) => {
      // Checked before deleting: a send refused afterwards would lose the turn.
      const {active} = get();
      if (active[sessionId] || Object.keys(active).length >= MAX_REPLYING) {
        return 'busy';
      }
      const list = get().messages[sessionId] ?? [];
      const at = list.findIndex(m => m.id === replyId);
      if (at < 0 || list[at].userSeq === undefined) {
        return 'unavailable';
      }
      let userAt = -1;
      for (let i = at - 1; i >= 0; i--) {
        if (list[i].role === 'user') {
          userAt = i;
          break;
        }
      }
      const user = list[userAt];
      // Only a stored turn can be removed; a reply that never reported its seq
      // would leave the old question behind for the server to answer twice.
      if (userAt < 0 || user.seq !== list[at].userSeq) {
        return 'unavailable';
      }
      // Later turns go too: answered again, the question becomes the newest turn,
      // and the stored conversation keeps the order the screen shows.
      await deleteMessages(sessionId, user.seq, {deleteUser: true, cascade: true}, agentParam(agentId));
      const drop = new Set(list.slice(userAt).map(m => m.id));
      set(s => ({
        messages: {
          ...s.messages,
          [sessionId]: (s.messages[sessionId] ?? []).filter(m => !drop.has(m.id)),
        },
      }));
      await get().send(sessionId, user.content, agentId, {
        attachments: user.attachments,
        voice: !!user.audioUrl,
        voiceUrl: user.audioUrl,
      });
      return 'ok';
    },

    editMessage: async (sessionId, messageId, agentId) => {
      if (get().active[sessionId]) {
        return {result: 'busy'};
      }
      const list = get().messages[sessionId] ?? [];
      const at = list.findIndex(m => m.id === messageId && m.role === 'user');
      const message = list[at];
      if (at < 0 || message.seq === undefined) {
        return {result: 'unavailable'};
      }
      await deleteMessages(sessionId, message.seq, {deleteUser: true, cascade: true}, agentParam(agentId));
      // An edit rewrites the conversation from this question on, as the
      // backend cascade just did.
      const drop = new Set(list.slice(at).map(m => m.id));
      set(s => ({
        messages: {
          ...s.messages,
          [sessionId]: (s.messages[sessionId] ?? []).filter(m => !drop.has(m.id)),
        },
      }));
      bumpEpoch(sessionId);
      return {result: 'ok', text: message.content, attachments: message.attachments};
    },
  };
});

resetOnSignOut(useChatStore, state => {
  Object.values(state.active).forEach(a => a.unsubscribe?.());
  pending.clear();
  thinking.clear();
  turnEpoch.clear();
  stoppedRequests.clear();
});

onServerEnvelope(envelope => {
  if (envelope.type !== 'push.message' || !envelope.payload.session_id) {
    return;
  }
  const sessionId = envelope.payload.session_id;
  useChatStore.setState(s => {
    if (!s.messages[sessionId]) {
      return s;
    }
    const pushed: ChatMessage = {
      id: `push-${envelope.seq}`,
      role: 'assistant',
      content: envelope.payload.content,
    };
    return {messages: {...s.messages, [sessionId]: [...s.messages[sessionId], pushed]}};
  });
});
