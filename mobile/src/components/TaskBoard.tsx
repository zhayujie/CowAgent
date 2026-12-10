import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import {
  faArrowRight,
  faCircleCheck,
  faCircleExclamation,
  faCirclePlay,
  faCircleStop,
  faCircleXmark,
  faClock,
  faCodeCompare,
  faCommentDots,
  faHand,
  faHandPointer,
  faHourglassHalf,
  faLayerGroup,
  faListCheck,
  faRotate,
  faShieldHalved,
  faSitemap,
} from '@fortawesome/free-solid-svg-icons';
import {useIsFocused, useNavigation} from '@react-navigation/native';
import type {StackNavigationProp} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {ActivityIndicator, Pressable, RefreshControl, SectionList, Text, View, type StyleProp, type TextStyle} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getBoardTasks} from '../api/cowApi';
import {tr, trf, type MessageKey} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {BoardStatus, BoardTask, TaskApproval} from '../protocol/resources';
import {useAgentStore} from '../store/agentStore';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore, useTaskLive} from '../store/taskInboxStore';
import {keepCards, keepView, peekView} from '../store/viewCache';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {isActive, isStopped, relTime, sourceLabel, statusLabel, taskDuration, taskTitle} from '../utils/board';
import {useForeground} from '../utils/useForeground';
import {AgentAvatar} from './AgentAvatar';
import {Icon} from './Icon';
import {IconTabs, StatusDot} from './TaskParts';
import {showToast} from './Toast';
import {EmptyState} from './ui';

/** The console's lanes, in its order. */
const LANES: {key: string; statuses: BoardStatus[]; label: MessageKey; empty: MessageKey; icon: IconDefinition; days?: number}[] = [
  {key: 'queued', statuses: ['queued'], label: 'board_lane_queued', empty: 'board_lane_empty_queued', icon: faHourglassHalf},
  {key: 'running', statuses: ['running', 'stopping'], label: 'board_lane_running', empty: 'board_lane_empty_running', icon: faCirclePlay},
  {key: 'waiting', statuses: ['waiting'], label: 'board_lane_waiting', empty: 'board_lane_empty_waiting', icon: faHand},
  // Finished lanes keep their recent end; a failure stays longer, it still wants a look.
  {key: 'done', statuses: ['done'], label: 'board_lane_done', empty: 'board_lane_empty_done', icon: faCircleCheck, days: 7},
  {
    key: 'failed',
    statuses: ['failed', 'cancelled'],
    label: 'board_lane_failed',
    empty: 'board_lane_empty_failed',
    icon: faCircleXmark,
    days: 30,
  },
];
const ALL = 'all';
export const SOURCE_ICONS: Record<string, IconDefinition> = {
  manual: faHandPointer,
  chat: faCommentDots,
  schedule: faClock,
  task: faSitemap,
};
const FINISHED_LIMIT = 30;
/** All lanes at once, a finished one shows only its latest few; picked on its own, it pages on. */
const FINISHED_PREVIEW = 10;
/** Queued, running and waiting tasks are few; past this the board would be no board. */
const ACTIVE_LIMIT = 100;
const BOARD_VIEW = 'board';
const DAY_S = 86_400;

interface BoardView {
  tasks: BoardTask[];
  /** Finished in each finished lane's window, beyond the few listed. */
  totals: Record<string, number>;
}

interface LanePage {
  tasks: BoardTask[];
  /** Where its next page starts; null at the end, absent on a server that cannot say. */
  cursor?: string | null;
  total: number;
}

/** One lane on its own: a finished one within its window, a page at a time. */
const laneQuery = (lane: (typeof LANES)[number]) =>
  lane.days
    ? {status: lane.statuses.join(','), limit: FINISHED_LIMIT, finishedAfter: Math.floor(Date.now() / 1000 - lane.days * DAY_S)}
    : {status: lane.statuses.join(','), limit: ACTIVE_LIMIT};

/** A sync conflict belongs to no task, yet waits on the user like one. */
type BoardItem = BoardTask | {conflict: TaskApproval};

const isConflictItem = (x: BoardItem): x is {conflict: TaskApproval} => 'conflict' in x;

interface Lane {
  key: string;
  title: string;
  empty: MessageKey;
  icon: IconDefinition;
  statuses: BoardStatus[];
  total: number;
  data: BoardItem[];
}

