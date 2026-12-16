import {faArrowUp, faLayerGroup, faListCheck} from '@fortawesome/free-solid-svg-icons';
import {useIsFocused} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {ActivityIndicator, FlatList, Pressable, RefreshControl, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getBoardTasks} from '../api/cowApi';
import {Icon} from '../components/Icon';
import {BoardCard, SOURCE_ICONS} from '../components/TaskBoard';
import {IconTabs} from '../components/TaskParts';
import {EmptyState, PageHeader, Segmented} from '../components/ui';
import {tr} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {BoardTask} from '../protocol/resources';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore} from '../store/taskInboxStore';
import {keepCards, keepView, peekView} from '../store/viewCache';
import {makeStyles, useTheme} from '../theme/theme';
import {sourceLabel} from '../utils/board';
import {useForeground} from '../utils/useForeground';

type Props = StackScreenProps<RootStackParamList, 'BoardHistory'>;
type StatusKey = 'all' | 'done' | 'failed,cancelled';
interface FirstPage {
  tasks: BoardTask[];
  total: number;
  cursor?: string | null;
}

const PAGE = 30;
const SOURCES = ['all', 'manual', 'chat', 'schedule', 'task'];

const statusParam = (s: StatusKey) => (s === 'all' ? undefined : s);
const sourceParam = (s: string) => (s === 'all' ? undefined : s);

/** Every background task, newest first, beyond the recent ones the board keeps. */
export function BoardHistoryScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const focused = useIsFocused();
  const initial = route.params?.status;
  const [status, setStatus] = useState<StatusKey>(initial === 'done' || initial === 'failed,cancelled' ? initial : 'all');
  const [source, setSource] = useState('all');
  const [items, setItems] = useState<BoardTask[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState<string | null | undefined>(undefined);
  const [loadingMore, setLoadingMore] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  /** Something moved while the list was scrolled past its first page. */
  const [fresh, setFresh] = useState(false);
  const seq = useRef(0);
  /** The first page is on its way; paging waits for it, as its answer replaces the list. */
  const loading = useRef(false);
  /** The `seq` a page further on was asked for under, or 0; one at a time. */
  const paging = useRef(0);
  const list = useRef<FlatList<BoardTask>>(null);

  const key = `history:${status}:${source}`;
  const load = useCallback(async () => {
    const mine = ++seq.current;
    loading.current = true;
    try {
      const page = await getBoardTasks({limit: PAGE, status: statusParam(status), source: sourceParam(source)});
      if (mine !== seq.current) {
        return;
      }
      keepView<FirstPage>(key, {tasks: page.tasks, total: page.total, cursor: page.cursor});
      keepCards(page.tasks);
      setItems(page.tasks);
      setTotal(page.total);
      setCursor(page.cursor);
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
  }, [key, status, source]);

  useEffect(() => {
    const cached = peekView<FirstPage>(key);
    setItems(cached?.tasks ?? null);
    setTotal(cached?.total ?? 0);
    setCursor(cached?.cursor);
    setFresh(false);
    setLoadingMore(false);
    load();
  }, [key, load]);

  // Reloading drops the pages scrolled past, so a list scrolled further says it is out of date instead.
  const onFirstPage = (items?.length ?? 0) <= PAGE;
  const version = useTaskInboxStore(s => s.version);
  const seenVersion = useRef(version);
  useEffect(() => {
    if (!focused || version === seenVersion.current) {
      return;
    }
    seenVersion.current = version;
    if (onFirstPage) {
      load();
    } else {
      setFresh(true);
    }
  }, [focused, version, onFirstPage, load]);
  useForeground(() => (onFirstPage ? load() : setFresh(true)), focused);

  const showFresh = () => {
    list.current?.scrollToOffset({offset: 0, animated: true});
    load();
  };

  // A server that pages by offset only sends no cursor.
  const hasMore = cursor === undefined ? (items?.length ?? 0) < total : cursor !== null;
  const more = async () => {
    const mine = seq.current;
    if (!items || loading.current || paging.current === mine || !hasMore) {
      return;
    }
    paging.current = mine;
    setLoadingMore(true);
    try {
      const page = await getBoardTasks({
        limit: PAGE,
        ...(cursor ? {before: cursor} : {offset: items.length}),
        status: statusParam(status),
        source: sourceParam(source),
      });
      if (mine === seq.current) {
        keepCards(page.tasks);
        setItems(prev => {
          const seen = new Set((prev ?? []).map(x => x.id));
          return [...(prev ?? []), ...page.tasks.filter(x => !seen.has(x.id))];
        });
        setTotal(page.total);
        setCursor(page.cursor);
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

  return (
    <View style={styles.root}>
      <PageHeader title={tr('board_all_tasks')} onBack={navigation.goBack} />
      <Segmented
        options={[
          {key: 'all' as StatusKey, label: tr('common_all')},
          {key: 'done' as StatusKey, label: tr('board_lane_done')},
          {key: 'failed,cancelled' as StatusKey, label: tr('board_lane_failed')},
        ]}
        value={status}
        onChange={setStatus}
      />
      <IconTabs
        value={source}
        onChange={setSource}
        items={SOURCES.map(s => ({
          key: s,
          icon: s === 'all' ? faLayerGroup : SOURCE_ICONS[s],
          label: s === 'all' ? tr('common_all') : sourceLabel(s),
        }))}
      />
      <View style={styles.root}>
        <FlatList
          key={key}
          ref={list}
          data={items ?? []}
          keyExtractor={x => String(x.id)}
          contentContainerStyle={[styles.list, {paddingBottom: insets.bottom + 24}]}
          renderItem={({item}) => <BoardCard task={item} showStatus onPress={() => navigation.navigate('BoardTask', {taskId: item.id})} />}
          onEndReachedThreshold={0.4}
          onEndReached={more}
          ListFooterComponent={loadingMore ? <ActivityIndicator style={styles.more} color={t.t3} /> : null}
          ListEmptyComponent={
            <EmptyState
              icon={error ? undefined : faListCheck}
              loading={!items && !error}
              title={error ? tr('board_load_failed') : tr('board_history_empty')}
              hint={error ?? undefined}
            />
          }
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
          }
        />
        {fresh && (
          <Pressable accessibilityRole="button" onPress={showFresh} style={({pressed}) => [styles.fresh, pressed && styles.pressed]}>
            <Icon icon={faArrowUp} size={11} color={t.t2} />
            <Text style={styles.freshText}>{tr('board_history_fresh')}</Text>
          </Pressable>
        )}
      </View>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  list: {flexGrow: 1, paddingTop: 8},
  more: {paddingVertical: 16},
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
  pressed: {opacity: 0.6},
}));
