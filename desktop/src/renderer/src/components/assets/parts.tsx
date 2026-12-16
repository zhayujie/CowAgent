import React from 'react'
import {
  Check,
  Flag,
  FolderGit2,
  GitBranch,
  GitMerge,
  Globe,
  History,
  Loader2,
  Monitor,
  MonitorSmartphone,
  Moon,
  Pencil,
  RotateCcw,
  Smartphone,
  Sprout,
  type LucideIcon,
} from 'lucide-react'
import { t } from '../../i18n'
import type { AssetDiff, AssetFileStatus, AssetVersion } from '../../assetsTypes'
import { isFirstVersion } from './assetsFormat'

export function PlatformIcon({ platform, size = 15 }: { platform: string; size?: number }) {
  if (platform === 'git') return <GitBranch size={size} />
  if (platform === 'github' || platform === 'gitlab') return <FolderGit2 size={size} />
  if (platform === 'desktop') return <Monitor size={size} />
  if (platform === 'web') return <Globe size={size} />
  if (['ios', 'android', 'harmony'].includes(platform)) return <Smartphone size={size} />
  return <MonitorSmartphone size={size} />
}

const KIND_ICONS: Record<string, LucideIcon> = {
  edit: Pencil,
  merge: GitMerge,
  revert: RotateCcw,
  restore: History,
  resolve: Check,
  dream: Moon,
  evolve: Sprout,
}

const KIND_TONES: Record<string, string> = {
  merge: 'text-info bg-[color-mix(in_srgb,var(--info)_12%,transparent)]',
  revert: 'text-warning bg-[color-mix(in_srgb,var(--warning)_14%,transparent)]',
  restore: 'text-warning bg-[color-mix(in_srgb,var(--warning)_14%,transparent)]',
  resolve: 'text-success bg-[color-mix(in_srgb,var(--success)_12%,transparent)]',
  evolve: 'text-success bg-[color-mix(in_srgb,var(--success)_12%,transparent)]',
  dream: 'text-[#6366f1] bg-[rgb(99_102_241/0.12)]',
}

/** The small badge before a version: what kind of change it was. */
export function KindIcon({ version, size = 18 }: { version: Pick<AssetVersion, 'kind' | 'parents'>; size?: number }) {
  const Icon = isFirstVersion(version) ? Flag : KIND_ICONS[version.kind] || Pencil
  const tone = isFirstVersion(version) ? '' : KIND_TONES[version.kind]
  return (
    <span
      style={{ width: size, height: size }}
      className={`flex-shrink-0 inline-flex items-center justify-center rounded-[5px] ${
        tone || 'text-content-tertiary bg-surface-2'
      }`}
    >
      <Icon size={Math.round(size * 0.55)} />
    </span>
  )
}

const STATUS_TONES: Record<AssetFileStatus, string> = {
  added: 'text-success bg-[color-mix(in_srgb,var(--success)_12%,transparent)]',
  modified: 'text-info bg-[color-mix(in_srgb,var(--info)_10%,transparent)]',
  deleted: 'text-danger bg-danger-soft',
}

export function FileStatus({ status }: { status: AssetFileStatus }) {
  return (
    <span className={`flex-shrink-0 px-[7px] rounded-full text-[11px] leading-4 ${STATUS_TONES[status] || ''}`}>
      {t(`assets_status_${status}`)}
    </span>
  )
}

export function DiffCounts({ added, removed }: { added: number; removed: number }) {
  return (
    <span className="text-xs font-mono whitespace-nowrap">
      <span className="text-success">+{added || 0}</span> <span className="text-danger">−{removed || 0}</span>
    </span>
  )
}

export const DiffNote: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="px-3 py-2.5 text-xs text-content-tertiary">{children}</div>
)

export const Spinner: React.FC = () => (
  <div className="py-10 flex justify-center text-content-tertiary">
    <Loader2 size={16} className="animate-spin" />
  </div>
)

/** A unified diff as a table with the old and new line numbers. */
export function DiffTable({ file }: { file: AssetDiff & { status?: AssetFileStatus } }) {
  if (file.binary) return <DiffNote>{t('assets_diff_binary')}</DiffNote>
  if (file.too_large) return <DiffNote>{t('assets_diff_large')}</DiffNote>
  if (!file.lines.length) {
    return <DiffNote>{t(file.status && file.status !== 'modified' ? 'assets_diff_blank' : 'assets_diff_empty')}</DiffNote>
  }
  let oldNo = 0
  let newNo = 0
  const rows = file.lines.map((line, i) => {
    const hunk = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/)
    if (hunk) {
      oldNo = +hunk[1]
      newNo = +hunk[2]
      return (
        <tr key={i} className="is-hunk">
          <td />
          <td />
          <td>{line}</td>
        </tr>
      )
    }
    const sign = line[0]
    const text = line.slice(1) || '\u00a0'
    if (sign === '+') {
      return (
        <tr key={i} className="is-add">
          <td />
          <td>{newNo++}</td>
          <td>+{text}</td>
        </tr>
      )
    }
    if (sign === '-') {
      return (
        <tr key={i} className="is-del">
          <td>{oldNo++}</td>
          <td />
          <td>-{text}</td>
        </tr>
      )
    }
    return (
      <tr key={i}>
        <td>{oldNo++}</td>
        <td>{newNo++}</td>
        <td>{'\u00a0' + text}</td>
      </tr>
    )
  })
  return (
    <>
      <div className="overflow-x-auto">
        <table className="assets-diff">
          <tbody>{rows}</tbody>
        </table>
      </div>
      {file.truncated && <DiffNote>{t('assets_diff_truncated')}</DiffNote>}
    </>
  )
}
