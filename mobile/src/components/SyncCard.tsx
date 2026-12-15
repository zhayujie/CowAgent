import {
  faArrowDown,
  faArrowRight,
  faArrowUp,
  faChevronRight,
  faClockRotateLeft,
  faCodeCompare,
  faMoon,
  faPlus,
  faRotate,
  faXmark,
} from '@fortawesome/free-solid-svg-icons';
import React, {useEffect, useState} from 'react';
import {ActivityIndicator, Pressable, type StyleProp, Text, View, type ViewStyle} from 'react-native';
import Svg, {Circle, Path} from 'react-native-svg';
import {tr, trf} from '../i18n';
import type {AssetsSync, AssetVersion, SyncEvent} from '../protocol/assets';
import {useAssetsStore} from '../store/assetsStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {
  assetsAgo,
  buildSyncModel,
  fileName,
  syncErrorText,
  syncFailureText,
  syncOn,
  syncWhenText,
  syncWhereText,
  versionTitle,
  type SyncModel,
  type SyncNode,
} from '../utils/assets';
import {KindIcon, platformIcon} from './AssetParts';
import {Icon} from './Icon';
import {ConfirmSheet, SettingCard, TileButtons, Toggle} from './settings';
import {SHEET_DISMISS_MS} from './Sheet';
import {SyncAddSheet, SyncSetupSheet} from './SyncSheets';

const REFRESH_MS = 30_000;
/** A phone's row holds this many devices before the rest fold into "+N". */
const MAX_NODES = 4;

// ---------------------------------------------------------------------------
// The picture: where the data lives on top, the devices below
// ---------------------------------------------------------------------------

type SlotBase = SyncNode | {more: number};
type Slot = SlotBase & {x: number};

const HUB_DISC = 52;
const NODE_DISC = 44;
const HUB_TOP = 4;
const ROW_TOP = 168;
const SLOT_WIDTH = 84;
const PICTURE_HEIGHT = ROW_TOP + NODE_DISC + 40;

/** A point on the edge's curve, for the dots that mark a transfer. */
function curvePoint(x0: number, y0: number, x1: number, y1: number, mid: number, s: number) {
  const u = 1 - s;
  return {
    x: u * u * u * x0 + 3 * u * u * s * x0 + 3 * u * s * s * x1 + s * s * s * x1,
    y: u * u * u * y0 + 3 * u * u * s * mid + 3 * u * s * s * mid + s * s * s * y1,
  };
}

