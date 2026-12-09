import React, { useState } from 'react'
import { AppWindow, ArrowLeft, Code2 } from 'lucide-react'
import { t, localizedLabel } from '../../i18n'
import type { ChannelInfo } from '../../types'
import Tooltip from '../../components/Tooltip'
import { Modal } from '../settings/primitives'
import ChannelConnection from './ChannelConnection'
import { ChannelIcon, KindIcon, type ConnectResult } from './channelUi'

const TypeButton: React.FC<{
  icon: React.ReactNode
  label: string
  onClick: () => void
  // Why it can't be picked, shown on hover.
  disabledHint?: string
}> = ({ icon, label, onClick, disabledHint }) => {
  const button = (
    <button
      type="button"
      onClick={onClick}
      disabled={!!disabledHint}
      className="w-full flex items-center gap-2.5 min-w-0 px-3 py-2.5 rounded-[10px] border border-default text-left text-[13px] text-content cursor-pointer transition-colors hover:border-strong hover:bg-surface-2 disabled:opacity-45 disabled:cursor-not-allowed disabled:hover:bg-transparent disabled:hover:border-default"
    >
      {icon}
      <span className="truncate">{label}</span>
    </button>
  )
  return disabledHint ? (
    <Tooltip label={disabledHint}>
      <span className="block">{button}</span>
    </Tooltip>
  ) : (
    button
  )
}

const TypeGroup: React.FC<{ title: string; children: React.ReactNode; columns?: number }> = ({ title, children, columns = 3 }) => (
  <div>
    <div className="mb-2 text-xs font-medium text-content-tertiary">{title}</div>
    <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
      {children}
    </div>
  </div>
)

/** Pick a kind, then fill it in or scan. Guest pages and the Chat API hand off to their own dialogs. */
const AddIntegrationDialog: React.FC<{
  channels: ChannelInfo[]
  multiAgent: boolean
  isMultiInstanceType: (name: string) => boolean
  apiEnabled: boolean
  onPickGuestPage: () => void
  onPickChatApi: () => void
  onConnected: (channel: ChannelInfo, notice?: string, res?: ConnectResult) => void
  onClose: () => void
}> = ({ channels, multiAgent, isMultiInstanceType, apiEnabled, onPickGuestPage, onPickChatApi, onConnected, onClose }) => {
  const [picked, setPicked] = useState('')
  // A multi-instance type gets a new instance with blank fields — never the
  // stored (masked) credentials of an existing one.
  const newInstance = multiAgent && isMultiInstanceType(picked)
  const base = channels.find((c) => c.name === picked)
  const channel: ChannelInfo | undefined =
    base && newInstance
      ? {
          ...base,
          active: false,
          instance_id: undefined,
          agent_id: '',
          members: [],
          login_status: undefined,
          fields: base.fields.map((f) => ({ ...f, value: f.type === 'bool' ? f.value : '' })),
        }
      : base

  const title = channel ? (
    <div className="flex items-center gap-2 min-w-0">
      <button
        type="button"
        aria-label="back"
        onClick={() => setPicked('')}
        className="-ml-1 p-1 rounded-md text-content-tertiary hover:text-content hover:bg-surface-2 cursor-pointer transition-colors"
      >
        <ArrowLeft size={16} />
      </button>
      <h3 className="font-semibold text-content truncate">{localizedLabel(channel.label)}</h3>
    </div>
  ) : (
    t('channels_add_title')
  )

  return (
    <Modal open size="lg" title={title} onClose={onClose}>
      {channel ? (
        <ChannelConnection
          key={channel.name}
          channel={channel}
          multiAgent={multiAgent}
          adding
          newInstance={newInstance}
          onConnected={(notice, res) => onConnected(channel, notice, res)}
        />
      ) : (
        <div className="space-y-5">
          <TypeGroup title={t('channels_group_im')}>
            {channels.map((ch) => (
              <TypeButton
                key={ch.name}
                icon={<ChannelIcon name={ch.name} size={28} />}
                label={localizedLabel(ch.label)}
                onClick={() => setPicked(ch.name)}
                // A multi-instance type can always be added again; others once.
                disabledHint={ch.active && !(multiAgent && isMultiInstanceType(ch.name)) ? t('channels_type_added') : undefined}
              />
            ))}
          </TypeGroup>
          <div className="grid grid-cols-3 gap-2">
            <TypeGroup title={t('channels_group_web')} columns={1}>
              <TypeButton icon={<KindIcon icon={AppWindow} size={28} />} label={t('shares_title')} onClick={onPickGuestPage} />
            </TypeGroup>
            <TypeGroup title={t('channels_group_api')} columns={1}>
              <TypeButton
                icon={<KindIcon icon={Code2} size={28} />}
                label={t('config_api')}
                onClick={onPickChatApi}
                disabledHint={apiEnabled ? t('channels_type_added') : undefined}
              />
            </TypeGroup>
          </div>
        </div>
      )}
    </Modal>
  )
}

export default AddIntegrationDialog
