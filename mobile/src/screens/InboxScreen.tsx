import {faCheck, faCheckDouble, faChevronDown, faChevronUp, faCircleCheck, faCircleXmark, faInbox} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  Text,
  View,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {AgentAvatar} from '../components/AgentAvatar';
import {AvoidKeyboard} from '../components/AvoidKeyboard';
import {Icon} from '../components/Icon';
import {Markdown} from '../components/Markdown';
import {ApprovalReply} from '../components/TaskParts';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader, Segmented} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {InboxResult, TaskApproval} from '../protocol/resources';
import {useAgentStore} from '../store/agentStore';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore} from '../store/taskInboxStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {relTime} from '../utils/board';

type Props = StackScreenProps<RootStackParamList, 'Inbox'>;
type Tab = 'pending' | 'results';

const DETAILS_FOLDED = 132;
/** Two lines of an approval's question, as its card shows it folded. */
const LABEL_FOLDED = 46;
/** How far from the end of the results the next page is asked for. */
const MORE_AHEAD = 400;

/**
 * The console's inbox in two tabs: the approvals tasks wait on, each with the task it
 * came from; and the results not yet opened. An answered approval reads back on its
 * task's page, as on the console.
 */
export function InboxScreen({navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const {approvals, approvalsCursor, pending, results, resultsCursor, unread, load, loadMoreApprovals, loadMoreResults, markAllRead} =
    useTaskInboxStore();
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadingApprovals, setLoadingApprovals] = useState(false);
  const [tab, setTab] = useState<Tab>('pending');
  /** The one approval card unfolded; opening another folds it. */
  const [expanded, setExpanded] = useState<number | null>(null);
  const picked = useRef(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const reload = useCallback(async () => {
    try {
      await load();
      setError(null);
    } catch (e) {
      setError(describeConnectError(e));
    } finally {
      setLoaded(true);
    }
  }, [load]);

  useEffect(() => navigation.addListener('focus', reload), [navigation, reload]);

  // Opens on what waits; with nothing waiting, on what came back. Once, so answering
  // the last approval doesn't move the page.
  useEffect(() => {
    if (!loaded || picked.current) {
      return;
    }
    picked.current = true;
    setTab(approvals.length || !results.length ? 'pending' : 'results');
  }, [loaded, approvals.length, results.length]);

  const pick = (key: Tab) => {
    picked.current = true;
    setTab(key);
  };
  const open = (taskId: number) => navigation.navigate('BoardTask', {taskId});
  const failed = (title: string) =>
    error ? (
      <EmptyState title={tr('board_load_failed')} hint={error} />
    ) : (
      <EmptyState icon={faCircleCheck} loading={!loaded} title={title} />
    );

  const moreApprovals = () => {
    setLoadingApprovals(true);
    loadMoreApprovals()
      .catch(e => showToast(trf('board_action_failed', {error: describeConnectError(e)})))
      .finally(() => setLoadingApprovals(false));
  };

  const pendingTab = approvals.length ? (
    <>
      {approvals.map(a => (
        <PendingCard
          key={a.id}
          approval={a}
          open={expanded === a.id}
          onToggle={() => setExpanded(id => (id === a.id ? null : a.id))}
          onPress={() => navigation.navigate('Approval', {approvalId: a.id})}
        />
      ))}
      {!!approvalsCursor && (
        <Pressable
          accessibilityRole="button"
          disabled={loadingApprovals}
          onPress={moreApprovals}
          style={({pressed}) => [styles.loadMore, pressed && styles.pressed]}>
          {loadingApprovals ? (
            <ActivityIndicator size="small" color={t.t3} />
          ) : (
            <Text style={styles.loadMoreText}>{tr('inbox_load_more')}</Text>
          )}
        </Pressable>
      )}
    </>
  ) : (
    failed(tr('inbox_empty'))
  );

  const more = () => {
    if (!resultsCursor || loadingMore) {
      return;
    }
    setLoadingMore(true);
    loadMoreResults()
      .catch(() => undefined)
      .finally(() => setLoadingMore(false));
  };
  const nearEnd = ({nativeEvent: e}: NativeSyntheticEvent<NativeScrollEvent>) =>
    e.layoutMeasurement.height + e.contentOffset.y >= e.contentSize.height - MORE_AHEAD;

  const resultsTab = results.length ? (
    <>
      {results.map(r => (
        <ResultRow key={r.id} result={r} onPress={() => open(r.id)} />
      ))}
      {loadingMore && <ActivityIndicator style={styles.more} color={t.t3} />}
    </>
  ) : (
    failed(tr('inbox_results_empty'))
  );
  const footer = tab === 'results' && results.length > 0;
  const bottomGap = footer ? 16 : insets.bottom + 24;

  return (
    <View style={styles.root}>
      <PageHeader
        title={tr('inbox_title')}
        onBack={navigation.goBack}
        right={
          <Pressable
            accessibilityRole="button"
            hitSlop={8}
            onPress={() => navigation.navigate('Tasks', {tab: 'board'})}
            style={({pressed}) => [styles.headLink, pressed && styles.pressed]}>
            <Text style={styles.headLinkText}>{tr('inbox_open_board')}</Text>
          </Pressable>
        }
      />
      <Segmented
        value={tab}
        onChange={pick}
        counts="all"
        options={[
          {
            key: 'pending',
            label: tr('inbox_approvals'),
            count: Math.max(pending, approvals.length),
            icon: faInbox,
          },
          {
            key: 'results',
            label: tr('inbox_results'),
            count: Math.max(unread, results.length),
            icon: faCircleCheck,
          },
        ]}
      />
      <AvoidKeyboard style={styles.root}>
        <ScrollView
          key={tab}
          keyboardShouldPersistTaps="handled"
          keyboardDismissMode="on-drag"
          scrollEventThrottle={200}
          onScroll={e => tab === 'results' && nearEnd(e) && more()}
          contentContainerStyle={[styles.body, {paddingBottom: bottomGap}]}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={async () => {
                setRefreshing(true);
                await reload();
                setRefreshing(false);
              }}
              tintColor={t.t3}
              colors={[t.green]}
            />
          }>
          {tab === 'pending' ? pendingTab : resultsTab}
        </ScrollView>
      </AvoidKeyboard>
      {footer && (
        <View style={[styles.footer, {paddingBottom: insets.bottom + 10}]}>
          <Pressable
            accessibilityRole="button"
            onPress={() =>
              markAllRead().catch(e =>
                showToast(
                  trf('board_action_failed', {
                    error: describeConnectError(e),
                  }),
                ),
              )
            }
            style={({pressed}) => [styles.markAll, pressed && styles.markAllPressed]}>
            <Icon icon={faCheckDouble} size={13} color={t.t2} />
            <Text style={styles.markAllText}>{tr('inbox_mark_all_read')}</Text>
          </Pressable>
        </View>
      )}
      <ToastHost bottom={insets.bottom + (footer ? 72 : 28)} />
    </View>
  );
}

