import {
  faArrowDownWideShort,
  faCalendarDays,
  faCalendarWeek,
  faClock,
  faClockRotateLeft,
  faList,
  faListCheck,
  faPlay,
  faPlus,
} from '@fortawesome/free-solid-svg-icons';
import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import {useFocusEffect, useIsFocused} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {ActivityIndicator, FlatList, Pressable, RefreshControl, StyleSheet, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getScheduledTasks, runTaskNow, toggleScheduledTask} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {Icon} from '../components/Icon';
import {ScheduleWeek} from '../components/ScheduleWeek';
import {TaskBoard} from '../components/TaskBoard';
import {ConfirmSheet, Toggle} from '../components/settings';
import {showToast, ToastHost} from '../components/Toast';
import {SwipeTabs} from '../components/SwipeTabs';
import {EmptyState, IconButton, PageHeader, Segmented} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {ScheduledTask} from '../protocol/resources';
import {useScheduleRuns} from '../scheduler/deliveries';
import {syncReminders} from '../scheduler/reminders';
import {useAgentStore} from '../store/agentStore';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore} from '../store/taskInboxStore';
import {useTaskViewStore} from '../store/taskViewStore';
import {keepView, peekView} from '../store/viewCache';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {fullTime, toDate} from '../utils/format';
import {useForeground} from '../utils/useForeground';

type Props = StackScreenProps<RootStackParamList, 'Tasks'>;
type Tab = 'board' | 'tasks';
const TABS: readonly Tab[] = ['tasks'];
/** With background tasks on, the board leads. */
const BOARD_TABS: readonly Tab[] = ['board', 'tasks'];
const SCHEDULES_VIEW = 'schedules';

const contentOf = (task: ScheduledTask) => task.action?.content || task.action?.task_description || '';

/**
 * Soonest first. A paused task, or one with no next run, goes last in the order the
 * server gave, which is newest first.
 */
function byNextRun(tasks: ScheduledTask[]): ScheduledTask[] {
  const at = (x: ScheduledTask) => (x.enabled ? toDate(x.next_run_at ?? null)?.getTime() ?? Infinity : Infinity);
  return tasks
    .map((task, i) => ({task, i, at: at(task), off: !task.enabled}))
    .sort((a, b) => Number(a.off) - Number(b.off) || a.at - b.at || a.i - b.i)
    .map(x => x.task);
}