function SyncTopology({model, onRemove}: {model: SyncModel; onRemove: (node: SyncNode) => void}) {
  const t = useTheme();
  const styles = useStyles();
  const [width, setWidth] = useState(0);

  const shown = model.nodes.slice(0, MAX_NODES);
  const more = model.nodes.length - shown.length;
  const raw: SlotBase[] = [...shown];
  if (more > 0) {
    raw.push({more});
  }
  const hubX = width / 2;
  const top = HUB_TOP + HUB_DISC + 44;
  const bottom = ROW_TOP - 6;
  const mid = (top + bottom) / 2;
  const gap = Math.min(SLOT_WIDTH + 12, Math.max(width - 8, 0) / Math.max(raw.length, 1));
  const startX = hubX - (gap * (raw.length - 1)) / 2;
  const slots = raw.map((s, i) => ({...s, x: startX + i * gap}) as Slot);
  const center = model.center;

  return (
    <View style={styles.picture} onLayout={e => setWidth(e.nativeEvent.layout.width)}>
      {width > 0 && (
        <>
          <Svg width={width} height={PICTURE_HEIGHT} style={styles.svg}>
            {slots.map((slot, i) => {
              if ('more' in slot) {
                return null;
              }
              const d = `M ${hubX} ${top} C ${hubX} ${mid}, ${slot.x} ${mid}, ${slot.x} ${bottom}`;
              const off = !slot.online;
              const live = !!slot.live;
              return (
                <React.Fragment key={i}>
                  <Path
                    d={d}
                    fill="none"
                    stroke={live ? t.accent : off ? t.line2 : t.t4}
                    strokeWidth={live ? 1.6 : 1.2}
                    strokeDasharray={off ? '4 4' : undefined}
                  />
                  {live &&
                    [0.25, 0.5, 0.75].map(s => {
                      const p = curvePoint(hubX, top, slot.x, bottom, mid, s);
                      return <Circle key={s} cx={p.x} cy={p.y} r={2.4} fill={t.accent} />;
                    })}
                </React.Fragment>
              );
            })}
          </Svg>

          {slots.map((slot, i) =>
            'more' in slot || !slot.live || !slot.count ? null : (
              <View
                key={`tag${i}`}
                style={[styles.edgeTag, {left: (hubX + slot.x) / 2 - 34, top: mid - 10}]}
                pointerEvents="none">
                <Icon icon={slot.dir === 'up' ? faArrowUp : faArrowDown} size={8} color={t.accent} />
                <Text style={styles.edgeTagText} numberOfLines={1}>
                  {trf('sync_edge_files', {n: slot.count})}
                </Text>
              </View>
            ),
          )}

          <View style={[styles.node, {left: hubX - SLOT_WIDTH, width: SLOT_WIDTH * 2, top: HUB_TOP}, center.off && styles.off]}>
            <View style={[styles.disc, styles.hubDisc, center.self && styles.selfDisc]}>
              <Icon icon={platformIcon(center.platform)} size={21} color={center.self ? t.accent : t.t2} />
            </View>
            <Text style={styles.nodeName} numberOfLines={1}>
              {center.name}
            </Text>
            <Text style={styles.nodeSub} numberOfLines={1}>
              {center.sub}
            </Text>
          </View>

          {slots.map((slot, i) => {
            const pos = {left: slot.x - SLOT_WIDTH / 2, top: ROW_TOP};
            if ('more' in slot) {
              return (
                <View key={`n${i}`} style={[styles.node, pos]}>
                  <View style={[styles.disc, styles.moreDisc]}>
                    <Text style={styles.moreText}>+{slot.more}</Text>
                  </View>
                </View>
              );
            }
            const removable = !!slot.removable && !!slot.id;
            return (
              <Pressable
                key={`n${i}`}
                accessibilityRole={removable ? 'button' : undefined}
                accessibilityHint={removable ? tr('sync_remove') : undefined}
                disabled={!removable}
                onPress={() => onRemove(slot)}
                style={({pressed}) => [styles.node, pos, !slot.online && styles.off, pressed && styles.pressed]}>
                <View style={[styles.disc, slot.self && styles.selfDisc]}>
                  <Icon icon={platformIcon(slot.platform)} size={17} color={slot.self ? t.accent : t.t2} />
                  {slot.moon && (
                    <View style={styles.moon} accessibilityLabel={tr('sync_consolidate')}>
                      <Icon icon={faMoon} size={8} color={t.kind.media[1]} />
                    </View>
                  )}
                  {removable && (
                    <View style={styles.remove}>
                      <Icon icon={faXmark} size={8} color={t.t3} />
                    </View>
                  )}
                </View>
                <Text style={styles.nodeName} numberOfLines={1}>
                  {slot.name}
                </Text>
                <Text style={styles.nodeSub} numberOfLines={1}>
                  {slot.sub}
                </Text>
              </Pressable>
            );
          })}
        </>
      )}
    </View>
  );
}

// ---------------------------------------------------------------------------
// What went where lately
// ---------------------------------------------------------------------------

function EventRow({e, model, last}: {e: SyncEvent; model: SyncModel; last: boolean}) {
  const t = useTheme();
  const styles = useStyles();
  const who = e.instance_id && e.instance_id === model.selfId ? model.selfName : e.name;
  const [from, to] = e.dir === 'up' ? [who, model.hubName] : [model.hubName, who];
  const first = fileName(String((e.files || [])[0] || ''));
  const what = e.count > 1 ? trf('sync_files_more', {name: first, n: e.count}) : first;
  return (
    <View style={[styles.feedRow, last && styles.feedRowLast]}>
      <View style={styles.feedIcon}>
        <Icon icon={e.dir === 'up' ? faArrowUp : faArrowDown} size={10} color={t.t3} />
      </View>
      <View style={styles.feedText}>
        <View style={styles.feedWho}>
          <Text style={styles.feedName} numberOfLines={1}>
            {from}
          </Text>
          <Icon icon={faArrowRight} size={9} color={t.t4} />
          <Text style={styles.feedName} numberOfLines={1}>
            {to}
          </Text>
        </View>
        <Text style={styles.feedMeta} numberOfLines={1}>
          {what}
        </Text>
      </View>
      <Text style={styles.feedTime}>{assetsAgo(e.at)}</Text>
    </View>
  );
}

