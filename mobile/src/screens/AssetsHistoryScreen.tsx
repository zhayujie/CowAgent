import {faChevronRight, faClockRotateLeft} from '@fortawesome/free-solid-svg-icons';
import {useFocusEffect} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useMemo, useRef, useState} from 'react';
import {ActivityIndicator, FlatList, Pressable, RefreshControl, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getAssetsLog} from '../api/cowApi';
import {graphColors, GraphCell, GraphGap, KindIcon} from '../components/AssetParts';
import {Icon} from '../components/Icon';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {AssetVersion} from '../protocol/assets';
import {useAssetsStore} from '../store/assetsStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {assetsDay, assetsTime, failureReason, fileName, versionGraph, versionTitle, type GraphRow} from '../utils/assets';

type Props = StackScreenProps<RootStackParamList, 'AssetsHistory'>;

const PAGE = 40;
const LOG_MAX = 100;
const ROW_HEIGHT = 62;
const NODE_Y = 22;
const DAY_HEIGHT = 34;

type Item =
  | {type: 'day'; key: string; day: string; lanes: ({color: number} | null)[]}
  | {type: 'version'; key: string; v: AssetVersion; row?: GraphRow};

/** Every version of the user's assets, newest first; `path` narrows it to one file. */
export function AssetsHistoryScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const path = route.params?.path ?? '';
  const self = useAssetsStore(s => s.sync?.self);
  const [versions, setVersions] = useState<AssetVersion[]>([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);
  const shown = useRef(0);
  shown.current = versions.length;

  const loadPage = useCallback(
    async (offset: number, limit = PAGE) => {
      const mine = ++seq.current;
      setLoading(true);
      try {
        const data = await getAssetsLog(limit, offset, path);
        if (mine !== seq.current) {
          return;
        }
        setVersions(list => (offset ? [...list, ...(data.versions || [])] : data.versions || []));
        setMore(!!data.more);
        setError(null);
      } catch (e) {
        if (mine === seq.current) {
          setError(failureReason(e) === 'unavailable' ? tr('assets_unavailable') : tr('assets_history_failed'));
        }
      } finally {
        if (mine === seq.current) {
          setLoading(false);
        }
      }
    },
    [path],
  );

  // Back from a version that was just undone or restored shows the new one on top, keeping as
  // many as were loaded so the list does not shrink back to its first page.
  useFocusEffect(
    useCallback(() => {
      loadPage(0, Math.min(LOG_MAX, Math.max(PAGE, shown.current)));
    }, [loadPage]),
  );

  const refresh = async () => {
    setRefreshing(true);
    await loadPage(0);
    setRefreshing(false);
  };

  const colors = graphColors(t);
  const graph = useMemo(
    () => versionGraph(versions, !!path, colors.length, self ? {id: self.id, name: self.name} : undefined),
    [versions, path, colors.length, self],
  );

  const items = useMemo(() => {
    const out: Item[] = [];
    let lastDay = '';
    versions.forEach((v, n) => {
      const day = assetsDay(v.time);
      if (day !== lastDay) {
        out.push({type: 'day', key: `d${v.id}`, day, lanes: graph && n ? graph.rows[n - 1].after : []});
        lastDay = day;
      }
      out.push({type: 'version', key: v.id, v, row: graph?.rows[n]});
    });
    return out;
  }, [versions, graph]);

  const renderItem = ({item}: {item: Item}) => {
    if (item.type === 'day') {
      return (
        <View style={styles.day}>
          {graph && <GraphGap lanes={item.lanes} width={graph.width} height={DAY_HEIGHT} />}
          <Text style={styles.dayText}>{item.day}</Text>
        </View>
      );
    }
    const v = item.v;
    return (
      <Pressable
        accessibilityRole="button"
        onPress={() => navigation.navigate('AssetsVersion', {id: v.id})}
        style={({pressed}) => [styles.row, pressed && styles.rowPressed]}>
        {graph && item.row && <GraphCell row={item.row} width={graph.width} height={ROW_HEIGHT} nodeY={NODE_Y} />}
        <View style={styles.kind}>
          <KindIcon version={v} />
        </View>
        <View style={styles.rowText}>
          <View style={styles.titleLine}>
            <Text style={styles.title} numberOfLines={1}>
              {versionTitle(v)}
            </Text>
            {!!(v.conflicts || []).length && <Text style={styles.chip}>{tr('assets_conflict_chip')}</Text>}
          </View>
          <Text style={styles.meta} numberOfLines={1}>
            {v.device_name} · {assetsTime(v.time)}
          </Text>
        </View>
        <Icon icon={faChevronRight} size={10} color={t.t4} />
      </Pressable>
    );
  };

  return (
    <View style={styles.root}>
      <PageHeader
        title={tr('assets_history_title')}
        subtitle={path ? trf('assets_filter_file', {name: fileName(path)}) : undefined}
        onBack={navigation.goBack}
      />
      <FlatList
        data={items}
        keyExtractor={item => item.key}
        renderItem={renderItem}
        contentContainerStyle={[styles.list, {paddingBottom: insets.bottom + 24}]}
        ListHeaderComponent={
          graph ? (
            <View style={styles.legend}>
              {graph.devices.map(d => (
                <View key={`${d.color}-${d.name}`} style={styles.legendItem}>
                  <View style={[styles.legendDot, {backgroundColor: colors[d.color]}]} />
                  <Text style={styles.legendText} numberOfLines={1}>
                    {d.name}
                  </Text>
                </View>
              ))}
            </View>
          ) : null
        }
        onEndReachedThreshold={0.4}
        onEndReached={() => {
          if (more && !loading) {
            loadPage(versions.length);
          }
        }}
        ListFooterComponent={
          !versions.length ? null : loading && !refreshing ? (
            <ActivityIndicator style={styles.more} color={t.t3} />
          ) : error ? (
            <Text style={styles.moreError}>{error}</Text>
          ) : null
        }
        ListEmptyComponent={
          <EmptyState
            icon={faClockRotateLeft}
            loading={loading && !error}
            title={error ?? tr('assets_history_empty')}
          />
        }
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={t.t3} colors={[t.green]} />
        }
      />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  list: {paddingHorizontal: 8, flexGrow: 1},
  legend: {flexDirection: 'row', flexWrap: 'wrap', gap: 12, paddingHorizontal: 10, paddingTop: 6, paddingBottom: 2},
  legendItem: {flexDirection: 'row', alignItems: 'center', gap: 6, maxWidth: '45%'},
  legendDot: {width: 7, height: 7, borderRadius: 4},
  legendText: {flexShrink: 1, fontSize: 12, color: t.t3},
  day: {flexDirection: 'row', alignItems: 'center', height: DAY_HEIGHT, paddingLeft: 6},
  dayText: {fontSize: 12, fontWeight: '500', color: t.t3, marginLeft: 4},
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    height: ROW_HEIGHT,
    paddingLeft: 6,
    paddingRight: 10,
    borderRadius: radius.sm,
  },
  rowPressed: {backgroundColor: t.bg2},
  kind: {marginLeft: 4, marginRight: 10},
  rowText: {flex: 1, minWidth: 0},
  titleLine: {flexDirection: 'row', alignItems: 'center', gap: 6},
  title: {flexShrink: 1, fontSize: 15, color: t.t1},
  chip: {
    fontSize: 11,
    fontWeight: '500',
    color: t.warn,
    backgroundColor: t.warnSoft,
    paddingHorizontal: 6,
    paddingVertical: 1,
    borderRadius: 8,
    overflow: 'hidden',
  },
  meta: {fontSize: 12, color: t.t3, marginTop: 3},
  more: {paddingVertical: 16},
  moreError: {textAlign: 'center', paddingVertical: 16, fontSize: 12, color: t.t3},
}));