/** Week or list: a small switch of its own, so it doesn't stack a second full-width bar under the tabs. */
function ViewSwitch<K extends string>({
  items,
  value,
  onChange,
}: {
  items: {key: K; icon: IconDefinition; label: string}[];
  value: K;
  onChange: (key: K) => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <View style={styles.switchRow} accessibilityRole="tablist">
      <View style={styles.switch}>
        {items.map(item => {
          const active = item.key === value;
          return (
            <Pressable
              key={item.key}
              accessibilityRole="tab"
              accessibilityState={{selected: active}}
              onPress={() => onChange(item.key)}
              style={[styles.switchItem, active && styles.switchItemActive]}>
              <Icon icon={item.icon} size={12} color={active ? t.accent : t.t3} />
              <Text style={[styles.switchText, active && styles.switchTextActive]}>{item.label}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

export function TasksScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const boardOn = useTaskInboxStore(s => s.enabled) === true;
  const asked = route.params?.tab;
  const savedTab = useTaskViewStore(s => s.tab);
  const view = useTaskViewStore(s => s.view);
  const setView = useTaskViewStore(s => s.setView);
  const [tab, setTabState] = useState<Tab>(asked ?? savedTab ?? (boardOn ? 'board' : 'tasks'));
  const [order, setOrder] = useState<'created' | 'next'>('created');
  const chose = useRef(!!asked);
  const setTab = useCallback((next: Tab) => {
    chose.current = true;
    setTabState(next);
    useTaskViewStore.getState().setTab(next);
  }, []);

  useEffect(() => {
    if (asked) {
      setTabState(asked);
    }
  }, [asked]);
  // Learned after opening: the board shows up, or goes when the server has none.
  useEffect(() => {
    if (boardOn && !chose.current) {
      setTabState(useTaskViewStore.getState().tab ?? 'board');
    } else if (!boardOn && tab === 'board') {
      setTabState('tasks');
    }
  }, [boardOn, tab]);
  const [tasks, setTasks] = useState<ScheduledTask[]>(() => peekView<ScheduledTask[]>(SCHEDULES_VIEW) ?? []);
  const [loading, setLoading] = useState(() => !peekView(SCHEDULES_VIEW));
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmRun, setConfirmRun] = useState<ScheduledTask | null>(null);
  const [runningId, setRunningId] = useState('');
  const agents = useAgentStore(s => s.agents);
  const defaultId = useAgentStore(s => s.defaultId);
  const ownerOf = (task: ScheduledTask) => (agents.length > 1 && task.agent_id ? agents.find(a => a.id === task.agent_id) : undefined);

  const load = useCallback(async (refresh = false) => {
    if (refresh) {
      setRefreshing(true);
    }
    try {
      const res = await getScheduledTasks();
      keepView(SCHEDULES_VIEW, res.tasks);
      setTasks(res.tasks);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  // Coming back from the editor brings the saved task with it.
  useFocusEffect(
    useCallback(() => {
      load();
    }, [load]),
  );
  const focused = useIsFocused();
  const watching = focused && tab === 'tasks';
  useForeground(load, watching);
  // A run starting or landing moves a schedule's last result and next time.
  const runsVersion = useScheduleRuns(s => s.version);
  const seenRuns = useRef(runsVersion);
  useEffect(() => {
    if (watching && runsVersion !== seenRuns.current) {
      seenRuns.current = runsVersion;
      load();
    }
  }, [watching, runsVersion, load]);

  const edit = (task?: ScheduledTask) => navigation.navigate('TaskEdit', task ? {task} : undefined);

  const toggle = async (task: ScheduledTask, enabled: boolean) => {
    setTasks(prev => prev.map(x => (x.id === task.id ? {...x, enabled} : x)));
    try {
      await toggleScheduledTask(task.id, enabled);
      syncReminders(enabled);
    } catch {
      setTasks(prev => prev.map(x => (x.id === task.id ? {...x, enabled: !enabled} : x)));
    }
  };

  const runFromRow = async () => {
    const task = confirmRun;
    if (!task) {
      return;
    }
    setConfirmRun(null);
    setRunningId(task.id);
    try {
      await runTaskNow(task.id, task.agent_id);
      showToast(tr('task_run_started_hint'));
    } catch (e) {
      showToast(trf('task_run_failed_detail', {error: describeConnectError(e)}));
    } finally {
      setRunningId('');
    }
  };

  const scheduleList = (
    <FlatList
      data={order === 'next' ? byNextRun(tasks) : tasks}
      keyExtractor={x => x.id}
      contentContainerStyle={[styles.list, {paddingBottom: insets.bottom + 24}]}
      ListHeaderComponent={
        <>
          {tasks.length > 1 && (
            <View style={styles.sortBar} accessibilityRole="tablist" accessibilityLabel={tr('task_sort')}>
              <Icon icon={faArrowDownWideShort} size={11} color={t.t4} />
              {(['created', 'next'] as const).map(key => (
                <Pressable
                  key={key}
                  accessibilityRole="tab"
                  accessibilityState={{selected: order === key}}
                  hitSlop={6}
                  onPress={() => setOrder(key)}>
                  <Text style={[styles.sortText, order === key && styles.sortTextActive]}>
                    {tr(key === 'created' ? 'task_sort_created' : 'task_sort_next')}
                  </Text>
                </Pressable>
              ))}
            </View>
          )}
        </>
      }
      renderItem={({item}) => {
        const content = contentOf(item);
        const next = item.enabled ? fullTime(item.next_run_at ?? null) : '';
        const owner = ownerOf(item);
        const title = item.name || content || tr('task_untitled');
        // On the web a button inside a button is invalid HTML: the card's press sits under the
        // text, and run and toggle are its siblings on top.
        return (
          <View style={[styles.row, !item.enabled && styles.rowOff]}>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={title}
              onPress={() => edit(item)}
              style={({pressed}) => [StyleSheet.absoluteFill, pressed && styles.rowPressed]}
            />
            <View pointerEvents="none">
              <Text style={[styles.name, !item.enabled && styles.off]} numberOfLines={2}>
                {title}
              </Text>
              {!!content && !!item.name && (
                <Text style={styles.content} numberOfLines={2}>
                  {content}
                </Text>
              )}
            </View>
            <View style={styles.footLine} pointerEvents="box-none">
              <View style={styles.next} pointerEvents="none">
                {!!owner && <AgentAvatar agent={owner} isDefault={owner.id === defaultId} size={16} />}
                <Icon icon={faClock} size={11} color={t.t4} />
                <Text style={styles.meta} numberOfLines={1}>
                  {item.enabled ? trf('task_next_run', {time: next || '--'}) : tr('task_paused')}
                </Text>
              </View>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={trf('task_run_named', {name: item.name || tr('task_fallback_name')})}
                disabled={runningId === item.id}
                hitSlop={6}
                onPress={() => setConfirmRun(item)}
                style={({pressed}) => [styles.play, pressed && styles.pressed]}>
                {runningId === item.id ? <ActivityIndicator size="small" color={t.t2} /> : <Icon icon={faPlay} size={10} color={t.t2} />}
              </Pressable>
              <Toggle
                value={item.enabled}
                onValueChange={v => toggle(item, v)}
                label={trf('task_enable_named', {name: item.name || tr('task_fallback_name')})}
              />
            </View>
          </View>
        );
      }}
      ListEmptyComponent={
        <EmptyState
          icon={error ? undefined : faCalendarDays}
          loading={loading}
          title={error ? tr('common_load_failed') : tr('task_empty')}
          hint={error ?? tr('task_empty_hint')}
        />
      }
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => load(true)} tintColor={t.t3} colors={[t.green]} />}
    />
  );

  return (
    <View style={styles.root}>
      <PageHeader
        title={boardOn ? tr('board_tasks_title') : tr('task_title')}
        onBack={navigation.goBack}
        right={
          <View style={styles.headerActions}>
            {tab === 'tasks' && (
              <IconButton icon={faClockRotateLeft} label={tr('task_runs')} size={13} onPress={() => navigation.navigate('TaskRuns')} />
            )}
            {tab === 'board' && (
              <IconButton
                icon={faClockRotateLeft}
                label={tr('board_all_tasks')}
                size={13}
                onPress={() => navigation.navigate('BoardHistory')}
              />
            )}
            {tab === 'board' ? (
              <IconButton
                icon={faPlus}
                label={tr('board_new')}
                filled
                size={13}
                color={t.t1}
                onPress={() => navigation.navigate('BoardTaskCreate')}
              />
            ) : (
              <IconButton icon={faPlus} label={tr('task_new')} filled size={13} color={t.t1} onPress={() => edit()} />
            )}
          </View>
        }
      />
      {boardOn && (
        <Segmented
          value={tab}
          onChange={setTab}
          options={[
            {key: 'board' as Tab, label: tr('board_tab'), icon: faListCheck},
            {key: 'tasks' as Tab, label: tr('board_tab_scheduled'), count: loading ? 0 : tasks.length, icon: faCalendarDays},
          ]}
        />
      )}
      <SwipeTabs tabs={boardOn ? BOARD_TABS : TABS} value={tab} onChange={setTab}>
        {tab === 'board' ? (
          <TaskBoard active />
        ) : (
          <View style={styles.flex}>
            <ViewSwitch
              value={view}
              onChange={setView}
              items={[
                {key: 'week', icon: faCalendarWeek, label: tr('board_view_week')},
                {key: 'list', icon: faList, label: tr('board_view_list')},
              ]}
            />
            {view === 'week' ? <ScheduleWeek /> : scheduleList}
          </View>
        )}
      </SwipeTabs>

      <ConfirmSheet
        visible={!!confirmRun}
        title={tr('task_run_now')}
        message={tr('task_run_confirm')}
        confirmLabel={tr('task_run_now')}
        onConfirm={runFromRow}
        onClose={() => setConfirmRun(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  list: {paddingTop: 10, flexGrow: 1},
  switchRow: {flexDirection: 'row', paddingHorizontal: 14, paddingTop: 8, paddingBottom: 6},
  switch: {flexDirection: 'row', padding: 2, borderRadius: radius.sm, backgroundColor: t.bg2},
  switchItem: {flexDirection: 'row', alignItems: 'center', gap: 5, paddingHorizontal: 12, paddingVertical: 5, borderRadius: radius.xs},
  switchItemActive: {backgroundColor: t.isDark ? t.bg3 : t.bg0},
  switchText: {fontSize: 13, color: t.t3},
  switchTextActive: {color: t.t1, fontWeight: '600'},
  sortBar: {flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 12, marginHorizontal: 16, marginBottom: 8},
  sortText: {fontSize: 12, color: t.t3},
  sortTextActive: {color: t.accent, fontWeight: '600'},
  headerActions: {flexDirection: 'row', alignItems: 'center', gap: 6},
  row: {
    marginHorizontal: 14,
    marginBottom: 8,
    padding: 14,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
    overflow: 'hidden',
  },
  rowOff: {opacity: 0.6},
  rowPressed: {backgroundColor: t.bg1},
  pressed: {opacity: 0.6},
  name: {fontSize: 15, lineHeight: 22, fontWeight: '600', color: t.t1},
  off: {color: t.t3},
  content: {fontSize: 13, lineHeight: 19, color: t.t3, marginTop: 4},
  footLine: {flexDirection: 'row', alignItems: 'center', gap: 10, marginTop: 10},
  next: {flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 5},
  meta: {flexShrink: 1, fontSize: 12, color: t.t3, fontVariant: ['tabular-nums']},
  play: {
    width: 28,
    height: 28,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.bg2,
  },
  flex: {flex: 1},
}));