function VersionRow({v, last, onOpen}: {v: AssetVersion; last: boolean; onOpen: () => void}) {
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onOpen}
      style={({pressed}) => [styles.feedRow, last && styles.feedRowLast, pressed && styles.pressed]}>
      <KindIcon version={v} size={24} />
      <View style={styles.feedText}>
        <Text style={styles.feedName} numberOfLines={1}>
          {versionTitle(v)}
        </Text>
        <Text style={styles.feedMeta} numberOfLines={1}>
          {v.device_name}
        </Text>
      </View>
      <Text style={styles.feedTime}>{assetsAgo(v.time)}</Text>
    </Pressable>
  );
}

function SyncFeed({
  model,
  recent,
  onHistory,
  onVersion,
}: {
  model: SyncModel;
  recent: AssetVersion[];
  onHistory: () => void;
  onVersion: (v: AssetVersion) => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const empty = (text: string) => <Text style={styles.feedEmpty}>{text}</Text>;
  let body: React.ReactNode;
  if (!model.events) {
    const list = recent.slice(0, 5);
    body = list.length
      ? list.map((v, i) => <VersionRow key={v.id} v={v} last={i === list.length - 1} onOpen={() => onVersion(v)} />)
      : empty(tr('assets_history_empty'));
  } else {
    const events = model.events.slice(0, 5);
    body = events.length
      ? events.map((e, i) => <EventRow key={`${e.at}-${i}`} e={e} model={model} last={i === events.length - 1} />)
      : empty(tr('sync_feed_empty'));
  }
  return (
    <View style={styles.feed}>
      <View style={styles.feedHead}>
        <Text style={styles.feedLabel}>{tr('sync_feed')}</Text>
        <Pressable
          accessibilityRole="button"
          hitSlop={8}
          onPress={onHistory}
          style={({pressed}) => [styles.feedLink, pressed && styles.pressed]}>
          <Text style={styles.feedLabel}>{tr('assets_history')}</Text>
          <Icon icon={faChevronRight} size={9} color={t.t3} />
        </Pressable>
      </View>
      {body}
    </View>
  );
}

function ConflictsRow({sync, onOpen}: {sync: AssetsSync; onOpen: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onOpen}
      style={({pressed}) => [styles.conflicts, pressed && styles.pressed]}>
      <Icon icon={faCodeCompare} size={12} color={t.warn} />
      <Text style={styles.conflictsText}>{trf('assets_conflicts', {n: sync.conflicts || 0})}</Text>
      <Icon icon={faChevronRight} size={10} color={t.warn} />
    </Pressable>
  );
}

// ---------------------------------------------------------------------------
// The card
// ---------------------------------------------------------------------------

/**
 * Devices › Data sync for the server in use: off, a switch; on, the devices
 * around where the data lives, what went between them lately, adding one and
 * syncing now.
 */
