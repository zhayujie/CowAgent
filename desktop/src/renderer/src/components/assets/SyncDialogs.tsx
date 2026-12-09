import React, { useEffect, useState } from 'react'
import { Check, KeyRound, Loader2, Plus, Server, GitBranch } from 'lucide-react'
import { t, tf } from '../../i18n'
import apiClient from '../../api/client'
import { instanceHost, type Instance } from '../../api/instances'
import type { AssetsResult, AssetsSync, SyncAction } from '../../assetsTypes'
import { useAssetsStore } from '../../store/assetsStore'
import { useInstanceStore, type InstanceStatus } from '../../store/instanceStore'
import { StatusDot } from '../instances/InstanceSwitcher'
import { Btn, Modal, TextInput } from '../../pages/settings/primitives'
import { syncFailureText } from './assetsFormat'
import { PlatformIcon } from './parts'

/** Per row: running, done, or what went wrong. */
type Progress = Record<string, 'busy' | 'ok' | string>

// ---------------------------------------------------------------------------
// Talking to devices: this one (item null) or one the app has a token for
// ---------------------------------------------------------------------------

async function remotePost(item: Instance, path: string, body: unknown, timeout: number): Promise<unknown> {
  const name = item.name || instanceHost(item.url)
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), timeout)
  let res: Response
  try {
    res = await fetch(`${item.url}${path}`, {
      method: 'POST',
      cache: 'no-store',
      credentials: 'omit',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${item.token}` },
      body: JSON.stringify(body),
      signal: ctrl.signal,
    })
  } catch {
    throw new Error(tf('sync_err_unreachable', { name }))
  } finally {
    clearTimeout(timer)
  }
  if (res.status === 404) throw new Error(tf('sync_err_old', { name }))
  try {
    return await res.json()
  } catch {
    throw new Error(t('assets_err_generic'))
  }
}

async function localCall<T>(run: () => Promise<T>, selfName: string): Promise<T> {
  try {
    return await run()
  } catch (e) {
    const message = (e as Error)?.message || ''
    if (message.startsWith('HTTP 404')) throw new Error(tf('sync_err_old', { name: selfName }))
    // Any other HTTP status got an answer; only a failed fetch means it could not be reached.
    if (message.startsWith('HTTP ')) throw new Error(t('assets_err_generic'))
    throw new Error(tf('sync_err_unreachable', { name: selfName }))
  }
}

/** POST /api/assets/sync on this device or a saved one; throws the failure in words. */
async function syncCall(item: Instance | null, body: SyncAction, selfName: string): Promise<AssetsResult & { sync?: AssetsSync }> {
  const data = item
    ? // Joining tries every address in the link, each with its own probe and pairing wait.
      ((await remotePost(item, '/api/assets/sync', body, body.action === 'join' ? 90000 : 30000)) as AssetsResult & {
        sync?: AssetsSync
      })
    : await localCall(() => apiClient.assetsSync(body), selfName)
  if (data.status !== 'success') throw new Error(syncFailureText(data, item ? item.name : undefined))
  return data
}

/** A pairing link from the device keeping the data. */
async function syncInvite(item: Instance | null, selfName: string): Promise<string> {
  const data = (
    item
      ? await remotePost(item, '/api/pairing', { base_url: item.url }, 10000)
      : await localCall(() => apiClient.createPairing(apiClient.getInstance()?.url || ''), selfName)
  ) as AssetsResult & { link?: string }
  if (data.status !== 'success' || !data.link) {
    throw new Error(
      data.reason === 'local_only'
        ? tf('sync_err_local_only', { name: item ? item.name : selfName })
        : data.message || t('devices_pair_failed'),
    )
  }
  return data.link
}

/** Devices the app can drive that could join: not the one it drives, not one syncing here already. */
function syncCandidates(sync: AssetsSync | null, items: Instance[], activeId: string): Instance[] {
  const taken = new Set<string>()
  if (sync?.self?.id) taken.add(sync.self.id)
  if (sync?.remote?.id) taken.add(sync.remote.id)
  const group = sync?.mode === 'git' ? null : sync?.group
  if (group) {
    if (group.hub?.id) taken.add(group.hub.id)
    for (const d of group.devices || []) if (d.instance_id) taken.add(d.instance_id)
  }
  return items.filter((i) => i.token && i.id !== activeId && !(i.instance_id && taken.has(i.instance_id)))
}

// A saved token goes only to an address just checked to still be that device.
const unusable = (st?: InstanceStatus) => st !== 'online'

// ---------------------------------------------------------------------------
// Rows
// ---------------------------------------------------------------------------

const PickList: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="rounded-[10px] border border-default overflow-hidden divide-y divide-subtle">{children}</div>
)

const Label: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="mt-5 mb-2.5 text-xs font-medium text-content-tertiary first:mt-1">{children}</div>
)

const RowIcon: React.FC<{ children: React.ReactNode; status?: InstanceStatus }> = ({ children, status }) => (
  <span className="relative w-8 h-8 rounded-lg bg-surface-2 text-content-secondary flex items-center justify-center flex-shrink-0">
    {children}
    {status && <StatusDot status={status === 'other' ? 'offline' : status} className="absolute -right-0.5 -bottom-0.5" />}
  </span>
)

function ProgressMark({ state }: { state?: string }) {
  if (!state) return null
  if (state === 'busy') return <Loader2 size={13} className="animate-spin text-content-tertiary" />
  if (state === 'ok') return <Check size={14} className="text-accent" />
  return (
    <span className="text-xs text-danger truncate" title={state}>
      {state}
    </span>
  )
}

function SelfCell({ sync, selfName }: { sync: AssetsSync | null; selfName: string }) {
  return (
    <>
      <RowIcon status="online">
        <PlatformIcon platform={sync?.self?.platform || 'desktop'} />
      </RowIcon>
      <span className="min-w-0 flex-1 flex items-center gap-2">
        <span className="text-sm font-medium text-content truncate">{sync?.self?.name || selfName}</span>
        <span className="inline-flex items-center h-5 px-2 rounded-full text-[11px] font-medium bg-accent-soft text-accent whitespace-nowrap">
          {t('devices_this_device')}
        </span>
      </span>
    </>
  )
}

function ItemCell({ item, status }: { item: Instance; status?: InstanceStatus }) {
  return (
    <>
      <RowIcon status={status || 'checking'}>
        <Server size={14} />
      </RowIcon>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-content truncate">{item.name || instanceHost(item.url)}</span>
        <span className="block text-xs text-content-tertiary truncate">{instanceHost(item.url)}</span>
      </span>
    </>
  )
}

const PickRow: React.FC<{
  type: 'radio' | 'checkbox'
  checked: boolean
  disabled?: boolean
  onChange: (on: boolean) => void
  state?: string
  children: React.ReactNode
}> = ({ type, checked, disabled, onChange, state, children }) => (
  <label
    className={`flex items-center gap-3 px-3.5 py-2.5 transition-colors ${
      disabled ? 'cursor-default' : 'cursor-pointer hover:bg-surface-2'
    } ${type === 'radio' && checked ? 'bg-[color-mix(in_srgb,var(--accent)_6%,transparent)]' : ''}`}
  >
    <input
      type={type}
      checked={checked}
      disabled={disabled}
      onChange={(e) => onChange(e.target.checked)}
      className="flex-shrink-0 accent-[var(--accent)]"
    />
    <span className={`min-w-0 flex-1 flex items-center gap-3 ${disabled && !checked ? 'opacity-50' : ''}`}>{children}</span>
    <span className="flex-shrink-0 flex items-center max-w-[45%]">
      <ProgressMark state={state} />
    </span>
  </label>
)

const StaticRow: React.FC<{ children: React.ReactNode; action?: React.ReactNode }> = ({ children, action }) => (
  <div className="flex items-center gap-3 px-3.5 py-2.5">
    {children}
    {action && <span className="flex-shrink-0 flex items-center max-w-[45%]">{action}</span>}
  </div>
)

const Field: React.FC<{ label: string; hint?: string; children: React.ReactNode }> = ({ label, hint, children }) => (
  <label className="grid gap-1.5">
    <span className="text-xs font-medium text-content-secondary">{label}</span>
    {children}
    {hint && <span className="text-xs text-content-tertiary">{hint}</span>}
  </label>
)

const LinkBtn: React.FC<{ onClick: () => void; disabled?: boolean; children: React.ReactNode }> = ({
  onClick,
  disabled,
  children,
}) => (
  <button
    type="button"
    onClick={onClick}
    disabled={disabled}
    className="mt-3 inline-flex items-center gap-1.5 text-[12.5px] text-content-tertiary hover:text-accent cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
  >
    {children}
  </button>
)

const BTN_SM = '!h-7 !px-3 !py-0 !text-xs inline-flex items-center justify-center gap-1 whitespace-nowrap'

/** Runs one device's step and shows it on its row; `strict` lets a failure stop the whole run. */
function useProgress() {
  const [progress, setProgress] = useState<Progress>({})
  const track = async (id: string, run: () => Promise<unknown>, strict = false): Promise<boolean> => {
    setProgress((p) => ({ ...p, [id]: 'busy' }))
    try {
      await run()
      setProgress((p) => ({ ...p, [id]: 'ok' }))
      return true
    } catch (e) {
      setProgress((p) => ({ ...p, [id]: (e as Error)?.message || t('assets_err_generic') }))
      if (strict) throw e
      return false
    }
  }
  return { progress, setProgress, track }
}

// ---------------------------------------------------------------------------
// Turning sync on: which device keeps the data, and who syncs with it
// ---------------------------------------------------------------------------

export const SyncSetupDialog: React.FC<{
  open: boolean
  selfName: string
  onClose: () => void
  onDone: (failed: string[]) => void
  onBusy: (busy: boolean) => void
}> = ({ open, selfName, onClose, onDone, onBusy }) => {
  const sync = useAssetsStore((s) => s.sync)
  const { items, activeId, status, refreshStatus } = useInstanceStore()
  const [hub, setHub] = useState('self')
  const [members, setMembers] = useState<Record<string, boolean>>({})
  const [url, setUrl] = useState('')
  const [token, setToken] = useState('')
  const [link, setLink] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { progress, setProgress, track } = useProgress()

  useEffect(() => {
    if (!open) return
    setHub('self')
    setMembers({})
    setUrl('')
    setToken('')
    setLink('')
    setCode('')
    setBusy(false)
    setError('')
    setProgress({})
    void refreshStatus()
  }, [open, refreshStatus, setProgress])

  const candidates = syncCandidates(sync, items, activeId)
  const pairLink = link.trim().startsWith('cowagent://')
  const optional = hub === 'code' ? [] : candidates.filter((i) => i.id !== hub)
  const showMembers = hub !== 'code' && !(hub === 'self' && !optional.length)

  const pickHub = (id: string) => {
    if (busy) return
    setHub(id)
    setMembers((m) => ({ ...m, [id]: false }))
    setError('')
  }

  const close = () => {
    if (!busy) onClose()
  }

  const start = async () => {
    if (busy) return
    const hubItem = candidates.find((i) => i.id === hub) || null
    const chosen = candidates.filter((i) => i.id !== hub && members[i.id] && !unusable(status[i.id]))
    const linkText = link.trim()
    if (hub === 'git' && !url.trim()) return setError(t('assets_err_fill'))
    if (hub === 'code' && (!linkText || (!pairLink && !code.trim()))) return setError(t('assets_err_fill'))
    if (!['self', 'git', 'code'].includes(hub) && !hubItem) return setError(t('sync_pick_required'))

    setBusy(true)
    onBusy(true)
    setError('')
    setProgress({})
    const failed: string[] = []
    const addOne = (item: Instance, from: Instance | null) =>
      track(item.id, async () => syncCall(item, { action: 'join', link: await syncInvite(from, selfName) }, selfName))
    try {
      if (hub === 'self') {
        await syncCall(null, { action: 'host' }, selfName)
        for (const item of chosen) if (!(await addOne(item, null))) failed.push(item.name)
      } else if (hub === 'code') {
        await syncCall(null, { action: 'join', link: linkText, code: code.trim() }, selfName)
      } else if (hub === 'git') {
        const body: SyncAction = { action: 'git', url: url.trim(), token: token.trim() }
        await syncCall(null, body, selfName)
        for (const item of chosen) if (!(await track(item.id, () => syncCall(item, body, selfName)))) failed.push(item.name)
      } else if (hubItem) {
        await track(hubItem.id, () => syncCall(hubItem, { action: 'host' }, selfName), true)
        await track(
          'self',
          async () => syncCall(null, { action: 'join', link: await syncInvite(hubItem, selfName) }, selfName),
          true,
        )
        for (const item of chosen) if (!(await addOne(item, hubItem))) failed.push(item.name)
      }
    } catch (e) {
      setBusy(false)
      onBusy(false)
      setError((e as Error)?.message || t('assets_err_generic'))
      return
    }
    setBusy(false)
    onBusy(false)
    onDone(failed)
  }

  const selfCell = <SelfCell sync={sync} selfName={selfName} />

  return (
    <Modal
      open={open}
      size="lg"
      onClose={close}
      title={
        <div className="min-w-0">
          <h3 className="font-semibold text-content">{t('sync_setup_title')}</h3>
          <p className="mt-1 text-xs leading-relaxed text-content-tertiary">{t('sync_setup_desc')}</p>
        </div>
      }
      footer={
        <>
          {error && <span className="flex-1 min-w-0 text-xs text-danger">{error}</span>}
          <Btn onClick={close} disabled={busy}>
            {t('cancel')}
          </Btn>
          <Btn variant="primary" onClick={() => void start()} disabled={busy}>
            <span className="inline-flex items-center gap-1.5">
              {busy && <Loader2 size={14} className="animate-spin" />}
              {t('sync_turn_on')}
            </span>
          </Btn>
        </>
      }
    >
      <div className="!mt-0">
        <Label>{t('sync_hub_label')}</Label>
        <PickList>
          <PickRow type="radio" checked={hub === 'self'} disabled={busy} onChange={() => pickHub('self')} state={progress.self}>
            {selfCell}
          </PickRow>
          {candidates.map((item) => (
            <PickRow
              key={item.id}
              type="radio"
              checked={hub === item.id}
              disabled={busy || unusable(status[item.id])}
              onChange={() => pickHub(item.id)}
              state={progress[item.id]}
            >
              <ItemCell item={item} status={status[item.id]} />
            </PickRow>
          ))}
          <PickRow type="radio" checked={hub === 'git'} disabled={busy} onChange={() => pickHub('git')}>
            <RowIcon>
              <GitBranch size={14} />
            </RowIcon>
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium text-content">{t('sync_git')}</span>
              <span className="block text-xs text-content-tertiary">{t('sync_git_desc')}</span>
            </span>
          </PickRow>
        </PickList>
        {hub !== 'code' && (
          <LinkBtn onClick={() => pickHub('code')} disabled={busy}>
            <KeyRound size={11} />
            {t('sync_use_code')}
          </LinkBtn>
        )}

        {hub === 'git' && (
          <div className="mt-3.5 grid gap-3.5">
            <Field label={t('assets_git_url')}>
              <TextInput
                autoFocus
                value={url}
                disabled={busy}
                spellCheck={false}
                autoComplete="off"
                placeholder="https://github.com/you/cow-memory.git"
                onChange={(e) => setUrl(e.target.value)}
              />
            </Field>
            <Field label={t('assets_git_token')} hint={t('sync_git_token_hint')}>
              <TextInput
                type="password"
                value={token}
                disabled={busy}
                autoComplete="off"
                onChange={(e) => setToken(e.target.value)}
              />
            </Field>
          </div>
        )}
        {hub === 'code' && (
          <div className="mt-3.5 grid gap-3.5">
            <Field label={t('assets_join_addr')}>
              <TextInput
                autoFocus
                value={link}
                disabled={busy}
                spellCheck={false}
                autoComplete="off"
                placeholder="http://192.168.1.10:9899"
                onChange={(e) => setLink(e.target.value)}
              />
            </Field>
            {!pairLink && (
              <Field label={t('devices_code')} hint={t('sync_code_where')}>
                <TextInput
                  value={code}
                  disabled={busy}
                  spellCheck={false}
                  autoComplete="off"
                  placeholder="XXXX-XXXX"
                  className="font-mono tracking-widest"
                  onChange={(e) => setCode(e.target.value)}
                />
              </Field>
            )}
          </div>
        )}

        {showMembers && (
          <>
            <Label>{t('sync_members_label')}</Label>
            <PickList>
              {hub !== 'self' && (
                <PickRow type="checkbox" checked disabled onChange={() => {}} state={progress.self}>
                  {selfCell}
                </PickRow>
              )}
              {optional.map((item) => (
                <PickRow
                  key={item.id}
                  type="checkbox"
                  checked={!!members[item.id] && !unusable(status[item.id])}
                  disabled={busy || unusable(status[item.id])}
                  onChange={(on) => setMembers((m) => ({ ...m, [item.id]: on }))}
                  state={progress[item.id]}
                >
                  <ItemCell item={item} status={status[item.id]} />
                </PickRow>
              ))}
            </PickList>
          </>
        )}
      </div>
    </Modal>
  )
}

// ---------------------------------------------------------------------------
// Adding a device once sync is on
// ---------------------------------------------------------------------------

export const SyncAddDialog: React.FC<{
  open: boolean
  selfName: string
  hubName: string
  onClose: () => void
  onAdded: () => void
}> = ({ open, selfName, hubName, onClose, onAdded }) => {
  const sync = useAssetsStore((s) => s.sync)
  const { items, activeId, status, refreshStatus, openAdd, addRequest } = useInstanceStore()
  const [token, setToken] = useState('')
  const { progress, setProgress, track } = useProgress()

  useEffect(() => {
    if (!open) return
    setToken('')
    setProgress({})
  }, [open, setProgress])

  // On opening, and back from connecting one more device: it may answer now.
  const adding = !!addRequest
  useEffect(() => {
    if (open && !adding) void refreshStatus()
  }, [open, adding, refreshStatus])

  const mode = sync?.mode
  // Who hands out pairing codes: this device, the main device if the app can drive it, or nobody (git).
  const inviterItem =
    mode === 'kernel' && sync?.remote?.id ? items.find((i) => i.token && i.instance_id === sync.remote?.id) || null : null
  const canInvite = mode === 'hub' || mode === 'git' || !!inviterItem

  const shown = new Set(syncCandidates(sync, items, activeId).map((i) => i.id))
  const listed = items.filter((i) => shown.has(i.id) || progress[i.id])

  const add = async (item: Instance) => {
    let added
    if (mode === 'git') {
      const body: SyncAction = { action: 'git', url: sync?.remote?.url || '', token: token.trim() }
      added = await track(item.id, () => syncCall(item, body, selfName))
    } else {
      added = await track(item.id, async () =>
        syncCall(item, { action: 'join', link: await syncInvite(mode === 'hub' ? null : inviterItem, selfName) }, selfName),
      )
    }
    if (added) onAdded()
  }

  return (
    <Modal open={open && !adding} title={t('sync_add')} onClose={onClose}>
      {!canInvite ? (
        <p className="text-sm text-content-secondary leading-relaxed">{tf('sync_add_on_hub', { name: hubName })}</p>
      ) : (
        <div className="!mt-0">
          {mode === 'git' && (
            <div className="mb-1">
              <Field label={t('assets_git_token')} hint={t('sync_add_git_hint')}>
                <TextInput type="password" value={token} autoComplete="off" onChange={(e) => setToken(e.target.value)} />
              </Field>
            </div>
          )}
          <Label>{t('devices_out_title')}</Label>
          <PickList>
            {!listed.length ? (
              <StaticRow>
                <span className="text-xs text-content-tertiary">{t('sync_add_none')}</span>
              </StaticRow>
            ) : (
              listed.map((item) => (
                <StaticRow
                  key={item.id}
                  action={
                    progress[item.id] ? (
                      <ProgressMark state={progress[item.id]} />
                    ) : (
                      <Btn className={BTN_SM} disabled={unusable(status[item.id])} onClick={() => void add(item)}>
                        {t('sync_join')}
                      </Btn>
                    )
                  }
                >
                  <ItemCell item={item} status={status[item.id]} />
                </StaticRow>
              ))
            )}
          </PickList>
          <LinkBtn onClick={() => openAdd()}>
            <Plus size={11} />
            {t('devices_connect_other')}
          </LinkBtn>
        </div>
      )}
    </Modal>
  )
}
