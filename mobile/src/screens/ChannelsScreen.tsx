// Integrations: chat apps, guest pages and the Chat API in one place, plus
// their users and addresses. Mirrors the desktop Integrations page.
import {
  faChevronRight,
  faCode,
  faCopy,
  faEllipsis,
  faGlobe,
  faLock,
  faPlus,
  faTowerBroadcast,
  faWindowMaximize,
} from '@fortawesome/free-solid-svg-icons';
import {useFocusEffect} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {Image, Pressable, RefreshControl, ScrollView, Text, TextInput, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {
  deleteGuestShare,
  getExternalApi,
  getGuestShares,
  getIntegrations,
  guestShareAction,
  listContacts,
  setContactAlias,
  setExternalApi,
} from '../api/cowApi';
import {ChannelIcon} from '../components/ChannelIcon';
import {Icon} from '../components/Icon';
import {ChoiceSheet, ConfirmSheet, FieldSheet} from '../components/settings';
import {Sheet, SHEET_DISMISS_MS} from '../components/Sheet';
import {Tile} from '../components/SkillIcon';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, IconButton, PageHeader, Segmented} from '../components/ui';
import {tr, trf} from '../i18n';
import {openWebPage} from '../navigation/openWeb';
import type {RootStackParamList} from '../navigation/types';
import type {
  ChannelInfo,
  Contact,
  ExternalApiState,
  GuestShare,
  GuestSharesOverview,
  IntegrationsState,
} from '../protocol/resources';
import {AccessPanel} from './AccessScreen';
import {
  SHARE_DONE,
  ShareConfirmSheet,
  shareMenuOptions,
  type ShareMenuKey,
  type ShareRisky,
} from './GuestSharesScreen';
import {useAgentStore} from '../store/agentStore';
import {useChannelStore} from '../store/channelStore';
import {activeServer, describeConnectError} from '../store/serverStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {relTime} from '../utils/board';
import {copyText} from '../utils/clipboard';
import {
  accessSummary,
  bindingSummary,
  CHANNEL_BLURB,
  channelKey,
  channelLabel,
  channelPending,
  channelStatusLabel,
  channelTitle,
  isMultiInstance,
  splitChannels,
} from '../utils/channels';
import {describeShareError, shareUrl, STATUS_LABEL} from '../utils/guestShares';
import {integrationBase} from '../utils/integrations';

type Props = StackScreenProps<RootStackParamList, 'Integrations'>;
type Tab = 'channels' | 'users' | 'settings';

const SETTLE_POLL_MS = 3000;

