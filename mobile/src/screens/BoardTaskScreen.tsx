import {faKeyboard} from '@fortawesome/free-regular-svg-icons';
import {
  faArrowUp,
  faBan,
  faChevronDown,
  faChevronUp,
  faCircleCheck,
  faCircleMinus,
  faCircleXmark,
  faClock,
  faEllipsis,
  faHand,
  faHourglassHalf,
  faMicrophone,
  faPaperclip,
  faStop,
  faUser,
} from '@fortawesome/free-solid-svg-icons';
import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import {useIsFocused} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {ActivityIndicator, Image, Keyboard, Platform, Pressable, ScrollView, Text, TextInput, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {boardTaskAction, getBoardTask, getHistory, replyBoardTask, serverFileUrl, transcribeVoice} from '../api/cowApi';
import {ApiError} from '../api/http';
import {AvoidKeyboard} from '../components/AvoidKeyboard';
import {AttachSheet, type AttachSource} from '../components/ComposerSheets';
import {AttachmentTray} from '../components/Dock';
import {Icon} from '../components/Icon';
import {Markdown} from '../components/Markdown';
import {MessageItem} from '../components/MessageItem';
import {SHEET_DISMISS_MS} from '../components/Sheet';
import {ApprovalCard} from '../components/TaskParts';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, IconButton, PageHeader} from '../components/ui';
import {HoldToTalk, VoiceOverlay, type Spoken} from '../components/VoiceInput';
import {tr, trf, type MessageKey} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {HistoryMessage, HistoryPage} from '../protocol/events';
import type {BoardTask, TaskApproval} from '../protocol/resources';
import {openFileRef, useImageViewer} from '../files/openFile';
import {LiveVoice} from '../media/liveVoice';
import {canTakePhoto, pickDocuments, pickPhotos, takePhoto} from '../media/picker';
import {agentParam, useAgentStore} from '../store/agentStore';
import {fromHistoryMessage, splitAttachments, type ChatMessage} from '../store/chatStore';
import {MAX_ATTACHMENTS, useTaskComposerStore} from '../store/composerStore';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore, useTaskLive, watchingTask} from '../store/taskInboxStore';
import {keepView, peekCard, peekView} from '../store/viewCache';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {STREAM_FLUSH_INTERVAL_MS} from '../config/defaults';
import {subscribeChat} from '../realtime/chatStream';
import {isActive, isStopped, relTime, stamp, taskTitle, userText, viaLabel} from '../utils/board';
import {clockTime} from '../utils/format';
import {applyLiveEvent, settleLive, startLive, type LiveReply} from '../utils/liveReply';
import {useForeground} from '../utils/useForeground';
import {webContentHeight} from '../utils/webTextarea';

type Props = StackScreenProps<RootStackParamList, 'BoardTask'>;

const POLL_MS = 3000;
const STREAM_RETRIES = 3;
const HISTORY_PAGE = 100;
const DESC_FOLD = 600;
const FOLD_LINES = 12;
/** Within this of the end, new output keeps the page at the bottom; scrolled further up, the reader stays put. */
const STICK_PX = 120;
/** Matches the chat rows, so the user's entries and the events line up with the Agent's replies. */
const AVATAR = 28;
/** The reply box grows with what is typed, up to six lines, as the chat's does. */
const INPUT_LINE = 24;
const INPUT_MAX = INPUT_LINE * 6;

interface Round {
  start: number;
  /** What the user added for this round; the first one's is the brief, shown above. */
  user: string;
  userAt: number;
  replies: ChatMessage[];
  approvals: TaskApproval[];
}

/** History of the task's session as rounds: each opens at a user turn, and its approvals land where they were asked. */
function toRounds(task: BoardTask, history: HistoryMessage[], approvals: TaskApproval[]): Round[] {
  let messages = history;
  // A schedule keeps one session across its firings; show this one's.
  if (!/^task_\d+$/.test(task.session_id || '')) {
    const since = (task.created_at || 0) - 2;
    messages = messages.filter(m => (m.created_at || 0) >= since);
  }
  const rounds: Round[] = [];
  let round: Round | null = null;
  messages.forEach((m, i) => {
    if (m.role === 'user') {
      round = {
        start: m.created_at || 0,
        user: rounds.length ? userText(m.display || m.content) : '',
        userAt: m.created_at,
        replies: [],
        approvals: [],
      };
      rounds.push(round);
      return;
    }
    if (!round) {
      round = {start: 0, user: '', userAt: 0, replies: [], approvals: []};
      rounds.push(round);
    }
    if (!m.content?.trim() && !m.steps?.length && !m.run_state) {
      return;
    }
    const speaker = {id: m.extras?.agent_id || task.agent_id};
    const target: Round = round;
    fromHistoryMessage(m, i).forEach(msg => target.replies.push({...msg, createdAt: m.created_at, speaker: msg.speaker ?? speaker}));
  });
  if (!rounds.length) {
    rounds.push({start: 0, user: '', userAt: 0, replies: [], approvals: []});
  }
  approvals.forEach(a => {
    let at = 0;
    rounds.forEach((r, i) => {
      if (r.start <= (a.created_at || 0) + 1) {
        at = i;
      }
    });
    rounds[at].approvals.push(a);
  });
  return rounds;
}

