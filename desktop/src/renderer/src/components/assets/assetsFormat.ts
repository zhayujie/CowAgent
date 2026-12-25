import { t, tf } from '../../i18n'
import type { AssetsResult, AssetsSync, AssetVersion, SyncDevice, SyncEvent } from '../../assetsTypes'

/** A transfer this recent still shows as flowing on its edge. */
const SYNC_LIVE_SECONDS = 180
export const SYNC_MAX_NODES = 6

export function assetsTime(ts: number): string {
  const d = new Date(ts * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  const today = new Date()
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  if (d.toDateString() === today.toDateString()) return time
  const year = d.getFullYear() === today.getFullYear() ? '' : `${d.getFullYear()}-`
  return `${year}${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${time}`
}

export function assetsAgo(ts?: number): string {
  if (!ts) return ''
  const mins = Math.floor((Date.now() / 1000 - ts) / 60)
  if (mins < 1) return t('assets_just_now')
  if (mins < 60) return tf('assets_minutes_ago', { n: mins })
  if (mins < 60 * 24) return tf('assets_hours_ago', { n: Math.floor(mins / 60) })
  return assetsTime(ts)
}

/** A device's first version: everything it had when its history began. */
export const isFirstVersion = (v: Pick<AssetVersion, 'parents'>): boolean => !(v.parents || []).length

function kindLabel(kind: string): string {
  const key = `assets_kind_${kind}`
  const label = t(key)
  return label === key ? t('assets_kind_edit') : label
}

/** Who made a version, where that is known, and the device it was made on. */
export function versionBy(v: Pick<AssetVersion, 'member' | 'device_name'>): string {
  return [v.member, v.device_name].filter(Boolean).join(' · ')
}

export function versionTitle(v: Pick<AssetVersion, 'parents' | 'kind' | 'merged_from'> & { files: { path: string }[] }): string {
  const files = v.files || []
  if (isFirstVersion(v)) return tf('assets_kind_first', { n: files.length })
  if (v.kind === 'merge') {
    if (!files.length) return t('assets_kind_merge')
    return v.merged_from
      ? tf('assets_kind_merge_from', { name: v.merged_from, n: files.length })
      : tf('assets_kind_merge_n', { n: files.length })
  }
  const label = kindLabel(v.kind)
  if (!files.length) return label
  const name = files[0].path.split('/').pop() || ''
  return files.length > 1 ? tf('assets_title_many', { kind: label, name, n: files.length }) : `${label} ${name}`
}

/** Why the last sync round failed, in words, or '' when it did not. */
export function syncErrorText(sync: AssetsSync): string {
  if (!sync.reason) return ''
  const git = sync.mode === 'git'
  const key =
    {
      auth: git ? 'assets_err_git_auth' : 'assets_err_removed',
      not_found: git ? 'assets_err_git_missing' : 'assets_err_upgrade',
      unreachable: 'assets_err_unreachable',
      busy: 'assets_err_unreachable',
    }[sync.reason] || 'assets_err_generic'
  return t(key)
}

const FAILURE_KEYS: Record<string, string> = {
  invalid: 'assets_err_fill',
  invalid_code: 'devices_err_code_invalid',
  locked: 'assets_err_locked',
  unreachable: 'assets_err_join_unreachable',
  git_unreachable: 'assets_err_git_unreachable',
  self: 'devices_err_self',
  is_hub: 'assets_err_is_hub',
  is_client: 'assets_err_is_client',
  already_syncing: 'assets_err_already',
  sync_unavailable: 'assets_err_upgrade',
  auth: 'assets_err_git_auth',
  not_found: 'assets_err_git_missing',
  local_only: 'sync_err_phone_host',
}

/** What a refused sync request means. */
export function syncFailureText(data: AssetsResult): string {
  const key = data.reason ? FAILURE_KEYS[data.reason] : ''
  return key ? t(key) : data.message || t('assets_err_generic')
}

// ---------------------------------------------------------------------------
// Who sits where in the picture, whichever way the data is kept
// ---------------------------------------------------------------------------

export interface SyncNode {
  /** The device's id on the main device, for turning it away. */
  id?: string
  /** A platform name, or 'git' / 'github' / 'gitlab' for a repository. */
  platform: string
  name: string
  sub: string
  self?: boolean
  online?: boolean
  live?: boolean
  dir?: 'up' | 'down'
  count?: number
  /** Consolidates memory for the others (dreams). */
  moon?: boolean
  /** The data's home could not be reached on the last round. */
  off?: boolean
  /** Shown on the main device, which can turn it away. */
  removable?: boolean
}

export interface SyncModel {
  center: SyncNode
  nodes: SyncNode[]
  /** Transfers to list, or null where none are known and versions show instead. */
  events: SyncEvent[] | null
  hubName: string
  selfId?: string
  canAdd?: boolean
}

function memberNode(d: SyncDevice, now: number, self: boolean): SyncNode {
  const up = d.up_at || 0
  const down = d.down_at || 0
  const towards = up >= down
  const seen = Math.max(d.last_seen_at || 0, up, down)
  return {
    id: d.id,
    platform: d.platform,
    name: d.name,
    self,
    online: !!d.online || self,
    sub: self ? `${t('devices_this_device')} · ${assetsAgo(seen) || '—'}` : assetsAgo(seen) || t('assets_waiting'),
    live: now - Math.max(up, down) < SYNC_LIVE_SECONDS,
    dir: towards ? 'up' : 'down',
    count: towards ? d.up_files : d.down_files,
  }
}

const selfFirst = (a: SyncNode, b: SyncNode) => Number(!!b.self) - Number(!!a.self)

/** `selfName` is what this device is called when status leaves it out; `remote` is whether the app drives another device. */
export function buildSyncModel(sync: AssetsSync, selfName: string, remote: boolean): SyncModel {
  const now = Date.now() / 1000
  const self = sync.self || { id: '', name: '', platform: 'desktop' }
  const thisDevice = t('devices_this_device')
  const name = self.name || selfName
  const selfNode = (sub: string): SyncNode => ({ platform: self.platform, name, self: true, online: true, sub })

  if (sync.mode === 'hub') {
    const group = sync.group || { devices: [], events: [] }
    return {
      center: { platform: self.platform, name, sub: t('sync_main_device'), self: true },
      nodes: (group.devices || []).map((d) => ({ ...memberNode(d, now, false), removable: true })),
      events: group.events || [],
      hubName: remote ? name : thisDevice,
      selfId: self.id,
      canAdd: true,
    }
  }

  if (sync.mode === 'kernel') {
    const group = sync.group
    const remoteInfo = sync.remote || { url: '', name: '' }
    const hub = group?.hub
    let host = remoteInfo.url
    try {
      host = new URL(remoteInfo.url).host
    } catch {
      // keep it as given
    }
    const hubName = hub?.name || remoteInfo.name || host
    const nodes = group ? (group.devices || []).map((d) => memberNode(d, now, d.instance_id === self.id)) : []
    if (!nodes.some((n) => n.self)) nodes.unshift(selfNode(`${thisDevice} · ${assetsAgo(sync.last_sync_at) || '—'}`))
    nodes.sort(selfFirst)
    return {
      center: { platform: hub?.platform || 'desktop', name: hubName, sub: t('sync_main_device'), off: !!sync.reason },
      nodes,
      events: group ? group.events || [] : null,
      hubName,
      selfId: self.id,
    }
  }

  const url = sync.remote?.url || ''
  const authors = (sync.authors || []).filter((a) => a.id)
  const dreamer = authors.reduce<(typeof authors)[number] | null>(
    (best, a) => ((a.dream_at || 0) > (best ? best.dream_at || 0 : 0) ? a : best),
    null,
  )
  const nodes: SyncNode[] = authors.map((a) => {
    const mine = a.id === self.id
    return {
      platform: mine ? self.platform : 'desktop',
      name: mine ? self.name || a.name : a.name,
      self: mine,
      online: true,
      moon: !!dreamer && dreamer.id === a.id,
      sub: mine ? `${thisDevice} · ${assetsAgo(a.last_at)}` : assetsAgo(a.last_at),
      live: now - (a.last_at || 0) < SYNC_LIVE_SECONDS,
      dir: 'up',
      count: 0,
    }
  })
  if (!nodes.some((n) => n.self)) nodes.unshift(selfNode(thisDevice))
  nodes.sort(selfFirst)
  const platform = /github\./i.test(url) ? 'github' : /gitlab\./i.test(url) ? 'gitlab' : 'git'
  return {
    center: { platform, name: sync.remote?.name || 'Git', sub: t('sync_git'), off: !!sync.reason },
    nodes,
    events: null,
    hubName: sync.remote?.name || 'Git',
  }
}

export function syncSubText(sync: AssetsSync, model: SyncModel, error: string): string {
  const when = sync.syncing
    ? t('assets_syncing')
    : error || (sync.last_sync_at ? tf('assets_synced_at', { t: assetsAgo(sync.last_sync_at) }) : t('assets_waiting'))
  if (sync.mode === 'hub') {
    return model.nodes.length ? tf('sync_sub_hub', { n: model.nodes.length + 1 }) : t('sync_sub_hub_alone')
  }
  if (sync.mode === 'kernel') return `${tf('sync_sub_member', { name: model.hubName })} · ${when}`
  return `${tf('sync_sub_git', { name: sync.remote?.name || '' })} · ${when}`
}

// ---------------------------------------------------------------------------
// The devices' lines beside the history, as git draws branches: each device
// writes down its own line, a sync joins two lines, and from there on they
// are one.
// ---------------------------------------------------------------------------

export const GRAPH_LANE = 12
export const GRAPH_NODE_Y = 17
export const GRAPH_COLORS = ['var(--accent)', '#3b82f6', '#f59e0b', '#8b5cf6', '#ec4899', '#06b6d4']

interface Lane {
  sha: string
  color: number
}

export interface GraphRow {
  col: number
  color: number
  /** Lines from above that run past this version: [lane, color]. */
  through: [number, number][]
  /** Lines from above that end at this version. */
  into: [number, number][]
  /** Lines to the other parents of a merge. */
  joins: [number, number][]
  down: boolean
  merge: boolean
  /** The lanes below this row, for the day headings between rows. */
  after: (Lane | null)[]
}

export interface VersionGraph {
  rows: GraphRow[]
  devices: { name: string; color: number }[]
  width: number
}

/** Where each version sits among the lines, or null where there is only one
 *  line (a single device, or a list narrowed to one file). */
export function versionGraph(versions: AssetVersion[], narrowed: boolean, self?: { id: string; name: string }): VersionGraph | null {
  if (narrowed || !versions.some((v) => (v.parents || []).length > 1)) return null
  const byId = Object.fromEntries(versions.map((v) => [v.id, v]))
  const colors: Record<string, number> = {}
  const devices: { name: string; color: number }[] = []
  const colorOf = (id: string, name: string) => {
    if (!(id in colors)) {
      colors[id] = devices.length % GRAPH_COLORS.length
      devices.push({ name, color: colors[id] })
    }
    return colors[id]
  }
  if (self?.id && versions.some((v) => v.device_id === self.id)) colorOf(self.id, self.name)
  const free = (lanes: (Lane | null)[]) => {
    const i = lanes.indexOf(null)
    return i < 0 ? lanes.length : i
  }
  const lanes: (Lane | null)[] = []
  let span = 1
  const rows = versions.map((v): GraphRow => {
    const above = lanes.slice()
    const color = colorOf(v.device_id, v.device_name)
    let col = lanes.findIndex((l) => l && l.sha === v.id)
    if (col < 0) col = free(lanes)
    const through: [number, number][] = []
    const into: [number, number][] = []
    above.forEach((l, i) => {
      if (l) (l.sha === v.id ? into : through).push([i, l.color])
    })
    lanes.forEach((l, i) => {
      if (l && l.sha === v.id) lanes[i] = null
    })
    const parents = v.parents || []
    lanes[col] = parents.length ? { sha: parents[0], color } : null
    const joins = parents.slice(1).map((p): [number, number] => {
      let j = lanes.findIndex((l) => l && l.sha === p)
      if (j < 0) {
        j = free(lanes)
        const from = byId[p]
        lanes[j] = { sha: p, color: from ? colorOf(from.device_id, from.device_name) : color }
      }
      return [j, lanes[j]!.color]
    })
    while (lanes.length && !lanes[lanes.length - 1]) lanes.pop()
    span = Math.max(span, above.length, lanes.length, col + 1)
    return { col, color, through, into, joins, down: parents.length > 0, merge: parents.length > 1, after: lanes.slice() }
  })
  return { rows, devices, width: 8 + span * GRAPH_LANE }
}
