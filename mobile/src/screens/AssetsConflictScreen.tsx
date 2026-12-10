import {faCheck, faCircleCheck, faCodeCompare} from '@fortawesome/free-solid-svg-icons';
import {useIsFocused} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Pressable, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {compareAsset} from '../api/cowApi';
import {DiffCounts, DiffNote, DiffView} from '../components/AssetParts';
import {Icon} from '../components/Icon';
import {Markdown} from '../components/Markdown';
import {ActionButton, MONO} from '../components/settings';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {AssetCompare} from '../protocol/assets';
import type {TaskApproval} from '../protocol/resources';
import {useAssetsStore} from '../store/assetsStore';
import {describeConnectError} from '../store/serverStore';
import {answeredHere, useTaskInboxStore} from '../store/taskInboxStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {useForeground} from '../utils/useForeground';

type Props = StackScreenProps<RootStackParamList, 'AssetsConflict'>;

interface Choice {
  label: string;
  /** The version this choice switches the file to; empty for keeping it as it is. */
  blob: string;
  view: AssetCompare | null;
  failed: boolean;
}

function choicesOf(appr: TaskApproval): Choice[] {
  const payload = appr.payload || {};
  const versions = Array.isArray(payload.versions) ? (payload.versions as {sha?: string}[]) : null;
  const blobs = versions ? versions.map(v => v.sha || '') : [String(payload.other_sha || '')];
  return (appr.options || []).map((label, i) => ({label, blob: i ? blobs[i - 1] || '' : '', view: null, failed: false}));
}

/** A sync conflict from the inbox: every choice with what it does to the file,
 *  so the pick is made from the diff rather than from the card's summary. */
