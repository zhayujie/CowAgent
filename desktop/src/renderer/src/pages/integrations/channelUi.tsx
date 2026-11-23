import React, { useState } from 'react'
import { AtSign, Bot, Building2, Hash, Headset, MessageCircle, MessageSquare, Plug } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { t, localizedLabel } from '../../i18n'
import type { ChannelField, ChannelInfo } from '../../types'
import { Toggle } from '../settings/primitives'
import { PaperPlaneIcon } from '../../components/icons'

// An icon component that takes a `size` prop (lucide icons and our PaperPlaneIcon).
type IconComponent = LucideIcon | React.FC<{ size?: number }>

// Per-channel icon + accent color, mirroring the web console's icons. Hex
// colors so the tinted background isn't purged by Tailwind's JIT.
const CHANNEL_STYLE: Record<string, { Icon: IconComponent; color: string }> = {
  weixin: { Icon: MessageCircle, color: '#10b981' },
  feishu: { Icon: PaperPlaneIcon, color: '#3b82f6' },
  dingtalk: { Icon: MessageSquare, color: '#3b82f6' },
  wecom_bot: { Icon: Bot, color: '#10b981' },
  qq: { Icon: MessageCircle, color: '#3b82f6' },
  wechatcom_app: { Icon: Building2, color: '#10b981' },
  wechat_kf: { Icon: Headset, color: '#10b981' },
  wechatmp: { Icon: MessageCircle, color: '#10b981' },
  telegram: { Icon: PaperPlaneIcon, color: '#0ea5e9' },
  slack: { Icon: Hash, color: '#a855f7' },
  discord: { Icon: AtSign, color: '#6366f1' },
}

export const ChannelIcon: React.FC<{ name: string; size?: number }> = ({ name, size = 32 }) => {
  const { Icon, color } = CHANNEL_STYLE[name] ?? { Icon: Plug, color: '#94a3b8' }
  return (
    <span
      className="rounded-lg flex items-center justify-center flex-shrink-0"
      style={{ width: size, height: size, backgroundColor: `${color}1a`, color }}
    >
      <Icon size={Math.round(size * 0.45)} />
    </span>
  )
}

/** A neutral tile for kinds without a brand color (guest page, API). */
export const KindIcon: React.FC<{ icon: LucideIcon; size?: number }> = ({ icon: Icon, size = 32 }) => (
  <span
    className="rounded-lg flex items-center justify-center flex-shrink-0 bg-surface-2 text-content-secondary"
    style={{ width: size, height: size }}
  >
    <Icon size={Math.round(size * 0.45)} />
  </span>
)

// A masked secret looks like "abcd****wxyz"; the backend skips such values.
export const MASK_RE = /\*{2,}/

// A running WeChat channel reports its own login state, which does not always
// match "connected": it can still be booting, or be waiting for someone to
// scan its QR. Every other channel has nothing pending.
export type Pending = 'none' | 'scanning' | 'starting'

export const pendingState = (ch: ChannelInfo): Pending => {
  const s = ch.login_status
  if (ch.name !== 'weixin' || !ch.active || !s || s === 'logged_in') return 'none'
  // 'idle'/'unknown' mean the channel is still coming up, not something to scan for.
  return s === 'waiting_scan' || s === 'scanned' ? 'scanning' : 'starting'
}

/** One connected channel as the list shows it: a per-type card or an instance. */
export interface ChannelRow extends ChannelInfo {
  /** The id access settings and the list key use: the instance id, else the type. */
  iid: string
  /** A multi-instance type's own record, titled with its instance name. */
  isInstance: boolean
}

export const channelTitle = (ch: ChannelRow) =>
  ch.isInstance ? ch.instance_name || localizedLabel(ch.label) : localizedLabel(ch.label)

export const accessSummary = (ch: ChannelInfo) => {
  if (ch.personal) return t('channel_access_sum_owner')
  if (ch.access_others === 'blocked') return t('channel_access_sum_admins')
  if (ch.access_others === 'guest') return t('channel_access_sum_guest')
  return t('channel_access_sum_all')
}

const STATE_TONE = {
  on: { dot: 'bg-primary-400', text: 'text-content-tertiary' },
  wait: { dot: 'bg-amber-400', text: 'text-amber-600 dark:text-amber-400' },
  off: { dot: 'bg-content-tertiary/50', text: 'text-content-tertiary' },
}

export const StateBadge: React.FC<{ tone: keyof typeof STATE_TONE; label: string }> = ({ tone, label }) => (
  <span className={`inline-flex items-center gap-1.5 flex-shrink-0 text-xs ${STATE_TONE[tone].text}`}>
    <span className={`w-1.5 h-1.5 rounded-full ${STATE_TONE[tone].dot}`} />
    {label}
  </span>
)

/** A bordered list of rows; rows and notes are separated by hairlines. */
export const IntgList: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="rounded-card border border-default bg-surface divide-y divide-subtle">{children}</div>
)

const ROW_EDGE = 'first:rounded-t-card last:rounded-b-card'

