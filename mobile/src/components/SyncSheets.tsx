import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import {faCircle} from '@fortawesome/free-regular-svg-icons';
import {
  faCheck,
  faCircleDot,
  faClock,
  faCodeBranch,
  faKeyboard,
  faQrcode,
  faRotateRight,
  faServer,
} from '@fortawesome/free-solid-svg-icons';
import React, {useCallback, useEffect, useState, type ReactNode} from 'react';
import {ActivityIndicator, Image, Pressable, ScrollView, Text, TextInput, View} from 'react-native';
import {assetsSync, createPairing, renameInstance} from '../api/cowApi';
import {ApiError, HttpClient, http} from '../api/http';
import {discover, sameDevice, type PairTarget} from '../api/pairing';
import {tr, trf} from '../i18n';
import {localDeviceName} from '../kernel/localKernel';
import type {AssetsSync, SyncAction} from '../protocol/assets';
import type {PairingCode} from '../protocol/resources';
import {useAssetsStore} from '../store/assetsStore';
import {
  activeServer,
  describePairError,
  savedToken,
  useLocalServer,
  useServerStore,
  type ServerProfile,
} from '../store/serverStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {failureReason, syncFailureText} from '../utils/assets';
import {platformIcon} from './AssetParts';
import {ConnectFields, connectTarget} from './ConnectSheet';
import {Icon} from './Icon';
import {QrScanner, qrScannerAvailable} from './QrScanner';
import {ActionButton, MONO, TileButtons} from './settings';
import {hostOf} from './ServerPicker';
import {Sheet} from './Sheet';

/** Per row: running, done, or what went wrong. */
type Progress = Record<string, 'busy' | 'ok' | string>;
type Reach = 'checking' | 'online' | 'offline';

// ---------------------------------------------------------------------------
// Talking to servers: the one in use (null) or another one this app has a token for
// ---------------------------------------------------------------------------

/** A client for a saved server, once its address is confirmed to still lead to it. */
async function clientFor(server: ServerProfile): Promise<HttpClient> {
  const token = await savedToken(server.id);
  if (!token) {
    throw new Error(trf('sync_err_no_token', {name: server.name}));
  }
  let info;
  try {
    info = await discover(server.baseUrl, 6000);
  } catch {
    throw new Error(trf('sync_err_unreachable', {name: server.name}));
  }
  if (!sameDevice(server.instanceId, info)) {
    throw new Error(trf('sync_err_wrong_device', {name: server.name}));
  }
  const client = new HttpClient();
  client.setBaseUrl(server.baseUrl);
  client.setToken(token);
  return client;
}

/** Turns a request's failure into words; `name` says which server. */
function describe(e: unknown, name: string): Error {
  if (e instanceof ApiError) {
    if (e.kind === 'network' || e.kind === 'timeout') {
      return new Error(trf('sync_err_unreachable', {name}));
    }
    if (e.kind === 'http' && e.status === 404) {
      return new Error(trf('sync_err_old', {name}));
    }
    if (e.kind === 'unauthorized') {
      return new Error(trf('sync_err_no_token', {name}));
    }
    return new Error(syncFailureText(e));
  }
  return e instanceof Error ? e : new Error(tr('assets_err_generic'));
}

async function syncCall(server: ServerProfile | null, body: SyncAction, selfName: string): Promise<AssetsSync | undefined> {
  const name = server ? server.name : selfName;
  try {
    // The phone's name lives in the app; the kernel joins under the one it was given.
    if (!server && activeServer()?.local && (body.action === 'join' || body.action === 'git')) {
      await renameInstance(localDeviceName()).catch(() => undefined);
    }
    const client = server ? await clientFor(server) : http;
    return (await assetsSync(body, client)).sync;
  } catch (e) {
    throw describe(e, name);
  }
}

