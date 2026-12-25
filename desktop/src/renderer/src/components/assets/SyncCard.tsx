import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  ChevronRight,
  GitCompareArrows,
  HelpCircle,
  History,
  Moon,
  Plus,
  RefreshCw,
  X,
} from 'lucide-react'
import { t, tf } from '../../i18n'
import type { AssetsSync, AssetVersion, SyncEvent } from '../../assetsTypes'
import { askConfirm } from '../../store/confirmStore'
import { syncOn, useAssetsStore } from '../../store/assetsStore'
import Tooltip from '../Tooltip'
import { Btn, Toggle } from '../../pages/settings/primitives'
import {
  SYNC_MAX_NODES,
  assetsAgo,
  buildSyncModel,
  syncErrorText,
  syncSubText,
  versionBy,
  versionTitle,
  type SyncModel,
  type SyncNode,
} from './assetsFormat'
import { KindIcon, PlatformIcon } from './parts'
import { SyncAddDialog, SyncSetupDialog } from './SyncDialogs'

const REFRESH_MS = 30000
const BTN_SM = '!h-8 !px-3 !py-0 !text-xs inline-flex items-center justify-center gap-1.5 whitespace-nowrap'

const IconBtn: React.FC<{ label: string; onClick: () => void; disabled?: boolean; children: React.ReactNode }> = ({
  label,
  onClick,
  disabled,
  children,
}) => (
  <Tooltip label={label}>
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      className="w-8 h-8 inline-flex items-center justify-center rounded-md text-content-tertiary cursor-pointer transition-colors hover:bg-surface-2 hover:text-content disabled:opacity-50 disabled:cursor-not-allowed"
    >
      {children}
    </button>
  </Tooltip>
)

// ---------------------------------------------------------------------------
// The picture: where the data lives on top, the devices below
// ---------------------------------------------------------------------------

type SlotBase = SyncNode | { more: number } | { add: true }
type Slot = SlotBase & { x: number }

const HUB_Y = 38
const ROW_Y = 226

