import {faCheck, faXmark} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Image, Pressable, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getChannelAccess, getChannelClaim, setChannelAdmin, setChannelOthers, startChannelClaim} from '../api/cowApi';
import {Icon} from '../components/Icon';
import {CardLabel, ConfirmSheet, FieldSheet, Footnote, MONO, SettingCard, SettingRow} from '../components/settings';
import {Sheet} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {Chip, EmptyState, PageHeader} from '../components/ui';
import {tr, trf, type MessageKey} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {ChannelAccess} from '../protocol/resources';
import {useChannelStore} from '../store/channelStore';
import {describeConnectError} from '../store/serverStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {copyText} from '../utils/clipboard';
import {SHARE_TOOLS, TOOL_LABEL} from '../utils/guestShares';

type Props = StackScreenProps<RootStackParamList, 'ChannelAccess'>;
type Others = ChannelAccess['others'];
type Person = {id: string; name?: string; avatar?: string};

const CLAIM_POLL_MS = 2000;

const MODES: {key: Others; title: Parameters<typeof tr>[0]; desc: Parameters<typeof tr>[0]}[] = [
  {key: '', title: 'channel_access_mode_all', desc: 'channel_access_mode_all_desc'},
  {key: 'blocked', title: 'channel_access_mode_admins', desc: 'channel_access_mode_admins_desc'},
  {key: 'guest', title: 'channel_access_mode_guest', desc: 'channel_access_mode_guest_desc'},
];