/** A pairing code from the server keeping the data. */
async function syncPairing(server: ServerProfile | null, selfName: string): Promise<PairingCode> {
  const name = server ? server.name : selfName;
  let data: PairingCode;
  try {
    data = server
      ? await (await clientFor(server)).request<PairingCode>('/api/pairing', {body: {base_url: server.baseUrl}})
      : await createPairing(http.getBaseUrl());
  } catch (e) {
    if (failureReason(e) === 'local_only') {
      throw new Error(trf('sync_err_local_only', {name}));
    }
    throw describe(e, name);
  }
  if (!data.link) {
    throw new Error(tr('assets_err_generic'));
  }
  return data;
}

const syncInvite = async (server: ServerProfile | null, selfName: string): Promise<string> =>
  (await syncPairing(server, selfName)).link;

/** Saved servers that could join: not the one in use, not one syncing here already. */
function syncCandidates(sync: AssetsSync | null, servers: ServerProfile[], activeId: string | null): ServerProfile[] {
  const taken = new Set<string>();
  if (sync?.self?.id) {
    taken.add(sync.self.id);
  }
  if (sync?.remote?.id) {
    taken.add(sync.remote.id);
  }
  const group = sync?.mode === 'git' ? null : sync?.group;
  if (group) {
    if (group.hub?.id) {
      taken.add(group.hub.id);
    }
    for (const d of group.devices || []) {
      if (d.instance_id) {
        taken.add(d.instance_id);
      }
    }
  }
  return servers.filter(s => !s.local && s.id !== activeId && !(s.instanceId && taken.has(s.instanceId)));
}