/** Background tasks in one column of sections, the ones that need the user first. */
export function TaskBoard({active}: {active: boolean}) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const navigation = useNavigation<StackNavigationProp<RootStackParamList>>();
  const focused = useIsFocused();
  const [cached] = useState(() => peekView<BoardView>(BOARD_VIEW));
  const [tasks, setTasks] = useState<BoardTask[] | null>(cached?.tasks ?? null);
  const [totals, setTotals] = useState<Record<string, number>>(cached?.totals ?? {});
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const approvals = useTaskInboxStore(s => s.approvals);
  const version = useTaskInboxStore(s => s.version);
  const agents = useAgentStore(s => s.agents);
  const defaultId = useAgentStore(s => s.defaultId);
  const seq = useRef(0);

  const load = useCallback(async () => {
    const mine = ++seq.current;
    try {
      // A finished lane lists only its latest few, and counts the rest within its window on the server.
      const now = Date.now() / 1000;
      const finished = LANES.filter(l => l.days);
      const [open, ...ends] = await Promise.all([
        getBoardTasks({status: 'queued,running,stopping,waiting', limit: ACTIVE_LIMIT}),
        ...finished.map(l => getBoardTasks({...laneQuery(l), limit: FINISHED_PREVIEW})),
      ]);
      if (mine !== seq.current) {
        return;
      }
      const list = [open, ...ends].flatMap(p => p.tasks);
      const nextTotals: Record<string, number> = {};
      finished.forEach((l, i) => {
        const since = now - (l.days ?? 0) * DAY_S;
        // A server that ignores the window counts every one ever finished.
        if (ends[i].tasks.every(x => (x.finished_at || x.updated_at) >= since)) {
          nextTotals[l.key] = ends[i].total;
        }
      });
      keepView<BoardView>(BOARD_VIEW, {tasks: list, totals: nextTotals});
      keepCards(list);
      setTasks(list);
      setTotals(nextTotals);
      setError(null);
    } catch (e) {
      if (mine === seq.current) {
        setError(describeConnectError(e));
      }
    }
  }, []);

  const [shown, setShown] = useState(ALL);
  /** The lane picked, as asked for on its own: a finished one pages on past what the board keeps. */
  const [pages, setPages] = useState<Record<string, LanePage>>({});
  const [switching, setSwitching] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const laneSeq = useRef(0);
  /** The lane's first page is on its way; paging waits for it, as its answer replaces the lane. */
  const laneLoading = useRef(false);
  /** The `laneSeq` a page further on was asked for under, or 0; one at a time. */
  const paging = useRef(0);

  const loadLane = useCallback(async (key: string, quiet = false) => {
    const lane = LANES.find(l => l.key === key);
    if (!lane) {
      return;
    }
    const mine = ++laneSeq.current;
    laneLoading.current = true;
    setLoadingMore(false);
    if (!quiet) {
      setSwitching(true);
    }
    try {
      const page = await getBoardTasks(laneQuery(lane));
      if (mine !== laneSeq.current) {
        return;
      }
      keepCards(page.tasks);
      setPages(p => ({...p, [key]: {tasks: page.tasks, cursor: page.cursor, total: page.total}}));
      setError(null);
    } catch (e) {
      if (mine === laneSeq.current && !quiet) {
        showToast(trf('board_action_failed', {error: describeConnectError(e)}));
      }
    } finally {
      if (mine === laneSeq.current) {
        laneLoading.current = false;
        setSwitching(false);
      }
    }
  }, []);

  const pick = (key: string) => {
    setShown(key);
    if (key === ALL) {
      laneSeq.current++;
      laneLoading.current = false;
      setLoadingMore(false);
      setSwitching(true);
      load().finally(() => setSwitching(false));
    } else {
      loadLane(key);
    }
  };

  const more = async () => {
    const lane = LANES.find(l => l.key === shown);
    const page = pages[shown];
    const mine = laneSeq.current;
    if (!lane?.days || !page?.cursor || laneLoading.current || paging.current === mine) {
      return;
    }
    paging.current = mine;
    setLoadingMore(true);
    const key = shown;
    try {
      const next = await getBoardTasks({...laneQuery(lane), before: page.cursor});
      if (mine !== laneSeq.current) {
        return;
      }
      keepCards(next.tasks);
      setPages(p => {
        const kept = p[key]?.tasks ?? [];
        const seen = new Set(kept.map(x => x.id));
        return {
          ...p,
          [key]: {tasks: [...kept, ...next.tasks.filter(x => !seen.has(x.id))], cursor: next.cursor, total: next.total},
        };
      });
    } catch {
      // The next scroll asks again.
    } finally {
      if (paging.current === mine) {
        paging.current = 0;
      }
      if (mine === laneSeq.current) {
        setLoadingMore(false);
      }
    }
  };

  const live = active && focused;
  useTaskLive(live);
  useEffect(() => {
    if (live) {
      useTaskInboxStore
        .getState()
        .load()
        .catch(() => undefined);
    }
  }, [live]);
  // On showing, and whenever the summary says something moved; a lane paged further keeps its place.
  const pagedFar = (pages[shown]?.tasks.length ?? 0) > FINISHED_LIMIT;
  const refreshAll = useCallback(() => {
    load();
    if (shown !== ALL && !pagedFar) {
      loadLane(shown, true);
    }
  }, [load, loadLane, shown, pagedFar]);
  useEffect(() => {
    if (live) {
      refreshAll();
    }
    // Only showing and the summary moving ask again; picking a lane loads it itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, version]);
  useForeground(refreshAll, live);

  const byTask = useMemo(() => {
    const map = new Map<number, TaskApproval[]>();
    approvals.forEach(a => map.set(a.task_id, [...(map.get(a.task_id) ?? []), a]));
    return map;
  }, [approvals]);
  const conflicts = useMemo(() => approvals.filter(a => a.kind === 'asset_conflict' && !a.task_id), [approvals]);

  const lanes = useMemo((): Lane[] => {
    const now = Date.now() / 1000;
    return LANES.map(lane => {
      const own = lane.key === shown ? pages[lane.key] : undefined;
      let items = (own?.tasks ?? tasks ?? []).filter(x => lane.statuses.includes(x.status));
      if (lane.key === 'queued') {
        items = items.slice().reverse();
      }
      if (lane.days) {
        const since = now - lane.days * DAY_S;
        items = items.filter(x => (x.finished_at || x.updated_at) >= since);
      }
      const extra = lane.key === 'waiting' ? conflicts.map(conflict => ({conflict})) : [];
      return {
        key: lane.key,
        icon: lane.icon,
        title: tr(lane.label),
        empty: lane.empty,
        statuses: lane.statuses,
        total: Math.max(totals[lane.key] ?? 0, items.length) + extra.length,
        data: [...extra, ...(lane.days && !own ? items.slice(0, FINISHED_PREVIEW) : items)],
      };
    });
  }, [tasks, totals, pages, shown, conflicts]);

  const picked = lanes.find(l => l.key === shown);
  const sections = picked ? [picked].filter(l => l.data.length > 0) : lanes.filter(l => l.data.length > 0);
  const showOwner = agents.length > 1;
  const busy = switching && !refreshing;

  return (
    <View style={styles.root}>
      <IconTabs
        value={shown}
        onChange={pick}
        items={[
          {key: ALL, icon: faLayerGroup, label: tr('common_all'), count: lanes.reduce((n, l) => n + l.total, 0)},
          ...lanes.map(l => ({key: l.key, icon: l.icon, label: l.title, count: l.total, alert: l.key === 'waiting'})),
        ]}
      />
      <SectionList
        key={shown}
        sections={sections}
        keyExtractor={x => (isConflictItem(x) ? `conflict-${x.conflict.id}` : String(x.id))}
        stickySectionHeadersEnabled={false}
        contentContainerStyle={[styles.list, {paddingBottom: insets.bottom + 24}]}
        renderSectionHeader={({section}) =>
          picked ? null : (
            <View style={styles.laneHead}>
              <StatusDot status={section.statuses[0]} size={6} />
              <Text style={styles.laneTitle}>{section.title}</Text>
              <Text style={[styles.laneCount, section.key === 'waiting' && styles.laneCountWarn]}>{section.total}</Text>
            </View>
          )
        }
        renderItem={({item, section}) => {
          if (isConflictItem(item)) {
            return (
              <ConflictCard
                approval={item.conflict}
                onPress={() => navigation.navigate('AssetsConflict', {approvalId: item.conflict.id})}
              />
            );
          }
          const owner = showOwner ? agents.find(a => a.id === item.agent_id) ?? agents.find(a => a.id === defaultId) : undefined;
          return (
            <BoardCard
              task={item}
              showStatus={section.statuses.length > 1}
              approvals={byTask.get(item.id) ?? []}
              owner={owner ? <AgentAvatar agent={owner} isDefault={owner.id === defaultId} size={16} /> : null}
              onPress={() => navigation.navigate('BoardTask', {taskId: item.id})}
            />
          );
        }}
        renderSectionFooter={({section}) =>
          !picked && section.total > section.data.length ? (
            <Pressable
              accessibilityRole="button"
              onPress={() => pick(section.key)}
              style={({pressed}) => [styles.laneMore, pressed && styles.pressed]}>
              <Text style={styles.laneMoreText}>{trf('board_lane_more', {count: section.total})}</Text>
              <Icon icon={faArrowRight} size={10} color={t.t3} />
            </Pressable>
          ) : null
        }
        onEndReachedThreshold={0.4}
        onEndReached={picked ? more : undefined}
        ListHeaderComponent={busy && sections.length > 0 ? <ActivityIndicator style={styles.switching} color={t.t3} /> : null}
        ListFooterComponent={loadingMore ? <ActivityIndicator style={styles.switching} color={t.t3} /> : null}
        ListEmptyComponent={
          busy ? (
            <EmptyState loading title="" />
          ) : error || !tasks?.length ? (
            <EmptyState
              icon={error ? undefined : faListCheck}
              loading={!tasks && !error}
              title={error ? tr('board_load_failed') : tr('board_empty')}
              hint={error ?? tr('board_empty_hint')}
            />
          ) : (
            <EmptyState icon={faListCheck} title={tr(picked ? picked.empty : 'board_recent_empty')} />
          )
        }
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={async () => {
              setRefreshing(true);
              await Promise.all([load(), shown === ALL ? undefined : loadLane(shown, true)]);
              setRefreshing(false);
            }}
            tintColor={t.t3}
            colors={[t.green]}
          />
        }
      />
    </View>
  );
}