export function AssetsConflictScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const {approvalId} = route.params;
  const focused = useIsFocused();
  const live = useTaskInboxStore(s => s.approvals.find(a => a.id === approvalId));
  // Deciding drops it from the store; keep showing it while the page goes back.
  const kept = useRef(live);
  if (live) {
    kept.current = live;
  }
  const appr = live ?? (answeredHere(approvalId) ? kept.current : undefined);
  const [loaded, setLoaded] = useState(!!live);
  const [choices, setChoices] = useState<Choice[]>([]);
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const path = String(appr?.payload?.path || '');
  const apprKey = appr ? `${appr.id}` : '';

  useEffect(() => {
    if (loaded) {
      return;
    }
    useTaskInboxStore
      .getState()
      .load()
      .catch(() => undefined)
      .finally(() => setLoaded(true));
  }, [loaded]);
  useForeground(() => {
    useTaskInboxStore
      .getState()
      .load()
      .catch(() => undefined);
  }, focused);

  useEffect(() => {
    const current = kept.current;
    if (!apprKey || !current) {
      return;
    }
    const list = choicesOf(current);
    setChoices(list);
    setSelected(list.length > 1 ? 1 : 0);
    let alive = true;
    list.forEach((choice, i) => {
      if (!choice.blob) {
        return;
      }
      compareAsset(path, choice.blob)
        .then(data => alive && setChoices(cs => cs.map((c, j) => (j === i ? {...c, view: data.compare} : c))))
        .catch(() => alive && setChoices(cs => cs.map((c, j) => (j === i ? {...c, failed: true} : c))));
    });
    return () => {
      alive = false;
    };
  }, [apprKey, path]);

  const pick = async () => {
    if (!appr || busy) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      await useTaskInboxStore.getState().decide(appr, 'approve', '', selected);
      useAssetsStore.getState().load();
      showToast(tr('assets_done'));
      navigation.goBack();
    } catch (e) {
      setBusy(false);
      setError(describeConnectError(e));
    }
  };

  // The file as it is now, from whichever comparison came back first.
  const now = () => {
    const loadedView = choices.find(c => c.view)?.view;
    if (!loadedView) {
      return choices.some(c => c.blob && !c.failed) ? (
        <ActivityIndicator style={styles.spinner} color={t.t3} />
      ) : (
        <DiffNote>{tr('assets_history_failed')}</DiffNote>
      );
    }
    if (!loadedView.exists) {
      return <DiffNote>{tr('assets_conflict_missing')}</DiffNote>;
    }
    if (typeof loadedView.current !== 'string') {
      return <DiffNote>{tr(loadedView.binary ? 'assets_diff_binary' : 'assets_diff_large')}</DiffNote>;
    }
    return (
      <Text style={styles.current} selectable>
        {loadedView.current}
      </Text>
    );
  };

  const choice = choices[selected];
  let body: React.ReactNode = null;
  if (choice) {
    if (!selected) {
      body = now();
    } else if (choice.view) {
      body = <DiffView file={choice.view} />;
    } else if (choice.failed) {
      body = <DiffNote>{tr('assets_history_failed')}</DiffNote>;
    } else {
      body = <ActivityIndicator style={styles.spinner} color={t.t3} />;
    }
  }

  return (
    <View style={styles.root}>
      <PageHeader title={tr('assets_conflict_title')} subtitle={path || undefined} onBack={navigation.goBack} />
      {!appr ? (
        <EmptyState icon={faCircleCheck} loading={!loaded} title={tr('assets_conflict_gone')} />
      ) : (
        <>
          <ScrollView contentContainerStyle={styles.body}>
            {!!appr.summary && (
              <View style={styles.summary}>
                <Markdown value={appr.summary} />
              </View>
            )}
            <View style={styles.choices}>
              {choices.map((c, i) => {
                const active = i === selected;
                return (
                  <Pressable
                    key={i}
                    accessibilityRole="radio"
                    accessibilityState={{checked: active}}
                    disabled={busy}
                    onPress={() => {
                      setSelected(i);
                      setError('');
                    }}
                    style={({pressed}) => [styles.choice, active && styles.choiceActive, pressed && styles.pressed]}>
                    <View style={[styles.choiceIcon, active && styles.choiceIconActive]}>
                      <Icon icon={i ? faCodeCompare : faCheck} size={11} color={active ? t.accent : t.t3} />
                    </View>
                    <View style={styles.choiceText}>
                      <Text style={[styles.choiceLabel, active && styles.choiceLabelActive]} numberOfLines={2}>
                        {c.label}
                      </Text>
                      {!i ? (
                        <Text style={styles.choiceMeta}>{tr('assets_conflict_keep')}</Text>
                      ) : c.view ? (
                        <DiffCounts added={c.view.added} removed={c.view.removed} />
                      ) : (
                        <Text style={styles.choiceMeta}>{c.failed ? tr('assets_history_failed') : '…'}</Text>
                      )}
                    </View>
                  </Pressable>
                );
              })}
            </View>
            {!!choice && (
              <Text style={styles.caption}>
                {selected ? tr('assets_conflict_change') : tr('assets_conflict_keep')}
              </Text>
            )}
            <View style={styles.view}>{body}</View>
          </ScrollView>
          <View style={[styles.footer, {paddingBottom: insets.bottom + 12}]}>
            {!!error && <Text style={styles.error}>{trf('board_action_failed', {error})}</Text>}
            <ActionButton
              label={tr('assets_conflict_pick')}
              icon={faCheck}
              tone="primary"
              loading={busy}
              disabled={!choice}
              onPress={pick}
            />
          </View>
        </>
      )}
      <ToastHost bottom={insets.bottom + 90} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  body: {paddingHorizontal: 16, paddingTop: 8, paddingBottom: 24},
  pressed: {opacity: 0.6},
  summary: {paddingHorizontal: 12, paddingVertical: 4, borderRadius: radius.sm, backgroundColor: t.bg1},
  choices: {gap: 8, marginTop: 14},
  choice: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: t.line1,
  },
  choiceActive: {borderColor: t.accentLine, backgroundColor: t.accentSoft},
  choiceIcon: {
    width: 26,
    height: 26,
    borderRadius: 7,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.bg2,
  },
  choiceIconActive: {backgroundColor: t.bg0},
  choiceText: {flex: 1, minWidth: 0, gap: 2},
  choiceLabel: {fontSize: 14, color: t.t1},
  choiceLabelActive: {fontWeight: '600'},
  choiceMeta: {fontSize: 12, color: t.t3},
  caption: {fontSize: 12, color: t.t3, marginTop: 16, marginBottom: 8},
  view: {borderRadius: radius.sm, borderWidth: 1, borderColor: t.line1, overflow: 'hidden'},
  current: {
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontFamily: MONO,
    fontSize: 12,
    lineHeight: 18,
    color: t.t1,
  },
  spinner: {paddingVertical: 28},
  footer: {
    paddingHorizontal: 16,
    paddingTop: 10,
    borderTopWidth: 1,
    borderTopColor: t.line1,
    backgroundColor: t.bg0,
  },
  error: {fontSize: 12, lineHeight: 18, color: t.danger, marginBottom: 8},
}));