/** Whether each saved server answers as itself now; checked when a sheet opens. */
function useReach(servers: ServerProfile[], open: boolean): Record<string, Reach> {
  const [reach, setReach] = useState<Record<string, Reach>>({});
  const ids = servers.map(s => s.id).join('|');
  useEffect(() => {
    if (!open) {
      return;
    }
    let alive = true;
    setReach(Object.fromEntries(servers.map(s => [s.id, 'checking' as Reach])));
    servers.forEach(s => {
      discover(s.baseUrl, 5000)
        .then(info => (sameDevice(s.instanceId, info) ? 'online' : 'offline'))
        .catch(() => 'offline' as const)
        .then(state => alive && setReach(r => ({...r, [s.id]: state as Reach})));
    });
    return () => {
      alive = false;
    };
    // `ids` stands for the list; a new array each render must not restart the checks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids, open]);
  return reach;
}

/** Runs one server's step and shows it on its row; `strict` lets a failure stop the whole run. */
function useProgress() {
  const [progress, setProgress] = useState<Progress>({});
  const track = useCallback(async (id: string, run: () => Promise<unknown>, strict = false): Promise<boolean> => {
    setProgress(p => ({...p, [id]: 'busy'}));
    try {
      await run();
      setProgress(p => ({...p, [id]: 'ok'}));
      return true;
    } catch (e) {
      // A failure that stops the run is shown once, under the sheet.
      if (strict) {
        setProgress(({[id]: _, ...rest}) => rest);
        throw e;
      }
      setProgress(p => ({...p, [id]: e instanceof Error ? e.message : tr('assets_err_generic')}));
      return false;
    }
  }, []);
  return {progress, setProgress, track};
}

// ---------------------------------------------------------------------------
// Rows
// ---------------------------------------------------------------------------

function Label({children}: {children: string}) {
  const styles = useStyles();
  return <Text style={styles.label}>{children}</Text>;
}

function RowIcon({icon, reach}: {icon: IconDefinition; reach?: Reach}) {
  const t = useTheme();
  const styles = useStyles();
  const dot = reach === 'online' ? t.green : reach === 'offline' ? t.t4 : reach === 'checking' ? t.kind.image[1] : null;
  return (
    <View style={styles.rowIcon}>
      <Icon icon={icon} size={13} color={t.t2} />
      {!!dot && <View style={[styles.reachDot, {backgroundColor: dot}]} />}
    </View>
  );
}

function ProgressMark({state}: {state?: string}) {
  const t = useTheme();
  const styles = useStyles();
  if (!state) {
    return null;
  }
  if (state === 'busy') {
    return <ActivityIndicator size="small" color={t.t3} />;
  }
  if (state === 'ok') {
    return <Icon icon={faCheck} size={13} color={t.accent} />;
  }
  return (
    <Text style={styles.rowError} numberOfLines={2}>
      {state}
    </Text>
  );
}

function SelfCell({sync, selfName}: {sync: AssetsSync | null; selfName: string}) {
  const styles = useStyles();
  return (
    <>
      <RowIcon icon={platformIcon(sync?.self?.platform || 'desktop')} reach="online" />
      <View style={styles.cellText}>
        <View style={styles.selfLine}>
          <Text style={styles.cellName} numberOfLines={1}>
            {sync?.self?.name || selfName}
          </Text>
          <Text style={styles.tag}>{tr('sync_current')}</Text>
        </View>
      </View>
    </>
  );
}

function ServerCell({server, reach}: {server: ServerProfile; reach?: Reach}) {
  const styles = useStyles();
  return (
    <>
      <RowIcon icon={faServer} reach={reach ?? 'checking'} />
      <View style={styles.cellText}>
        <Text style={styles.cellName} numberOfLines={1}>
          {server.name}
        </Text>
        <Text style={styles.cellMeta} numberOfLines={1}>
          {hostOf(server.baseUrl)}
        </Text>
      </View>
    </>
  );
}

function PickRow({
  checked,
  disabled,
  onPress,
  state,
  last,
  children,
}: {
  checked: boolean;
  disabled?: boolean;
  onPress: () => void;
  state?: string;
  last?: boolean;
  children: ReactNode;
}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="radio"
      accessibilityState={{checked, disabled}}
      disabled={disabled}
      onPress={onPress}
      style={({pressed}) => [
        styles.row,
        last && styles.rowLast,
        checked && styles.rowPicked,
        pressed && styles.pressed,
      ]}>
      <Icon icon={checked ? faCircleDot : faCircle} size={16} color={checked ? t.accent : t.t4} />
      <View style={[styles.rowBody, disabled && !checked && styles.dim]}>{children}</View>
      {!!state && (
        <View style={styles.rowState}>
          <ProgressMark state={state} />
        </View>
      )}
    </Pressable>
  );
}

function Field({
  label,
  hint,
  value,
  onChange,
  placeholder,
  secure,
  mono,
  editable,
}: {
  label: string;
  hint?: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  secure?: boolean;
  mono?: boolean;
  editable: boolean;
}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <View style={styles.fieldWrap}>
      <Text style={styles.fieldLabel}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChange}
        placeholder={placeholder}
        placeholderTextColor={t.t4}
        selectionColor={t.accent}
        cursorColor={t.accent}
        secureTextEntry={secure}
        editable={editable}
        autoCapitalize="none"
        autoCorrect={false}
        style={[styles.field, mono && styles.mono]}
      />
      {!!hint && <Text style={styles.fieldHint}>{hint}</Text>}
    </View>
  );
}

// ---------------------------------------------------------------------------
// Turning sync on: which server keeps the data for this one
// ---------------------------------------------------------------------------