/**
 * What a task is: its title, then what it waits on, why it failed or what it came
 * back with, and a foot of who has it, where it came from and when. `showStatus`
 * names the status too, for a list not already split by it. The number is left to
 * the detail page.
 */
export function BoardCard({
  task,
  approvals = [],
  owner,
  showStatus,
  onPress,
}: {
  task: BoardTask;
  approvals?: TaskApproval[];
  owner?: React.ReactNode;
  showStatus?: boolean;
  onPress: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const running = task.status === 'running';
  const muted = task.status === 'cancelled';
  const when = running
    ? ''
    : approvals.length > 1
    ? trf('board_pending_n', {n: approvals.length})
    : relTime(isActive(task.status) ? task.started_at || task.created_at : task.finished_at || task.updated_at);
  const asks = approvals
    .map(a => a.label)
    .filter(Boolean)
    .join(tr('chat_names_sep'));
  const stopped = isStopped(task, approvals.length);
  const waiting = task.status === 'waiting' && !stopped;
  const failed = task.status === 'failed' && !!task.error;
  const preview = task.status === 'done' ? task.result_preview || '' : '';
  const callout = failed
    ? {icon: faCircleExclamation, color: t.danger, style: styles.calloutError, text: task.error}
    : waiting
    ? {icon: faShieldHalved, color: t.warn, style: styles.calloutWait, text: statusLabel('waiting') + (asks ? ` · ${asks}` : '')}
    : stopped
    ? {icon: faHand, color: t.warn, style: styles.calloutWait, text: tr('board_status_stopped')}
    : task.status === 'stopping'
    ? {icon: faCircleStop, color: t.t3, style: styles.calloutMuted, text: statusLabel('stopping')}
    : null;

  return (
    <Pressable accessibilityRole="button" onPress={onPress} style={({pressed}) => [styles.card, pressed && styles.cardPressed]}>
      <Text style={[styles.cardTitle, muted && styles.muted]} numberOfLines={2}>
        {taskTitle(task)}
      </Text>
      {callout && (
        <View style={[styles.callout, callout.style]}>
          <View style={styles.calloutIcon}>
            <Icon icon={callout.icon} size={12} color={callout.color} />
          </View>
          <Text style={[styles.calloutText, {color: callout.color}]} numberOfLines={2}>
            {callout.text}
          </Text>
        </View>
      )}
      {!!preview && (
        <Text style={styles.detail} numberOfLines={2}>
          {preview}
        </Text>
      )}
      <View style={styles.cardFoot}>
        {owner}
        <View style={styles.footItem}>
          <Icon icon={SOURCE_ICONS[task.source] ?? faHandPointer} size={11} color={t.t4} />
          <Text style={styles.footText}>{sourceLabel(task.source)}</Text>
        </View>
        {showStatus && (
          <View style={styles.footItem}>
            <StatusDot status={task.status} size={6} />
            <Text style={[styles.footText, task.status === 'failed' && {color: t.danger}]}>{statusLabel(task.status)}</Text>
          </View>
        )}
        {running ? <Elapsed task={task} style={[styles.cardWhen, styles.cardWhenLive]} /> : <Text style={styles.cardWhen}>{when}</Text>}
      </View>
    </Pressable>
  );
}

function ConflictCard({approval, onPress}: {approval: TaskApproval; onPress: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const summary = (approval.summary || '').replace(/`/g, '');
  return (
    <Pressable accessibilityRole="button" onPress={onPress} style={({pressed}) => [styles.card, pressed && styles.cardPressed]}>
      <Text style={styles.cardTitle} numberOfLines={2}>
        {String(approval.payload?.path || approval.label || '')}
      </Text>
      <View style={[styles.callout, styles.calloutWait]}>
        <View style={styles.calloutIcon}>
          <Icon icon={faCodeCompare} size={12} color={t.warn} />
        </View>
        <Text style={[styles.calloutText, {color: t.warn}]} numberOfLines={2}>
          {tr('assets_conflict_title') + (summary ? ` · ${summary}` : '')}
        </Text>
      </View>
      <View style={styles.cardFoot}>
        <View style={styles.footItem}>
          <Icon icon={faRotate} size={11} color={t.t4} />
          <Text style={styles.footText}>{tr('sync_title')}</Text>
        </View>
        <Text style={styles.cardWhen}>{relTime(approval.created_at)}</Text>
      </View>
    </Pressable>
  );
}

/** How long a running task has been at it, counted here rather than asked for. */
function Elapsed({task, style}: {task: BoardTask; style: StyleProp<TextStyle>}) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return <Text style={style}>{taskDuration(task, now)}</Text>;
}

const useStyles = makeStyles(t => ({
  root: {flex: 1},
  list: {flexGrow: 1, paddingTop: 4},
  pressed: {opacity: 0.6},
  laneHead: {flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 18, paddingTop: 18, paddingBottom: 8},
  laneTitle: {fontSize: 13, fontWeight: '600', color: t.t2},
  laneCount: {fontSize: 12, color: t.t4, fontVariant: ['tabular-nums']},
  laneCountWarn: {color: t.warn, fontWeight: '600'},
  card: {
    marginHorizontal: 14,
    marginBottom: 8,
    padding: 14,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
  },
  cardPressed: {backgroundColor: t.bg1},
  cardFoot: {flexDirection: 'row', alignItems: 'center', gap: 12, marginTop: 10},
  footItem: {flexDirection: 'row', alignItems: 'center', gap: 4},
  footText: {fontSize: 12, color: t.t3},
  cardWhen: {marginLeft: 'auto', fontSize: 12, color: t.t4, fontVariant: ['tabular-nums']},
  cardWhenLive: {color: t.run},
  cardTitle: {fontSize: 15, lineHeight: 22, fontWeight: '600', color: t.t1},
  muted: {color: t.t3},
  detail: {fontSize: 13, lineHeight: 19, color: t.t3, marginTop: 4},
  callout: {flexDirection: 'row', gap: 6, marginTop: 8, paddingHorizontal: 10, paddingVertical: 7, borderRadius: radius.sm},
  calloutWait: {backgroundColor: t.warnSoft},
  calloutError: {backgroundColor: t.dangerSoft},
  calloutMuted: {backgroundColor: t.bg2},
  calloutIcon: {marginTop: 3},
  calloutText: {flex: 1, fontSize: 13, lineHeight: 19},
  laneMore: {flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, paddingVertical: 10, marginBottom: 4},
  laneMoreText: {fontSize: 13, color: t.t2},
  switching: {paddingVertical: 14},
}));