function SyncTopology({
  model,
  onAdd,
  onRemove,
}: {
  model: SyncModel
  onAdd: () => void
  onRemove: (node: SyncNode) => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => setWidth(el.clientWidth)
    measure()
    if (typeof ResizeObserver !== 'function') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const w = Math.max(width, 280)
  const shown = model.nodes.slice(0, SYNC_MAX_NODES)
  const more = model.nodes.length - shown.length
  const raw: SlotBase[] = [...shown]
  if (more > 0) raw.push({ more })
  if (model.canAdd && !model.nodes.length) raw.push({ add: true })

  const hubX = w / 2
  const top = HUB_Y + 88
  const bottom = ROW_Y - 38
  const mid = (top + bottom) / 2
  const gap = Math.min(132, (w - 40) / Math.max(raw.length, 1))
  const startX = hubX - (gap * (raw.length - 1)) / 2
  const slots = raw.map((s, i) => ({ ...s, x: startX + i * gap }) as Slot)

  return (
    <div ref={ref} className="sync-topo">
      {width > 0 && (
        <>
          <svg className="sync-topo-svg" width={w} height={280}>
            {slots.map((slot, i) => {
              if ('more' in slot) return null
              const d = `M ${hubX} ${top} C ${hubX} ${mid}, ${slot.x} ${mid}, ${slot.x} ${bottom}`
              if ('add' in slot) return <path key={i} d={d} className="sync-topo-edge is-off" />
              const back = `M ${slot.x} ${bottom} C ${slot.x} ${mid}, ${hubX} ${mid}, ${hubX} ${top}`
              const cls = slot.live ? 'is-live' : slot.online ? '' : 'is-off'
              return (
                <g key={i}>
                  <path d={d} className={`sync-topo-edge ${cls}`} />
                  {slot.live &&
                    [0, 1, 2].map((k) => (
                      <circle key={k} r={2.5} className="sync-topo-dot">
                        <animateMotion
                          dur="2.4s"
                          repeatCount="indefinite"
                          begin={`-${k * 0.8}s`}
                          path={slot.dir === 'up' ? back : d}
                        />
                      </circle>
                    ))}
                </g>
              )
            })}
          </svg>

          {slots.map((slot, i) =>
            'more' in slot || 'add' in slot || !slot.live || !slot.count ? null : (
              <div key={`tag${i}`} className="sync-topo-tag" style={{ left: (hubX + slot.x) / 2, top: mid }}>
                {slot.dir === 'up' ? <ArrowUp size={9} /> : <ArrowDown size={9} />}
                {tf('sync_edge_files', { n: slot.count })}
              </div>
            ),
          )}

          <div
            className={`sync-topo-node is-hub${model.center.off ? ' is-off' : ''}`}
            style={{ left: hubX, top: HUB_Y }}
          >
            <div className="sync-topo-disc">
              <PlatformIcon platform={model.center.platform} size={23} />
            </div>
            <div className="sync-topo-name">{model.center.name}</div>
            <div className="sync-topo-sub">{model.center.sub}</div>
          </div>

          {slots.map((slot, i) => {
            if ('more' in slot) {
              return (
                <div key={`n${i}`} className="sync-topo-node is-more" style={{ left: slot.x, top: ROW_Y }}>
                  <div className="sync-topo-disc">+{slot.more}</div>
                </div>
              )
            }
            if ('add' in slot) {
              return (
                <button
                  key={`n${i}`}
                  type="button"
                  className="sync-topo-node is-add"
                  style={{ left: slot.x, top: ROW_Y }}
                  onClick={onAdd}
                >
                  <div className="sync-topo-disc">
                    <Plus size={16} />
                  </div>
                  <div className="sync-topo-name">{t('sync_add')}</div>
                </button>
              )
            }
            const cls = `${slot.self ? ' is-self' : ''}${slot.online ? '' : ' is-off'}`
            return (
              <div key={`n${i}`} className={`sync-topo-node${cls}`} style={{ left: slot.x, top: ROW_Y }}>
                <div className="sync-topo-disc">
                  <PlatformIcon platform={slot.platform} size={19} />
                  {slot.moon && (
                    <span className="sync-topo-moon" title={t('sync_consolidate')}>
                      <Moon size={9} />
                    </span>
                  )}
                  {slot.removable && slot.id && (
                    <button
                      type="button"
                      className="sync-topo-remove"
                      title={t('sync_remove')}
                      aria-label={t('sync_remove')}
                      onClick={() => onRemove(slot)}
                    >
                      <X size={10} strokeWidth={2.5} />
                    </button>
                  )}
                </div>
                <div className="sync-topo-name">{slot.name}</div>
                <div className="sync-topo-sub">{slot.sub}</div>
              </div>
            )
          })}
        </>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// What went where lately
// ---------------------------------------------------------------------------

const EventIcon: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <span className="flex-shrink-0 w-[22px] h-[22px] mt-px rounded-md flex items-center justify-center text-content-tertiary bg-surface-2">
    {children}
  </span>
)

function EventRow({ e, model }: { e: SyncEvent; model: SyncModel }) {
  const who = e.instance_id && e.instance_id === model.selfId ? t('devices_this_device') : e.name
  const [from, to] = e.dir === 'up' ? [who, model.hubName] : [model.hubName, who]
  const first = String((e.files || [])[0] || '').split('/').pop() || ''
  const what = e.count > 1 ? tf('sync_files_more', { name: first, n: e.count, m: e.count - 1 }) : first
  return (
    <div className="flex items-start gap-2.5 py-2.5">
      <EventIcon>{e.dir === 'up' ? <ArrowUp size={11} /> : <ArrowDown size={11} />}</EventIcon>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 min-w-0 text-[12.5px] font-medium text-content">
          <span className="truncate">{from}</span>
          <ArrowRight size={10} className="flex-shrink-0 text-content-disabled" />
          <span className="truncate">{to}</span>
        </div>
        <div className="mt-0.5 text-xs text-content-tertiary truncate" title={(e.files || []).join('\n')}>
          {what}
        </div>
      </div>
      <span className="flex-shrink-0 mt-px text-[11.5px] text-content-tertiary">{assetsAgo(e.at)}</span>
    </div>
  )
}

function VersionRow({ v, onOpen }: { v: AssetVersion; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} className="group w-full flex items-start gap-2.5 py-2.5 text-left cursor-pointer">
      <span className="mt-px">
        <KindIcon version={v} size={22} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-[12.5px] font-medium text-content truncate transition-colors group-hover:text-accent">
          {versionTitle(v)}
        </div>
        <div className="mt-0.5 text-xs text-content-tertiary truncate">{versionBy(v)}</div>
      </div>
      <span className="flex-shrink-0 mt-px text-[11.5px] text-content-tertiary">{assetsAgo(v.time)}</span>
    </button>
  )
}

function SyncFeed({ model, recent, onHistory }: { model: SyncModel; recent: AssetVersion[]; onHistory: () => void }) {
  const empty = (text: string) => <div className="py-5 text-[12.5px] text-content-tertiary">{text}</div>
  let body: React.ReactNode
  if (!model.events) {
    body = recent.length
      ? recent.slice(0, 5).map((v) => <VersionRow key={v.id} v={v} onOpen={onHistory} />)
      : empty(t('assets_history_empty'))
  } else {
    const events = model.events.slice(0, 5)
    body = events.length
      ? events.map((e, i) => <EventRow key={`${e.at}-${i}`} e={e} model={model} />)
      : empty(t('sync_feed_empty'))
  }
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between mb-1.5 text-xs font-medium text-content-tertiary">
        <span>{t('sync_feed')}</span>
        <button
          type="button"
          onClick={onHistory}
          className="inline-flex items-center gap-1 font-normal hover:text-accent cursor-pointer transition-colors"
        >
          {t('assets_history')}
          <ChevronRight size={11} />
        </button>
      </div>
      <div className="divide-y divide-subtle">{body}</div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// The card
// ---------------------------------------------------------------------------

/** Settings > Devices > Data sync: off, a switch; on, the devices around where
 *  the data lives, what went between them lately, adding a device, syncing now. */
const SyncCard: React.FC<{
  /** What the device in use is called, for when status leaves it out. */
  selfName: string
  /** Whether the app drives another device rather than its own backend. */
  remote: boolean
  notice: (text: string) => void
  /** Devices connected here changed (someone joined or left). */
  onDevicesChanged: () => void
}> = ({ selfName, remote, notice, onDevicesChanged }) => {
  const sync = useAssetsStore((s) => s.sync)
  const recent = useAssetsStore((s) => s.recent)
  const { load, syncNow, leave, removeDevice: removeFromSync, openHistory, openInbox } = useAssetsStore.getState()
  const [dialog, setDialog] = useState<'setup' | 'add' | null>(null)
  const [setupBusy, setSetupBusy] = useState(false)
  const [, setMinute] = useState(0)

  useEffect(() => {
    void load()
    const timer = setInterval(() => {
      void load()
      setMinute((n) => n + 1)
    }, REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])

  const on = syncOn(sync)

  const onSwitch = async (next: boolean) => {
    if (next) {
      setDialog('setup')
      return
    }
    const ok = await askConfirm({
      titleKey: 'assets_leave',
      msgKey: sync?.mode === 'hub' ? 'sync_leave_hub_confirm' : 'assets_leave_confirm',
      okKey: 'assets_leave',
    })
    if (!ok) return
    await leave()
    onDevicesChanged()
  }

  const afterSetup = async () => {
    setDialog(null)
    notice(t('assets_joined'))
    await load()
    onDevicesChanged()
    setTimeout(() => void load(), 5000)
  }

  const removeDevice = async (node: SyncNode) => {
    const ok = await askConfirm({
      titleKey: 'sync_remove_title',
      msgKey: 'sync_remove_confirm',
      okKey: 'sync_remove',
      vars: { name: node.name },
    })
    if (!ok || !node.id) return
    const failure = await removeFromSync(node.id)
    notice(failure || tf('sync_removed', { name: node.name }))
    if (!failure) onDevicesChanged()
  }

  const model = on && sync ? buildSyncModel(sync, selfName, remote) : null
  const error = on && sync ? syncErrorText(sync) : ''
  const sub = !sync || !sync.enabled || !on ? (sync && !sync.enabled ? t('assets_unavailable') : t('sync_desc')) : syncSubText(sync, model!, error)

  return (
    <div className="rounded-card border border-default bg-surface p-5">
      <div className="flex items-center gap-2.5">
        <div className="w-8 h-8 rounded-lg bg-[color-mix(in_srgb,var(--info)_12%,transparent)] text-info flex items-center justify-center flex-shrink-0">
          <RefreshCw size={16} />
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="font-semibold text-content leading-tight inline-flex items-center gap-1.5">
            {t('sync_title')}
            <Tooltip label={t('sync_tip')} multiline>
              <span className="inline-flex text-content-tertiary hover:text-content-secondary cursor-help">
                <HelpCircle size={13} />
              </span>
            </Tooltip>
          </h3>
          <p className={`text-xs mt-0.5 truncate ${error ? 'text-warning' : 'text-content-tertiary'}`}>{sub}</p>
        </div>
        <div className="flex items-center gap-1.5 flex-shrink-0">
          {on ? (
            <>
              <IconBtn label={t('assets_sync_now')} disabled={!!sync?.syncing} onClick={() => void syncNow()}>
                <RefreshCw size={14} className={sync?.syncing ? 'animate-spin' : ''} />
              </IconBtn>
              <Btn onClick={() => setDialog('add')} className={BTN_SM}>
                <span className="inline-flex items-center gap-1.5">
                  <Plus size={13} />
                  {t('sync_add')}
                </span>
              </Btn>
            </>
          ) : (
            sync?.enabled && (
              <IconBtn label={t('assets_history')} onClick={() => openHistory()}>
                <History size={14} />
              </IconBtn>
            )
          )}
          <span className={`ml-1.5 inline-flex ${!sync?.enabled || setupBusy ? 'opacity-50' : ''}`}>
            <Toggle checked={on} disabled={!sync?.enabled || setupBusy} onChange={(v) => void onSwitch(v)} />
          </span>
        </div>
      </div>

      {model && sync && (
        <>
          {/* Settings is one narrow column: the picture spans it, the feed sits below. */}
          <div className="mt-5 grid gap-4 grid-cols-1">
            <SyncTopology model={model} onAdd={() => setDialog('add')} onRemove={(node) => void removeDevice(node)} />
            <SyncFeed model={model} recent={recent} onHistory={() => openHistory()} />
          </div>
          {!!sync.conflicts && <ConflictsRow sync={sync} onOpen={openInbox} />}
        </>
      )}

      <SyncSetupDialog
        open={dialog === 'setup'}
        selfName={selfName}
        onClose={() => setDialog(null)}
        onDone={() => void afterSetup()}
        onBusy={setSetupBusy}
      />
      <SyncAddDialog
        open={dialog === 'add'}
        selfName={selfName}
        hubName={model?.hubName || ''}
        onClose={() => setDialog(null)}
      />
    </div>
  )
}

function ConflictsRow({ sync, onOpen }: { sync: AssetsSync; onOpen: () => void }) {
  return (
    <button
      type="button"
      onClick={onOpen}
      className="mt-5 w-full flex items-center gap-2 px-3 py-2.5 rounded-lg text-left text-[12.5px] text-warning bg-[color-mix(in_srgb,var(--warning)_9%,transparent)] cursor-pointer"
    >
      <GitCompareArrows size={13} className="flex-shrink-0" />
      <span className="flex-1">{tf('assets_conflicts', { n: sync.conflicts || 0 })}</span>
      <ChevronRight size={12} className="flex-shrink-0" />
    </button>
  )
}

export default SyncCard
