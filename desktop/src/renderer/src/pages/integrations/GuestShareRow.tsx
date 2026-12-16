import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Code2, Copy, ExternalLink, History, Lock, MoreHorizontal, Pause, Pencil, Play, RotateCw, Trash2 } from 'lucide-react'
import { t } from '../../i18n'
import apiClient, { type GuestShare } from '../../api/client'
import Tooltip from '../../components/Tooltip'
import { shareConfig, shareUrl } from './shares/shareCommon'
import { Chip, ICON_BTN, IntgNote, IntgRow, StateBadge } from './channelUi'

export type ShareAction = 'confirm' | 'reset-link' | 'disable' | 'enable' | 'delete'

const STATE: Record<string, 'on' | 'wait' | 'off'> = {
  active: 'on',
  unconfirmed: 'wait',
  password_missing: 'wait',
  disabled: 'off',
  expired: 'off',
}

type MenuItem = { icon: React.ReactNode; label: string; onClick: () => void; danger?: boolean } | 'sep'

const ShareMenu: React.FC<{ items: MenuItem[] }> = ({ items }) => {
  const [open, setOpen] = useState(false)
  const [up, setUp] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (!open || !ref.current || !menuRef.current) return
    const below = window.innerHeight - ref.current.getBoundingClientRect().bottom
    setUp(below < menuRef.current.offsetHeight + 12)
  }, [open])
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  return (
    <div ref={ref} className="relative flex-shrink-0">
      <button type="button" className={ICON_BTN} onClick={() => setOpen((v) => !v)} aria-label="more">
        <MoreHorizontal size={15} />
      </button>
      {open && (
        <div
          ref={menuRef}
          className={`absolute right-0 ${up ? 'bottom-8' : 'top-8'} z-20 w-44 py-1 rounded-btn border border-default bg-elevated shadow-lg`}
        >
          {items.map((item, i) =>
            item === 'sep' ? (
              <div key={i} className="my-1 border-t border-default" />
            ) : (
              <button
                key={i}
                type="button"
                onClick={() => {
                  setOpen(false)
                  item.onClick()
                }}
                className={`w-full flex items-center gap-2 px-3 py-2 text-sm text-left cursor-pointer transition-colors ${
                  item.danger ? 'text-danger hover:bg-danger-soft' : 'text-content-secondary hover:bg-surface-2'
                }`}
              >
                {item.icon}
                {item.label}
              </button>
            )
          )}
        </div>
      )}
    </div>
  )
}

/** A guest page in the list, with the notes that need the owner's attention under it. */
const GuestShareRow: React.FC<{
  share: GuestShare
  base: string
  onEdit: (focus?: 'password') => void
  onEmbed: () => void
  onLogs: () => void
  onAction: (action: ShareAction) => void
  onNotice: (text: string) => void
}> = ({ share, base, onEdit, onEmbed, onLogs, onAction, onNotice }) => {
  const cfg = shareConfig(share)
  const url = shareUrl(share, base)
  const status = share.status in STATE ? share.status : 'disabled'
  const pending = share.pending || []

  const copy = () =>
    void navigator.clipboard
      .writeText(url)
      .then(() => onNotice(t('shares_link_copied')))
      .catch(() => onNotice(t('shares_copy_failed')))

  const items: MenuItem[] = [
    { icon: <Pencil size={14} />, label: t('shares_edit'), onClick: () => onEdit() },
    ...(url
      ? [
          { icon: <ExternalLink size={14} />, label: t('shares_open'), onClick: () => window.open(url, '_blank', 'noopener') },
          { icon: <Code2 size={14} />, label: t('shares_embed'), onClick: onEmbed },
        ]
      : []),
    { icon: <History size={14} />, label: t('shares_logs'), onClick: onLogs },
    'sep',
    { icon: <RotateCw size={14} />, label: t('shares_reset_link'), onClick: () => onAction('reset-link') },
    share.disabled
      ? { icon: <Play size={14} />, label: t('shares_enable'), onClick: () => onAction('enable') }
      : { icon: <Pause size={14} />, label: t('shares_disable'), onClick: () => onAction('disable') },
    'sep',
    { icon: <Trash2 size={14} />, label: t('shares_delete'), onClick: () => onAction('delete'), danger: true },
  ]

  return (
    <>
      <IntgRow
        onClick={() => onEdit()}
        icon={
          <img
            src={apiClient.guestShareLogoUrl(share)}
            alt=""
            className="w-8 h-8 rounded-lg object-cover border border-default flex-shrink-0"
          />
        }
        title={<span className="truncate">{share.name || share.slug}</span>}
        sub={url ? <span className="font-mono">{url}</span> : t('shares_no_link')}
        aside={
          <>
            {cfg.access?.password_required && (
              <Chip title={t('shares_chip_password')}>
                <Lock size={11} />
              </Chip>
            )}
            {url && (
              <Tooltip label={t('shares_copy_link')} placement="bottom">
                <button
                  type="button"
                  className={ICON_BTN}
                  onClick={(e) => {
                    e.stopPropagation()
                    copy()
                  }}
                >
                  <Copy size={13} />
                </button>
              </Tooltip>
            )}
            <StateBadge tone={STATE[status]} label={t(`shares_status_${status}`)} />
            <div onClick={(e) => e.stopPropagation()}>
              <ShareMenu items={items} />
            </div>
          </>
        }
      />
      {(share.status === 'unconfirmed' || pending.length > 0) && (
        <IntgNote title={pending.join('\n')} action={{ label: t('shares_confirm'), onClick: () => onAction('confirm') }}>
          {t(pending.length ? 'shares_pending' : 'shares_unconfirmed')}
        </IntgNote>
      )}
      {share.status === 'password_missing' && (
        <IntgNote action={{ label: t('shares_set_password'), onClick: () => onEdit('password') }}>
          {t('shares_password_missing')}
        </IntgNote>
      )}
      {(share.notices || []).length > 0 && (
        <IntgNote info>
          {t('shares_notices')} <span className="font-mono text-xs">{share.notices.join(' · ')}</span>
        </IntgNote>
      )}
    </>
  )
}

export default GuestShareRow
