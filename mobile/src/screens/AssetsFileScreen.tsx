import {faClockRotateLeft, faRotateLeft} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useState} from 'react';
import {ActivityIndicator, FlatList, Pressable, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getAssetsFileDiff, restoreAsset} from '../api/cowApi';
import {DiffCounts, DiffLine, DiffNote, diffNote, FileStatus} from '../components/AssetParts';
import {Icon} from '../components/Icon';
import {ConfirmSheet, MONO} from '../components/settings';
import {SHEET_DISMISS_MS} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {AssetFileDiff} from '../protocol/assets';
import {useAssetsStore} from '../store/assetsStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {diffRows, fileName, historyFailureText, type DiffRow} from '../utils/assets';

type Props = StackScreenProps<RootStackParamList, 'AssetsFile'>;

/** How one file changed in a version, line by line, with putting it back as that version had it. */
export function AssetsFileScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const {id, path, status, restoreTo} = route.params;
  const deleted = status === 'deleted';
  const [file, setFile] = useState<AssetFileDiff | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setFile(await getAssetsFileDiff(id, path));
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [id, path]);

  useEffect(() => {
    load();
  }, [load]);

  const note = file ? diffNote(file) : '';
  const rows = useMemo(() => (file && !note ? diffRows(file.lines) : []), [file, note]);

  const restore = async () => {
    setError('');
    try {
      const res = await restoreAsset(path, restoreTo);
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

  const restoreKey = deleted ? 'assets_restore_deleted' : 'assets_restore';

  return (
    <View style={styles.root}>
      <PageHeader title={fileName(path)} onBack={navigation.goBack} />
      <FlatList
        data={rows}
        keyExtractor={(_row, i) => String(i)}
        renderItem={({item}: {item: DiffRow}) => <DiffLine row={item} />}
        initialNumToRender={40}
        contentContainerStyle={{paddingBottom: insets.bottom + 32}}
        ListHeaderComponent={
          <View style={styles.head}>
            <View style={styles.headLine}>
              <FileStatus status={status} />
              <Text style={styles.path} selectable>
                {path}
              </Text>
              {!!file && (file.added > 0 || file.removed > 0) && <DiffCounts added={file.added} removed={file.removed} />}
            </View>
            <View style={styles.actions}>
              <Pressable
                accessibilityRole="button"
                hitSlop={6}
                onPress={() => navigation.push('AssetsHistory', {path})}
                style={({pressed}) => [styles.action, pressed && styles.pressed]}>
                <Icon icon={faClockRotateLeft} size={10} color={t.t2} />
                <Text style={styles.actionText}>{tr('assets_file_history')}</Text>
              </Pressable>
              {!!restoreTo && (
                <Pressable
                  accessibilityRole="button"
                  hitSlop={6}
                  onPress={() => setConfirming(true)}
                  style={({pressed}) => [styles.action, pressed && styles.pressed]}>
                  <Icon icon={faRotateLeft} size={10} color={t.t2} />
                  <Text style={styles.actionText}>{tr(restoreKey)}</Text>
                </Pressable>
              )}
            </View>
            {!!error && <Text style={styles.error}>{error}</Text>}
          </View>
        }
        ListEmptyComponent={
          loading ? (
            <ActivityIndicator style={styles.loading} color={t.t3} />
          ) : (
            <DiffNote>{failed ? tr('assets_history_failed') : note}</DiffNote>
          )
        }
        ListFooterComponent={file?.truncated && !note ? <DiffNote>{tr('assets_diff_truncated')}</DiffNote> : null}
      />
      <ConfirmSheet
        visible={confirming}
        title={tr(restoreKey)}
        message={trf(deleted ? 'assets_restore_deleted_confirm' : 'assets_restore_confirm', {path})}
        confirmLabel={tr(restoreKey)}
        onConfirm={restore}
        onClose={() => setConfirming(false)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  head: {
    paddingHorizontal: 16,
    paddingTop: 8,
    paddingBottom: 12,
    gap: 10,
    marginBottom: 4,
    borderBottomWidth: 1,
    borderBottomColor: t.line1,
  },
  headLine: {flexDirection: 'row', alignItems: 'center', gap: 8},
  path: {flex: 1, minWidth: 0, fontFamily: MONO, fontSize: 12.5, color: t.t1},
  actions: {flexDirection: 'row', flexWrap: 'wrap', gap: 8},
  action: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    height: 28,
    paddingHorizontal: 10,
    borderRadius: radius.xs,
    backgroundColor: t.bg2,
    borderWidth: 1,
    borderColor: t.line1,
  },
  actionText: {fontSize: 12, color: t.t2},
  pressed: {opacity: 0.6},
  error: {fontSize: 13, lineHeight: 19, color: t.danger},
  loading: {marginTop: 32},
}));
