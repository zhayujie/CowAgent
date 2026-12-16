import {faCheck, faPaperclip, faXmark} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useState} from 'react';
import {RefreshControl, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getGuestShareLog, getGuestShareLogs} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {Icon} from '../components/Icon';
import {Markdown} from '../components/Markdown';
import {SettingCard, SettingRow} from '../components/settings';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {GuestShareRecord, GuestShareSession} from '../protocol/resources';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {fullTime} from '../utils/format';

const shortId = (sessionId: string) => sessionId.slice(-8);

// Same geometry as the chat's message bubbles.
const ROW_PADDING = 14;
const AVATAR = 28;
const AVATAR_GAP = 10;
const BUBBLE_PADDING = 13;
const BUBBLE_RADIUS = 18;
const BUBBLE_INSET = ROW_PADDING * 2 + AVATAR + AVATAR_GAP + BUBBLE_PADDING * 2 + 2;

/** Every visitor conversation of one guest page, newest first. */
export function GuestShareLogsScreen({navigation, route}: StackScreenProps<RootStackParamList, 'GuestShareLogs'>) {
  const {slug, name} = route.params;
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [sessions, setSessions] = useState<GuestShareSession[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      setSessions((await getGuestShareLogs(slug)).sessions ?? []);
      setError(null);
    } catch (e) {
      setError(describeConnectError(e));
    }
  }, [slug]);

  useEffect(() => {
    load();
  }, [load]);

  const refresh = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  return (
    <View style={styles.root}>
      <PageHeader title={tr('share_logs')} subtitle={name || slug} onBack={navigation.goBack} background={t.grouped} />
      {!sessions ? (
        <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />
      ) : !sessions.length ? (
        <EmptyState title={tr('share_logs_empty')} />
      ) : (
        <ScrollView
          contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={t.t3} colors={[t.green]} />}>
          <SettingCard>
            {sessions.map((s, i) => (
              <SettingRow
                key={s.session_id}
                title={s.last || trf('share_logs_chat', {id: shortId(s.session_id)})}
                detail={[
                  `#${shortId(s.session_id)}`,
                  fullTime(s.updated_at),
                  ...(s.questions ? [trf('share_logs_questions', {n: s.questions})] : []),
                  ...(s.deleted ? [tr('share_logs_deleted')] : []),
                ].join(' · ')}
                onPress={() => navigation.navigate('GuestShareLog', {slug, sessionId: s.session_id})}
                last={i === sessions.length - 1}
              />
            ))}
          </SettingCard>
        </ScrollView>
      )}
    </View>
  );
}

/** One visitor conversation, turn by turn. */
export function GuestShareLogScreen({navigation, route}: StackScreenProps<RootStackParamList, 'GuestShareLog'>) {
  const {slug, sessionId} = route.params;
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [records, setRecords] = useState<GuestShareRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getGuestShareLog(slug, sessionId).then(
      res => setRecords(res.records ?? []),
      e => setError(describeConnectError(e)),
    );
  }, [slug, sessionId]);

  return (
    <View style={styles.page}>
      <PageHeader title={trf('share_logs_chat', {id: shortId(sessionId)})} onBack={navigation.goBack} />
      {!records ? (
        <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />
      ) : !records.length ? (
        <EmptyState title={tr('share_logs_empty')} />
      ) : (
        <ScrollView contentContainerStyle={[styles.turns, {paddingBottom: insets.bottom + 32}]}>
          {records.map((rec, i) => (
            <Turn key={`${rec.ts}-${i}`} rec={rec} />
          ))}
        </ScrollView>
      )}
    </View>
  );
}