/**
 * An approval waiting: which Agent and task ask and when, then what is asked and the
 * details, with the recommended option as the suggestion; that much opens the page
 * showing it in full. Under it a note and reject or approve, to settle it right here.
 * Details too long unfold in place, and once read in full the answers are the options
 * the Agent offers, each its own button.
 */
function PendingCard({
  approval,
  open,
  onToggle,
  onPress,
}: {
  approval: TaskApproval;
  open: boolean;
  onToggle: () => void;
  onPress: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const [detailsHeight, setDetailsHeight] = useState(0);
  const [labelHeight, setLabelHeight] = useState(0);
  const defaultId = useAgentStore(s => s.defaultId);
  const agent = useAgentStore(s => {
    const id = approval.agent_id || s.defaultId || '';
    return s.agents.find(a => a.id === id) ?? s.roster.find(a => a.id === id);
  });
  // A sync conflict or an Agent's own request has no task.
  const source =
    approval.task_title ||
    (approval.task_id
      ? trf('inbox_from_task', {id: approval.task_id})
      : approval.kind === 'asset_conflict'
        ? tr('sync_title')
        : '');
  const summary = approval.summary?.trim() ?? '';
  const suggested = approval.options?.[0];
  const foldable = labelHeight > LABEL_FOLDED + 4 || detailsHeight > DETAILS_FOLDED + 4 || (approval.options?.length ?? 0) > 1;
  return (
    <View style={styles.pending}>
      <View style={styles.pendingTop}>
        <Pressable accessibilityRole="button" onPress={onPress} style={({pressed}) => [styles.pendingHead, pressed && styles.pressed]}>
          <AgentAvatar agent={agent} isDefault={!agent || agent.id === defaultId} size={20} />
          <Text style={styles.pendingSource} numberOfLines={1}>
            <Text style={styles.pendingAgent}>{agent?.name || approval.agent_id || 'Agent'}</Text>
            {source ? ` · ${source}` : ''}
          </Text>
          <Text style={styles.pendingTime}>{relTime(approval.created_at)}</Text>
        </Pressable>
        {foldable && (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={tr(open ? 'approval_less' : 'approval_more')}
            hitSlop={8}
            onPress={onToggle}
            style={({pressed}) => [styles.fold, pressed && styles.pressed]}>
            <Icon icon={open ? faChevronUp : faChevronDown} size={11} color={t.t2} />
          </Pressable>
        )}
      </View>
      {/* No button role: the summary's code blocks carry their own copy buttons, and the web can't nest a button in one. */}
      <Pressable onPress={onPress} style={({pressed}) => pressed && styles.pressed}>
        <View>
          {/* Laid out in full, unseen, to tell whether the two lines shown cut it short. */}
          <Text
            style={[styles.pendingLabel, styles.measure]}
            onLayout={e => setLabelHeight(e.nativeEvent.layout.height)}
            accessibilityElementsHidden
            importantForAccessibility="no-hide-descendants">
            {approval.label}
          </Text>
          <Text style={styles.pendingLabel} numberOfLines={open ? undefined : 2}>
            {approval.label}
          </Text>
        </View>
        {!!summary && (
          <View style={[styles.pendingDetails, !open && styles.pendingDetailsFolded]}>
            <View onLayout={e => setDetailsHeight(e.nativeEvent.layout.height)}>
              <Markdown value={summary} />
            </View>
          </View>
        )}
      </Pressable>
      {!!suggested && !open && (
        <View style={styles.suggest}>
          <Icon icon={faCheck} size={11} color={t.t3} />
          <Text style={styles.suggestText} numberOfLines={2}>
            {trf('approval_suggest', {choice: suggested})}
          </Text>
        </View>
      )}
      <ApprovalReply approval={approval} compact allOptions={open} />
    </View>
  );
}

/** A finished task not opened yet: its outcome, title and opening words. */
function ResultRow({result, onPress}: {result: InboxResult; onPress: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const failed = result.status === 'failed';
  return (
    <Pressable accessibilityRole="button" onPress={onPress} style={({pressed}) => [styles.result, pressed && styles.resultPressed]}>
      <View style={styles.resultIcon}>
        <Icon icon={failed ? faCircleXmark : faCircleCheck} size={14} color={failed ? t.danger : t.accent} />
      </View>
      <View style={styles.resultBody}>
        <View style={styles.resultTop}>
          <Text style={styles.resultTitle} numberOfLines={1}>
            {result.title ? `#${result.id} ${result.title}` : `#${result.id}`}
          </Text>
          <Text style={styles.resultTime}>{relTime(result.finished_at)}</Text>
        </View>
        {!!result.preview && (
          <Text style={[styles.resultPreview, failed && {color: t.danger}]} numberOfLines={2}>
            {result.preview}
          </Text>
        )}
      </View>
    </Pressable>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  body: {flexGrow: 1, gap: 8, paddingHorizontal: 14, paddingTop: 6},
  pressed: {opacity: 0.6},
  headLink: {paddingHorizontal: 8, height: 36, justifyContent: 'center'},
  headLinkText: {fontSize: 14, color: t.accent},
  footer: {
    paddingHorizontal: 14,
    paddingTop: 10,
    borderTopWidth: 1,
    borderTopColor: t.line1,
    backgroundColor: t.bg0,
  },
  markAll: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    minHeight: 44,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
  },
  markAllPressed: {opacity: 0.85},
  markAllText: {fontSize: 15, fontWeight: '600', color: t.t1},
  more: {paddingVertical: 12},
  loadMore: {alignItems: 'center', justifyContent: 'center', minHeight: 44, borderRadius: radius.sm, backgroundColor: t.bg2},
  loadMoreText: {fontSize: 14, color: t.t2},
  pending: {
    padding: 14,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
  },
  pendingTop: {flexDirection: 'row', alignItems: 'center', gap: 10},
  pendingHead: {flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 8},
  pendingSource: {flex: 1, minWidth: 0, fontSize: 13, color: t.t3},
  pendingAgent: {color: t.t2, fontWeight: '500'},
  pendingTime: {fontSize: 12, color: t.t4, fontVariant: ['tabular-nums']},
  pendingLabel: {fontSize: 16, lineHeight: 23, fontWeight: '600', color: t.t1, marginTop: 10},
  measure: {position: 'absolute', left: 0, right: 0, opacity: 0},
  pendingDetails: {marginTop: 4},
  pendingDetailsFolded: {maxHeight: DETAILS_FOLDED, overflow: 'hidden'},
  fold: {width: 26, height: 26, borderRadius: 13, alignItems: 'center', justifyContent: 'center', backgroundColor: t.bg2},
  suggest: {flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 8},
  suggestText: {flexShrink: 1, fontSize: 13, lineHeight: 19, fontWeight: '500', color: t.t2},
  result: {
    flexDirection: 'row',
    gap: 10,
    padding: 14,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
  },
  resultPressed: {backgroundColor: t.bg1},
  resultIcon: {marginTop: 4},
  resultBody: {flex: 1, minWidth: 0},
  resultTop: {flexDirection: 'row', alignItems: 'baseline', gap: 8},
  resultTitle: {
    flex: 1,
    fontSize: 15,
    lineHeight: 22,
    fontWeight: '600',
    color: t.t1,
  },
  resultTime: {fontSize: 12, color: t.t4, fontVariant: ['tabular-nums']},
  resultPreview: {fontSize: 13, lineHeight: 19, color: t.t3, marginTop: 3},
}));
