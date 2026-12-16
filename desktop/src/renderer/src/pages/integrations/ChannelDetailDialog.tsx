import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Pencil } from 'lucide-react'
import { t, localizedLabel } from '../../i18n'
import apiClient from '../../api/client'
import { useAgentStore } from '../../store/agentStore'
import { askConfirm } from '../../store/confirmStore'
import ChannelTeamSelect from '../../components/ChannelTeamSelect'
import { Btn, FieldTip, Modal } from '../settings/primitives'
import { SegTabs } from '../skills/SegTabs'
import ChannelConnection from './ChannelConnection'
import ChannelAccess from './ChannelAccess'
import { ChannelProjectDialog } from './ChannelProjectDialog'
import { ChannelIcon, SectionTitle, channelTitle, pendingState, type ChannelRow } from './channelUi'

export type DetailTab = 'conn' | 'access' | 'agent'

/** One connected channel: its connection, who may use it, and which Agent answers. */
const ChannelDetailDialog: React.FC<{
  channel: ChannelRow
  multiAgent: boolean
  // The default project directory lives on a channel_instances record, which
  // only multi-instance types have.
  projectEditable: boolean
  tab?: DetailTab
  claim?: boolean
  onClose: () => void
  // Refresh the list behind the dialog without closing it.
  onReload: () => void
  onNotice: (text: string) => void
}> = ({ channel, multiAgent, projectEditable, tab: initialTab, claim, onClose, onReload, onNotice }) => {
  const team = multiAgent && !!channel.instance_id
  const tabs = [
    { value: 'conn' as const, label: t('channel_detail_conn') },
    // Only the account's owner can message a personal channel: no one to grant access to.
    ...(channel.personal ? [] : [{ value: 'access' as const, label: t('channel_access_title') }]),
    ...(team || projectEditable
      ? [{ value: 'agent' as const, label: team ? t('channel_detail_agent') : t('channels_project_tab') }]
      : []),
  ]
  const [tab, setTab] = useState<DetailTab>(initialTab || 'conn')
  const shown = tabs.some((x) => x.value === tab) ? tab : 'conn'
  const [busy, setBusy] = useState(false)

  const disconnect = async () => {
    if (!(await askConfirm({ titleKey: 'channels_disconnect', msgKey: 'channels_disconnect_confirm', okKey: 'channels_disconnect' })))
      return
    setBusy(true)
    try {
      const res = await apiClient.channelAction('disconnect', channel.name, undefined, channel.isInstance ? channel.iid : undefined)
      if (res.status !== 'success') throw new Error((res.message as string) || t('channels_disconnect_error'))
      onClose()
    } catch (e) {
      onNotice(e instanceof Error && e.message ? e.message : t('channels_disconnect_error'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open
      size="lg"
      onClose={onClose}
      title={<DetailHeader channel={channel} onRenamed={onReload} />}
      footer={
        <>
          <button
            type="button"
            disabled={busy}
            onClick={() => void disconnect()}
            className="mr-auto text-sm text-content-tertiary hover:text-danger cursor-pointer transition-colors disabled:opacity-50"
          >
            {t('channels_disconnect')}
          </button>
          <Btn onClick={onClose}>{t('channel_access_done')}</Btn>
        </>
      }
    >
      <div className="min-h-[min(22rem,45vh)]">
        {tabs.length > 1 && (
          <div className="mb-5">
            <SegTabs tabs={tabs} value={shown} onChange={setTab} />
          </div>
        )}
        {shown === 'conn' && (
          <ChannelConnection
            // A changed login swaps the QR for the logged-in state and back.
            key={pendingState(channel)}
            channel={channel}
            multiAgent={multiAgent}
            onConnected={onReload}
            onSaved={onReload}
          />
        )}
        {shown === 'access' && <ChannelAccess channel={channel} claim={claim} onNotice={onNotice} />}
        {shown === 'agent' && (
          // Leaves room for the agent picker's menu inside the scrolling body.
          <div className={`space-y-6 ${team ? 'min-h-[21rem]' : ''}`}>
            {team && <ChannelBinding channel={channel} />}
            {projectEditable && <ChannelProject channel={channel} onChanged={onReload} onNotice={onNotice} />}
          </div>
        )}
      </div>
    </Modal>
  )
}

// The title, with an inline rename for instances: it only sets a display
// label, never touching credentials or the live connection. Enter commits
// unless an IME composition is active.
const DetailHeader: React.FC<{ channel: ChannelRow; onRenamed: () => void }> = ({ channel, onRenamed }) => {
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const composingRef = useRef(false)

  const commit = async () => {
    const name = value.trim()
    setEditing(false)
    if (!name || name === (channel.instance_name || '')) return
    try {
      await apiClient.renameChannelInstance(channel.channel_type || channel.name, channel.instance_id || '', name)
      onRenamed()
    } catch (err) {
      console.error('Failed to rename instance:', err)
    }
  }

  return (
    <div className="flex items-center gap-3 min-w-0">
      <ChannelIcon name={channel.name} size={32} />
      <div className="min-w-0 flex-1">
        {editing ? (
          <input
            autoFocus
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onCompositionStart={() => (composingRef.current = true)}
            onCompositionEnd={() => (composingRef.current = false)}
            onBlur={() => void commit()}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !composingRef.current) void commit()
              else if (e.key === 'Escape') setEditing(false)
            }}
            placeholder={t('channels_instance_name_placeholder')}
            className="w-56 px-2 py-0.5 rounded-btn border border-strong bg-inset text-sm text-content focus:outline-none focus:border-accent"
          />
        ) : (
          <div className="flex items-center gap-2 min-w-0">
            <h3 className="font-semibold text-content truncate">{channelTitle(channel)}</h3>
            {channel.isInstance && (
              <button
                type="button"
                title={t('channel_rename')}
                onClick={() => {
                  setValue(channel.instance_name || '')
                  setEditing(true)
                }}
                className="text-content-tertiary hover:text-accent cursor-pointer transition-colors flex-shrink-0"
              >
                <Pencil size={12} />
              </button>
            )}
          </div>
        )}
        {channel.isInstance && (
          <div className="mt-0.5 text-xs text-content-tertiary truncate">
            {localizedLabel(channel.label)} · <span className="font-mono">{channel.iid}</span>
          </div>
        )}
      </div>
    </div>
  )
}