export function ChannelsScreen({navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const data = useChannelStore(s => s.data);
  const error = useChannelStore(s => s.error);
  const loadChannels = useChannelStore(s => s.load);
  const agents = useAgentStore(s => s.agents);
  const [tab, setTab] = useState<Tab>('channels');
  const [refreshing, setRefreshing] = useState(false);
  const [picking, setPicking] = useState(false);
  const [shares, setShares] = useState<GuestSharesOverview | null>(null);
  const [api, setApi] = useState<ExternalApiState | null>(null);
  const [access, setAccess] = useState<IntegrationsState | null>(null);
  const [accessError, setAccessError] = useState<string | null>(null);
  const [extrasLoaded, setExtrasLoaded] = useState(false);
  const [enableApi, setEnableApi] = useState(false);
  const [shareMenu, setShareMenu] = useState<GuestShare | null>(null);
  const [shareConfirm, setShareConfirm] = useState<{share: GuestShare; action: ShareRisky} | null>(null);

  const loadExtras = useCallback(async () => {
    const [shareRes, apiRes, accessRes] = await Promise.allSettled([
      getGuestShares(),
      getExternalApi(),
      getIntegrations(),
    ]);
    if (shareRes.status === 'fulfilled') {
      setShares(shareRes.value);
    }
    if (apiRes.status === 'fulfilled') {
      setApi(apiRes.value);
    }
    if (accessRes.status === 'fulfilled') {
      setAccess(accessRes.value);
      setAccessError(null);
    } else {
      setAccessError(describeConnectError(accessRes.reason));
    }
    // Guest pages and the Chat API load alongside channels; keep the list in a
    // loading state until they settle so those sections don't pop in late.
    setExtrasLoaded(true);
  }, []);

  useFocusEffect(
    useCallback(() => {
      loadChannels();
      loadExtras();
    }, [loadChannels, loadExtras]),
  );

  const {connected} = useMemo(
    () => (data ? splitChannels(data) : {connected: [] as ChannelInfo[], available: [] as ChannelInfo[]}),
    [data],
  );
  const settling = connected.some(c => channelPending(c) !== 'none');
  const shareList = shares?.shares ?? [];
  const hasAnything = connected.length > 0 || shareList.length > 0 || !!api?.enabled;

  useEffect(() => {
    if (!settling) {
      return;
    }
    const timer = setInterval(loadChannels, SETTLE_POLL_MS);
    return () => clearInterval(timer);
  }, [settling, loadChannels]);

  const refresh = async () => {
    setRefreshing(true);
    await Promise.all([loadChannels(), loadExtras()]);
    setRefreshing(false);
  };

  const nameOf = (id: string) => agents.find(a => a.id === id)?.name;
  const open = (c: ChannelInfo) => navigation.navigate('Channel', {name: c.name, instanceId: c.instance_id});
  const addChannel = (c: ChannelInfo) => {
    setPicking(false);
    setTimeout(() => navigation.navigate('Channel', {name: c.name, add: true}), SHEET_DISMISS_MS);
  };

  const pickGuest = () => {
    setPicking(false);
    setTimeout(() => {
      // Feature toggle lives on the guest-pages page; open it first when still off.
      if (shares && !shares.feature.enabled) {
        navigation.navigate('GuestShares');
      } else {
        navigation.navigate('GuestShareEdit', {});
      }
    }, SHEET_DISMISS_MS);
  };

  const pickApi = () => {
    setPicking(false);
    if (api?.enabled) {
      setTimeout(() => navigation.navigate('ExternalApi'), SHEET_DISMISS_MS);
      return;
    }
    setTimeout(() => setEnableApi(true), SHEET_DISMISS_MS);
  };

  const confirmEnableApi = async () => {
    try {
      const next = await setExternalApi('enable');
      setApi(next);
      setEnableApi(false);
      if (next.enabled) {
        navigation.navigate('ExternalApi');
      }
    } catch (e) {
      showToast(trf('extapi_action_failed', {error: describeConnectError(e)}));
    }
  };

  const feature = shares?.feature;
  const reason = feature?.reason;
  const linkBase = integrationBase(access, activeServer()?.baseUrl ?? '');

  const editShare = (share: GuestShare, focus?: 'password') =>
    navigation.navigate('GuestShareEdit', {slug: share.slug, focus});

  const copyShare = async (url: string) => {
    showToast(tr((await copyText(url)) ? 'share_link_copied' : 'access_copy_failed'));
  };

  const runShare = async (share: GuestShare, action: 'confirm' | 'enable' | ShareRisky) => {
    try {
      if (action === 'delete') {
        await deleteGuestShare(share.slug);
        setShares(prev => (prev ? {...prev, shares: prev.shares.filter(s => s.slug !== share.slug)} : prev));
      } else {
        const next = (await guestShareAction(share.slug, action)).share;
        setShares(prev => (prev ? {...prev, shares: prev.shares.map(s => (s.slug === next.slug ? next : s))} : prev));
      }
      setShareConfirm(null);
      showToast(tr(SHARE_DONE[action]));
    } catch (e) {
      showToast(describeShareError(e));
    }
  };

  const onShareMenu = (key: ShareMenuKey) => {
    const share = shareMenu;
    setShareMenu(null);
    if (!share) {
      return;
    }
    const url = shareUrl(share, linkBase);
    if (key === 'edit') {
      editShare(share);
    } else if (key === 'copy') {
      copyShare(url);
    } else if (key === 'open') {
      openWebPage(url);
    } else if (key === 'embed') {
      navigation.navigate('GuestShareEmbed', {slug: share.slug});
    } else if (key === 'logs') {
      navigation.navigate('GuestShareLogs', {slug: share.slug, name: share.name});
    } else if (key === 'enable') {
      runShare(share, 'enable');
    } else {
      setTimeout(() => setShareConfirm({share, action: key}), SHEET_DISMISS_MS);
    }
  };

  return (
    <View style={styles.root}>
      <PageHeader
        title={tr('channel_list_title')}
        onBack={navigation.goBack}
        right={
          tab === 'channels' ? (
            <IconButton
              icon={faPlus}
              label={tr('channel_add')}
              filled
              size={13}
              color={t.t1}
              onPress={() => setPicking(true)}
            />
          ) : undefined
        }
      />
      <Segmented
        value={tab}
        onChange={setTab}
        options={[
          {key: 'channels' as Tab, label: tr('channel_tab_channels')},
          {key: 'users' as Tab, label: tr('channel_tab_users')},
          {key: 'settings' as Tab, label: tr('channel_tab_settings')},
        ]}
      />

      {tab === 'channels' && (
        !data || !extrasLoaded ? (
          <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />
        ) : (
          <ScrollView
            contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}
            refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={t.t3} colors={[t.green]} />}>
            {!hasAnything ? (
              <View style={styles.hero}>
                <Tile icon={faTowerBroadcast} tone="accent" size={52} />
                <Text style={styles.heroTitle}>{tr('channel_empty')}</Text>
                <Text style={styles.heroHint}>{tr('channel_empty_hint')}</Text>
              </View>
            ) : (
              <>
                {!!connected.length && (
                  <>
                    <SectionHead title={tr('channel_group_im')} count={connected.length} />
                    <View style={styles.listCard}>
                      {connected.map((c, i) => {
                        const pending = channelPending(c);
                        const binding = data.multi_agent && c.instance_id ? bindingSummary(c, nameOf) : '';
                        const who = accessSummary(c);
                        const sub = [who, binding].filter(Boolean).join(' · ');
                        return (
                          <React.Fragment key={channelKey(c)}>
                            <Row
                              first={i === 0}
                              onPress={() => open(c)}
                              label={trf('channel_a11y_pair', {title: channelTitle(c), value: channelStatusLabel(c)})}>
                              <ChannelIcon name={c.name} />
                              <View style={styles.rowText}>
                                <View style={styles.titleLine}>
                                  <Text style={styles.rowTitle} numberOfLines={1}>
                                    {channelTitle(c)}
                                  </Text>
                                  {!!c.instance_name && <Text style={styles.tag}>{channelLabel(c)}</Text>}
                                </View>
                                <View style={styles.statusLine}>
                                  <View style={[styles.dot, pending !== 'none' ? styles.dotPending : styles.dotOn]} />
                                  <Text style={[styles.statusText, pending !== 'none' && styles.pendingText]} numberOfLines={1}>
                                    {channelStatusLabel(c)}
                                    {!!sub && <Text style={styles.bindingText}>{`  ·  ${sub}`}</Text>}
                                  </Text>
                                </View>
                              </View>
                            </Row>
                            {pending === 'scanning' && (
                              <Pressable
                                accessibilityRole="button"
                                onPress={() => open(c)}
                                style={({pressed}) => [styles.note, pressed && styles.warnPressed]}>
                                <Text style={styles.noteText}>{tr('channel_weixin_note')}</Text>
                                <Text style={styles.noteAction}>{tr('channel_weixin_login')}</Text>
                              </Pressable>
                            )}
                          </React.Fragment>
                        );
                      })}
                    </View>
                  </>
                )}

                {!!shareList.length && (
                  <>
                    <SectionHead title={tr('channel_group_web')} count={shareList.length} />
                    {reason === 'public_url_required' && (
                      <Pressable
                        accessibilityRole="button"
                        onPress={() => setTab('settings')}
                        style={({pressed}) => [styles.callout, pressed && styles.warnPressed]}>
                        <Icon icon={faGlobe} size={14} color={t.warn} />
                        <Text style={styles.calloutText}>{tr('channel_share_need_public_url')}</Text>
                        <Text style={styles.calloutAction}>{tr('channel_share_go_settings')}</Text>
                      </Pressable>
                    )}
                    {/* The access password is set on the console; the phone has no place for it. */}
                    {reason === 'web_password_required' && (
                      <View style={styles.callout}>
                        <Icon icon={faLock} size={14} color={t.warn} />
                        <Text style={styles.calloutText}>{tr('channel_share_need_password')}</Text>
                      </View>
                    )}
                    <View style={styles.listCard}>
                      {shareList.map((s, i) => (
                        <ShareRow
                          key={s.slug}
                          first={i === 0}
                          share={s}
                          url={shareUrl(s, linkBase)}
                          onEdit={focus => editShare(s, focus)}
                          onCopy={copyShare}
                          onMenu={() => setShareMenu(s)}
                          onConfirm={() => runShare(s, 'confirm')}
                        />
                      ))}
                    </View>
                  </>
                )}

                {!!api?.enabled && (
                  <>
                    <SectionHead title={tr('channel_group_api')} />
                    <View style={styles.listCard}>
                      <Row
                        first
                        onPress={() => navigation.navigate('ExternalApi')}
                        label={tr('extapi_title')}>
                        <KindTile icon={faCode} />
                        <View style={styles.rowText}>
                          <Text style={styles.rowTitle}>{tr('extapi_title')}</Text>
                          <Text style={styles.rowMeta} numberOfLines={1}>
                            {`${linkBase}/v1`}
                          </Text>
                        </View>
                        <View style={styles.statusLineAside}>
                          <View style={[styles.dot, styles.dotOn]} />
                          <Text style={styles.statusText}>{tr('channel_status_connected')}</Text>
                        </View>
                      </Row>
                    </View>
                  </>
                )}
              </>
            )}
          </ScrollView>
        )
      )}

      {tab === 'users' && (
        <UsersPane
          channelSources={Array.from(new Set(connected.map(c => c.name)))}
          sourceLabel={name => {
            const ch = data?.channels.find(c => c.name === name);
            return ch ? channelLabel(ch) : name;
          }}
          bottomPad={insets.bottom + 32}
        />
      )}

      {tab === 'settings' &&
        (access ? (
          <AccessPanel
            state={access}
            onReload={async () => {
              const next = await getIntegrations();
              setAccess(next);
              loadExtras();
            }}
            refreshing={refreshing}
            onRefresh={refresh}
            bottomPad={insets.bottom + 32}
          />
        ) : (
          <EmptyState loading={!accessError} title={tr('common_load_failed')} hint={accessError ?? undefined} />
        ))}

      <Sheet visible={picking} onClose={() => setPicking(false)} title={tr('channel_add_title')}>
        <ScrollView style={styles.pickList} bounces={false}>
          <Text style={styles.pickGroup}>{tr('channel_group_im')}</Text>
          {(data?.channels ?? []).map(c => {
            const multi = !!data && isMultiInstance(data, c.name);
            const disabled = c.active && !multi;
            return (
              <Pressable
                key={c.name}
                accessibilityRole="button"
                disabled={disabled}
                onPress={() => addChannel(c)}
                style={({pressed}) => [styles.pickRow, pressed && !disabled && styles.pickPressed, disabled && styles.pickDisabled]}>
                <ChannelIcon name={c.name} size={34} />
                <View style={styles.rowText}>
                  <Text style={styles.pickName}>{channelLabel(c)}</Text>
                  {!!CHANNEL_BLURB[c.name] && <Text style={styles.pickDesc}>{CHANNEL_BLURB[c.name]}</Text>}
                </View>
                {disabled && <Text style={styles.pickBadge}>{tr('channel_type_added')}</Text>}
              </Pressable>
            );
          })}
          <Text style={[styles.pickGroup, styles.pickGroupGap]}>{tr('channel_group_web')}</Text>
          <Pressable
            accessibilityRole="button"
            onPress={pickGuest}
            style={({pressed}) => [styles.pickRow, pressed && styles.pickPressed]}>
            <KindTile icon={faWindowMaximize} size={34} />
            <View style={styles.rowText}>
              <Text style={styles.pickName}>{tr('share_title')}</Text>
              <Text style={styles.pickDesc}>{tr('share_subtitle')}</Text>
            </View>
          </Pressable>
          <Text style={[styles.pickGroup, styles.pickGroupGap]}>{tr('channel_group_api')}</Text>
          <Pressable
            accessibilityRole="button"
            onPress={pickApi}
            style={({pressed}) => [styles.pickRow, pressed && styles.pickPressed]}>
            <KindTile icon={faCode} size={34} />
            <View style={styles.rowText}>
              <Text style={styles.pickName}>{tr('extapi_title')}</Text>
              <Text style={styles.pickDesc}>{tr('extapi_desc')}</Text>
            </View>
            {!!api?.enabled && <Text style={styles.pickBadge}>{tr('channel_type_added')}</Text>}
          </Pressable>
        </ScrollView>
      </Sheet>

      <ConfirmSheet
        visible={enableApi}
        title={tr('extapi_enable')}
        message={tr('extapi_enable_confirm')}
        confirmLabel={tr('extapi_enable_ok')}
        onConfirm={confirmEnableApi}
        onClose={() => setEnableApi(false)}
      />
      <ChoiceSheet
        visible={!!shareMenu}
        title={shareMenu?.name || shareMenu?.slug || ''}
        options={shareMenu ? shareMenuOptions(shareMenu, shareUrl(shareMenu, linkBase)) : []}
        onSelect={onShareMenu}
        onClose={() => setShareMenu(null)}
      />
      <ShareConfirmSheet
        confirm={shareConfirm}
        onConfirm={() => (shareConfirm ? runShare(shareConfirm.share, shareConfirm.action) : undefined)}
        onClose={() => setShareConfirm(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

function SectionHead({title, count}: {title: string; count?: number}) {
  const styles = useStyles();
  return (
    <View style={styles.sectionHead}>
      <Text style={styles.sectionTitle}>{title}</Text>
      {!!count && count > 1 && <Text style={styles.sectionCount}>{count}</Text>}
    </View>
  );
}

function KindTile({icon, size = 36}: {icon: typeof faCode; size?: number}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <View style={[styles.kindTile, {width: size, height: size, borderRadius: Math.round(size * 0.28)}]}>
      <Icon icon={icon} size={Math.round(size * 0.42)} color={t.t2} />
    </View>
  );
}

function Row({
  first,
  onPress,
  label,
  aside,
  children,
}: {
  first: boolean;
  onPress: () => void;
  label: string;
  /** Replaces the chevron. */
  aside?: ReactNode;
  children: ReactNode;
}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      style={({pressed}) => [styles.row, !first && styles.divider, pressed && styles.listPressed]}>
      {children}
      {aside ?? <Icon icon={faChevronRight} size={10} color={t.t4} />}
    </Pressable>
  );
}

function ShareRow({
  first,
  share,
  url,
  onEdit,
  onCopy,
  onMenu,
  onConfirm,
}: {
  first: boolean;
  share: GuestShare;
  url: string;
  onEdit: (focus?: 'password') => void;
  onCopy: (url: string) => void;
  onMenu: () => void;
  onConfirm: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const name = share.name || share.slug;
  const live = share.status === 'active';
  const warn = share.status === 'unconfirmed' || share.status === 'password_missing';
  const pending = share.pending ?? [];
  return (
    <>
      <Row
        first={first}
        onPress={() => onEdit()}
        label={trf('share_edit_name', {name})}
        aside={
          <View style={styles.rowActions}>
            {!!url && (
              <IconButton icon={faCopy} size={13} color={t.t2} label={tr('share_copy_link')} onPress={() => onCopy(url)} />
            )}
            <IconButton icon={faEllipsis} size={14} color={t.t2} label={trf('share_more_actions', {name})} onPress={onMenu} />
          </View>
        }>
        <KindTile icon={faWindowMaximize} />
        <View style={styles.rowText}>
          <Text style={styles.rowTitle} numberOfLines={1}>
            {name}
          </Text>
          <View style={styles.statusLine}>
            <View style={[styles.dot, live ? styles.dotOn : warn ? styles.dotPending : styles.dotOff]} />
            <Text style={[styles.statusText, warn && styles.pendingText]} numberOfLines={1}>
              {STATUS_LABEL[share.status]}
            </Text>
          </View>
        </View>
      </Row>
      {(share.status === 'unconfirmed' || pending.length > 0) && (
        <Pressable
          accessibilityRole="button"
          onPress={onConfirm}
          style={({pressed}) => [styles.note, pressed && styles.warnPressed]}>
          <Text style={styles.noteText}>{tr(pending.length ? 'share_pending' : 'share_unconfirmed')}</Text>
          <Text style={styles.noteAction}>{tr('share_confirm_apply')}</Text>
        </Pressable>
      )}
      {share.status === 'password_missing' && (
        <Pressable
          accessibilityRole="button"
          onPress={() => onEdit('password')}
          style={({pressed}) => [styles.note, pressed && styles.warnPressed]}>
          <Text style={styles.noteText}>{tr('share_password_missing')}</Text>
          <Text style={styles.noteAction}>{tr('share_set_password')}</Text>
        </Pressable>
      )}
    </>
  );
}

function UsersPane({
  channelSources,
  sourceLabel,
  bottomPad,
}: {
  channelSources: string[];
  sourceLabel: (source: string) => string;
  bottomPad: number;
}) {
  const t = useTheme();
  const styles = useStyles();
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [source, setSource] = useState('');
  const [rows, setRows] = useState<Contact[] | null>(null);
  const [sources, setSources] = useState<string[]>([]);
  const [profiles, setProfiles] = useState<{slug: string; name: string}[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Contact | null>(null);
  const [pickingSource, setPickingSource] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setSearch(query), 300);
    return () => clearTimeout(timer);
  }, [query]);

  const loadSeq = useRef(0);
  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    try {
      const data = await listContacts(source, search);
      if (seq !== loadSeq.current) {
        return;
      }
      if (data.status !== 'success') {
        throw new Error(data.message || tr('common_load_failed'));
      }
      setRows(data.contacts || []);
      setSources(data.sources || []);
      setProfiles(data.profiles || []);
      setError(null);
    } catch (e) {
      if (seq === loadSeq.current) {
        setError(describeConnectError(e));
      }
    }
  }, [source, search]);

  useEffect(() => {
    load();
  }, [load]);

  const label = (s: string) => (s === 'web' ? tr('contacts_source_web') : sourceLabel(s));
  const allSources = Array.from(new Set([...channelSources, ...sources, ...(source ? [source] : [])]));
  const defaultName = (c: Contact) =>
    c.channel_type === 'web' ? trf('contacts_web_visitor', {id: c.id.slice(-6)}) : c.id;

  const where = (c: Contact) => {
    const parts = [label(c.channel_type)];
    if (c.channel_name) {
      parts.push(c.channel_name);
    }
    if (c.channel_type === 'web') {
      parts.push(profiles.find(p => p.slug === c.instance_id)?.name || c.instance_id);
    } else if (c.instance_id && c.instance_id !== c.channel_type) {
      parts.push(c.instance_id);
    }
    return parts.join(' · ');
  };

  const saveAlias = async (value: string) => {
    if (!editing) {
      return;
    }
    const res = await setContactAlias(editing, value.trim(), editing.alias_avatar || '');
    if (res.status !== 'success' || !res.contact) {
      throw new Error(res.message || trf('common_save_failed_detail', {error: ''}));
    }
    const next = res.contact;
    setRows(
      prev =>
        prev?.map(c => (c.id === next.id && c.instance_id === next.instance_id && c.kind === next.kind ? next : c)) ?? null,
    );
    showToast(tr('contacts_saved'));
  };

  if (!rows) {
    return <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />;
  }

  return (
    <View style={styles.flex}>
      <View style={styles.usersTools}>
        <Pressable
          accessibilityRole="button"
          onPress={() => setPickingSource(true)}
          style={({pressed}) => [styles.sourceChip, pressed && styles.listPressed]}>
          <Text style={styles.sourceChipText} numberOfLines={1}>
            {source ? label(source) : tr('contacts_source_all')}
          </Text>
          <Icon icon={faChevronRight} size={9} color={t.t3} />
        </Pressable>
        <View style={styles.toolsDivider} />
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder={tr('contacts_search')}
          placeholderTextColor={t.t4}
          style={styles.search}
          autoCorrect={false}
          autoCapitalize="none"
          clearButtonMode="while-editing"
        />
      </View>
      <ScrollView contentContainerStyle={[styles.usersBody, {paddingBottom: bottomPad}]}>
        {!rows.length ? (
          <EmptyState title={tr('contacts_empty')} hint={tr('contacts_empty_hint')} />
        ) : (
          <View style={[styles.listCard, styles.usersList]}>
            {rows.map((c, i) => {
              const avatar = c.alias_avatar || c.avatar || c.channel_avatar;
              const title = c.alias || c.name || c.channel_name || defaultName(c);
              return (
                <Pressable
                  key={`${c.instance_id}:${c.kind}:${c.id}`}
                  accessibilityRole="button"
                  onPress={() => setEditing(c)}
                  style={({pressed}) => [styles.row, i > 0 && styles.divider, pressed && styles.listPressed]}>
                  {avatar ? (
                    <Image source={{uri: avatar}} style={styles.avatar} />
                  ) : (
                    <View style={[styles.avatar, styles.avatarFallback]}>
                      <Text style={styles.avatarLetter}>{title.slice(0, 1).toUpperCase()}</Text>
                    </View>
                  )}
                  <View style={styles.rowText}>
                    <View style={styles.titleLine}>
                      <Text style={styles.rowTitle} numberOfLines={1}>
                        {title}
                      </Text>
                      {c.kind === 'group' && <Text style={styles.tag}>{tr('contacts_group')}</Text>}
                    </View>
                    <Text style={styles.rowMeta} numberOfLines={1}>
                      {where(c)}
                      {c.messages > 0 ? ` · ${trf('contacts_messages', {n: c.messages})}` : ''}
                      {c.last_seen ? ` · ${relTime(c.last_seen)}` : ''}
                    </Text>
                  </View>
                </Pressable>
              );
            })}
          </View>
        )}
      </ScrollView>

      <Sheet visible={pickingSource} onClose={() => setPickingSource(false)} title={tr('contacts_source_all')}>
        <Pressable
          onPress={() => {
            setSource('');
            setPickingSource(false);
          }}
          style={({pressed}) => [styles.pickRow, pressed && styles.pickPressed]}>
          <Text style={styles.pickName}>{tr('contacts_source_all')}</Text>
        </Pressable>
        {allSources.map(s => (
          <Pressable
            key={s}
            onPress={() => {
              setSource(s);
              setPickingSource(false);
            }}
            style={({pressed}) => [styles.pickRow, pressed && styles.pickPressed]}>
            <Text style={styles.pickName}>{label(s)}</Text>
          </Pressable>
        ))}
      </Sheet>

      <FieldSheet
        visible={!!editing}
        title={tr('contacts_edit_title')}
        initial={editing?.alias || ''}
        placeholder={editing ? editing.name || editing.channel_name || defaultName(editing) : ''}
        hint={tr('contacts_alias_hint')}
        onSubmit={saveAlias}
        onClose={() => setEditing(null)}
      />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  flex: {flex: 1},
  body: {paddingTop: 4, flexGrow: 1},
  sectionHead: {flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 18, marginTop: 14, marginBottom: 10},
  sectionTitle: {fontSize: 16, fontWeight: '600', letterSpacing: -0.2, color: t.t1},
  sectionCount: {
    fontSize: 11,
    fontWeight: '600',
    color: t.t3,
    paddingHorizontal: 6,
    paddingVertical: 1,
    borderRadius: 5,
    overflow: 'hidden',
    backgroundColor: t.bg2,
  },
  usersBody: {flexGrow: 1},
  usersList: {marginTop: 4},
  listCard: {
    marginHorizontal: 14,
    borderRadius: radius.md,
    backgroundColor: t.bg0,
    borderWidth: 1,
    borderColor: t.line2,
    overflow: 'hidden',
  },
  listPressed: {backgroundColor: t.bg1},
  warnPressed: {opacity: 0.7},
  row: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 14, paddingVertical: 12},
  divider: {borderTopWidth: 1, borderTopColor: t.line1},
  rowText: {flex: 1, minWidth: 0},
  rowActions: {flexDirection: 'row', alignItems: 'center', marginVertical: -6, marginRight: -6},
  titleLine: {flexDirection: 'row', alignItems: 'center', gap: 6},
  rowTitle: {flexShrink: 1, fontSize: 15, fontWeight: '600', color: t.t1, letterSpacing: -0.1},
  rowMeta: {fontSize: 12.5, color: t.t3, marginTop: 3},
  tag: {
    fontSize: 10.5,
    color: t.t3,
    paddingHorizontal: 5,
    paddingVertical: 1,
    borderRadius: 5,
    overflow: 'hidden',
    backgroundColor: t.bg2,
  },
  statusLine: {flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 4},
  statusLineAside: {flexDirection: 'row', alignItems: 'center', gap: 6, marginRight: 2},
  statusText: {flexShrink: 1, fontSize: 12.5, color: t.t3},
  bindingText: {color: t.t3},
  dot: {width: 6, height: 6, borderRadius: 3},
  dotOn: {backgroundColor: t.accent},
  dotPending: {backgroundColor: t.warn},
  dotOff: {backgroundColor: t.t4},
  pendingText: {color: t.warn},
  note: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderTopWidth: 1,
    borderTopColor: t.line1,
    backgroundColor: t.warnSoft,
  },
  noteText: {flex: 1, fontSize: 12.5, color: t.warn},
  noteAction: {fontSize: 12.5, fontWeight: '600', color: t.warn},
  callout: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginHorizontal: 14,
    marginBottom: 8,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: radius.md,
    backgroundColor: t.warnSoft,
  },
  calloutText: {flex: 1, fontSize: 12.5, color: t.warn},
  calloutAction: {fontSize: 12.5, fontWeight: '600', color: t.warn},
  hero: {
    alignItems: 'center',
    marginHorizontal: 14,
    marginTop: 10,
    paddingHorizontal: 28,
    paddingTop: 30,
    paddingBottom: 26,
    borderRadius: radius.md,
    borderWidth: 1,
    borderStyle: 'dashed',
    borderColor: t.line2,
  },
  heroTitle: {fontSize: 16, fontWeight: '600', color: t.t1, marginTop: 16, letterSpacing: -0.2},
  heroHint: {fontSize: 13, lineHeight: 20, color: t.t3, marginTop: 6, textAlign: 'center'},
  pickList: {maxHeight: 520},
  pickGroup: {fontSize: 13, fontWeight: '600', color: t.t3, paddingHorizontal: 12, paddingTop: 4, paddingBottom: 6},
  pickGroupGap: {marginTop: 10},
  pickRow: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 12, paddingVertical: 10, borderRadius: radius.md},
  pickPressed: {backgroundColor: t.bg2},
  pickDisabled: {opacity: 0.45},
  pickName: {fontSize: 15, fontWeight: '500', color: t.t1},
  pickDesc: {fontSize: 12, lineHeight: 17, color: t.t3, marginTop: 2},
  pickBadge: {fontSize: 11, color: t.t3},
  kindTile: {
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.bg2,
  },
  usersTools: {
    flexDirection: 'row',
    alignItems: 'center',
    marginHorizontal: 14,
    marginTop: 8,
    marginBottom: 6,
    borderRadius: radius.md,
    backgroundColor: t.bg0,
    borderWidth: 1,
    borderColor: t.line2,
    overflow: 'hidden',
  },
  sourceChip: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'stretch',
    gap: 4,
    maxWidth: 130,
    paddingHorizontal: 12,
  },
  sourceChipText: {flexShrink: 1, fontSize: 13, fontWeight: '500', color: t.t2},
  toolsDivider: {width: 1, height: 18, backgroundColor: t.line2},
  search: {
    flex: 1,
    fontSize: 14,
    color: t.t1,
    paddingHorizontal: 12,
    paddingVertical: 10,
  },
  avatar: {width: 36, height: 36, borderRadius: 18},
  avatarFallback: {alignItems: 'center', justifyContent: 'center', backgroundColor: t.bg2},
  avatarLetter: {fontSize: 14, fontWeight: '600', color: t.t2},
}));
