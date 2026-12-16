import {faChevronRight, faRotateLeft} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useState} from 'react';
import {FlatList, Pressable, RefreshControl, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getAssetsVersion, revertAssetsVersion} from '../api/cowApi';
import {DiffCounts, FileStatus, KindIcon} from '../components/AssetParts';
import {Icon} from '../components/Icon';
import {ConfirmSheet, MONO} from '../components/settings';
import {SHEET_DISMISS_MS} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {AssetVersionDetail} from '../protocol/assets';
import {useAssetsStore} from '../store/assetsStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {assetsTime, historyFailureText, isFirstVersion, versionTitle} from '../utils/assets';

type Props = StackScreenProps<RootStackParamList, 'AssetsVersion'>;
type ChangedFile = AssetVersionDetail['files'][number];

/**
 * One version: the files it changed, each opened on its own so a large version never
 * loads every diff at once, and undoing the whole version.
 */
export function AssetsVersionScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const {id} = route.params;
  const [detail, setDetail] = useState<AssetVersionDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setDetail((await getAssetsVersion(id)).version);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const revert = async () => {
    setError('');
    try {
      const res = await revertAssetsVersion(id);
      // Toasts sit under the sheet's modal, so they wait for it to close.
      const done = res?.version ? tr('assets_done') : tr('assets_nothing_changed');
      setTimeout(() => showToast(done), SHEET_DISMISS_MS);
      useAssetsStore.getState().load();
    } catch (e) {
      setError(historyFailureText(e));
    } finally {
      setConfirming(false);
    }
  };

  const v = detail;
  const first = !!v && isFirstVersion(v);

  const openFile = (f: ChangedFile) => {
    if (!v) {
      return;
    }
    // A deleted file comes back as it was just before; anything else as this version left it.
    const restoreTo = f.status === 'deleted' ? v.parents[0] || '' : v.id;
    navigation.navigate('AssetsFile', {id: v.id, path: f.path, status: f.status, restoreTo});
  };

  const renderFile = ({item: f}: {item: ChangedFile}) => (
    <Pressable
      accessibilityRole="button"
      onPress={() => openFile(f)}
      style={({pressed}) => [styles.file, pressed && styles.filePressed]}>
      <FileStatus status={f.status} />
      <Text style={styles.filePath} numberOfLines={2}>
        {f.path}
      </Text>
      {((f.added ?? 0) > 0 || (f.removed ?? 0) > 0) && <DiffCounts added={f.added ?? 0} removed={f.removed ?? 0} />}
      <Icon icon={faChevronRight} size={10} color={t.t4} />
    </Pressable>
  );

  return (
    <View style={styles.root}>
      <PageHeader title={tr('assets_version_title')} onBack={navigation.goBack} />
      {!v ? (
        <EmptyState loading={loading} title={failed ? tr('assets_history_failed') : ''} />
      ) : (
        <FlatList
          data={v.files}
          keyExtractor={f => f.path}
          renderItem={renderFile}
          initialNumToRender={30}
          contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}
          refreshControl={<RefreshControl refreshing={false} onRefresh={load} tintColor={t.t3} colors={[t.green]} />}
          ListHeaderComponent={
            <View style={styles.header}>
              <View style={styles.head}>
                <KindIcon version={v} size={34} />
                <View style={styles.headText}>
                  <Text style={styles.title} selectable>
                    {versionTitle(v)}
                  </Text>
                  <Text style={styles.meta} selectable>
                    {v.device_name} · {assetsTime(v.time)} · <Text style={styles.sha}>{v.id.slice(0, 8)}</Text>
                  </Text>
                </View>
              </View>
              {!first && !!v.files.length && (
                <Pressable
                  accessibilityRole="button"
                  onPress={() => setConfirming(true)}
                  style={({pressed}) => [styles.revert, pressed && styles.pressed]}>
                  <Icon icon={faRotateLeft} size={12} color={t.t1} />
                  <Text style={styles.revertText}>{tr('assets_revert')}</Text>
                </Pressable>
              )}
              {!!(v.conflicts || []).length && (
                <Text style={[styles.note, styles.noteWarn]}>
                  {trf('assets_detail_conflicts', {files: v.conflicts.join(', ')})}
                </Text>
              )}
              {first && <Text style={styles.note}>{trf('assets_first_note', {name: v.device_name || ''})}</Text>}
              {!!error && <Text style={styles.error}>{error}</Text>}
            </View>
          }
          ListEmptyComponent={<Text style={styles.empty}>{tr('assets_diff_empty')}</Text>}
        />
      )}
      <ConfirmSheet
        visible={confirming}
        title={tr('assets_revert')}
        message={tr('assets_revert_confirm')}
        confirmLabel={tr('assets_revert')}
        onConfirm={revert}
        onClose={() => setConfirming(false)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  body: {paddingHorizontal: 16, paddingTop: 8},
  header: {paddingBottom: 8},
  pressed: {opacity: 0.6},
  head: {flexDirection: 'row', alignItems: 'flex-start', gap: 12},
  headText: {flex: 1, minWidth: 0},
  title: {fontSize: 17, fontWeight: '600', lineHeight: 23, color: t.t1, letterSpacing: -0.2},
  meta: {fontSize: 12.5, color: t.t3, marginTop: 3},
  sha: {fontFamily: MONO},
  revert: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    height: 40,
    marginTop: 14,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
    borderWidth: 1,
    borderColor: t.line1,
  },
  revertText: {fontSize: 14, fontWeight: '500', color: t.t1},
  note: {
    marginTop: 12,
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderRadius: radius.sm,
    fontSize: 13,
    lineHeight: 19,
    color: t.t2,
    backgroundColor: t.bg2,
    overflow: 'hidden',
  },
  noteWarn: {color: t.warn, backgroundColor: t.warnSoft},
  error: {marginTop: 12, fontSize: 13, lineHeight: 19, color: t.danger},
  empty: {marginTop: 18, fontSize: 14, color: t.t3},
  file: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    minHeight: 48,
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: t.line1,
  },
  filePressed: {opacity: 0.6},
  filePath: {flex: 1, minWidth: 0, fontFamily: MONO, fontSize: 12.5, color: t.t1},
}));