export function SyncCard({
  selfName,
  notice,
  onDevicesChanged,
  onHistory,
  onVersion,
  onInbox,
  style,
}: {
  /** What the server in use is called, for when status leaves it out. */
  selfName: string;
  notice: (text: string) => void;
  /** Devices connected to the server changed (someone joined or left). */
  onDevicesChanged: () => void;
  onHistory: () => void;
  onVersion: (v: AssetVersion) => void;
  onInbox: () => void;
  style?: StyleProp<ViewStyle>;
}) {
  const t = useTheme();
  const styles = useStyles();
  const sync = useAssetsStore(s => s.sync);
  const recent = useAssetsStore(s => s.recent);
  const {load, syncNow, leave, removeDevice} = useAssetsStore.getState();
  const [sheet, setSheet] = useState<'setup' | 'add' | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [removing, setRemoving] = useState<SyncNode | null>(null);
  const [setupBusy, setSetupBusy] = useState(false);
  const [, setMinute] = useState(0);

  useEffect(() => {
    load();
    const timer = setInterval(() => {
      load();
      setMinute(n => n + 1);
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  const on = syncOn(sync);
  const model = on && sync ? buildSyncModel(sync, selfName) : null;
  const error = on && sync ? syncErrorText(sync) : '';
  const live = on && !!model && !!sync;
  const headline = live ? syncWhereText(sync, model) : sync && !sync.enabled ? tr('assets_unavailable') : tr('sync_setup_title');
  const status = live ? syncWhenText(sync, error) : '';

  const onSwitch = (next: boolean) => (next ? setSheet('setup') : setConfirm(true));

  const runLeave = async () => {
    let failure = '';
    try {
      await leave();
      onDevicesChanged();
    } catch (e) {
      failure = syncFailureText(e);
    }
    setConfirm(false);
    if (failure) {
      setTimeout(() => notice(failure), SHEET_DISMISS_MS);
    }
  };

  const runRemove = async () => {
    const node = removing;
    if (!node?.id) {
      return;
    }
    let text = trf('sync_removed', {name: node.name});
    try {
      await removeDevice(node.id);
      onDevicesChanged();
    } catch (e) {
      text = syncFailureText(e);
    }
    setRemoving(null);
    setTimeout(() => notice(text), SHEET_DISMISS_MS);
  };

  const afterSetup = async () => {
    setSheet(null);
    setTimeout(() => notice(tr('assets_joined')), SHEET_DISMISS_MS);
    await load();
    onDevicesChanged();
    setTimeout(load, 5000);
  };

  return (
    <SettingCard style={style}>
      <View style={styles.head}>
        <View style={styles.headText}>
          <Text style={styles.title} numberOfLines={1}>
            {headline}
          </Text>
          {!!status && (
            <Text style={[styles.status, !!error && styles.warn]} numberOfLines={2}>
              {status}
            </Text>
          )}
        </View>
        {on && (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={tr('assets_sync_now')}
            disabled={!!sync?.syncing}
            hitSlop={6}
            onPress={syncNow}
            style={({pressed}) => [styles.headButton, pressed && styles.pressed]}>
            {sync?.syncing ? (
              <ActivityIndicator size="small" color={t.t3} />
            ) : (
              <Icon icon={faRotate} size={13} color={t.t2} />
            )}
          </Pressable>
        )}
        <Toggle
          value={on}
          onValueChange={onSwitch}
          disabled={!sync?.enabled || setupBusy}
          label={tr('sync_title')}
        />
      </View>

      {model && sync && (
        <View style={styles.body}>
          <SyncTopology model={model} onRemove={setRemoving} />
          <SyncFeed model={model} recent={recent} onHistory={onHistory} onVersion={onVersion} />
          {!!sync.conflicts && <ConflictsRow sync={sync} onOpen={onInbox} />}
          <TileButtons
            inSheet
            style={styles.tiles}
            items={[{icon: faPlus, label: tr('sync_add'), onPress: () => setSheet('add')}]}
          />
        </View>
      )}
      {!on && !!sync?.enabled && (
        <Pressable
          accessibilityRole="button"
          onPress={onHistory}
          style={({pressed}) => [styles.historyRow, pressed && styles.pressed]}>
          <Icon icon={faClockRotateLeft} size={12} color={t.t2} />
          <Text style={styles.historyText}>{tr('assets_history')}</Text>
          <Icon icon={faChevronRight} size={10} color={t.t4} />
        </Pressable>
      )}

      <SyncSetupSheet
        visible={sheet === 'setup'}
        selfName={selfName}
        onClose={() => setSheet(null)}
        onDone={afterSetup}
        onBusy={setSetupBusy}
      />
      <SyncAddSheet
        visible={sheet === 'add'}
        selfName={selfName}
        hubName={model?.hubName || ''}
        onClose={() => setSheet(null)}
      />
      <ConfirmSheet
        visible={confirm}
        title={tr('assets_leave')}
        message={tr(sync?.mode === 'hub' ? 'sync_leave_hub_confirm' : 'assets_leave_confirm')}
        confirmLabel={tr('assets_leave')}
        danger
        onConfirm={runLeave}
        onClose={() => setConfirm(false)}
      />
      <ConfirmSheet
        visible={!!removing}
        title={trf('sync_remove_title', {name: removing?.name || ''})}
        message={tr('sync_remove_confirm')}
        confirmLabel={tr('sync_remove')}
        danger
        onConfirm={runRemove}
        onClose={() => setRemoving(null)}
      />
    </SettingCard>
  );
}

const useStyles = makeStyles(t => ({
  head: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 14, minHeight: 54, paddingVertical: 10},
  headText: {flex: 1, minWidth: 0},
  title: {fontSize: 16, color: t.t1, letterSpacing: -0.2},
  status: {fontSize: 13, lineHeight: 18, color: t.t3, marginTop: 3},
  warn: {color: t.warn},
  headButton: {width: 32, height: 32, borderRadius: 16, alignItems: 'center', justifyContent: 'center'},
  body: {paddingHorizontal: 14, paddingBottom: 14},
  picture: {height: PICTURE_HEIGHT, marginTop: 2},
  svg: {position: 'absolute', left: 0, top: 0},
  node: {position: 'absolute', width: SLOT_WIDTH, alignItems: 'center'},
  disc: {
    width: NODE_DISC,
    height: NODE_DISC,
    borderRadius: radius.sm + 2,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg3 : t.bg2,
    borderWidth: 1,
    borderColor: t.line1,
  },
  hubDisc: {width: HUB_DISC, height: HUB_DISC, borderRadius: radius.md},
  selfDisc: {borderColor: t.accentLine, backgroundColor: t.accentSoft},
  moreDisc: {backgroundColor: t.bg2},
  moreText: {fontSize: 13, fontWeight: '600', color: t.t2},
  moon: {
    position: 'absolute',
    right: -5,
    top: -5,
    width: 17,
    height: 17,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg1 : t.bg0,
    borderWidth: 1,
    borderColor: t.line2,
  },
  remove: {
    position: 'absolute',
    left: -5,
    top: -5,
    width: 17,
    height: 17,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg1 : t.bg0,
    borderWidth: 1,
    borderColor: t.line2,
  },
  nodeName: {maxWidth: '100%', fontSize: 12.5, fontWeight: '600', color: t.t1, marginTop: 6},
  nodeSub: {maxWidth: '100%', fontSize: 11, color: t.t3, marginTop: 1},
  off: {opacity: 0.45},
  edgeTag: {
    position: 'absolute',
    width: 68,
    height: 20,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 3,
    borderRadius: 10,
    backgroundColor: t.isDark ? t.bg1 : t.bg0,
    borderWidth: 1,
    borderColor: t.accentLine,
  },
  edgeTagText: {fontSize: 10.5, color: t.accent},
  feed: {marginTop: 4},
  feedHead: {flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 2},
  feedLabel: {fontSize: 12, color: t.t3},
  feedLink: {flexDirection: 'row', alignItems: 'center', gap: 4},
  feedRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: t.line1,
  },
  feedRowLast: {borderBottomWidth: 0},
  feedIcon: {
    width: 24,
    height: 24,
    borderRadius: 7,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.bg2,
  },
  feedText: {flex: 1, minWidth: 0},
  feedWho: {flexDirection: 'row', alignItems: 'center', gap: 6},
  feedName: {flexShrink: 1, fontSize: 14, fontWeight: '500', color: t.t1},
  feedMeta: {fontSize: 12, color: t.t3, marginTop: 2},
  feedTime: {fontSize: 11.5, color: t.t3},
  feedEmpty: {fontSize: 13, color: t.t3, paddingVertical: 14},
  conflicts: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginTop: 10,
    paddingHorizontal: 12,
    paddingVertical: 11,
    borderRadius: radius.sm,
    backgroundColor: t.warnSoft,
  },
  conflictsText: {flex: 1, fontSize: 13, lineHeight: 18, color: t.warn},
  tiles: {marginTop: 12},
  historyRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    marginHorizontal: 14,
    paddingVertical: 13,
    borderTopWidth: 1,
    borderTopColor: t.line1,
  },
  historyText: {flex: 1, fontSize: 15, color: t.t1},
  pressed: {opacity: 0.6},
}));