/** Who a channel's bot answers. Same settings as the console's channel Access tab. */
export function ChannelAccessScreen({navigation, route}: Props) {
  const {name: channel} = route.params;
  const instanceId = route.params.instanceId ?? '';
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const reloadChannels = useChannelStore(s => s.load);
  const [data, setData] = useState<ChannelAccess | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(!!route.params.claim);
  const fresh = useRef(!!route.params.claim);
  const [editingDaily, setEditingDaily] = useState(false);
  const [removing, setRemoving] = useState<Person | null>(null);
  // A restricting mode picked before there was an admin, applied once one is added.
  const pending = useRef<Others | null>(null);
  const saveSeq = useRef(0);

  const load = useCallback(async () => {
    try {
      setData(await getChannelAccess(channel, instanceId));
      setError(null);
    } catch (e) {
      setError(describeConnectError(e));
    }
  }, [channel, instanceId]);

  useEffect(() => {
    load();
  }, [load]);

  /** Only the latest save redraws, so quick edits in a row never undo each other on screen. */
  const applyOthers = async (others: Others, guest?: ChannelAccess['guest']) => {
    const seq = ++saveSeq.current;
    try {
      const next = await setChannelOthers(channel, instanceId, others, guest);
      if (seq === saveSeq.current) {
        setData(next);
      }
      reloadChannels();
    } catch (e) {
      showToast(describeConnectError(e));
      load();
    }
  };

  if (!data) {
    return (
      <View style={styles.root}>
        <PageHeader title={tr('channel_access_title')} onBack={navigation.goBack} background={t.grouped} />
        <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />
      </View>
    );
  }

  const mode = data.others;
  const guest = data.guest;

  const pickMode = (next: Others) => {
    if (next === mode) {
      return;
    }
    // Restricting with no admin would lock everyone out, the owner included.
    if (next && !data.admins.length) {
      pending.current = next;
      setAdding(true);
      return;
    }
    applyOthers(next);
  };

  const saveGuest = (change: Partial<ChannelAccess['guest']>) => {
    const nextGuest = {...guest, ...change};
    setData({...data, guest: nextGuest});
    return applyOthers(mode, nextGuest);
  };

  const toggleTool = (tool: string) => {
    const tools = guest.tools.includes(tool) ? guest.tools.filter(x => x !== tool) : [...guest.tools, tool];
    saveGuest({tools});
  };

  const saveDaily = async (text: string) => {
    const value = Number(text);
    if (text && (!Number.isInteger(value) || value < 1)) {
      throw new Error(tr('channel_access_guest_daily_invalid'));
    }
    await saveGuest({daily_messages: text ? value : 0});
  };

  const onAdded = (who: string, next: ChannelAccess | null) => {
    fresh.current = false;
    setAdding(false);
    if (next) {
      setData(next);
    } else {
      load();
    }
    showToast(trf('channel_access_claimed', {name: who}));
    const restrict = pending.current;
    pending.current = null;
    if (restrict) {
      applyOthers(restrict);
    } else {
      reloadChannels();
    }
  };

  const removeAdmin = async (person: Person) => {
    try {
      setData(await setChannelAdmin(channel, instanceId, person.id, false));
      setRemoving(null);
    } catch (e) {
      setRemoving(null);
      showToast(describeConnectError(e));
    }
  };

  const askRemove = (person: Person) => {
    if (data.admins.length > 1 || !mode) {
      removeAdmin(person);
    } else {
      setRemoving(person);
    }
  };

  return (
    <View style={styles.root}>
      <PageHeader title={tr('channel_access_title')} onBack={navigation.goBack} background={t.grouped} />
      <ScrollView contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}>
        <CardLabel>{tr('channel_access_who')}</CardLabel>
        <SettingCard>
          {MODES.map((m, i) => (
            <SettingRow
              key={m.key || 'all'}
              title={tr(m.title)}
              detail={tr(m.desc)}
              chevron={false}
              right={mode === m.key ? <Icon icon={faCheck} size={14} color={t.green} /> : undefined}
              onPress={() => pickMode(m.key)}
              last={i === MODES.length - 1}
            />
          ))}
        </SettingCard>

        {mode === 'guest' && (
          <>
            <CardLabel>{tr('channel_access_mode_guest')}</CardLabel>
            <SettingCard>
              <SettingRow
                title={tr('channel_access_guest_daily')}
                value={guest.daily_messages ? String(guest.daily_messages) : tr('channel_access_guest_daily_none')}
                onPress={() => setEditingDaily(true)}
              />
              <View style={styles.toolsBlock}>
                <Text style={styles.toolsTitle}>{tr('channel_access_guest_tools')}</Text>
                <View style={styles.tools}>
                  {SHARE_TOOLS.map(tool => (
                    <Chip
                      key={tool}
                      label={TOOL_LABEL[tool] ?? tool}
                      active={guest.tools.includes(tool)}
                      onPress={() => toggleTool(tool)}
                    />
                  ))}
                </View>
              </View>
            </SettingCard>
            <Footnote>{tr('channel_access_guest_tools_tip')}</Footnote>
          </>
        )}

        {!!mode && (
          <>
            <CardLabel
              action={
                <Pressable accessibilityRole="button" hitSlop={8} onPress={() => setAdding(true)}>
                  <Text style={styles.link}>{tr('channel_access_add')}</Text>
                </Pressable>
              }>
              {tr('channel_access_admins')}
            </CardLabel>
            <SettingCard>
              {data.admins.length ? (
                data.admins.map((a, i) => (
                  <SettingRow
                    key={a.id}
                    leading={<Avatar person={a} />}
                    title={a.name || a.id}
                    detail={a.name ? a.id : undefined}
                    chevron={false}
                    action={
                      <Pressable
                        accessibilityRole="button"
                        accessibilityLabel={tr('channel_access_remove')}
                        hitSlop={10}
                        onPress={() => askRemove(a)}
                        style={styles.remove}>
                        <Icon icon={faXmark} size={14} color={t.t3} />
                      </Pressable>
                    }
                    last={i === data.admins.length - 1}
                  />
                ))
              ) : (
                <SettingRow title={tr('channel_access_no_admin')} dim last />
              )}
            </SettingCard>
            <Footnote>{tr('channel_access_admins_tip')}</Footnote>
          </>
        )}
      </ScrollView>

      <AddAdminSheet
        visible={adding}
        channel={channel}
        instanceId={instanceId}
        data={data}
        note={
          pending.current
            ? 'channel_access_need_admin'
            : fresh.current
              ? mode === 'guest'
                ? 'channel_access_new_bot_guest'
                : 'channel_access_new_bot'
              : undefined
        }
        onAdded={onAdded}
        onClose={() => {
          pending.current = null;
          fresh.current = false;
          setAdding(false);
        }}
      />
      <FieldSheet
        visible={editingDaily}
        title={tr('channel_access_guest_daily')}
        initial={guest.daily_messages ? String(guest.daily_messages) : ''}
        placeholder={tr('channel_access_guest_daily_none')}
        keyboardType="number-pad"
        onSubmit={saveDaily}
        onClose={() => setEditingDaily(false)}
      />
      <ConfirmSheet
        visible={!!removing}
        title={tr('channel_access_remove')}
        message={tr('channel_access_remove_last')}
        confirmLabel={tr('channel_access_remove')}
        danger
        onConfirm={() => (removing ? removeAdmin(removing) : undefined)}
        onClose={() => setRemoving(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

/** A code the person sends the bot privately proves the account is theirs; someone who already messaged it can be picked. */
function AddAdminSheet({
  visible,
  channel,
  instanceId,
  data,
  note,
  onAdded,
  onClose,
}: {
  visible: boolean;
  channel: string;
  instanceId: string;
  data: ChannelAccess;
  note?: MessageKey;
  /** `next` is null when the fresh settings could not be read. */
  onAdded: (who: string, next: ChannelAccess | null) => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  const [code, setCode] = useState('');
  const [status, setStatus] = useState<'waiting' | 'expired' | 'error'>('waiting');
  const [minutes, setMinutes] = useState(0);
  const [claimError, setClaimError] = useState('');
  const [round, setRound] = useState(0);
  const onAddedRef = useRef(onAdded);
  onAddedRef.current = onAdded;

  useEffect(() => {
    if (!visible) {
      return;
    }
    let alive = true;
    let timer: ReturnType<typeof setInterval> | undefined;
    setCode('');
    setStatus('waiting');
    startChannelClaim(channel, instanceId).then(
      claim => {
        if (!alive) {
          return;
        }
        setCode(claim.code);
        setMinutes(Math.round(claim.expires_in / 60));
        timer = setInterval(async () => {
          try {
            const s = await getChannelClaim(channel, instanceId);
            if (!alive) {
              return;
            }
            if (s.claimed_by) {
              clearInterval(timer);
              const next = await getChannelAccess(channel, instanceId).catch(() => null);
              if (alive) {
                onAddedRef.current(s.claimed_by.name || s.claimed_by.id, next);
              }
            } else if (!s.pending) {
              clearInterval(timer);
              setStatus('expired');
            }
          } catch {
            // Keep polling through a blip.
          }
        }, CLAIM_POLL_MS);
      },
      e => {
        if (alive) {
          setStatus('error');
          setClaimError(describeConnectError(e));
        }
      },
    );
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [visible, round, channel, instanceId]);

  const suggested = data.suggested;
  const candidates: (Person & {owner?: boolean})[] = [
    ...(suggested ? [{...suggested, owner: true}] : []),
    ...data.contacts.filter(c => !suggested || c.id !== suggested.id),
  ];

  const pick = async (person: Person) => {
    try {
      onAdded(person.name || person.id, await setChannelAdmin(channel, instanceId, person.id, true, person.name ?? ''));
    } catch (e) {
      showToast(describeConnectError(e));
    }
  };

  const command = code ? `/claim ${code}` : '/claim ······';

  return (
    <Sheet visible={visible} onClose={onClose} title={tr('channel_admin_title')}>
      <ScrollView style={styles.sheetBody} bounces={false} keyboardShouldPersistTaps="handled">
        {note && <Text style={styles.need}>{tr(note)}</Text>}

        <Text style={styles.way}>{tr('channel_admin_way_code')}</Text>
        <Text style={styles.wayTip}>
          {tr(
            channel === 'telegram'
              ? 'channel_admin_code_tip_telegram'
              : channel === 'discord'
                ? 'channel_admin_code_tip_discord'
                : 'channel_admin_code_tip',
          )}
        </Text>
        <Pressable
          accessibilityRole="button"
          disabled={!code}
          onPress={async () => showToast(tr((await copyText(command)) ? 'common_copied' : 'access_copy_failed'))}
          style={({pressed}) => [styles.code, pressed && styles.codePressed]}>
          <Text style={styles.codeText} selectable>
            {command}
          </Text>
          {!!code && <Text style={styles.link}>{tr('common_copy')}</Text>}
        </Pressable>
        {status === 'waiting' && !!code && (
          <Text style={styles.claimStatus}>{trf('channel_admin_code_wait', {minutes})}</Text>
        )}
        {status === 'expired' && (
          <Text style={styles.claimStatus}>
            {tr('channel_access_claim_expired')}
            {'  '}
            <Text style={styles.link} onPress={() => setRound(r => r + 1)}>
              {tr('channel_admin_code_renew')}
            </Text>
          </Text>
        )}
        {status === 'error' && <Text style={[styles.claimStatus, styles.error]}>{claimError}</Text>}

        <Text style={[styles.way, styles.wayGap]}>{tr('channel_admin_way_pick')}</Text>
        {candidates.length ? (
          <View style={styles.pickList}>
            {candidates.map((c, i) => {
              const name = c.name || (c.owner ? tr('channel_access_owner_tag') : c.id);
              return (
                <Pressable
                  key={c.id}
                  accessibilityRole="button"
                  onPress={() => pick(c)}
                  style={({pressed}) => [styles.pickRow, i > 0 && styles.pickDivider, pressed && styles.codePressed]}>
                  <Avatar person={{...c, name}} />
                  <View style={styles.pickText}>
                    <View style={styles.pickNameLine}>
                      <Text style={styles.pickName} numberOfLines={1}>
                        {name}
                      </Text>
                      {c.owner && !!c.name && <Text style={styles.tag}>{tr('channel_access_owner_tag')}</Text>}
                    </View>
                    {name !== c.id && (
                      <Text style={styles.pickId} numberOfLines={1}>
                        {c.id}
                      </Text>
                    )}
                  </View>
                  <Text style={styles.link}>{tr('channel_access_add')}</Text>
                </Pressable>
              );
            })}
          </View>
        ) : (
          <Text style={styles.wayTip}>{tr('channel_admin_pick_empty')}</Text>
        )}
      </ScrollView>
    </Sheet>
  );
}

function Avatar({person}: {person: Person}) {
  const styles = useStyles();
  const [failed, setFailed] = useState(false);
  if (person.avatar && !failed) {
    return <Image source={{uri: person.avatar}} style={styles.avatar} onError={() => setFailed(true)} />;
  }
  return (
    <View style={[styles.avatar, styles.avatarFallback]}>
      <Text style={styles.avatarLetter}>{((person.name || person.id || '?').trim()[0] || '?').toUpperCase()}</Text>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  body: {paddingTop: 8},
  link: {fontSize: 13, fontWeight: '500', color: t.accent},
  remove: {paddingVertical: 8, paddingLeft: 12},
  toolsBlock: {paddingHorizontal: 14, paddingTop: 12, paddingBottom: 14},
  toolsTitle: {fontSize: 15, color: t.t1, marginBottom: 10},
  tools: {flexDirection: 'row', flexWrap: 'wrap', gap: 8},
  avatar: {width: 30, height: 30, borderRadius: 15},
  avatarFallback: {alignItems: 'center', justifyContent: 'center', backgroundColor: t.bg2},
  avatarLetter: {fontSize: 13, fontWeight: '600', color: t.t2},
  sheetBody: {maxHeight: 560, paddingHorizontal: 18},
  need: {fontSize: 13, lineHeight: 19, color: t.warn, marginBottom: 12},
  way: {fontSize: 14, fontWeight: '600', color: t.t1},
  wayGap: {marginTop: 22},
  wayTip: {fontSize: 13, lineHeight: 19, color: t.t3, marginTop: 4},
  code: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    marginTop: 10,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
  },
  codePressed: {opacity: 0.7},
  codeText: {flex: 1, fontFamily: MONO, fontSize: 15, color: t.t1},
  claimStatus: {fontSize: 12.5, color: t.t3, marginTop: 8},
  error: {color: t.danger},
  pickList: {marginTop: 10, borderRadius: radius.sm, borderWidth: 1, borderColor: t.line1, overflow: 'hidden'},
  pickRow: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 12, paddingVertical: 10},
  pickDivider: {borderTopWidth: 1, borderTopColor: t.line1},
  pickText: {flex: 1, minWidth: 0},
  pickNameLine: {flexDirection: 'row', alignItems: 'center', gap: 6},
  pickName: {flexShrink: 1, fontSize: 15, color: t.t1},
  pickId: {fontFamily: MONO, fontSize: 12, color: t.t3, marginTop: 2},
  tag: {
    fontSize: 10.5,
    color: t.t3,
    paddingHorizontal: 6,
    paddingVertical: 1,
    borderRadius: 4,
    overflow: 'hidden',
    backgroundColor: t.bg2,
  },
}));
