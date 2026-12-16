import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Copy, Loader2, Plus, X } from 'lucide-react'
import { t, tf } from '../../i18n'
import apiClient from '../../api/client'
import type { ChannelAccessView, ChannelGuestSettings } from '../../types'
import { askConfirm } from '../../store/confirmStore'
import Tooltip from '../../components/Tooltip'
import { FieldTip, Modal } from '../settings/primitives'
import { SHARE_TOOLS } from './shares/shareCommon'
import { ContactAvatar, ICON_BTN, IntgList, IntgRow, SectionTitle, type ChannelRow } from './channelUi'

type AccessAction = Parameters<typeof apiClient.channelAccess>[0]
type Call = <T = ChannelAccessView>(action?: AccessAction, extra?: Record<string, unknown>) => Promise<T>
type Mode = ChannelAccessView['others']

// Apps whose private chat is easy to miss get their own hint for where to send the code.
const CODE_TIP_CHANNELS = new Set(['telegram', 'discord'])

const NOTE_INLINE =
  'px-3 py-2 rounded-btn text-[13px] bg-amber-50 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300'

/**
 * Who the channel's bot answers: everyone (the default), only its admins, or
 * admins plus everyone else with limits — a sandboxed chat with the tools and
 * daily allowance set here. Admins only matter once access is restricted, so
 * their list shows only then.
 */
