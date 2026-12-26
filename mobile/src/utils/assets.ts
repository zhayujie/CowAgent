import {ApiError} from '../api/http';
import {tr, trf, type MessageKey} from '../i18n';
import type {AssetsSync, AssetVersion, SyncDevice, SyncEvent} from '../protocol/assets';

/** A transfer this recent still shows as flowing on its edge. */
const SYNC_LIVE_SECONDS = 180;

const pad = (n: number) => String(n).padStart(2, '0');

export function assetsTime(ts: number): string {
  const d = new Date(ts * 1000);
  const today = new Date();
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (d.toDateString() === today.toDateString()) {
    return time;
  }
  const year = d.getFullYear() === today.getFullYear() ? '' : `${d.getFullYear()}-`;
  return `${year}${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${time}`;
}

export function assetsAgo(ts?: number): string {
  if (!ts) {
    return '';
  }
  const mins = Math.floor((Date.now() / 1000 - ts) / 60);
  if (mins < 1) {
    return tr('assets_just_now');
  }
  if (mins < 60) {
    return trf('assets_minutes_ago', {n: mins});
  }
  if (mins < 60 * 24) {
    return trf('assets_hours_ago', {n: Math.floor(mins / 60)});
  }
  return assetsTime(ts);
}

/** The day a version belongs to, for the headings between them. */
export function assetsDay(ts: number): string {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export const fileName = (path: string) => path.split('/').pop() || path;

/** A device's first version: everything it had when its history began. */
export const isFirstVersion = (v: Pick<AssetVersion, 'parents'>): boolean => !(v.parents || []).length;

function kindLabel(kind: string): string {
  const key = `assets_kind_${kind}` as MessageKey;
  const label = tr(key);
  return label === key ? tr('assets_kind_edit') : label;
}

export function versionTitle(v: Pick<AssetVersion, 'parents' | 'kind' | 'merged_from'> & {files: {path: string}[]}): string {
  const files = v.files || [];
  if (isFirstVersion(v)) {
    return trf('assets_kind_first', {n: files.length});
  }
  if (v.kind === 'merge') {
    if (!files.length) {
      return tr('assets_kind_merge');
    }
    return v.merged_from
      ? trf('assets_kind_merge_from', {name: v.merged_from, n: files.length})
      : trf('assets_kind_merge_n', {n: files.length});
  }
  const label = kindLabel(v.kind);
  if (!files.length) {
    return label;
  }
  const name = fileName(files[0].path);
  return files.length > 1 ? trf('assets_title_many', {kind: label, name, n: files.length}) : `${label} ${name}`;
}

/** Why the last sync round failed, in words, or '' when it did not. */
export function syncErrorText(sync: AssetsSync): string {
  if (!sync.reason) {
    return '';
  }
  const git = sync.mode === 'git';
  const keys: Record<string, MessageKey> = {
    auth: git ? 'assets_err_git_auth' : 'assets_err_removed',
    not_found: git ? 'assets_err_git_missing' : 'assets_err_upgrade',
    unreachable: 'assets_err_unreachable',
    busy: 'assets_err_unreachable',
  };
  return tr(keys[sync.reason] ?? 'assets_err_generic');
}

const FAILURE_KEYS: Record<string, MessageKey> = {
  invalid: 'assets_err_fill',
  invalid_code: 'assets_err_code',
  locked: 'assets_err_locked',
  unreachable: 'assets_err_join_unreachable',
  git_unreachable: 'assets_err_git_unreachable',
  self: 'assets_err_self',
  is_hub: 'assets_err_is_hub',
  is_client: 'assets_err_is_client',
  already_syncing: 'assets_err_already',
  sync_unavailable: 'assets_err_upgrade',
  unavailable: 'assets_unavailable',
  local_only: 'sync_err_phone_host',
  auth: 'assets_err_git_auth',
  not_found: 'assets_err_git_missing',
};

/** The reason code of a refused assets request, or ''. */
export const failureReason = (e: unknown): string =>
  e instanceof ApiError ? String(e.body?.reason ?? '') : '';

/** What a refused revert or restore means. */
export function historyFailureText(e: unknown): string {
  const reason = failureReason(e);
  if (reason === 'changed_since') {
    const paths = e instanceof ApiError && Array.isArray(e.body?.paths) ? (e.body?.paths as string[]) : [];
    return trf('assets_err_changed_since', {files: paths.join(', ')});
  }
  if (reason === 'busy' || reason === 'not_here') {
    return tr(reason === 'busy' ? 'assets_err_busy' : 'assets_err_not_here');
  }
  return e instanceof ApiError && e.kind === 'server' && e.message ? e.message : tr('assets_err_generic');
}

/** What a refused sync request means. */
export function syncFailureText(e: unknown): string {
  const key = FAILURE_KEYS[failureReason(e)];
  if (key) {
    return tr(key);
  }
  return e instanceof ApiError && e.kind === 'server' && e.message ? e.message : tr('assets_err_generic');
}

// ---------------------------------------------------------------------------
// Who sits where in the picture, whichever way the data is kept
// ---------------------------------------------------------------------------

export interface SyncNode {
  /** The device's id on the main device, for turning it away. */
  id?: string;
  /** A platform name, or 'git' / 'github' / 'gitlab' for a repository. */
  platform: string;
  name: string;
  sub: string;
  self?: boolean;
  online?: boolean;
  live?: boolean;
  dir?: 'up' | 'down';
  count?: number;
  /** Consolidates memory for the others (dreams). */
  moon?: boolean;
  /** The data's home could not be reached on the last round. */
  off?: boolean;
  /** Shown on the main device, which can turn it away. */
  removable?: boolean;
}

export interface SyncModel {
  center: SyncNode;
  nodes: SyncNode[];
  /** Transfers to list, or null where none are known and versions show instead. */
  events: SyncEvent[] | null;
  hubName: string;
  selfId?: string;
  /** What the device the app drives is called in the feed. */
  selfName: string;
  git?: boolean;
}

function memberNode(d: SyncDevice, now: number, self: boolean): SyncNode {
  const up = d.up_at || 0;
  const down = d.down_at || 0;
  const towards = up >= down;
  const seen = Math.max(d.last_seen_at || 0, up, down);
  return {
    id: d.id,
    platform: d.platform,
    name: d.name,
    self,
    online: !!d.online || self,
    sub: self ? `${tr('sync_current')} · ${assetsAgo(seen) || '—'}` : assetsAgo(seen) || tr('assets_waiting'),
    live: now - Math.max(up, down) < SYNC_LIVE_SECONDS,
    dir: towards ? 'up' : 'down',
    count: towards ? d.up_files : d.down_files,
  };
}

const selfFirst = (a: SyncNode, b: SyncNode) => Number(!!b.self) - Number(!!a.self);

function hostName(url: string): string {
  return url.replace(/^https?:\/\//i, '').replace(/\/.*$/, '');
}

/** `selfName` is what the device the app drives is called when status leaves it out. */
export function buildSyncModel(sync: AssetsSync, selfName: string): SyncModel {
  const now = Date.now() / 1000;
  const self = sync.self || {id: '', name: '', platform: 'desktop'};
  const name = self.name || selfName;
  const current = tr('sync_current');
  const selfNode = (sub: string): SyncNode => ({platform: self.platform, name, self: true, online: true, sub});

  if (sync.mode === 'hub') {
    const group = sync.group || {devices: [], events: []};
    return {
      center: {platform: self.platform, name, sub: tr('sync_main_device'), self: true},
      nodes: (group.devices || []).map(d => ({...memberNode(d, now, false), removable: true})),
      events: group.events || [],
      hubName: name,
      selfId: self.id,
      selfName: name,
    };
  }

  if (sync.mode === 'kernel') {
    const group = sync.group;
    const remote = sync.remote || {url: '', name: ''};
    const hub = group?.hub;
    const hubName = hub?.name || remote.name || hostName(remote.url);
    const nodes = group ? (group.devices || []).map(d => memberNode(d, now, d.instance_id === self.id)) : [];
    if (!nodes.some(n => n.self)) {
      nodes.unshift(selfNode(`${current} · ${assetsAgo(sync.last_sync_at) || '—'}`));
    }
    nodes.sort(selfFirst);
    return {
      center: {platform: hub?.platform || 'desktop', name: hubName, sub: tr('sync_main_device'), off: !!sync.reason},
      nodes,
      events: group ? group.events || [] : null,
      hubName,
      selfId: self.id,
      selfName: name,
    };
  }

  const url = sync.remote?.url || '';
  const authors = (sync.authors || []).filter(a => a.id);
  const dreamer = authors.reduce<(typeof authors)[number] | null>(
    (best, a) => ((a.dream_at || 0) > (best ? best.dream_at || 0 : 0) ? a : best),
    null,
  );
  const nodes: SyncNode[] = authors.map(a => {
    const mine = a.id === self.id;
    return {
      platform: mine ? self.platform : 'desktop',
      name: mine ? self.name || a.name : a.name,
      self: mine,
      online: true,
      moon: !!dreamer && dreamer.id === a.id,
      sub: mine ? `${current} · ${assetsAgo(a.last_at)}` : assetsAgo(a.last_at),
      live: now - (a.last_at || 0) < SYNC_LIVE_SECONDS,
      dir: 'up',
      count: 0,
    };
  });
  if (!nodes.some(n => n.self)) {
    nodes.unshift(selfNode(current));
  }
  nodes.sort(selfFirst);
  const platform = /github\./i.test(url) ? 'github' : /gitlab\./i.test(url) ? 'gitlab' : 'git';
  return {
    center: {platform, name: sync.remote?.name || 'Git', sub: tr('sync_git'), off: !!sync.reason},
    nodes,
    events: null,
    hubName: sync.remote?.name || 'Git',
    selfName: name,
    git: true,
  };
}

/** Where the data lives, for the sync card's first line. */
export function syncWhereText(sync: AssetsSync, model: SyncModel): string {
  if (sync.mode === 'hub') {
    return model.nodes.length ? trf('sync_sub_hub', {n: model.nodes.length + 1}) : tr('sync_sub_hub_alone');
  }
  if (sync.mode === 'kernel') {
    return trf('sync_sub_member', {name: model.hubName});
  }
  return trf('sync_sub_git', {name: sync.remote?.name || ''});
}

/** How the last sync went, under it; a main device has no sync of its own to report. */
export function syncWhenText(sync: AssetsSync, error: string): string {
  if (sync.mode === 'hub') {
    return error;
  }
  if (sync.syncing) {
    return tr('assets_syncing');
  }
  return error || (sync.last_sync_at ? trf('assets_synced_at', {t: assetsAgo(sync.last_sync_at)}) : tr('assets_waiting'));
}

/** Whether the device syncs with others, beyond keeping its own history. */
export const syncOn = (sync: AssetsSync | null): boolean => !!sync?.enabled && !!sync.mode && sync.mode !== 'local';

// ---------------------------------------------------------------------------
// The devices' lines beside the history, as git draws branches: each device
// writes down its own line, a sync joins two lines, and from there on they
// are one.
// ---------------------------------------------------------------------------

export const GRAPH_LANE = 12;

interface Lane {
  sha: string;
  color: number;
}

export interface GraphRow {
  col: number;
  color: number;
  /** Lines from above that run past this version: [lane, color]. */
  through: [number, number][];
  /** Lines from above that end at this version. */
  into: [number, number][];
  /** Lines to the other parents of a merge. */
  joins: [number, number][];
  down: boolean;
  merge: boolean;
  /** The lanes below this row, for the day headings between rows. */
  after: (Lane | null)[];
}

export interface VersionGraph {
  rows: GraphRow[];
  devices: {name: string; color: number}[];
  width: number;
}

/** Where each version sits among the lines, or null where there is only one
 *  line (a single device, or a list narrowed to one file). */
export function versionGraph(
  versions: AssetVersion[],
  narrowed: boolean,
  colors: number,
  self?: {id: string; name: string},
): VersionGraph | null {
  if (narrowed || !versions.some(v => (v.parents || []).length > 1)) {
    return null;
  }
  const byId = Object.fromEntries(versions.map(v => [v.id, v]));
  const byDevice: Record<string, number> = {};
  const devices: {name: string; color: number}[] = [];
  const colorOf = (id: string, name: string) => {
    if (!(id in byDevice)) {
      byDevice[id] = devices.length % colors;
      devices.push({name, color: byDevice[id]});
    }
    return byDevice[id];
  };
  if (self?.id && versions.some(v => v.device_id === self.id)) {
    colorOf(self.id, self.name);
  }
  const free = (lanes: (Lane | null)[]) => {
    const i = lanes.indexOf(null);
    return i < 0 ? lanes.length : i;
  };
  const lanes: (Lane | null)[] = [];
  let span = 1;
  const rows = versions.map((v): GraphRow => {
    const above = lanes.slice();
    const color = colorOf(v.device_id, v.device_name);
    let col = lanes.findIndex(l => l && l.sha === v.id);
    if (col < 0) {
      col = free(lanes);
    }
    const through: [number, number][] = [];
    const into: [number, number][] = [];
    above.forEach((l, i) => {
      if (l) {
        (l.sha === v.id ? into : through).push([i, l.color]);
      }
    });
    lanes.forEach((l, i) => {
      if (l && l.sha === v.id) {
        lanes[i] = null;
      }
    });
    const parents = v.parents || [];
    lanes[col] = parents.length ? {sha: parents[0], color} : null;
    const joins = parents.slice(1).map((p): [number, number] => {
      let j = lanes.findIndex(l => l && l.sha === p);
      if (j < 0) {
        j = free(lanes);
        const from = byId[p];
        lanes[j] = {sha: p, color: from ? colorOf(from.device_id, from.device_name) : color};
      }
      return [j, lanes[j]!.color];
    });
    while (lanes.length && !lanes[lanes.length - 1]) {
      lanes.pop();
    }
    span = Math.max(span, above.length, lanes.length, col + 1);
    return {col, color, through, into, joins, down: parents.length > 0, merge: parents.length > 1, after: lanes.slice()};
  });
  return {rows, devices, width: 8 + span * GRAPH_LANE};
}

// ---------------------------------------------------------------------------
// Diff lines with their numbers on each side
// ---------------------------------------------------------------------------

export interface DiffRow {
  kind: 'hunk' | 'add' | 'del' | 'ctx';
  text: string;
  old?: number;
  new?: number;
}

export function diffRows(lines: string[]): DiffRow[] {
  let oldNo = 0;
  let newNo = 0;
  return lines.map((line): DiffRow => {
    if (line.startsWith('@@')) {
      const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(line);
      if (m) {
        oldNo = Number(m[1]);
        newNo = Number(m[2]);
      }
      return {kind: 'hunk', text: line};
    }
    if (line.startsWith('+')) {
      return {kind: 'add', text: line.slice(1), new: newNo++};
    }
    if (line.startsWith('-')) {
      return {kind: 'del', text: line.slice(1), old: oldNo++};
    }
    return {kind: 'ctx', text: line.slice(1), old: oldNo++, new: newNo++};
  });
}
