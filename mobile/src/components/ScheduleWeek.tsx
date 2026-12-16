import {faCalendarDay, faChevronDown, faChevronLeft, faChevronRight, faRepeat, faRotateLeft} from '@fortawesome/free-solid-svg-icons';
import {useIsFocused, useNavigation} from '@react-navigation/native';
import type {StackNavigationProp} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {ActivityIndicator, Pressable, RefreshControl, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getScheduleCalendar} from '../api/cowApi';
import {ApiError} from '../api/http';
import {tr, trf, type MessageKey} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {CalendarItem, CalendarSummary, ScheduleCalendar} from '../protocol/resources';
import {useScheduleRuns} from '../scheduler/deliveries';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore} from '../store/taskInboxStore';
import {keepView, peekView} from '../store/viewCache';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {calStatusLabel, dayBounds, slotTone as tone, weekStart} from '../utils/board';
import {clockTime, dateVars, startOfDay} from '../utils/format';
import {useForeground} from '../utils/useForeground';
import {Icon} from './Icon';
import {Sheet} from './Sheet';
import {StatusPill} from './TaskParts';
import {EmptyState} from './ui';

const WEEKDAY: MessageKey[] = [
  'task_weekday_1',
  'task_weekday_2',
  'task_weekday_3',
  'task_weekday_4',
  'task_weekday_5',
  'task_weekday_6',
  'task_weekday_0',
];
/** Most dots a day shows under its date; past that the list says how many. */
const DAY_DOTS = 4;
const LIVE_MS = 30_000;
const WEEK_MS = 7 * 86_400_000;
const weekKey = (start: Date) => `week:${start.getTime()}`;

function every(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const parts = [h && `${h}h`, m && `${m}m`, (s || (!h && !m)) && `${s}s`].filter(Boolean);
  return parts.join(' ');
}

