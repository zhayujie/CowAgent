import {faArrowUp, faCircleExclamation, faClock, faClockRotateLeft, faHandPointer, faTrashCan} from '@fortawesome/free-solid-svg-icons';
import {useFocusEffect, useIsFocused, useNavigation} from '@react-navigation/native';
import type {StackNavigationProp} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {ActivityIndicator, Pressable, RefreshControl, SectionList, StyleSheet, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {deleteTaskRun, getTaskRuns} from '../api/cowApi';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {TaskRun} from '../protocol/resources';
import {useAgentStore} from '../store/agentStore';
import {useScheduleRuns} from '../scheduler/deliveries';
import {describeConnectError} from '../store/serverStore';
import {keepView, peekView} from '../store/viewCache';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {dateVars, daysAgo, formatDuration, pad, toDate} from '../utils/format';
import {useForeground} from '../utils/useForeground';
import {AgentAvatar} from './AgentAvatar';
import {Icon} from './Icon';
import {ConfirmSheet} from './settings';
import {StatusPill} from './TaskParts';
import {showToast} from './Toast';
import {EmptyState} from './ui';

const PAGE = 30;
/** Scrolled less than this, the list counts as at its top. */
const TOP_PX = 40;

export const RUN_STATUS: Record<string, {label: string; tone: 'ok' | 'bad' | 'busy'}> = {
  done: {get label() { return tr('task_status_done'); }, tone: 'ok'},
  success: {get label() { return tr('task_status_done'); }, tone: 'ok'},
  error: {get label() { return tr('task_status_failed'); }, tone: 'bad'},
  failed: {get label() { return tr('task_status_failed'); }, tone: 'bad'},
  running: {get label() { return tr('task_status_running'); }, tone: 'busy'},
};

export const runStatus = (run: TaskRun) => RUN_STATUS[run.status] ?? {label: run.status, tone: 'busy' as const};

const SLOT_OF = {ok: 'done', bad: 'failed', busy: 'running'} as const;
/** The board status whose pill a run wears. */
export const runSlot = (run: TaskRun) => SLOT_OF[runStatus(run).tone];

export function runDuration(run: TaskRun): string {
  return run.ended_at && run.started_at ? formatDuration((run.ended_at - run.started_at) * 1000) : '';
}

function dayTitle(d: Date | null, now = new Date()): string {
  if (!d) {
    return '';
  }
  const diff = daysAgo(d, now);
  if (diff === 0) {
    return tr('common_today');
  }
  if (diff === 1) {
    return tr('common_yesterday');
  }
  return trf(d.getFullYear() === now.getFullYear() ? 'common_month_day' : 'common_year_month_day', dateVars(d));
}

export const triggerLabel = (run: TaskRun) => (run.trigger === 'manual' ? tr('task_trigger_manual') : tr('task_trigger_scheduled'));

/** Run history grouped by day; reloads whenever the screen regains focus so deletions show up. */
export function RunList({taskId}: {taskId?: string}) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const navigation = useNavigation<StackNavigationProp<RootStackParamList>>();
  const focused = useIsFocused();
  const viewKey = `runs:${taskId ?? ''}`;
  const [runs, setRuns] = useState<TaskRun[] | null>(() => peekView<TaskRun[]>(viewKey) ?? null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [hasMore, setHasMore] = useState(() => (runs?.length ?? 0) >= PAGE);
  const [loadingMore, setLoadingMore] = useState(false);
  const [deleting, setDeleting] = useState<TaskRun | null>(null);
  const count = useRef(0);
  const seq = useRef(0);
  /** The first page is on its way; paging waits for it, as its answer replaces the list. */
  const loading = useRef(false);
  /** The `seq` a page further on was asked for under, or 0; one at a time. */
  const paging = useRef(0);
  const listRef = useRef<SectionList<TaskRun, {title: string; data: TaskRun[]}>>(null);
  const atTop = useRef(true);
  /** Runs moved while the list was scrolled down. */
  const [fresh, setFresh] = useState(false);
  const agents = useAgentStore(s => s.agents);
  const defaultId = useAgentStore(s => s.defaultId);

  const remove = async () => {
    const run = deleting;
    if (!run) {
      return;
    }
    try {
      await deleteTaskRun(run.run_id);
      setRuns(prev => (prev ? prev.filter(r => r.run_id !== run.run_id) : prev));
      count.current = Math.max(0, count.current - 1);
    } catch (e) {
      showToast(trf('common_delete_failed', {error: describeConnectError(e)}));
    } finally {
      setDeleting(null);
    }
  };

  const load = useCallback(async () => {
    const mine = ++seq.current;
    loading.current = true;
    try {
      const res = await getTaskRuns({taskId, limit: Math.max(PAGE, count.current)});
      if (mine !== seq.current) {
        return;
      }
      count.current = res.runs.length;
      keepView(viewKey, res.runs.slice(0, PAGE));
      setRuns(res.runs);
      setHasMore(res.runs.length >= PAGE);
      setFresh(false);
      setError(null);
    } catch (e) {
      if (mine === seq.current) {
        setError(describeConnectError(e));
      }
    } finally {
      if (mine === seq.current) {
        loading.current = false;
      }
    }
  }, [taskId, viewKey]);

  useFocusEffect(
    useCallback(() => {
      load();
    }, [load]),
  );
  useForeground(load, focused);

  // A new run lands at the top: at the top it shows at once, scrolled down a note says so instead.
  const runsVersion = useScheduleRuns(s => s.version);
  const seenRuns = useRef(runsVersion);
  useEffect(() => {
    if (!focused || runsVersion === seenRuns.current) {
      return;
    }
    seenRuns.current = runsVersion;
    if (atTop.current) {
      load();
    } else {
      setFresh(true);
    }
  }, [focused, runsVersion, load]);
  const showFresh = () => {
    listRef.current?.getScrollResponder()?.scrollTo({y: 0, animated: true});
    load();
  };

  const more = async () => {
    const mine = seq.current;
    if (!hasMore || !runs || loading.current || paging.current === mine) {
      return;
    }
    paging.current = mine;
    setLoadingMore(true);
    try {
      const res = await getTaskRuns({taskId, limit: PAGE, offset: runs.length});
      if (mine === seq.current) {
        setRuns(prev => {
          const base = prev ?? [];
          const seen = new Set(base.map(r => r.run_id));
          const next = [...base, ...res.runs.filter(r => !seen.has(r.run_id))];
          count.current = next.length;
          return next;
        });
        setHasMore(res.runs.length >= PAGE);
      }
    } catch {
      // The next scroll asks again.
    } finally {
      if (paging.current === mine) {
        paging.current = 0;
      }
      if (mine === seq.current) {
        setLoadingMore(false);
      }
    }
  };

  const sections = useMemo(() => {
    const out: {title: string; data: TaskRun[]}[] = [];
    for (const run of runs ?? []) {
      const title = dayTitle(toDate(run.started_at));
      const last = out[out.length - 1];
      if (last && last.title === title) {
        last.data.push(run);
      } else {
        out.push({title, data: [run]});
      }
    }
    return out;
  }, [runs]);

  return (
    <View style={styles.root}>
      <SectionList
        ref={listRef}
        scrollEventThrottle={100}
        onScroll={e => {
          atTop.current = e.nativeEvent.contentOffset.y < TOP_PX;
          if (atTop.current && fresh) {
            setFresh(false);
            load();
          }
        }}
        sections={sections}
        keyExtractor={r => r.run_id}
        stickySectionHeadersEnabled={false}
        contentContainerStyle={[styles.list, {paddingBottom: insets.bottom + 24}]}
        renderSectionHeader={({section}) => <Text style={styles.day}>{section.title}</Text>}
        renderItem={({item}) => {
          const d = toDate(item.started_at);
          const status = runStatus(item);
          const failed = status.tone === 'bad';
          const preview = failed ? '' : item.output_preview || '';
          const duration = runDuration(item);
          const owner = agents.length > 1 && item.agent_id ? agents.find(a => a.id === item.agent_id) : undefined;
          const name = item.task_name || item.task_id || tr('task_title');
          const manual = item.trigger === 'manual';
          // On the web a button inside a button is invalid HTML: the card's press sits under the
          // text, and the delete button is its sibling on top.
          return (
            <View style={styles.card}>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={name}
                onPress={() =>
                  item.background_task_exists && item.background_task_id
                    ? navigation.navigate('BoardTask', {taskId: item.background_task_id})
                    : navigation.navigate('TaskRun', {runId: item.run_id, run: item})
                }
                style={({pressed}) => [StyleSheet.absoluteFill, pressed && styles.cardPressed]}
              />
              <View pointerEvents="none">
                <View style={styles.head}>
                  <Text style={styles.title} numberOfLines={2}>
                    {name}
                  </Text>
                  <StatusPill status={SLOT_OF[status.tone]} label={status.label} />
                </View>
                {failed && !!item.error && (
                  <View style={styles.callout}>
                    <View style={styles.calloutIcon}>
                      <Icon icon={faCircleExclamation} size={12} color={t.danger} />
                    </View>
                    <Text style={styles.calloutText} numberOfLines={2}>
                      {item.error}
                    </Text>
                  </View>
                )}
                {!!preview && (
                  <Text style={styles.detail} numberOfLines={2}>
                    {preview}
                  </Text>
                )}
                {!preview && !failed && status.tone === 'ok' && <Text style={styles.noOutput}>{tr('task_run_no_output')}</Text>}
              </View>
              <View style={styles.foot} pointerEvents="box-none">
                <View style={styles.footMain} pointerEvents="none">
                  {!!owner && <AgentAvatar agent={owner} isDefault={owner.id === defaultId} size={16} />}
                  <View style={styles.footItem}>
                    <Icon icon={manual ? faHandPointer : faClock} size={11} color={t.t4} />
                    <Text style={styles.footText}>{triggerLabel(item)}</Text>
                  </View>
                  <Text style={styles.when}>
                    {d ? `${pad(d.getHours())}:${pad(d.getMinutes())}` : '--'}
                    {duration ? ` · ${trf('task_run_duration', {duration})}` : ''}
                  </Text>
                </View>
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={tr('task_run_delete_title')}
                  hitSlop={10}
                  onPress={() => setDeleting(item)}
                  style={({pressed}) => [styles.delete, pressed && styles.pressed]}>
                  <Icon icon={faTrashCan} size={12} color={t.t4} />
                </Pressable>
              </View>
            </View>
          );
        }}
        onEndReachedThreshold={0.4}
        onEndReached={more}
        ListFooterComponent={loadingMore ? <ActivityIndicator style={styles.more} color={t.t3} /> : null}
        ListEmptyComponent={
          <EmptyState
            icon={error ? undefined : faClockRotateLeft}
            loading={!runs && !error}
            title={error ? tr('common_load_failed') : tr('task_runs_empty')}
            hint={error ?? tr('task_runs_empty_hint')}
          />
        }
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={async () => {
              setRefreshing(true);
              count.current = 0;
              await load();
              setRefreshing(false);
            }}
            tintColor={t.t3}
            colors={[t.green]}
          />
        }
      />
      <ConfirmSheet
        visible={!!deleting}
        title={tr('task_run_delete_title')}
        message={tr('task_run_delete_confirm')}
        confirmLabel={tr('common_delete')}
        danger
        onConfirm={remove}
        onClose={() => setDeleting(null)}
      />
      {fresh && (
        <Pressable accessibilityRole="button" onPress={showFresh} style={({pressed}) => [styles.fresh, pressed && styles.pressed]}>
          <Icon icon={faArrowUp} size={11} color={t.t2} />
          <Text style={styles.freshText}>{tr('task_runs_fresh')}</Text>
        </Pressable>
      )}
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1},
  fresh: {
    position: 'absolute',
    top: 10,
    alignSelf: 'center',
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    height: 32,
    paddingHorizontal: 14,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: t.line1,
    backgroundColor: t.bg2,
  },
  freshText: {fontSize: 13, fontWeight: '500', color: t.t1},
  list: {flexGrow: 1, paddingTop: 4},
  day: {fontSize: 13, fontWeight: '600', color: t.t2, paddingHorizontal: 18, paddingTop: 18, paddingBottom: 8},
  card: {
    marginHorizontal: 14,
    marginBottom: 8,
    padding: 14,
    overflow: 'hidden',
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
  },
  cardPressed: {backgroundColor: t.bg1},
  pressed: {opacity: 0.6},
  head: {flexDirection: 'row', alignItems: 'flex-start', gap: 10},
  title: {flex: 1, minWidth: 0, fontSize: 15, lineHeight: 22, fontWeight: '600', color: t.t1},
  callout: {
    flexDirection: 'row',
    gap: 6,
    marginTop: 8,
    paddingHorizontal: 10,
    paddingVertical: 7,
    borderRadius: radius.sm,
    backgroundColor: t.dangerSoft,
  },
  calloutIcon: {marginTop: 3},
  calloutText: {flex: 1, fontSize: 13, lineHeight: 19, color: t.danger},
  detail: {fontSize: 13, lineHeight: 19, color: t.t3, marginTop: 4},
  noOutput: {fontSize: 13, color: t.t4, marginTop: 4},
  foot: {flexDirection: 'row', alignItems: 'center', gap: 12, marginTop: 10},
  footMain: {flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 12},
  footItem: {flexDirection: 'row', alignItems: 'center', gap: 4},
  footText: {fontSize: 12, color: t.t3},
  when: {marginLeft: 'auto', fontSize: 12, color: t.t4, fontVariant: ['tabular-nums']},
  delete: {width: 22, height: 22, alignItems: 'center', justifyContent: 'center'},
  more: {paddingVertical: 16},
}));