// Persists the owner + members through the roster's `bind_channel_instance`
// action, which hot-updates the running channel without restarting it.
const ChannelBinding: React.FC<{ channel: ChannelRow }> = ({ channel }) => {
  const agents = useAgentStore((s) => s.agents)
  const defaultAgentId = useAgentStore((s) => s.defaultAgentId)
  // Optimistic, re-seeded whenever the server binding changes.
  const initial = useMemo(() => {
    const owner = channel.agent_id ? [channel.agent_id] : []
    return [...owner, ...(channel.members || [])]
  }, [channel.agent_id, channel.members])
  const [value, setValue] = useState<string[]>(initial)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    setValue(initial)
  }, [initial])

  const persist = async (next: string[]) => {
    setValue(next)
    setBusy(true)
    try {
      await apiClient.agentAction({
        action: 'bind_channel_instance',
        channel_type: channel.channel_type || channel.name,
        instance_id: channel.instance_id,
        agent_id: next[0] || '',
        members: next.slice(1),
      })
      void useAgentStore.getState().refresh()
    } catch {
      setValue(initial)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <SectionTitle>
        {t('channel_bound_agent')}
        <FieldTip tip={t('channel_bound_agent_hint')} />
      </SectionTitle>
      <ChannelTeamSelect agents={agents} defaultAgentId={defaultAgentId} value={value} onChange={persist} disabled={busy} />
    </div>
  )
}

const ChannelProject: React.FC<{ channel: ChannelRow; onChanged: () => void; onNotice: (text: string) => void }> = ({
  channel,
  onChanged,
  onNotice,
}) => {
  const [picking, setPicking] = useState(false)
  const dir = channel.project_dir || ''

  const save = async (path: string) => {
    // The first directory moves the channel onto fresh conversations.
    if (
      path &&
      !channel.session_namespace &&
      !(await askConfirm({
        titleKey: 'channels_project_isolate_title',
        msgKey: 'channels_project_isolate_message',
        okKey: 'channels_save',
        tone: 'primary',
      }))
    )
      return
    const data = await apiClient.setChannelProject(channel.name, channel.instance_id || '', path)
    if (data.status !== 'success') throw new Error(data.message || t('channels_save_error'))
    setPicking(false)
    onChanged()
  }

  const link = 'flex-shrink-0 px-1.5 py-0.5 text-xs text-accent hover:underline cursor-pointer'
  return (
    <div>
      <SectionTitle>
        {t('channels_project_label')}
        <FieldTip tip={t('channels_project_hint')} />
      </SectionTitle>
      <div className="flex items-center gap-2 min-w-0 pl-3 pr-2 py-2 rounded-btn border border-strong bg-inset">
        <span
          title={dir}
          className={`flex-1 min-w-0 truncate ${dir ? 'font-mono text-[12.5px] text-content-secondary' : 'text-[13px] text-content-tertiary'}`}
        >
          {dir || t('channels_project_none')}
        </span>
        <button type="button" className={link} onClick={() => setPicking(true)}>
          {t(dir ? 'channels_project_change' : 'channels_project_choose')}
        </button>
        {dir && (
          <button
            type="button"
            className={link}
            onClick={() => save('').catch((e: Error) => onNotice(e.message || t('channels_save_error')))}
          >
            {t('channels_project_reset')}
          </button>
        )}
      </div>
      {picking && <ChannelProjectDialog current={dir} onClose={() => setPicking(false)} onSave={save} />}
    </div>
  )
}

export default ChannelDetailDialog