/** The stored part of the reply still streaming, which the live one continues in place. */
function runningReply(rounds: Round[]): ChatMessage | null {
  for (let r = rounds.length - 1; r >= 0; r--) {
    const replies = rounds[r].replies;
    for (let i = replies.length - 1; i >= 0; i--) {
      if (!replies[i].peer && replies[i].runState === 'running') {
        return replies[i];
      }
    }
  }
  return null;
}

const approvalSig = (list: TaskApproval[]) => list.map(a => `${a.id}:${a.status}`).join(',');

const turnKey = (m: HistoryMessage) => `${m._seq ?? ''}:${m.created_at}:${m.role}`;

/** An earlier page joined to a later one; pages counted from the newest shift as turns are added, so they can overlap. */
function joinPages(earlier: HistoryMessage[], later: HistoryMessage[]): HistoryMessage[] {
  const seen = new Set(later.map(turnKey));
  return [...earlier.filter(m => !seen.has(turnKey(m))), ...later];
}

/** Whether pages before `page` can still hold this task's turns; a schedule's shared session goes back past it. */
function olderMayMatter(task: BoardTask, page: HistoryPage): boolean {
  if (!page.has_more) {
    return false;
  }
  return /^task_\d+$/.test(task.session_id || '') || (page.messages?.[0]?.created_at ?? 0) >= (task.created_at || 0) - 2;
}

interface TaskView {
  task: BoardTask;
  approvals: TaskApproval[];
  rounds: Round[];
}
const viewKey = (taskId: number) => `task:${taskId}`;