const ChannelAccess: React.FC<{
  channel: ChannelRow
  // Open on adding the first admin, as for a bot just connected.
  claim?: boolean
  onNotice: (text: string) => void
}> = ({ channel, claim = false, onNotice }) => {
  const [data, setData] = useState<ChannelAccessView | null>(null)
  const [adminDialog, setAdminDialog] = useState<{ note?: string } | null>(
    claim ? { note: channel.access_others === 'guest' ? 'channel_access_new_bot_guest' : 'channel_access_new_bot' } : null
  )
  const [daily, setDaily] = useState('')
  // The mode to apply once the first admin is added.
  const pendingRef = useRef<Mode | null>(null)
  const savingRef = useRef<Promise<unknown>>(Promise.resolve())
  const seqRef = useRef(0)

  const call = useCallback<Call>(
    async (action = 'access_get', extra = {}) => {
      const res = await apiClient.channelAccess(action, channel.name, channel.iid, extra)
      if (res.status !== 'success') throw new Error(res.message || t('channels_save_error'))
      return res as never
    },
    [channel.name, channel.iid]
  )

  const show = (next: ChannelAccessView) => {
    setData(next)
    setDaily(next.guest?.daily_messages ? String(next.guest.daily_messages) : '')
  }

  useEffect(() => {
    call()
      .then(show)
      .catch((e: Error) => onNotice(e.message))
  }, [call]) // eslint-disable-line react-hooks/exhaustive-deps

  // Saves run one after another and only the last one redraws, so quick edits
  // in a row neither race on the server nor undo each other on screen.
  const applyOthers = (others: Mode, guest?: ChannelGuestSettings) => {
    const seq = ++seqRef.current
    const save = () =>
      call('access_set_others', guest ? { others, guest } : { others })
        .then((next) => seq === seqRef.current && show(next))
        .catch((e: Error) => {
          onNotice(e.message)
          return call().then(show)
        })
    savingRef.current = savingRef.current.then(save, save)
  }

  // Applied locally first: leaving the count box for a tool chip saves both.
  const saveGuest = (change: Partial<ChannelGuestSettings>) => {
    if (!data) return
    const guest = { ...data.guest, ...change }
    setData({ ...data, guest })
    applyOthers(data.others || '', guest)
  }

  const pickMode = (mode: Mode) => {
    if (!data || mode === (data.others || '')) return
    // Restricting with no admin would lock everyone out, the owner included.
    if (mode && !data.admins.length) {
      pendingRef.current = mode
      setAdminDialog({ note: 'channel_access_need_admin' })
      return
    }
    applyOthers(mode)
  }

  const commitDaily = () => {
    if (!data) return
    const text = daily.trim()
    const value = Number(text)
    if (text === (data.guest?.daily_messages ? String(data.guest.daily_messages) : '')) return
    if (text && (!Number.isInteger(value) || value < 1)) {
      onNotice(t('channel_access_guest_daily_invalid'))
      setDaily(data.guest?.daily_messages ? String(data.guest.daily_messages) : '')
      return
    }
    saveGuest({ daily_messages: text ? value : null })
  }

  const removeAdmin = async (index: number) => {
    const a = data?.admins[index]
    if (!data || !a) return
    if (
      data.admins.length === 1 &&
      data.others &&
      !(await askConfirm({ titleKey: 'channel_access_remove', msgKey: 'channel_access_remove_last', okKey: 'channel_access_remove' }))
    )
      return
    call('access_set_admin', { id: a.id, admin: false })
      .then(show)
      .catch((e: Error) => onNotice(e.message))
  }

  const onAdminAdded = (name: string, next: ChannelAccessView) => {
    const pending = pendingRef.current
    pendingRef.current = null
    setAdminDialog(null)
    onNotice(tf('channel_access_claimed', { name }))
    show(next)
    if (pending) applyOthers(pending)
  }

  if (!data) {
    return (
      <div className="flex justify-center py-10 text-content-tertiary">
        <Loader2 size={16} className="animate-spin" />
      </div>
    )
  }

  const mode = data.others || ''
  const tools = data.guest?.tools || []
  const option = (value: Mode, title: string, desc: string, extra?: React.ReactNode) => {
    const active = mode === value
    return (
      <div
        key={value || 'all'}
        onClick={() => pickMode(value)}
        className={`flex gap-2.5 px-3.5 py-3 rounded-[10px] border cursor-pointer transition-colors ${
          active ? 'border-accent bg-accent/5' : 'border-default hover:border-strong'
        }`}
      >
        <span
          className={`relative flex-shrink-0 w-4 h-4 mt-0.5 rounded-full border-[1.5px] ${active ? 'border-accent' : 'border-strong'}`}
        >
          {active && <span className="absolute inset-[3px] rounded-full bg-accent" />}
        </span>
        <div className="flex-1 min-w-0">
          <div className="text-sm text-content">{title}</div>
          <div className="mt-0.5 text-xs text-content-tertiary">{desc}</div>
          {extra}
        </div>
      </div>
    )
  }

  const guestSettings = (
    <div className="grid gap-3.5 mt-3 cursor-default" onClick={(e) => e.stopPropagation()}>
      <div>
        <div className="flex items-center gap-1.5 mb-2 text-[13px] text-content-secondary">
          {t('channel_access_guest_tools')}
          <FieldTip tip={t('channel_access_guest_tools_tip')} />
        </div>
        <div className="flex flex-wrap gap-2">
          {SHARE_TOOLS.map((id) => {
            const on = tools.includes(id)
            return (
              <button
                key={id}
                type="button"
                onClick={() => saveGuest({ tools: on ? tools.filter((x) => x !== id) : [...tools, id] })}
                className={`inline-flex items-center px-2.5 py-1 rounded-full border text-xs cursor-pointer transition-colors ${
                  on ? 'border-accent bg-accent-soft text-accent' : 'border-strong text-content-tertiary hover:text-content-secondary'
                }`}
              >
                {t(`shares_tool_${id}`)}
              </button>
            )
          })}
        </div>
      </div>
      <div>
        <div className="flex items-center gap-1.5 mb-2 text-[13px] text-content-secondary">
          {t('channel_access_guest_daily')}
          <FieldTip tip={t('channel_access_guest_daily_tip')} />
        </div>
        <div className="flex items-center w-40 rounded-btn border border-strong bg-inset focus-within:border-accent transition-colors">
          <input
            type="number"
            min={1}
            max={100000}
            step={1}
            value={daily}
            placeholder={t('channel_access_guest_daily_none')}
            onChange={(e) => setDaily(e.target.value)}
            onBlur={commitDaily}
            onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
            className="flex-1 min-w-0 px-3 py-1.5 bg-transparent text-sm text-content placeholder:text-content-tertiary focus:outline-none"
          />
          {t('shares_quota_unit') && <span className="pr-3 text-xs text-content-tertiary">{t('shares_quota_unit')}</span>}
        </div>
      </div>
    </div>
  )

  return (
    <div>
      <SectionTitle>{t('channel_access_who')}</SectionTitle>
      <div className="grid gap-2">
        {option('', t('channel_access_mode_all'), t('channel_access_mode_all_desc'))}
        {option('blocked', t('channel_access_mode_admins'), t('channel_access_mode_admins_desc'))}
        {option('guest', t('channel_access_mode_guest'), t('channel_access_mode_guest_desc'), mode === 'guest' && guestSettings)}
      </div>

      {mode && (
        <div className="mt-6">
          <div className="flex items-center justify-between mb-2">
            <SectionTitle className="!mb-0">
              {t('channel_access_admins')}
              <FieldTip tip={t('channel_access_admins_tip')} />
            </SectionTitle>
            <button
              type="button"
              onClick={() => setAdminDialog({})}
              className="inline-flex items-center gap-1 text-sm font-medium text-accent hover:text-accent-hover cursor-pointer"
            >
              <Plus size={13} />
              {t('channel_access_add')}
            </button>
          </div>
          {data.admins.length ? (
            <IntgList>
              {data.admins.map((a, i) => (
                <IntgRow
                  key={a.id}
                  icon={<ContactAvatar name={a.name || a.id} avatar={a.avatar} />}
                  title={<span className="truncate">{a.name || a.id}</span>}
                  sub={a.name ? <span className="font-mono">{a.id}</span> : undefined}
                  aside={
                    <Tooltip label={t('channel_access_remove')}>
                      <button type="button" className={ICON_BTN} onClick={() => void removeAdmin(i)}>
                        <X size={14} />
                      </button>
                    </Tooltip>
                  }
                />
              ))}
            </IntgList>
          ) : (
            <p className={NOTE_INLINE}>{t('channel_access_no_admin')}</p>
          )}
        </div>
      )}

      {adminDialog && (
        <AdminDialog
          channelName={channel.name}
          note={adminDialog.note}
          data={data}
          call={call}
          onAdded={onAdminAdded}
          onNotice={onNotice}
          onClose={() => {
            pendingRef.current = null
            setAdminDialog(null)
          }}
        />
      )}
    </div>
  )
}