export const IntgRow: React.FC<{
  icon: React.ReactNode
  title: React.ReactNode
  sub?: React.ReactNode
  aside?: React.ReactNode
  onClick?: () => void
}> = ({ icon, title, sub, aside, onClick }) => (
  <div
    onClick={onClick}
    className={`flex items-center gap-3 min-w-0 pl-4 pr-3 py-3 ${ROW_EDGE} ${
      onClick ? 'cursor-pointer hover:bg-surface-2 transition-colors' : ''
    }`}
  >
    {icon}
    <div className="flex-1 min-w-0">
      <div className="flex items-center gap-2 min-w-0 text-sm font-medium text-content">{title}</div>
      {sub && <div className="mt-0.5 text-xs text-content-tertiary truncate">{sub}</div>}
    </div>
    {aside && <div className="flex items-center gap-2.5 flex-shrink-0">{aside}</div>}
  </div>
)

/** A line under a row that needs the owner's attention. */
export const IntgNote: React.FC<{
  children: React.ReactNode
  action?: { label: string; onClick: () => void }
  info?: boolean
  title?: string
}> = ({ children, action, info, title }) => (
  <div
    title={title}
    className={`flex items-center gap-2.5 pl-[60px] pr-3 py-2 text-[12.5px] ${ROW_EDGE} ${
      info
        ? 'bg-surface-2 text-content-secondary'
        : 'bg-amber-50 text-amber-800 dark:bg-amber-500/10 dark:text-amber-200'
    }`}
  >
    <span className="flex-1 min-w-0">{children}</span>
    {action && (
      <button
        type="button"
        onClick={action.onClick}
        className="flex-shrink-0 font-medium text-amber-700 dark:text-amber-300 hover:underline cursor-pointer"
      >
        {action.label}
      </button>
    )}
  </div>
)

export const Chip: React.FC<{ title?: string; children: React.ReactNode }> = ({ title, children }) => (
  <span
    title={title}
    className="inline-flex items-center gap-1.5 max-w-[180px] px-2 py-0.5 rounded-md bg-surface-2 text-xs text-content-tertiary truncate"
  >
    {children}
  </span>
)

/** A section label inside a dialog, with an optional `?` tip next to it. */
export const SectionTitle: React.FC<{ children: React.ReactNode; className?: string }> = ({ children, className = '' }) => (
  <div className={`flex items-center gap-1.5 mb-2 text-[13px] font-medium text-content-secondary ${className}`}>
    {children}
  </div>
)

export const CALLOUT =
  'flex items-center gap-2.5 px-3 py-2.5 rounded-btn border text-xs leading-relaxed border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200'

export const ICON_BTN =
  'w-7 h-7 flex items-center justify-center rounded-md text-content-tertiary hover:text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors'

/** A contact's avatar, or its initial when there is none or it fails to load. */
export const ContactAvatar: React.FC<{ name: string; avatar?: string; size?: number }> = ({ name, avatar, size = 32 }) => {
  const [failed, setFailed] = useState('')
  const style = { width: size, height: size }
  if (avatar && failed !== avatar) {
    return (
      <img
        src={avatar}
        alt=""
        referrerPolicy="no-referrer"
        onError={() => setFailed(avatar)}
        className="rounded-full object-cover flex-shrink-0"
        style={style}
      />
    )
  }
  return (
    <span
      className="rounded-full bg-surface-2 text-content-secondary flex items-center justify-center flex-shrink-0 text-xs font-medium"
      style={style}
    >
      {(Array.from(name.trim())[0] || '?').toUpperCase()}
    </span>
  )
}

// Segmented tab used by channels that support several connect modes.
export const ModeTab: React.FC<{ icon: LucideIcon; label: string; active: boolean; onClick: () => void }> = ({
  icon: Icon,
  label,
  active,
  onClick,
}) => (
  <button
    type="button"
    onClick={onClick}
    className={`flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-[6px] text-sm font-medium cursor-pointer transition-colors ${
      active ? 'bg-elevated dark:bg-white/10 text-content shadow-sm' : 'text-content-tertiary hover:text-content-secondary'
    }`}
  >
    <Icon size={14} />
    {label}
  </button>
)

export const FieldRow: React.FC<{
  field: ChannelField
  value: string
  onChange: (v: string) => void
  onFocusSecret: () => void
}> = ({ field, value, onChange, onFocusSecret }) => {
  const label = localizedLabel(field.label)
  if (field.type === 'bool') {
    return (
      <div className="flex items-center justify-between">
        <span className="text-sm text-content-secondary">{label}</span>
        <Toggle checked={value === 'true' || value === '1'} onChange={(v) => onChange(v ? 'true' : 'false')} />
      </div>
    )
  }
  if (field.type === 'select') {
    return (
      <label className="block text-sm text-content-secondary">
        {label}
        <select value={value} onChange={(e) => onChange(e.target.value)}
          className="mt-1.5 w-full px-3 py-2 rounded-btn border border-strong bg-inset text-content">
          {Object.entries(field.options || {}).map(([key, text]) => (
            <option key={key} value={key}>{localizedLabel(text)}</option>
          ))}
        </select>
      </label>
    )
  }
  return (
    <div>
      <label className="block text-sm text-content-secondary mb-1.5">{label}</label>
      <input
        type={field.type === 'number' ? 'number' : 'text'}
        value={value}
        placeholder={label}
        onChange={(e) => onChange(e.target.value)}
        onFocus={onFocusSecret}
        className="w-full px-3 py-2 rounded-btn border border-strong bg-inset text-sm text-content placeholder:text-content-tertiary focus:outline-none focus:border-accent font-mono transition-colors"
      />
    </div>
  )
}