export function BoardTaskScreen({navigation, route}: Props) {
  const {taskId} = route.params;
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const focused = useIsFocused();
  const agents = useAgentStore(s => s.agents);
  const roster = useAgentStore(s => s.roster);
  const defaultId = useAgentStore(s => s.defaultId);

  // Opens on what was shown last, or the card it was opened from, while the page loads.
  const [cached] = useState(() => peekView<TaskView>(viewKey(taskId)));
  const [task, setTask] = useState<BoardTask | null>(() => cached?.task ?? peekCard(taskId) ?? null);
  const [approvals, setApprovals] = useState<TaskApproval[]>(() => cached?.approvals ?? []);
  const [rounds, setRounds] = useState<Round[] | null>(() => cached?.rounds ?? null);
  const [error, setError] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  const [descOpen, setDescOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const [inputHeight, setInputHeight] = useState(INPUT_LINE);
  const growInput = (height: number) => setInputHeight(Math.min(INPUT_MAX, Math.max(INPUT_LINE, height)));
  const [sending, setSending] = useState(false);
  const input = useRef<TextInput>(null);
  const [voiceMode, setVoiceMode] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [attachOpen, setAttachOpen] = useState(false);
  const attachments = useTaskComposerStore(s => s.items);
  const [stopping, setStopping] = useState(false);
  // Set the moment Stop is pressed so the page reads as stopped at once, before the server catches up.
  const [halted, setHalted] = useState(false);
  const haltedRef = useRef(false);
  const [sent, setSent] = useState<{text: string; at: number} | null>(null);
  const [live, setLive] = useState<ChatMessage | null>(null);
  const prev = useRef<{task: BoardTask; approvals: string} | null>(null);
  const seq = useRef(0);
  const markedRead = useRef(0);
  const scroller = useRef<ScrollView>(null);
  const stick = useRef(true);
  /** Set while the screen is focused; work that lands after blur or unmount must not start a stream nobody stops. */
  const alive = useRef(false);
  /** The run being followed live; while it streams, the stored transcript is not reloaded under it. */
  const stream = useRef<{stop: () => void} | null>(null);
  const liveRef = useRef<LiveReply | null>(null);
  const liveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Runs whose stream already ended; the history can still call one active for a moment after. */
  const ended = useRef(new Set<string>());
  const retries = useRef(new Map<string, number>());
  /** The latest page of the transcript, and the earlier ones the user asked for. */
  const newest = useRef<HistoryMessage[]>([]);
  const older = useRef<HistoryMessage[]>([]);
  const olderPage = useRef(1);
  const [hasOlder, setHasOlder] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const refreshRef = useRef<() => Promise<unknown>>(async () => null);

  const showLive = useCallback(() => {
    if (liveTimer.current) {
      clearTimeout(liveTimer.current);
      liveTimer.current = null;
    }
    setLive(liveRef.current?.message ?? null);
  }, []);

  const stopLive = useCallback(() => {
    stream.current?.stop();
    stream.current = null;
    liveRef.current = null;
    showLive();
  }, [showLive]);

  const follow = useCallback(
    (requestId: string, afterSeq: number, seed: ChatMessage | null, agentId?: string) => {
      stream.current?.stop();
      const own = {stop: () => {}};
      stream.current = own;
      liveRef.current = startLive(seed, agentId);
      showLive();
      own.stop = subscribeChat(
        requestId,
        {
          onEvent: event => {
            if (stream.current !== own || !liveRef.current) {
              return;
            }
            liveRef.current = applyLiveEvent(liveRef.current, event);
            if (event.type === 'delta' || event.type === 'reasoning' || event.type === 'tool_progress') {
              liveTimer.current ??= setTimeout(showLive, STREAM_FLUSH_INTERVAL_MS);
            } else {
              showLive();
            }
            if (event.type === 'tool_end' && event.tool === 'request_approval') {
              setTimeout(() => alive.current && refreshRef.current(), 300);
            }
          },
          onEnd: end => {
            if (stream.current !== own) {
              return;
            }
            stream.current = null;
            // A stream that broke off (the app away, the network gone) is picked up again where it stopped, a few times at most.
            if (end.kind === 'complete') {
              ended.current.add(requestId);
            } else {
              retries.current.set(requestId, (retries.current.get(requestId) ?? 0) + 1);
            }
            if (liveRef.current) {
              liveRef.current = {message: settleLive(liveRef.current), thinkingSince: null};
              showLive();
            }
            // The stored copy replaces the streamed one, and picks up the next round when a reply queued another.
            setTimeout(() => {
              if (alive.current) {
                prev.current = null;
                refreshRef.current();
              }
            }, 400);
          },
        },
        afterSeq,
      );
    },
    [showLive],
  );

  const refresh = useCallback(async () => {
    if (!alive.current) {
      return null;
    }
    const mine = ++seq.current;
    try {
      const res = await getBoardTask(taskId);
      if (mine !== seq.current) {
        return null;
      }
      const next = res.task;
      const list = res.approvals ?? [];
      const last = prev.current;
      const moved =
        !last ||
        last.task.status !== next.status ||
        last.task.run_count !== next.run_count ||
        (last.task.pending_display || '') !== (next.pending_display || '') ||
        next.status === 'running' ||
        last.approvals !== approvalSig(list);
      prev.current = {task: next, approvals: approvalSig(list)};
      setTask(next);
      setApprovals(list);
      setError(null);
      if (moved && !stream.current) {
        const page = await getHistory(next.session_id, next.agent_id || undefined, 1, HISTORY_PAGE);
        if (mine === seq.current && alive.current && !stream.current) {
          newest.current = page.messages ?? [];
          if (olderPage.current === 1) {
            setHasOlder(olderMayMatter(next, page));
          }
          const nextRounds = toRounds(next, joinPages(older.current, newest.current), list);
          setRounds(nextRounds);
          keepView<TaskView>(viewKey(taskId), {task: next, approvals: list, rounds: nextRounds});
          const req = page.active_request;
          if (
            req?.request_id &&
            !haltedRef.current &&
            !ended.current.has(req.request_id) &&
            (retries.current.get(req.request_id) ?? 0) <= STREAM_RETRIES
          ) {
            follow(req.request_id, req.after_seq ?? 0, runningReply(nextRounds), next.agent_id || undefined);
          } else if (liveRef.current) {
            liveRef.current = null;
            showLive();
          }
        }
      }
      return next;
    } catch (e) {
      if (mine !== seq.current) {
        return null;
      }
      if (e instanceof ApiError && (e.status === 404 || /not found/i.test(e.message))) {
        setGone(true);
      } else {
        setError(describeConnectError(e));
      }
      return null;
    }
  }, [taskId, follow, showLive]);
  refreshRef.current = refresh;

  useEffect(() => {
    if (!focused) {
      return;
    }
    alive.current = true;
    watchingTask(taskId);
    refresh();
    return () => {
      alive.current = false;
      watchingTask(null);
      stopLive();
      prev.current = null;
    };
  }, [focused, refresh, stopLive, taskId]);

  // Whatever the summary sees move (a start, an end, an answer given elsewhere) reloads the page.
  const version = useTaskInboxStore(s => s.version);
  useTaskLive(focused);
  const seenVersion = useRef(version);
  useEffect(() => {
    if (focused && version !== seenVersion.current) {
      seenVersion.current = version;
      refresh();
    }
  }, [focused, version, refresh]);

  // Back from the background the stream was cut; it is followed again from where it stopped.
  useForeground(() => {
    retries.current.clear();
    stopLive();
    prev.current = null;
    refresh();
  }, focused);

  // Asked after only while it runs (or winds down from a stop) with nothing streaming: between rounds,
  // or until its stream shows up.
  const waitingForStream = (task?.status === 'running' || task?.status === 'stopping') && !live;
  useEffect(() => {
    if (!focused || !waitingForStream) {
      return;
    }
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      await refresh();
      if (!stopped) {
        timer = setTimeout(tick, POLL_MS);
      }
    };
    timer = setTimeout(tick, POLL_MS);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [focused, waitingForStream, refresh]);

  // A finished task opened here no longer counts as a new result.
  useEffect(() => {
    if (!task || !(task.status === 'done' || task.status === 'failed')) {
      return;
    }
    if ((task.read_at || 0) >= task.finished_at || markedRead.current === task.finished_at) {
      return;
    }
    markedRead.current = task.finished_at;
    boardTaskAction(task.id, 'read').catch(() => undefined);
    useTaskInboxStore.getState().forget(task.id);
  }, [task]);

  // Once the task has actually settled, the local halt can let go.
  useEffect(() => {
    if (task && !isActive(task.status)) {
      haltedRef.current = false;
      setHalted(false);
    }
  }, [task]);

  useEffect(() => {
    const {clear} = useTaskComposerStore.getState();
    clear();
    return clear;
  }, [taskId]);

  const pick = (source: AttachSource) => {
    setAttachOpen(false);
    setTimeout(async () => {
      if (!task) {
        return;
      }
      try {
        const files =
          source === 'photos' ? await pickPhotos() : source === 'camera' ? await takePhoto() : await pickDocuments();
        if (!files.length) {
          return;
        }
        const skipped = useTaskComposerStore.getState().add(files, task.session_id, task.agent_id || null);
        if (skipped) {
          showToast(trf('chat_attach_skipped', {max: MAX_ATTACHMENTS, n: skipped}));
        }
      } catch (e) {
        showToast(describeConnectError(e));
      }
    }, SHEET_DISMISS_MS);
  };

  const agent = useMemo(() => {
    const id = task?.agent_id || defaultId || '';
    return agents.find(a => a.id === id) ?? roster.find(a => a.id === id) ?? null;
  }, [task?.agent_id, agents, roster, defaultId]);
  const agentName = agent?.name || task?.agent_id || 'Agent';

  /** Sends the draft, or what was said. */
  const send = async (spoken?: string) => {
    const message = spoken ?? draft.trim();
    const store = useTaskComposerStore.getState();
    const files = store.items
      .filter(a => a.status === 'done' && a.path)
      .map(a => ({name: a.name, path: a.path as string, kind: a.kind}));
    if (!task || (!message && !files.length) || store.items.some(a => a.status === 'uploading') || sending) {
      return;
    }
    setSending(true);
    try {
      await replyBoardTask(task.id, message, files);
      store.clear();
      setDraft('');
      setInputHeight(INPUT_LINE);
      setSent({text: userText(message), at: Date.now() / 1000});
      stick.current = true;
      prev.current = null;
      await refresh();
    } catch (e) {
      showToast(trf('board_action_failed', {error: describeConnectError(e)}));
      // What was said is not lost: it can be sent again as text.
      if (spoken) {
        setDraft(spoken);
        setVoiceMode(false);
      }
    } finally {
      setSending(false);
    }
  };

  const sendVoice = async (rec: Spoken) => {
    setTranscribing(true);
    try {
      const res = await (rec instanceof LiveVoice
        ? rec.result()
        : transcribeVoice(rec, agentParam(task?.agent_id)));
      const text = res.text?.trim();
      if (text) {
        await send(text);
      } else {
        showToast(tr('voice_not_heard'));
      }
    } catch (e) {
      showToast(trf('voice_failed', {error: describeConnectError(e)}));
    } finally {
      setTranscribing(false);
    }
  };

  const toggleVoice = () => {
    if (voiceMode) {
      setVoiceMode(false);
      // The text box mounts on the next render.
      setTimeout(() => input.current?.focus(), 60);
    } else {
      Keyboard.dismiss();
      setVoiceMode(true);
    }
  };

  const stop = async () => {
    if (!task || stopping) {
      return;
    }
    // Drop the live reply now so the page shows stopped at once; the refresh below won't re-follow it.
    haltedRef.current = true;
    setHalted(true);
    stopLive();
    setStopping(true);
    try {
      await boardTaskAction(task.id, 'cancel');
      prev.current = null;
      await refresh();
    } catch (e) {
      haltedRef.current = false;
      setHalted(false);
      showToast(trf('board_action_failed', {error: describeConnectError(e)}));
    } finally {
      setStopping(false);
    }
  };

  const loadOlder = async () => {
    if (!task || loadingOlder) {
      return;
    }
    setLoadingOlder(true);
    // What comes in opens under the button tapped; the page stays where the reader is.
    stick.current = false;
    try {
      const pageNo = olderPage.current + 1;
      const page = await getHistory(task.session_id, task.agent_id || undefined, pageNo, HISTORY_PAGE);
      older.current = joinPages(page.messages ?? [], older.current);
      olderPage.current = pageNo;
      setHasOlder(olderMayMatter(task, page));
      setRounds(toRounds(task, joinPages(older.current, newest.current), approvals));
    } catch (e) {
      showToast(trf('board_action_failed', {error: describeConnectError(e)}));
    } finally {
      setLoadingOlder(false);
    }
  };

  if (!task || gone) {
    return (
      <View style={styles.root}>
        <PageHeader title={trf('board_detail_fallback', {id: taskId})} onBack={navigation.goBack} />
        <EmptyState
          loading={!error && !gone}
          title={gone ? tr('board_gone') : tr('board_load_failed')}
          hint={gone ? undefined : error ?? undefined}
        />
      </View>
    );
  }

  const pending = approvals.filter(a => a.status === 'pending');
  const origin =
    task.source === 'chat'
      ? trf('board_desc_from_chat', {agent: agentName})
      : tr(task.source === 'schedule' ? 'board_desc_from_schedule' : 'board_desc_from_manual');
  const prompt = task.prompt || '';
  const longPrompt = prompt.length > DESC_FOLD;
  const placeholder: MessageKey =
    task.status === 'running' || task.status === 'stopping'
      ? 'board_reply_ph_running'
      : task.status === 'queued' || task.status === 'waiting'
      ? 'board_reply_ph_more'
      : 'board_reply_ph_finished';
  const uploading = attachments.some(a => a.status === 'uploading');
  const ready = attachments.some(a => a.status === 'done');
  const canSend = (!!draft.trim() || ready) && !uploading && !sending;
  // With nothing typed, a task still working offers to stop; typing turns it back into send, to steer it.
  const canStop =
    !draft.trim() &&
    !attachments.length &&
    (task.status === 'running' || task.status === 'queued' || task.status === 'stopping');

  return (
    <View style={styles.root}>
      <PageHeader
        title={taskTitle(task)}
        onBack={navigation.goBack}
        right={
          <IconButton icon={faEllipsis} label={tr('board_info')} onPress={() => navigation.navigate('BoardTaskInfo', {taskId: task.id})} />
        }
      />
      <AvoidKeyboard style={styles.flex}>
        <ScrollView
          ref={scroller}
          contentContainerStyle={styles.body}
          keyboardShouldPersistTaps="handled"
          scrollEventThrottle={32}
          onScroll={e => {
            const {contentOffset, contentSize, layoutMeasurement} = e.nativeEvent;
            stick.current = contentSize.height - contentOffset.y - layoutMeasurement.height < STICK_PX;
          }}
          onContentSizeChange={() => {
            if (stick.current) {
              scroller.current?.scrollToEnd({animated: false});
            }
          }}>
          {pending.length > 0 && (
            <View style={styles.pending}>
              {pending.map(a => (
                <ApprovalCard key={a.id} approval={a} onDecided={() => refresh()} />
              ))}
            </View>
          )}

          <View style={styles.desc}>
            <View style={styles.descHead}>
              <Text style={styles.descTitle}>{tr('board_desc_title')}</Text>
              <Text style={styles.descMeta} numberOfLines={1}>
                {origin} · {stamp(task.created_at)}
              </Text>
            </View>
            {longPrompt && !descOpen ? (
              <Text style={styles.descPlain} numberOfLines={FOLD_LINES}>
                {prompt}
              </Text>
            ) : (
              <Markdown value={prompt} />
            )}
            {longPrompt && (
              <Pressable hitSlop={8} onPress={() => setDescOpen(v => !v)} style={styles.descMore}>
                <Text style={styles.link}>{tr(descOpen ? 'board_desc_less' : 'board_desc_more')}</Text>
                <Icon icon={descOpen ? faChevronUp : faChevronDown} size={9} color={t.accent} />
              </Pressable>
            )}
          </View>

          <Text style={styles.sectionTitle}>{tr('board_activity')}</Text>
          {rounds && hasOlder && (
            <Pressable
              accessibilityRole="button"
              disabled={loadingOlder}
              onPress={loadOlder}
              style={({pressed}) => [styles.older, pressed && styles.olderPressed]}>
              {loadingOlder ? <ActivityIndicator size="small" color={t.t3} /> : <Icon icon={faChevronUp} size={10} color={t.t3} />}
              <Text style={styles.olderText}>{tr('board_activity_older')}</Text>
            </Pressable>
          )}
          {rounds ? (
            <Timeline
              task={task}
              rounds={rounds}
              agentName={agentName}
              live={live}
              halted={halted}
              sent={sent}
              onSentShown={() => setSent(null)}
            />
          ) : (
            <ActivityIndicator style={styles.loading} color={t.t3} />
          )}
        </ScrollView>

        <View style={[styles.composer, {paddingBottom: insets.bottom + 6}]}>
          <View style={styles.composerCard}>
            <AttachmentTray
              items={attachments}
              onRemove={id => useTaskComposerStore.getState().remove(id)}
              onRetry={id => useTaskComposerStore.getState().retry(id, task.session_id, task.agent_id || null)}
            />
            {voiceMode ? (
              <HoldToTalk
                disabled={transcribing || sending || uploading || task.status === 'stopping'}
                waitLabel={
                  transcribing ? tr('chat_transcribing') : uploading ? tr('composer_uploading_a11y') : undefined
                }
                agentId={task.agent_id || ''}
                onRecorded={sendVoice}
              />
            ) : (
              <TextInput
                ref={input}
                value={draft}
                onChangeText={setDraft}
                onContentSizeChange={e => growInput(e.nativeEvent.contentSize.height)}
                onChange={Platform.OS === 'web' ? e => growInput(webContentHeight(e) ?? inputHeight) : undefined}
                placeholder={tr(placeholder)}
                placeholderTextColor={t.t3}
                selectionColor={t.accent}
                cursorColor={t.accent}
                multiline
                style={[styles.input, {height: inputHeight}]}
              />
            )}
            <View style={styles.composerBar}>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={tr('composer_attach_a11y')}
                onPress={() => setAttachOpen(true)}
                hitSlop={4}
                style={({pressed}) => [styles.attach, pressed && styles.pressed]}>
                <Icon icon={faPaperclip} size={17} color={t.t2} />
              </Pressable>
              <View style={styles.barSpacer} />
              {(voiceMode || !draft.trim()) && (
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={voiceMode ? tr('composer_to_keyboard') : tr('composer_to_voice')}
                  onPress={toggleVoice}
                  hitSlop={4}
                  style={({pressed}) => [styles.attach, pressed && styles.pressed]}>
                  <Icon icon={voiceMode ? faKeyboard : faMicrophone} size={18} color={t.t2} />
                </Pressable>
              )}
              {canStop ? (
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={tr('composer_stop')}
                  disabled={task.status === 'stopping' || stopping}
                  onPress={stop}
                  hitSlop={6}
                  style={({pressed}) => [styles.send, styles.stop, pressed && styles.pressed]}>
                  {stopping || task.status === 'stopping' ? (
                    <ActivityIndicator size="small" color={t.onAccent} />
                  ) : (
                    <Icon icon={faStop} size={12} color={t.onAccent} />
                  )}
                </Pressable>
              ) : voiceMode ? null : (
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={tr('board_send')}
                  disabled={!canSend}
                  onPress={() => send()}
                  hitSlop={6}
                  style={({pressed}) => [styles.send, !canSend && styles.sendOff, pressed && styles.pressed]}>
                  {sending ? (
                    <ActivityIndicator size="small" color={t.t3} />
                  ) : (
                    <Icon icon={faArrowUp} size={16} color={canSend ? t.onAccent : t.t3} />
                  )}
                </Pressable>
              )}
            </View>
          </View>
        </View>
      </AvoidKeyboard>

      <AttachSheet
        visible={attachOpen}
        onClose={() => setAttachOpen(false)}
        onPick={pick}
        canTakePhoto={canTakePhoto}
        remaining={MAX_ATTACHMENTS - attachments.length}
      />
      <VoiceOverlay />
      <ToastHost bottom={insets.bottom + 120} />
    </View>
  );
}

type Tone = 'warn' | 'danger' | 'accent' | 'muted';

const OUTCOME: Record<string, {icon: IconDefinition; label: MessageKey; tone: Tone}> = {
  approved: {icon: faCircleCheck, label: 'approval_state_approved', tone: 'accent'},
  rejected: {icon: faCircleXmark, label: 'approval_state_rejected', tone: 'danger'},
  expired: {icon: faCircleMinus, label: 'approval_state_expired', tone: 'muted'},
};

/** What ran, as a task's activity reads on the web: each entry by who made it, the approvals where they were asked, then where it stands. */
function Timeline({
  task,
  rounds,
  agentName,
  live,
  halted,
  sent,
  onSentShown,
}: {
  task: BoardTask;
  rounds: Round[];
  agentName: string;
  /** The reply streaming now, in place of its stored part. */
  live: ChatMessage | null;
  /** The user just pressed Stop: read a working task as stopped until the server confirms. */
  halted: boolean;
  sent: {text: string; at: number} | null;
  onSentShown: () => void;
}) {
  const styles = useStyles();
  const items: React.ReactNode[] = [];
  let lastShownUser = '';
  let lastUser = '';
  let resultId: string | null = null;
  rounds.forEach(r => {
    r.replies.forEach(m => {
      if (!m.peer) {
        resultId = m.id;
      }
    });
  });
  const multi = rounds.length > 1;
  const metaOf = (m: ChatMessage, round: string) => [round, m.createdAt ? clockTime(m.createdAt) : ''].filter(Boolean).join(' · ');
  let livePlaced = false;

  rounds.forEach((r, ri) => {
    if (r.user) {
      lastUser = r.user;
    }
    if (r.user && r.user !== lastShownUser) {
      items.push(<FollowUp key={`user-${ri}`} text={r.user} at={r.userAt} />);
      lastShownUser = r.user;
    }
    const round = multi ? trf('board_round', {n: ri + 1}) : '';
    r.replies.forEach(stored => {
      let m = live && stored.id === live.id ? live : stored;
      if (halted && m.runState === 'running') {
        m = {...m, runState: 'interrupted'};
      }
      livePlaced ||= m === live;
      const result = !live && task.status === 'done' && m.id === resultId;
      items.push(<MessageItem key={m.id} message={m} meta={metaOf(m, round)} badge={result ? tr('board_section_result') : undefined} />);
    });
    r.approvals.forEach(a => items.push(<ApprovalEvent key={`appr-${a.id}`} approval={a} agentName={agentName} />));
  });

  const pendingText = userText(task.pending_display);
  const sentText = sent && !lastUser.includes(sent.text) ? sent : null;
  useEffect(() => {
    if (sent && lastUser.includes(sent.text)) {
      onSentShown();
    }
  }, [sent, lastUser, onSentShown]);
  if (pendingText && pendingText !== lastShownUser && pendingText !== lastUser) {
    items.push(<FollowUp key="pending" text={pendingText} queued />);
  } else if (sentText && sentText.text !== pendingText) {
    items.push(<FollowUp key="sent" text={sentText.text} at={sentText.at} />);
  }
  if (live && !livePlaced) {
    items.push(<MessageItem key={live.id} message={live} meta={metaOf(live, multi ? trf('board_round', {n: rounds.length}) : '')} />);
  }

  if (task.status === 'queued' && !live && !halted) {
    items.push(<Notice key="tail" icon={faHourglassHalf} text={tr('board_detail_queued')} />);
  } else if (task.status === 'running' && !live && !halted) {
    items.push(<Notice key="tail" spinner text={tr('board_detail_running')} />);
  } else if (task.status === 'stopping' || (halted && isActive(task.status))) {
    items.push(<Notice key="tail" spinner text={tr('board_status_stopping')} />);
  } else if (isStopped(task, rounds.reduce((n, r) => n + r.approvals.filter(a => a.status === 'pending').length, 0))) {
    items.push(<EventRow key="tail" icon={faHand} tone="warn" line={tr('board_event_stopped')} at={task.updated_at} />);
  } else if (task.status === 'failed') {
    items.push(
      <EventRow key="tail" icon={faCircleXmark} tone="danger" line={tr('board_event_failed')} at={task.finished_at || task.updated_at}>
        {!!task.error && (
          <View style={styles.errorBox}>
            <Text style={styles.errorText} selectable>
              {task.error}
            </Text>
          </View>
        )}
      </EventRow>,
    );
  } else if (task.status === 'cancelled') {
    items.push(
      <EventRow key="tail" icon={faBan} tone="muted" line={tr('board_event_cancelled')} at={task.finished_at || task.updated_at} />,
    );
  }

  if (!items.length) {
    return <Text style={styles.none}>{tr('board_no_transcript')}</Text>;
  }
  return <View style={styles.timeline}>{items}</View>;
}

/** A follow-up the user sent, as an entry like the Agent's: who and when over a card. */
function FollowUp({text, at, queued}: {text: string; at?: number; queued?: boolean}) {
  const t = useTheme();
  const styles = useStyles();
  const {text: body, attachments: files} = splitAttachments(text);
  const when = queued ? tr('board_reply_waiting') : at ? clockTime(at) : '';
  return (
    <View style={styles.item}>
      <View style={styles.userAvatar}>
        <Icon icon={faUser} size={11} color={t.t3} />
      </View>
      <View style={styles.flex}>
        <View style={styles.itemHead}>
          <Text style={styles.itemWho}>{tr('board_you')}</Text>
          <Text style={styles.itemMeta}>{[tr('board_followup'), when].filter(Boolean).join(' · ')}</Text>
          {queued && <Icon icon={faClock} size={10} color={t.t4} />}
        </View>
        <View style={[styles.userCard, queued && styles.userCardQueued]}>
          {!!files?.length && (
            <View style={styles.userFiles}>
              {files.map((f, i) =>
                f.kind === 'image' ? (
                  <Pressable
                    key={`${f.path}-${i}`}
                    accessibilityRole="imagebutton"
                    accessibilityLabel={trf('chat_view_image', {name: f.name})}
                    onPress={() => useImageViewer.getState().show({name: f.name, kind: 'image', rawUrl: serverFileUrl(f.path)})}>
                    <Image source={{uri: f.previewUri}} style={styles.userImage} resizeMethod="resize" />
                  </Pressable>
                ) : (
                  <Pressable
                    key={`${f.path}-${i}`}
                    accessibilityRole="button"
                    accessibilityLabel={trf('file_open_named', {path: f.name})}
                    onPress={() => openFileRef(f.path)}
                    style={styles.userFile}>
                    <Text style={styles.userFileName} numberOfLines={1} ellipsizeMode="middle">
                      {f.name}
                    </Text>
                  </Pressable>
                ),
              )}
            </View>
          )}
          {!!body && (
            <Text style={styles.userText} selectable>
              {body}
            </Text>
          )}
        </View>
      </View>
    </View>
  );
}

/** Something that happened to the task rather than a message: an icon in the avatar column, a line, then any detail. */
function EventRow({
  icon,
  tone,
  line,
  at,
  spinner,
  children,
}: {
  icon?: IconDefinition;
  tone: Tone;
  line: string;
  at?: number;
  spinner?: boolean;
  children?: React.ReactNode;
}) {
  const t = useTheme();
  const styles = useStyles();
  const [bg, fg] =
    tone === 'warn'
      ? [t.warnSoft, t.warn]
      : tone === 'danger'
      ? [t.dangerSoft, t.danger]
      : tone === 'accent'
      ? [t.accentSoft, t.accent]
      : [t.bg2, t.t3];
  return (
    <View style={styles.item}>
      <View style={[styles.eventIcon, {backgroundColor: bg}]}>
        {spinner ? <ActivityIndicator size="small" color={fg} /> : icon && <Icon icon={icon} size={11} color={fg} />}
      </View>
      <View style={styles.flex}>
        <View style={styles.eventLine}>
          <Text style={styles.eventText} numberOfLines={2}>
            {line}
          </Text>
          {!!at && <Text style={styles.eventTime}>{relTime(at)}</Text>}
        </View>
        {children}
      </View>
    </View>
  );
}

function ApprovalEvent({approval, agentName}: {approval: TaskApproval; agentName: string}) {
  const t = useTheme();
  const styles = useStyles();
  const asked = trf('approval_asked', {agent: agentName});
  if (approval.status === 'pending') {
    return <EventRow icon={faHand} tone="warn" line={approval.label ? `${asked} · ${approval.label}` : asked} at={approval.created_at} />;
  }
  const outcome = OUTCOME[approval.status] ?? OUTCOME.expired;
  const color = outcome.tone === 'accent' ? t.accent : outcome.tone === 'danger' ? t.danger : t.t4;
  const said = [
    tr(outcome.label),
    approval.choice ?? '',
    viaLabel(approval.decided_via),
    approval.decided_at ? relTime(approval.decided_at) : '',
  ]
    .filter(Boolean)
    .join(' · ');
  return (
    <EventRow icon={faHand} tone={outcome.tone} line={asked} at={approval.created_at}>
      <View style={styles.eventCard}>
        <Text style={styles.eventTitle}>{approval.label}</Text>
        {!!approval.summary && (
          <Text style={styles.eventSummary} numberOfLines={4}>
            {approval.summary}
          </Text>
        )}
        <View style={styles.eventOutcome}>
          <Icon icon={outcome.icon} size={11} color={color} />
          <Text style={[styles.eventOutcomeText, {color}]}>{said}</Text>
        </View>
        {!!approval.decision_note && <Text style={styles.eventNote}>{approval.decision_note}</Text>}
      </View>
    </EventRow>
  );
}

function Notice({icon, spinner, text}: {icon?: IconDefinition; spinner?: boolean; text: string}) {
  return <EventRow icon={icon} spinner={spinner} tone="muted" line={text} />;
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  flex: {flex: 1, minWidth: 0},
  pressed: {opacity: 0.6},
  link: {fontSize: 13, color: t.accent},
  body: {paddingBottom: 24},
  pending: {gap: 10, paddingHorizontal: 14, paddingTop: 8},
  desc: {marginHorizontal: 18, paddingTop: 8, paddingBottom: 16, borderBottomWidth: 1, borderBottomColor: t.line1},
  descHead: {flexDirection: 'row', alignItems: 'baseline', gap: 8, marginBottom: 8},
  descTitle: {fontSize: 13, fontWeight: '600', color: t.t2},
  descMeta: {flex: 1, fontSize: 12, color: t.t4, textAlign: 'right'},
  descPlain: {fontSize: 15, lineHeight: 23, color: t.t1},
  descMore: {flexDirection: 'row', alignItems: 'center', gap: 5, alignSelf: 'flex-start', paddingTop: 8},
  sectionTitle: {fontSize: 13, fontWeight: '600', color: t.t2, paddingHorizontal: 18, paddingTop: 18},
  older: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    alignSelf: 'center',
    gap: 6,
    minHeight: 36,
    paddingHorizontal: 14,
    marginTop: 10,
    borderRadius: 18,
    backgroundColor: t.bg2,
  },
  olderPressed: {opacity: 0.6},
  olderText: {fontSize: 13, color: t.t2},
  loading: {paddingVertical: 24},
  none: {fontSize: 14, color: t.t4, paddingHorizontal: 18, paddingVertical: 12},
  timeline: {paddingBottom: 4},
  item: {flexDirection: 'row', alignItems: 'flex-start', gap: 10, paddingHorizontal: 14, paddingTop: 16},
  userAvatar: {
    width: AVATAR,
    height: AVATAR,
    marginTop: 1,
    borderRadius: AVATAR / 2,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.bg2,
  },
  itemHead: {flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 4, marginLeft: 2},
  itemWho: {fontSize: 11.5, fontWeight: '500', color: t.t3},
  itemMeta: {fontSize: 11.5, color: t.t4, fontVariant: ['tabular-nums']},
  userCard: {
    paddingHorizontal: 13,
    paddingVertical: 11,
    borderRadius: 18,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.bg1,
  },
  userCardQueued: {borderStyle: 'dashed', backgroundColor: 'transparent'},
  userText: {fontSize: 15, lineHeight: 22, color: t.t1},
  userFiles: {flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 8},
  userImage: {width: 96, height: 96, borderRadius: 10, backgroundColor: t.bg2},
  userFile: {maxWidth: 220, paddingHorizontal: 10, paddingVertical: 7, borderRadius: 10, backgroundColor: t.bg2},
  userFileName: {fontSize: 13, color: t.t2},
  eventIcon: {width: AVATAR, height: AVATAR, borderRadius: AVATAR / 2, alignItems: 'center', justifyContent: 'center'},
  eventLine: {flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: AVATAR},
  eventText: {flex: 1, fontSize: 13, color: t.t2},
  eventTime: {fontSize: 12, color: t.t4, fontVariant: ['tabular-nums']},
  eventCard: {
    marginTop: 6,
    padding: 12,
    borderRadius: radius.sm,
    backgroundColor: t.bg1,
    borderWidth: 1,
    borderColor: t.line1,
  },
  eventTitle: {fontSize: 14, fontWeight: '600', color: t.t1},
  eventSummary: {fontSize: 13, lineHeight: 19, color: t.t3, marginTop: 4},
  eventOutcome: {flexDirection: 'row', alignItems: 'center', gap: 5, marginTop: 8},
  eventOutcomeText: {fontSize: 12, fontWeight: '500'},
  eventNote: {fontSize: 13, lineHeight: 19, color: t.t2, marginTop: 6},
  errorBox: {marginTop: 6, padding: 12, borderRadius: radius.sm, backgroundColor: t.dangerSoft},
  errorText: {fontSize: 13, lineHeight: 20, color: t.danger},
  composer: {paddingHorizontal: 12, paddingTop: 6, backgroundColor: t.bg0},
  composerCard: {
    borderRadius: 26,
    backgroundColor: t.isDark ? t.bg2 : t.card,
    borderWidth: 1,
    borderColor: t.line2,
    shadowColor: '#000',
    shadowOpacity: t.isDark ? 0 : 0.05,
    shadowRadius: 10,
    shadowOffset: {width: 0, height: 2},
    elevation: t.isDark ? 0 : 2,
  },
  input: {
    marginHorizontal: 18,
    marginTop: 14,
    marginBottom: 2,
    padding: 0,
    fontSize: 16,
    lineHeight: INPUT_LINE,
    color: t.t1,
    textAlignVertical: 'top',
  },
  composerBar: {flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 8, paddingTop: 4, paddingBottom: 8},
  barSpacer: {flex: 1},
  attach: {width: 38, height: 38, borderRadius: 19, alignItems: 'center', justifyContent: 'center'},
  send: {width: 38, height: 38, borderRadius: 19, marginRight: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: t.green},
  sendOff: {backgroundColor: t.bg3},
  stop: {backgroundColor: t.t4},
}));