/**
 * Add an admin: a one-time code the person sends the bot privately proves the
 * account is theirs; someone who already messaged it can also be picked.
 */
const AdminDialog: React.FC<{
  channelName: string
  note?: string
  data: ChannelAccessView
  call: Call
  onAdded: (name: string, data: ChannelAccessView) => void
  onNotice: (text: string) => void
  onClose: () => void
}> = ({ channelName, note, data, call, onAdded, onNotice, onClose }) => {
  const [code, setCode] = useState('')
  const [claim, setClaim] = useState<{ state: 'loading' | 'waiting' | 'expired' | 'error'; text?: string }>({ state: 'loading' })
  const [round, setRound] = useState(0)

  useEffect(() => {
    let alive = true
    let timer: ReturnType<typeof setInterval> | undefined
    setCode('')
    setClaim({ state: 'loading' })
    call<{ code: string; expires_in: number }>('access_claim')
      .then((res) => {
        if (!alive) return
        setCode(res.code)
        setClaim({ state: 'waiting', text: tf('channel_admin_code_wait', { minutes: String(Math.round(res.expires_in / 60)) }) })
        timer = setInterval(async () => {
          try {
            const s = await call<{ pending: boolean; claimed_by?: { id: string; name?: string } }>('access_claim_status')
            if (!alive) return
            if (s.claimed_by) {
              clearInterval(timer)
              const next = await call()
              if (alive) onAdded(s.claimed_by.name || s.claimed_by.id, next)
            } else if (!s.pending) {
              clearInterval(timer)
              setClaim({ state: 'expired' })
            }
          } catch {
            /* keep polling */
          }
        }, 2000)
      })
      .catch((e: Error) => alive && setClaim({ state: 'error', text: e.message }))
    return () => {
      alive = false
      if (timer) clearInterval(timer)
    }
  }, [round]) // eslint-disable-line react-hooks/exhaustive-deps

  const suggested = data.suggested
  const candidates = [
    ...(suggested ? [{ ...suggested, owner: true }] : []),
    ...data.contacts.filter((c) => !suggested || c.id !== suggested.id).map((c) => ({ ...c, owner: false })),
  ]

  const pick = (id: string, name: string) =>
    call('access_set_admin', { id, admin: true, name })
      .then((next) => onAdded(name || id, next))
      .catch((e: Error) => onNotice(e.message))

  const full = code ? `/claim ${code}` : '/claim ······'

  return (
    <Modal open elevated title={t('channel_admin_title')} onClose={onClose}>
      {note && <p className={NOTE_INLINE}>{t(note)}</p>}
      <div>
        <SectionTitle>{t('channel_admin_way_code')}</SectionTitle>
        <p className="text-sm text-content-secondary">
          {t(CODE_TIP_CHANNELS.has(channelName) ? `channel_admin_code_tip_${channelName}` : 'channel_admin_code_tip')}
        </p>
        <div className="flex items-center justify-between gap-2 mt-2 pl-3.5 pr-2 py-2.5 rounded-[10px] border border-default bg-surface-2">
          <code className="font-mono text-base font-semibold tracking-wide text-content">{full}</code>
          <Tooltip label={t('config_api_copy')}>
            <button
              type="button"
              className={ICON_BTN}
              disabled={!code}
              onClick={() =>
                void navigator.clipboard
                  .writeText(full)
                  .then(() => onNotice(t('channel_admin_copied')))
                  .catch(() => {})
              }
            >
              <Copy size={13} />
            </button>
          </Tooltip>
        </div>
        <p className="mt-2 text-xs text-content-tertiary min-h-[1rem]">
          {claim.state === 'waiting' && (
            <span className="inline-flex items-center gap-1.5">
              <Loader2 size={12} className="animate-spin" />
              {claim.text}
            </span>
          )}
          {claim.state === 'expired' && (
            <>
              {t('channel_access_claim_expired')}
              <button type="button" onClick={() => setRound((r) => r + 1)} className="ml-1 text-accent hover:text-accent-hover cursor-pointer">
                {t('channel_admin_code_renew')}
              </button>
            </>
          )}
          {claim.state === 'error' && <span className="text-danger">{claim.text}</span>}
        </p>
      </div>
      <div className="pt-2">
        <SectionTitle>{t('channel_admin_way_pick')}</SectionTitle>
        {candidates.length ? (
          <IntgList>
            {candidates.map((c) => {
              // An owner known only by id reads as "App owner", the id below.
              const name = c.name || (c.owner ? t('channel_access_owner_tag') : c.id)
              return (
                <IntgRow
                  key={c.id}
                  onClick={() => void pick(c.id, c.name || '')}
                  icon={<ContactAvatar name={name} avatar={c.avatar} />}
                  title={
                    <>
                      <span className="truncate">{name}</span>
                      {c.owner && c.name && (
                        <span className="flex-shrink-0 px-2 py-0.5 rounded-md bg-surface-2 text-xs font-normal text-content-tertiary">
                          {t('channel_access_owner_tag')}
                        </span>
                      )}
                    </>
                  }
                  sub={name !== c.id ? <span className="font-mono">{c.id}</span> : undefined}
                  aside={<span className="text-xs text-accent">{t('channel_access_add')}</span>}
                />
              )
            })}
          </IntgList>
        ) : (
          <p className="text-sm text-content-tertiary">{t('channel_admin_pick_empty')}</p>
        )}
      </div>
    </Modal>
  )
}

export default ChannelAccess