function Turn({rec}: {rec: GuestShareRecord}) {
  const t = useTheme();
  const styles = useStyles();
  const time = fullTime(rec.ts);
  if (rec.role === 'event') {
    const key = rec.event === 'deleted' ? 'share_logs_event_deleted' : 'share_logs_event_clear';
    return <Text style={styles.event}>{`${tr(key)} · ${time}`}</Text>;
  }
  const isUser = rec.role === 'user';
  const files = isUser
    ? rec.attachments ?? []
    : (rec.files ?? []).map(f => f.path || f.file_name || '').filter(Boolean);
  const tools = isUser ? [] : (rec.steps ?? []).filter(s => s.type === 'tool');
  const meta = [
    tr(isUser ? 'share_logs_visitor' : 'share_logs_agent'),
    time,
    ...(!isUser && rec.tokens ? [`${rec.tokens} tokens`] : []),
    ...(!isUser && rec.status && rec.status !== 'done' && rec.status !== 'success' ? [rec.status] : []),
  ];
  const body = rec.content || (!isUser && rec.error ? `_${rec.error}_` : '');
  const fileChips = !!files.length && (
    <View style={[styles.chips, isUser && styles.chipsEnd]}>
      {files.map((f, i) => (
        <View key={`${f}-${i}`} style={styles.chip}>
          <Icon icon={faPaperclip} size={10} color={t.t3} />
          <Text style={styles.chipText} numberOfLines={1}>
            {f}
          </Text>
        </View>
      ))}
    </View>
  );

  if (isUser) {
    return (
      <View style={styles.userRow}>
        <Text style={[styles.meta, styles.metaEnd]}>{meta.join(' · ')}</Text>
        {!!body && (
          <View style={styles.userBubble}>
            <Text style={styles.userText} selectable>
              {body}
            </Text>
          </View>
        )}
        {fileChips}
      </View>
    );
  }
  return (
    <View style={styles.agentRow}>
      <AgentAvatar isDefault size={AVATAR} />
      <View style={styles.agentColumn}>
        <Text style={styles.meta}>{meta.join(' · ')}</Text>
        <View style={styles.bubble}>
          {!!tools.length && (
            <View style={styles.chips}>
              {tools.map((s, i) => (
                <View key={`${s.name}-${i}`} style={styles.chip}>
                  <Icon icon={s.is_error ? faXmark : faCheck} size={10} color={s.is_error ? t.danger : t.t3} />
                  <Text style={[styles.chipText, s.is_error && styles.chipError]}>{s.name || ''}</Text>
                </View>
              ))}
            </View>
          )}
          {!!body && <Markdown value={body} inset={BUBBLE_INSET} />}
          {fileChips}
        </View>
      </View>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  page: {flex: 1, backgroundColor: t.bg0},
  body: {paddingTop: 8},
  turns: {paddingTop: 4},
  meta: {marginBottom: 4, marginHorizontal: 2, fontSize: 11.5, color: t.t3, fontVariant: ['tabular-nums']},
  metaEnd: {textAlign: 'right'},
  userRow: {paddingHorizontal: ROW_PADDING, paddingTop: 18, alignItems: 'flex-end', gap: 6},
  userBubble: {
    maxWidth: '80%',
    paddingHorizontal: 15,
    paddingVertical: 10,
    borderRadius: BUBBLE_RADIUS,
    backgroundColor: t.green,
  },
  userText: {fontSize: 15, lineHeight: 22.5, color: t.onAccent, letterSpacing: 0.1},
  agentRow: {flexDirection: 'row', alignItems: 'flex-start', gap: AVATAR_GAP, paddingHorizontal: ROW_PADDING, paddingTop: 16},
  agentColumn: {flex: 1, minWidth: 0},
  bubble: {
    gap: 8,
    paddingHorizontal: BUBBLE_PADDING,
    paddingVertical: 11,
    borderRadius: BUBBLE_RADIUS,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.isDark ? t.bg1 : t.bg0,
  },
  event: {marginTop: 18, paddingHorizontal: ROW_PADDING, textAlign: 'center', fontSize: 12, color: t.t4},
  chips: {flexDirection: 'row', flexWrap: 'wrap', gap: 6},
  chipsEnd: {justifyContent: 'flex-end', maxWidth: '80%'},
  chip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    maxWidth: '100%',
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: t.line1,
  },
  chipText: {flexShrink: 1, fontSize: 11.5, color: t.t3},
  chipError: {color: t.danger},
}));
