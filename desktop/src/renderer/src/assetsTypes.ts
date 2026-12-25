// Asset sync and change history (/api/assets/*): the user's memory, skills,
// rules and knowledge, kept the same across devices and versioned with git.

/** `local`: history only; `hub`: others sync here; `kernel`: syncs with a hub; `git`: a remote repository. */
export type SyncMode = 'local' | 'hub' | 'kernel' | 'git'

export interface SyncDevice {
  id: string
  /** The CowAgent instance id it signed in with, when it said. */
  instance_id: string
  name: string
  platform: string
  online: boolean
  last_seen_at: number
  up_at: number
  up_files: number
  down_at: number
  down_files: number
}

/** One transfer between the hub and a device: `up` sent changes to the hub, `down` took them. */
export interface SyncEvent {
  device: string
  instance_id: string
  name: string
  dir: 'up' | 'down'
  /** The first few paths only; `count` is the whole number. */
  files: string[]
  count: number
  at: number
}

export interface SyncGroup {
  hub?: { id: string; name: string; platform: string }
  devices: SyncDevice[]
  events: SyncEvent[]
}

/** A device behind recent versions in a git repository. */
export interface SyncAuthor {
  id: string
  name: string
  last_at: number
  dream_at: number
}

export interface AssetsSync {
  enabled: boolean
  mode?: SyncMode
  self?: { id: string; name: string; platform: string }
  head?: string
  syncing?: boolean
  last_sync_at?: number
  error?: string
  reason?: string
  /** Sync conflicts still waiting in the inbox. */
  conflicts?: number
  remote?: { url: string; name: string; id?: string }
  group?: SyncGroup | null
  authors?: SyncAuthor[]
}

export type AssetFileStatus = 'added' | 'modified' | 'deleted'

export interface AssetDiff {
  binary: boolean
  too_large?: boolean
  /** Unified diff lines without the file headers, hunks included. */
  lines: string[]
  truncated?: boolean
  added: number
  removed: number
}

export interface AssetVersion {
  id: string
  time: number
  device_name: string
  device_id: string
  /** Who made the change, where the instance knows its people. */
  member?: string
  kind: string
  summary: string
  parents: string[]
  conflicts: string[]
  reverts: string
  merged_from?: string
  files: { path: string; status: AssetFileStatus }[]
}

export type AssetFileDiff = AssetDiff & { path: string; status: AssetFileStatus }

export interface AssetVersionDetail extends Omit<AssetVersion, 'files'> {
  /** Only the paths when asked without diffs; an older server sends every diff anyway. */
  files: (AssetVersion['files'][number] & Partial<AssetDiff>)[]
}

/** What a file would become as another version, against the file as it is now. */
export interface AssetCompare extends AssetDiff {
  path: string
  exists: boolean
  /** The file now, when it is text and small enough to show. */
  current?: string
}

/** Every assets endpoint answers {status, message?, reason?} with HTTP 200 on refusal. */
export interface AssetsResult {
  status: string
  message?: string
  reason?: string
  /** Files that block a revert (`changed_since`). */
  paths?: string[]
}

export type SyncAction =
  | { action: 'host' }
  | { action: 'join'; link: string; code?: string }
  | { action: 'git'; url: string; token: string; username?: string }
  | { action: 'leave' }
  | { action: 'remove'; device: string }
  | { action: 'now' }
