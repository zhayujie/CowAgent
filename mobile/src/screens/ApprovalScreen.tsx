import {faArrowUpRightFromSquare, faCircleCheck} from '@fortawesome/free-solid-svg-icons';
import {useIsFocused} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useEffect, useRef, useState} from 'react';
import {Pressable, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {Icon} from '../components/Icon';
import {AvoidKeyboard} from '../components/AvoidKeyboard';
import {ApprovalCard} from '../components/TaskParts';
import {ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import {describeConnectError} from '../store/serverStore';
import {answeredHere, useTaskInboxStore} from '../store/taskInboxStore';
import {makeStyles, useTheme} from '../theme/theme';
import {relTime} from '../utils/board';
import {useForeground} from '../utils/useForeground';

type Props = StackScreenProps<RootStackParamList, 'Approval'>;

/** One approval opened from the inbox, to read in full and answer; back to the inbox once answered. */
export function ApprovalScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const {approvalId} = route.params;
  const focused = useIsFocused();
  const live = useTaskInboxStore(s => s.approvals.find(a => a.id === approvalId));
  // Answering drops it from the store; keep showing it while the page goes back.
  const kept = useRef(live);
  if (live) {
    kept.current = live;
  }
  // One answered on another device drops out the same way, and can no longer be answered here.
  const approval = live ?? (answeredHere(approvalId) ? kept.current : undefined);
  const [loaded, setLoaded] = useState(!!live);
  const [error, setError] = useState<string | null>(null);

  // Opened from a link before the inbox loaded, or answered elsewhere meanwhile.
  useEffect(() => {
    if (loaded) {
      return;
    }
    useTaskInboxStore
      .getState()
      .load()
      .catch(e => setError(describeConnectError(e)))
      .finally(() => setLoaded(true));
  }, [loaded]);
  useForeground(() => {
    useTaskInboxStore
      .getState()
      .load()
      .catch(() => undefined);
  }, focused);

  const openTask = (id: number) => navigation.navigate('BoardTask', {taskId: id});
  const from = approval
    ? [
        approval.task_id
          ? trf('inbox_from_task', {id: approval.task_id}) + (approval.task_title ? ` · ${approval.task_title}` : '')
          : approval.kind === 'asset_conflict'
            ? tr('sync_title')
            : '',
        relTime(approval.created_at),
      ]
        .filter(Boolean)
        .join(' · ')
    : '';

  return (
    <View style={styles.root}>
      <PageHeader
        title={tr('approval_page_title')}
        onBack={navigation.goBack}
        right={
          approval?.task_id ? (
            <Pressable
              accessibilityRole="button"
              hitSlop={8}
              onPress={() => openTask(approval.task_id)}
              style={({pressed}) => [styles.headLink, pressed && styles.pressed]}>
              <Text style={styles.headLinkText}>{tr('approval_open_task')}</Text>
            </Pressable>
          ) : undefined
        }
      />
      <AvoidKeyboard style={styles.root}>
        {approval ? (
          <ScrollView
            keyboardShouldPersistTaps="handled"
            keyboardDismissMode="on-drag"
            contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}>
            {!!approval.task_id && (
              <Pressable
                accessibilityRole="link"
                onPress={() => openTask(approval.task_id)}
                style={({pressed}) => [styles.from, pressed && styles.pressed]}>
                <Icon icon={faArrowUpRightFromSquare} size={9} color={t.t4} />
                <Text style={styles.fromText} numberOfLines={1}>
                  {from}
                </Text>
              </Pressable>
            )}
            <ApprovalCard approval={approval} page onDecided={() => navigation.goBack()} />
          </ScrollView>
        ) : error ? (
          <EmptyState title={tr('board_load_failed')} hint={error} />
        ) : (
          <EmptyState icon={faCircleCheck} loading={!loaded} title={tr('approval_gone')} />
        )}
      </AvoidKeyboard>
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  body: {paddingHorizontal: 18, paddingTop: 8},
  pressed: {opacity: 0.6},
  headLink: {paddingHorizontal: 8, height: 36, justifyContent: 'center'},
  headLinkText: {fontSize: 14, color: t.accent},
  from: {flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 10},
  fromText: {flexShrink: 1, fontSize: 13, color: t.t3},
}));