/** The schedules' week: what fired, what is due, and what was missed, one day at a time. */
export function ScheduleWeek() {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const navigation = useNavigation<StackNavigationProp<RootStackParamList>>();
  const focused = useIsFocused();
  const [offset, setOffset] = useState(0);
  const [day, setDay] = useState(() => (new Date().getDay() + 6) % 7);
  const [data, setData] = useState<ScheduleCalendar | null>(() => peekView<ScheduleCalendar>(weekKey(weekStart(0))) ?? null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [picking, setPicking] = useState(false);

  const start = useMemo(() => weekStart(offset), [offset]);
  const days = useMemo(
    () => Array.from({length: 7}, (_, i) => new Date(start.getFullYear(), start.getMonth(), start.getDate() + i)),
    [start],
  );

  const seq = useRef(0);
  /** False when the server predates the calendar, so asking again is no use. */
  const load = useCallback(async () => {
    const mine = ++seq.current;
    try {
      const res = await getScheduleCalendar(dayBounds(start, 8));
      if (mine === seq.current) {
        keepView(weekKey(start), res);
        setData(res);
        setError(null);
      }
      return true;
    } catch (e) {
      const old = e instanceof ApiError && e.status === 404;
      if (mine === seq.current) {
        setError(old ? tr('cal_old_server') : describeConnectError(e));
      }
      return !old;
    }
  }, [start]);

  useEffect(() => {
    setData(peekView<ScheduleCalendar>(weekKey(start)) ?? null);
  }, [start]);

  // A run starting or ending moves the summary; the clock passing a slot's time does not, so this week is also looked at again now and then.
  const version = useTaskInboxStore(s => s.version);
  const runsVersion = useScheduleRuns(s => s.version);
  const thisWeek = offset === 0;
  useEffect(() => {
    if (!focused) {
      return;
    }
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      const again = await load();
      if (!stopped && thisWeek && again) {
        timer = setTimeout(tick, LIVE_MS);
      }
    };
    tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [focused, thisWeek, version, runsVersion, load]);
  useForeground(load, focused);

  const shift = (by: number) => {
    setOffset(o => o + by);
    if (offset + by === 0) {
      setDay((new Date().getDay() + 6) % 7);
    }
  };

  const jump = (d: Date) => {
    // Rounded, as a week across a daylight-saving change is an hour short or long.
    setOffset(Math.round((weekStart(0, d).getTime() - weekStart(0).getTime()) / WEEK_MS));
    setDay((d.getDay() + 6) % 7);
    setPicking(false);
  };

  const today = startOfDay(new Date());
  const itemsOf = (d: number) => (data?.items ?? []).filter(x => x.day === d);
  const summariesOf = (d: number) => (data?.summaries ?? []).filter(x => x.day === d);
  const dayItems = itemsOf(day);
  const daySummaries = summariesOf(day);

  const open = (item: CalendarItem) => {
    if (item.board_task_id) {
      navigation.navigate('BoardTask', {taskId: item.board_task_id});
    } else if (item.run?.run_id) {
      navigation.navigate('TaskRun', {runId: item.run.run_id, run: item.run});
    } else {
      const task = data?.schedules.find(s => s.id === item.schedule_id);
      if (task) {
        navigation.navigate('TaskEdit', {task});
      }
    }
  };

  const range = trf('cal_range', {
    start: trf('common_month_day', dateVars(days[0])),
    end: trf('common_month_day', dateVars(days[6])),
  });

  return (
    <View style={styles.root}>
      <View style={styles.weekCard}>
        <View style={styles.nav}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={tr('cal_prev_week')}
            hitSlop={8}
            onPress={() => shift(-1)}
            style={styles.navButton}>
            <Icon icon={faChevronLeft} size={12} color={t.t2} />
          </Pressable>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${tr('cal_pick_date')}, ${range}`}
            hitSlop={6}
            onPress={() => setPicking(true)}
            style={({pressed}) => [styles.rangeButton, pressed && styles.pressed]}>
            <Text style={styles.range}>{range}</Text>
            <Icon icon={faChevronDown} size={9} color={t.t3} />
          </Pressable>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={tr('cal_next_week')}
            hitSlop={8}
            onPress={() => shift(1)}
            style={styles.navButton}>
            <Icon icon={faChevronRight} size={12} color={t.t2} />
          </Pressable>
          <View style={styles.flex} />
          {offset !== 0 && (
            <Pressable
              accessibilityRole="button"
              hitSlop={6}
              onPress={() => shift(-offset)}
              style={({pressed}) => [styles.backPill, pressed && styles.pressed]}>
              <Icon icon={faRotateLeft} size={10} color={t.t2} />
              <Text style={styles.backText}>{tr('cal_back_this_week')}</Text>
            </Pressable>
          )}
        </View>

        <View style={styles.strip}>
          {days.map((d, i) => {
            const selected = i === day;
            const isToday = d.getTime() === today;
            const marks = [...itemsOf(i).map(x => x.status), ...summariesOf(i).map(() => 'scheduled')];
            return (
              <Pressable
                key={i}
                accessibilityRole="tab"
                accessibilityState={{selected}}
                onPress={() => setDay(i)}
                style={[styles.day, selected && styles.daySelected]}>
                <Text style={[styles.weekday, selected && styles.weekdaySelected]}>{tr(WEEKDAY[i])}</Text>
                <Text style={[styles.date, isToday && styles.dateToday, selected && styles.dateSelected]}>{d.getDate()}</Text>
                <View style={styles.dots}>
                  {marks.slice(0, DAY_DOTS).map((s, k) => (
                    <View key={k} style={[styles.mark, {backgroundColor: tone(t, s).bar}]} />
                  ))}
                </View>
              </Pressable>
            );
          })}
        </View>
      </View>

      <ScrollView
        contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 24}]}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={async () => {
              setRefreshing(true);
              await load();
              setRefreshing(false);
            }}
            tintColor={t.t3}
            colors={[t.green]}
          />
        }>
        {!data && !error ? (
          <ActivityIndicator style={styles.loading} color={t.t3} />
        ) : error && !data ? (
          <EmptyState title={tr('board_load_failed')} hint={error} />
        ) : !dayItems.length && !daySummaries.length ? (
          <EmptyState icon={faCalendarDay} title={tr('cal_empty_day')} />
        ) : (
          <View style={styles.list}>
            {daySummaries.map(s => (
              <SummaryRow key={`${s.schedule_id}:${s.day}`} summary={s} />
            ))}
            {dayItems.map((item, i) => (
              <ItemRow key={`${item.schedule_id}:${item.at}:${i}`} item={item} onPress={() => open(item)} />
            ))}
          </View>
        )}
      </ScrollView>
      <Sheet visible={picking} onClose={() => setPicking(false)}>
        <MonthPicker selected={days[day]} onPick={jump} />
      </Sheet>
    </View>
  );
}

/** A month at a glance, Monday first, the week on show banded; a tap on any day opens its week. */
function MonthPicker({selected, onPick}: {selected: Date; onPick: (d: Date) => void}) {
  const t = useTheme();
  const styles = useStyles();
  const [cursor, setCursor] = useState(() => new Date(selected.getFullYear(), selected.getMonth(), 1));
  const first = weekStart(0, cursor);
  // Always six rows, so the sheet keeps its height from month to month.
  const rows = Array.from({length: 6}, (_r, r) =>
    Array.from({length: 7}, (_c, c) => new Date(first.getFullYear(), first.getMonth(), first.getDate() + r * 7 + c)),
  );
  const today = startOfDay(new Date());
  const picked = startOfDay(selected);
  const band = weekStart(0, selected).getTime();
  const turn = (by: number) => setCursor(c => new Date(c.getFullYear(), c.getMonth() + by, 1));

  return (
    <View style={styles.picker}>
      <View style={styles.pickerHead}>
        <Text style={styles.pickerTitle}>{trf('cal_year_month', dateVars(cursor))}</Text>
        <Pressable accessibilityRole="button" hitSlop={8} onPress={() => onPick(new Date(today))} style={styles.todayButton}>
          <Text style={styles.link}>{tr('common_today')}</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={tr('cal_prev_month')}
          hitSlop={6}
          onPress={() => turn(-1)}
          style={styles.navButton}>
          <Icon icon={faChevronLeft} size={12} color={t.t2} />
        </Pressable>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={tr('cal_next_month')}
          hitSlop={6}
          onPress={() => turn(1)}
          style={styles.navButton}>
          <Icon icon={faChevronRight} size={12} color={t.t2} />
        </Pressable>
      </View>
      <View style={styles.gridRow}>
        {WEEKDAY.map(k => (
          <Text key={k} style={styles.gridWeekday}>
            {tr(k)}
          </Text>
        ))}
      </View>
      {rows.map(row => (
        <View key={row[0].getTime()} style={[styles.gridRow, row[0].getTime() === band && styles.gridBand]}>
          {row.map(d => {
            const at = d.getTime();
            const isPicked = at === picked;
            return (
              <Pressable
                key={at}
                accessibilityRole="button"
                accessibilityState={{selected: isPicked}}
                accessibilityLabel={trf('common_month_day', dateVars(d))}
                onPress={() => onPick(d)}
                style={styles.cell}>
                <View style={[styles.cellMark, isPicked && styles.cellPicked]}>
                  <Text
                    style={[
                      styles.cellText,
                      d.getMonth() !== cursor.getMonth() && styles.cellOut,
                      at === today && styles.dateToday,
                      isPicked && styles.cellPickedText,
                    ]}>
                    {d.getDate()}
                  </Text>
                </View>
              </Pressable>
            );
          })}
        </View>
      ))}
    </View>
  );
}

function ItemRow({item, onPress}: {item: CalendarItem; onPress: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const note =
    item.status === 'skipped'
      ? tr('cal_skipped_tip')
      : item.status === 'missed'
      ? tr('cal_missed_tip')
      : item.made_up_at
      ? `${tr('cal_made_up')} ${clockTime(item.made_up_at)}`
      : '';
  const c = tone(t, item.status);
  const struck = item.status === 'skipped' || item.status === 'cancelled';
  return (
    <Pressable accessibilityRole="button" onPress={onPress} style={({pressed}) => [styles.item, pressed && styles.itemPressed]}>
      <View style={[styles.bar, {backgroundColor: c.bar}]} />
      <Text style={[styles.time, struck && styles.faded]}>{clockTime(item.at)}</Text>
      <View style={[styles.dot, {backgroundColor: c.bar}]} />
      <View style={styles.flex}>
        <Text style={[styles.name, struck && styles.struck]} numberOfLines={1}>
          {item.name || tr('task_untitled')}
        </Text>
        {!!note && (
          <Text style={styles.note} numberOfLines={2}>
            {note}
          </Text>
        )}
      </View>
      <StatusPill status={item.status} label={calStatusLabel(item.status)} />
    </Pressable>
  );
}

function SummaryRow({summary}: {summary: CalendarSummary}) {
  const t = useTheme();
  const styles = useStyles();
  const failed = summary.counts.failed ?? 0;
  return (
    <View style={styles.item}>
      <View style={[styles.bar, {backgroundColor: tone(t, failed > 0 ? 'failed' : 'scheduled').bar}]} />
      <Text style={styles.time}>{clockTime(summary.first_at)}</Text>
      <View style={styles.dotIcon}>
        <Icon icon={faRepeat} size={10} color={t.t3} />
      </View>
      <View style={styles.flex}>
        <Text style={styles.name} numberOfLines={1}>
          {summary.name || tr('task_untitled')}
        </Text>
        <Text style={styles.note}>
          {[summary.every_seconds ? trf('cal_every', {interval: every(summary.every_seconds)}) : '', trf('cal_times', {n: summary.count})]
            .filter(Boolean)
            .join(' · ')}
        </Text>
      </View>
      {failed > 0 && <StatusPill status="failed" label={`${calStatusLabel('failed')} ${failed}`} />}
    </View>
  );
}

const useStyles = makeStyles(t => ({
  flex: {flex: 1, minWidth: 0},
  pressed: {opacity: 0.6},
  link: {fontSize: 13, color: t.accent},
  root: {flex: 1, paddingTop: 4},
  body: {flexGrow: 1},
  weekCard: {
    marginHorizontal: 14,
    marginBottom: 12,
    paddingBottom: 8,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
  },
  nav: {flexDirection: 'row', alignItems: 'center', gap: 4, paddingLeft: 6, paddingRight: 10, paddingTop: 8, paddingBottom: 4},
  backPill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    height: 28,
    paddingHorizontal: 10,
    borderRadius: 14,
    backgroundColor: t.bg2,
  },
  backText: {fontSize: 12, fontWeight: '500', color: t.t2},
  navButton: {width: 30, height: 30, borderRadius: radius.sm, alignItems: 'center', justifyContent: 'center'},
  rangeButton: {flexDirection: 'row', alignItems: 'center', gap: 5, height: 30, paddingHorizontal: 4},
  range: {fontSize: 14, fontWeight: '600', color: t.t1, fontVariant: ['tabular-nums']},
  picker: {paddingHorizontal: 8, paddingBottom: 4},
  pickerHead: {flexDirection: 'row', alignItems: 'center', gap: 2, paddingLeft: 6, paddingBottom: 10},
  pickerTitle: {flex: 1, fontSize: 17, fontWeight: '600', color: t.t1, fontVariant: ['tabular-nums']},
  todayButton: {paddingHorizontal: 10, height: 30, justifyContent: 'center'},
  gridRow: {flexDirection: 'row', borderRadius: radius.sm},
  gridBand: {backgroundColor: t.bg2},
  gridWeekday: {flex: 1, textAlign: 'center', fontSize: 11, color: t.t4, paddingBottom: 8},
  cell: {flex: 1, height: 44, alignItems: 'center', justifyContent: 'center'},
  cellMark: {width: 34, height: 34, borderRadius: 17, alignItems: 'center', justifyContent: 'center'},
  cellPicked: {backgroundColor: t.t1},
  cellText: {fontSize: 15, color: t.t1, fontVariant: ['tabular-nums']},
  cellOut: {color: t.t4},
  cellPickedText: {color: t.bg0, fontWeight: '600'},
  strip: {flexDirection: 'row', gap: 4, paddingHorizontal: 8},
  day: {flex: 1, alignItems: 'center', paddingTop: 8, paddingBottom: 8, borderRadius: radius.sm},
  daySelected: {backgroundColor: t.accentSoft},
  weekday: {fontSize: 12, color: t.t3},
  weekdaySelected: {color: t.t1},
  date: {fontSize: 17, fontWeight: '500', color: t.t1, marginTop: 6, fontVariant: ['tabular-nums']},
  dateToday: {color: t.accent, fontWeight: '700'},
  dateSelected: {fontWeight: '700'},
  dots: {flexDirection: 'row', gap: 3, height: 5, marginTop: 6},
  mark: {width: 4, height: 4, borderRadius: 2},
  loading: {paddingVertical: 32},
  list: {gap: 8, marginHorizontal: 14},
  item: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    minHeight: 58,
    paddingVertical: 12,
    paddingLeft: 16,
    paddingRight: 12,
    overflow: 'hidden',
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
  },
  itemPressed: {backgroundColor: t.bg1},
  bar: {position: 'absolute', left: 0, top: 0, bottom: 0, width: 3},
  time: {fontSize: 15, fontWeight: '600', color: t.t1, fontVariant: ['tabular-nums']},
  dot: {width: 7, height: 7, borderRadius: 3.5},
  dotIcon: {width: 10, alignItems: 'center'},
  name: {fontSize: 15, color: t.t1},
  struck: {color: t.t3, textDecorationLine: 'line-through'},
  note: {fontSize: 12, lineHeight: 17, color: t.t3, marginTop: 3},
  faded: {color: t.t3},
}));