export function SyncSetupSheet({
  visible,
  selfName,
  onClose,
  onDone,
  onBusy,
}: {
  visible: boolean;
  selfName: string;
  onClose: () => void;
  onDone: () => void;
  onBusy: (busy: boolean) => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const sync = useAssetsStore(s => s.sync);
  const servers = useServerStore(s => s.servers);
  const activeId = useServerStore(s => s.activeId);
  // Nothing else can reach the phone's kernel, so it joins and never keeps the data.
  const local = useLocalServer();
  // `new`: a device not connected yet, by the address typed below.
  const [hub, setHub] = useState(local ? '' : 'self');
  const [address, setAddress] = useState('');
  const [code, setCode] = useState('');
  const [url, setUrl] = useState('');
  const [username, setUsername] = useState('');
  const [token, setToken] = useState('');
  const [scanning, setScanning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const {progress, setProgress, track} = useProgress();
  const candidates = syncCandidates(sync, servers, activeId);
  const reach = useReach(candidates, visible);

  useEffect(() => {
    if (!visible) {
      return;
    }
    setHub(local ? '' : 'self');
    setAddress('');
    setCode('');
    setUrl('');
    setToken('');
    setBusy(false);
    setError('');
    setProgress({});
  }, [visible, local, setProgress]);

  const pickHub = (id: string) => {
    if (busy) {
      return;
    }
    setHub(id);
    setError('');
  };

  const close = () => {
    if (!busy) {
      onClose();
    }
  };

  /** `scanned`: a device just scanned, which becomes the main device. */
  const start = async (scanned?: PairTarget) => {
    if (busy) {
      return;
    }
    const target = scanned ?? (hub === 'new' ? connectTarget(address, code) : null);
    let hubServer = candidates.find(s => s.id === hub) || null;
    if (hub === 'new' && !target) {
      return setError(tr('assets_err_fill'));
    }
    if (hub === 'git' && !url.trim()) {
      return setError(tr('assets_err_fill'));
    }
    if (!target && !['self', 'git'].includes(hub) && !hubServer) {
      return setError(tr('sync_pick_required'));
    }

    setBusy(true);
    onBusy(true);
    setError('');
    setProgress({});
    try {
      if (target) {
        try {
          hubServer = await useServerStore.getState().addPaired(target);
        } catch (e) {
          throw new Error(describePairError(e));
        }
        setHub(hubServer.id);
      }
      if (hub === 'self' && !target) {
        await syncCall(null, {action: 'host'}, selfName);
      } else if (hub === 'git' && !target) {
        await syncCall(null, {action: 'git', url: url.trim(), username: username.trim(), token: token.trim()}, selfName);
      } else if (hubServer) {
        const main = hubServer;
        await track(main.id, () => syncCall(main, {action: 'host'}, selfName), true);
        await track(
          'self',
          async () => syncCall(null, {action: 'join', link: await syncInvite(main, selfName)}, selfName),
          true,
        );
      }
    } catch (e) {
      setBusy(false);
      onBusy(false);
      setError(e instanceof Error ? e.message : tr('assets_err_generic'));
      return;
    }
    setBusy(false);
    onBusy(false);
    onDone();
  };

  const selfCell = <SelfCell sync={sync} selfName={selfName} />;
  const hubRows = candidates.length + (local ? 0 : 1);

  return (
    <Sheet visible={visible} onClose={close} title={tr('sync_setup_title')}>
      <ScrollView style={styles.scroll} bounces={false} keyboardShouldPersistTaps="handled">
        <View style={styles.body}>
          <Text style={styles.desc}>{local ? tr('sync_setup_desc_phone') : tr('sync_setup_desc')}</Text>
          <Label>{tr('sync_hub_label')}</Label>
          {hubRows > 0 && (
            <View style={[styles.list, styles.listGap]}>
              {!local && (
                <PickRow
                  checked={hub === 'self'}
                  disabled={busy}
                  onPress={() => pickHub('self')}
                  state={progress.self}
                  last={!candidates.length}>
                  {selfCell}
                </PickRow>
              )}
              {candidates.map((s, i) => (
                <PickRow
                  key={s.id}
                  checked={hub === s.id}
                  disabled={busy || reach[s.id] === 'offline'}
                  onPress={() => pickHub(s.id)}
                  state={progress[s.id]}
                  last={i === candidates.length - 1}>
                  <ServerCell server={s} reach={reach[s.id]} />
                </PickRow>
              ))}
            </View>
          )}
          <TileButtons
            inSheet
            items={[
              ...(qrScannerAvailable
                ? [{icon: faQrcode, label: tr('connect_scan'), onPress: () => !busy && setScanning(true)}]
                : []),
              {icon: faKeyboard, label: tr('connect_manual_short'), onPress: () => pickHub('new')},
            ]}
          />
          {hub === 'new' && (
            <ConnectFields
              address={address}
              code={code}
              onAddress={setAddress}
              onCode={setCode}
              editable={!busy}
              onSubmit={() => start()}
            />
          )}

          {hub === 'git' && (
            <>
              <Field
                label={tr('assets_git_url')}
                value={url}
                onChange={setUrl}
                editable={!busy}
                placeholder="https://github.com/you/cow-memory.git"
              />
              <Field
                label={tr('assets_git_username')}
                value={username}
                onChange={setUsername}
                editable={!busy}
              />
              <Field
                label={tr('assets_git_token')}
                hint={tr('sync_git_token_hint')}
                value={token}
                onChange={setToken}
                editable={!busy}
                secure
              />
            </>
          )}

          {hub !== 'git' && (
            <Pressable
              accessibilityRole="button"
              disabled={busy}
              hitSlop={6}
              onPress={() => pickHub('git')}
              style={({pressed}) => [styles.link, pressed && styles.pressed]}>
              <Icon icon={faCodeBranch} size={11} color={t.t3} />
              <Text style={styles.linkText}>{tr('sync_use_git')}</Text>
            </Pressable>
          )}
        </View>
      </ScrollView>
      <View style={styles.footer}>
        {!!error && <Text style={styles.error}>{error}</Text>}
        <View style={styles.actions}>
          <ActionButton label={tr('common_cancel')} onPress={close} disabled={busy} style={styles.flex} />
          <ActionButton label={tr('sync_turn_on')} tone="primary" loading={busy} onPress={() => start()} style={styles.flex} />
        </View>
      </View>
      <QrScanner
        visible={scanning}
        onClose={() => setScanning(false)}
        onScanned={target => {
          setScanning(false);
          start(target);
        }}
        onManual={() => {
          setScanning(false);
          pickHub('new');
        }}
      />
    </Sheet>
  );
}

// ---------------------------------------------------------------------------
// How another device joins: from itself, with this pairing code at hand
// ---------------------------------------------------------------------------

type Pairing = PairingCode & {expiresAt: number};

const countdown = (secs: number) => `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`;

function Bold({text, name, small}: {text: string; name: string; small?: boolean}) {
  const styles = useStyles();
  const [before, after] = text.split('{name}');
  return (
    <Text style={small ? styles.hint : styles.stepText}>
      {before}
      <Text style={styles.stepName}>{name}</Text>
      {after}
    </Text>
  );
}

function Step({n, children}: {n: number; children: ReactNode}) {
  const styles = useStyles();
  return (
    <View style={styles.step}>
      <Text style={styles.stepNo}>{n}</Text>
      <View style={styles.flex}>{children}</View>
    </View>
  );
}

export function SyncAddSheet({
  visible,
  selfName,
  hubName,
  onClose,
}: {
  visible: boolean;
  selfName: string;
  hubName: string;
  onClose: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const sync = useAssetsStore(s => s.sync);
  const servers = useServerStore(s => s.servers);
  const [pairing, setPairing] = useState<Pairing | null>(null);
  const [error, setError] = useState('');
  const [now, setNow] = useState(Date.now());

  const mode = sync?.mode;
  // Who can hand out a pairing code for the main device: the server in use, or the main device if the app holds a token for it.
  const inviter =
    mode === 'kernel' && sync?.remote?.id ? servers.find(s => !s.local && s.instanceId === sync.remote?.id) || null : null;
  const canInvite = mode === 'hub' || !!inviter;
  const name = mode === 'hub' ? sync?.self?.name || selfName : hubName;

  const fetchPairing = useCallback(async () => {
    setPairing(null);
    setError('');
    try {
      const data = await syncPairing(mode === 'hub' ? null : inviter, selfName);
      setPairing({...data, expiresAt: Date.now() + (data.expires_in || 300) * 1000});
    } catch (e) {
      setError(e instanceof Error ? e.message : tr('assets_err_generic'));
    }
  }, [mode, inviter, selfName]);

  useEffect(() => {
    if (!visible) {
      return;
    }
    setPairing(null);
    setError('');
    if (canInvite) {
      fetchPairing();
    }
    // Once per opening: the code stays valid while the sheet is up.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);

  const left = pairing ? Math.max(0, Math.round((pairing.expiresAt - now) / 1000)) : 0;
  const expired = !!pairing && left === 0;
  useEffect(() => {
    if (!visible || !pairing || expired) {
      return;
    }
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [visible, pairing, expired]);

  return (
    <Sheet visible={visible} onClose={onClose} title={tr('sync_add')}>
      <ScrollView style={styles.scroll} bounces={false}>
        <View style={styles.body}>
          <View style={styles.steps}>
            <Step n={1}>
              <Text style={styles.stepText}>{tr('sync_join_step_open')}</Text>
            </Step>
            <Step n={2}>
              {mode === 'git' ? (
                <>
                  <Text style={styles.stepText}>{tr('sync_join_step_git')}</Text>
                  <Text style={styles.stepMono} selectable>
                    {sync?.remote?.url}
                  </Text>
                </>
              ) : (
                <Bold text={tr('sync_join_step_hub')} name={name} />
              )}
            </Step>
          </View>
          {mode !== 'git' &&
            (!canInvite ? (
              <Bold text={tr('sync_join_code_on_hub')} name={name} small />
            ) : (
              <View style={styles.pair}>
                {error ? (
                  <Text style={styles.error}>{error}</Text>
                ) : !pairing ? (
                  <ActivityIndicator size="small" color={t.t3} style={styles.pairWait} />
                ) : (
                  <>
                    {!!pairing.qr_image && (
                      <Image
                        source={{uri: pairing.qr_image}}
                        accessibilityLabel={tr('devices_code')}
                        style={[styles.pairQr, expired && styles.dim]}
                        resizeMode="contain"
                      />
                    )}
                    <View style={styles.flex}>
                      <Text style={styles.cellMeta}>{tr('sync_join_code')}</Text>
                      <Text style={[styles.pairCode, expired && styles.pairCodeExpired]} selectable>
                        {pairing.code}
                      </Text>
                      {pairing.urls.map(u => (
                        <Text key={u} style={styles.stepMono} selectable numberOfLines={1}>
                          {u}
                        </Text>
                      ))}
                      {expired ? (
                        <Pressable
                          accessibilityRole="button"
                          hitSlop={6}
                          onPress={fetchPairing}
                          style={({pressed}) => [styles.link, pressed && styles.pressed]}>
                          <Icon icon={faRotateRight} size={11} color={t.accent} />
                          <Text style={[styles.linkText, styles.accent]}>{tr('devices_regenerate')}</Text>
                        </Pressable>
                      ) : (
                        <View style={styles.clock}>
                          <Icon icon={faClock} size={10} color={t.t3} />
                          <Text style={styles.cellMeta}>{trf('devices_expires_in', {t: countdown(left)})}</Text>
                        </View>
                      )}
                    </View>
                  </>
                )}
              </View>
            ))}
        </View>
      </ScrollView>
    </Sheet>
  );
}

const useStyles = makeStyles(t => ({
  scroll: {flexGrow: 0, flexShrink: 1},
  body: {paddingHorizontal: 12, paddingBottom: 8},
  desc: {fontSize: 13, lineHeight: 19, color: t.t3},
  label: {fontSize: 12, fontWeight: '500', color: t.t3, marginTop: 16, marginBottom: 8},
  listGap: {marginBottom: 10},
  list: {
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: t.line1,
    overflow: 'hidden',
    backgroundColor: t.isDark ? t.bg2 : t.bg0,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    minHeight: 54,
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderBottomWidth: 1,
    borderBottomColor: t.line1,
  },
  rowLast: {borderBottomWidth: 0},
  rowPicked: {backgroundColor: t.accentSoft},
  rowBody: {flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 10},
  rowState: {flexShrink: 0, maxWidth: '45%', alignItems: 'flex-end'},
  rowError: {fontSize: 12, color: t.danger, textAlign: 'right'},
  rowIcon: {
    width: 32,
    height: 32,
    borderRadius: radius.xs,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg3 : t.bg2,
  },
  reachDot: {
    position: 'absolute',
    right: -2,
    bottom: -2,
    width: 9,
    height: 9,
    borderRadius: 5,
    borderWidth: 2,
    borderColor: t.isDark ? t.bg2 : t.bg0,
  },
  cellText: {flex: 1, minWidth: 0},
  selfLine: {flexDirection: 'row', alignItems: 'center', gap: 8},
  cellName: {flexShrink: 1, fontSize: 15, fontWeight: '500', color: t.t1},
  cellMeta: {fontSize: 12, lineHeight: 17, color: t.t3, marginTop: 1},
  tag: {
    fontSize: 11,
    fontWeight: '500',
    color: t.accent,
    backgroundColor: t.accentSoft,
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 8,
    overflow: 'hidden',
  },
  dim: {opacity: 0.45},
  pressed: {opacity: 0.6},
  link: {flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', marginTop: 12, paddingVertical: 2},
  linkText: {fontSize: 13, color: t.t3},
  hint: {fontSize: 12, lineHeight: 18, color: t.t4, marginTop: 16},
  accent: {color: t.accent},
  steps: {gap: 12, marginTop: 4},
  step: {flexDirection: 'row', gap: 10},
  stepNo: {
    width: 20,
    height: 20,
    borderRadius: 10,
    overflow: 'hidden',
    textAlign: 'center',
    lineHeight: 20,
    fontSize: 11,
    fontWeight: '600',
    color: t.accent,
    backgroundColor: t.accentSoft,
  },
  stepText: {fontSize: 14, lineHeight: 20, color: t.t2},
  stepName: {fontWeight: '600', color: t.t1},
  stepMono: {fontFamily: MONO, fontSize: 12, lineHeight: 17, color: t.t3, marginTop: 2},
  pair: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
    marginTop: 16,
    padding: 12,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: t.line1,
    backgroundColor: t.isDark ? t.bg2 : t.bg0,
  },
  pairWait: {flex: 1, paddingVertical: 36},
  pairQr: {width: 96, height: 96, borderRadius: 8, backgroundColor: '#fff'},
  pairCode: {fontFamily: MONO, fontSize: 20, fontWeight: '600', letterSpacing: 2, color: t.t1, marginTop: 4, marginBottom: 4},
  pairCodeExpired: {opacity: 0.4, textDecorationLine: 'line-through'},
  clock: {flexDirection: 'row', alignItems: 'center', gap: 5, marginTop: 6},
  fieldWrap: {marginTop: 14},
  fieldLabel: {fontSize: 12, fontWeight: '500', color: t.t2, marginBottom: 6},
  field: {
    minHeight: 44,
    paddingHorizontal: 13,
    paddingVertical: 10,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
    borderWidth: 1,
    borderColor: t.line1,
    fontSize: 15,
    color: t.t1,
  },
  mono: {fontFamily: MONO, letterSpacing: 2},
  fieldHint: {fontSize: 12, lineHeight: 17, color: t.t4, marginTop: 6},
  footer: {paddingHorizontal: 12, paddingTop: 10},
  error: {fontSize: 12, lineHeight: 18, color: t.danger, marginBottom: 8},
  actions: {flexDirection: 'row', gap: 10},
  flex: {flex: 1},
}));
