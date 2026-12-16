import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { ArrowRight, Code2, Folder, Globe, Loader2, Lock, Plus } from 'lucide-react'
import { t, tf, localizedLabel, getLang } from '../i18n'
import apiClient, {
  lanUrls,
  type ExternalApiState,
  type GuestShare,
  type GuestSharesOverview,
  type IntegrationsState,
} from '../api/client'
import type { ChannelInfo } from '../types'
import { useAgentStore } from '../store/agentStore'
import { askConfirm } from '../store/confirmStore'
import AgentAvatar from '../components/AgentAvatar'
import Tooltip from '../components/Tooltip'
import { Btn } from './settings/primitives'
import { SegTabs } from './skills/SegTabs'
import {
  CALLOUT,
  ChannelIcon,
  Chip,
  IntgList,
  IntgNote,
  IntgRow,
  KindIcon,
  StateBadge,
  accessSummary,
  UNCLAIMED_NOTES,
  channelTitle,
  pendingState,
  type ChannelRow,
} from './integrations/channelUi'
import AddIntegrationDialog from './integrations/AddIntegrationDialog'
import ChannelDetailDialog, { type DetailTab } from './integrations/ChannelDetailDialog'
import ChatApiDialog from './integrations/ChatApiDialog'
import GuestShareRow, { type ShareAction } from './integrations/GuestShareRow'
import UsersTab from './integrations/UsersTab'
import AddressesCard from './integrations/AddressesCard'
import ShareEditor from './integrations/shares/ShareEditor'
import { ShareEmbedDialog, ShareLogsDialog } from './integrations/shares/ShareDialogs'

type Tab = 'channels' | 'users' | 'settings'
const TABS: Tab[] = ['channels', 'users', 'settings']

const SHARE_CONFIRMS: Partial<Record<ShareAction, { title: string; msg: string }>> = {
  'reset-link': { title: 'shares_reset_link', msg: 'shares_reset_link_confirm' },
  disable: { title: 'shares_disable', msg: 'shares_disable_confirm' },
  delete: { title: 'shares_delete', msg: 'shares_delete_confirm' },
}

const MAX_FACES = 3

/** Chat apps, guest pages and the Chat API in one place, plus their users and addresses. */
const IntegrationsPage: React.FC<{ baseUrl: string }> = ({ baseUrl }) => {
  const location = useLocation()
  const navigate = useNavigate()
  const requested = new URLSearchParams(location.search).get('tab') as Tab | null
  const tab: Tab = requested && TABS.includes(requested) ? requested : 'channels'
  const setTab = (next: Tab) => navigate({ search: next === 'channels' ? '' : `?tab=${next}` }, { replace: true })

  const [channels, setChannels] = useState<ChannelInfo[]>([])
  const [instances, setInstances] = useState<ChannelInfo[]>([])
  const [multiAgent, setMultiAgent] = useState(false)
  const [multiInstanceTypes, setMultiInstanceTypes] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [shares, setShares] = useState<GuestSharesOverview | null>(null)
  const [defaultModel, setDefaultModel] = useState('')
  const [api, setApi] = useState<ExternalApiState | null>(null)
  const [addr, setAddr] = useState<IntegrationsState | null>(null)
  const [lan, setLan] = useState<string[]>([])

  const [adding, setAdding] = useState(false)
  const [detail, setDetail] = useState<{ iid: string; tab?: DetailTab; claim?: boolean } | null>(null)
  const [apiOpen, setApiOpen] = useState(false)
  const [editor, setEditor] = useState<{ slug: string; focus?: 'password' } | null>(null)
  const [embedSlug, setEmbedSlug] = useState('')
  const [logsSlug, setLogsSlug] = useState('')
  const [toast, setToast] = useState<{ text: string; shown: boolean } | null>(null)

  const agents = useAgentStore((s) => s.agents)
  const defaultAgentId = useAgentStore((s) => s.defaultAgentId)

  const notice = useCallback((text: string) => {
    if (text) setToast({ text, shown: true })
  }, [])

  useEffect(() => {
    if (!toast?.shown) return
    const timer = setTimeout(() => setToast((v) => (v ? { ...v, shown: false } : v)), 2200)
    return () => clearTimeout(timer)
  }, [toast])

  const isMultiInstanceType = useCallback((name: string) => multiInstanceTypes.includes(name), [multiInstanceTypes])

  // `silent` keeps the list on screen (the WeChat login poll, a refresh behind a dialog).
  const loadChannels = useCallback(async (silent = false) => {
    if (!silent) setLoading(true)
    try {
      const data = await apiClient.getChannelsFull()
      setChannels(data.channels || [])
      setMultiAgent(!!data.multi_agent)
      setMultiInstanceTypes(data.multi_instance_types || [])
      setInstances(data.instances || [])
      setLoadError(false)
    } catch (err) {
      console.error('Failed to load channels:', err)
      if (!silent) setLoadError(true)
    } finally {
      if (!silent) setLoading(false)
    }
  }, [])

  const loadShares = useCallback(() => {
    apiClient
      .listGuestShares()
      .then(setShares)
      .catch(() => {})
  }, [])

  const applyAddr = useCallback(async (data: IntegrationsState) => {
    setAddr(data)
    setLan(await lanUrls(data))
  }, [])

  // Refetch on a language switch too: the backend orders the list for the
  // language we ask with.
  useEffect(() => {
    apiClient.setBaseUrl(baseUrl)
    void loadChannels()
    loadShares()
    apiClient
      .getExternalApi()
      .then((res) => res.status === 'success' && setApi(res))
      .catch(() => {})
    apiClient
      .getIntegrations()
      .then((res) => {
        if (res.status === 'success') return applyAddr(res)
      })
      .catch(() => {})
    apiClient
      .getConfig()
      .then((cfg) => setDefaultModel(String((cfg as { model?: string }).model || '')))
      .catch(() => {})
  }, [baseUrl, getLang()]) // eslint-disable-line react-hooks/exhaustive-deps

  const rows: ChannelRow[] = useMemo(() => {
    const list: ChannelRow[] = channels
      .filter((c) => c.active && !(multiAgent && isMultiInstanceType(c.name)))
      .map((c) => ({ ...c, iid: c.name, isInstance: false }))
    if (multiAgent) {
      instances.forEach((inst) =>
        list.push({
          ...inst,
          iid: inst.instance_id || inst.name,
          isInstance: isMultiInstanceType(inst.name) && !!inst.instance_id,
        })
      )
    }
    // WeChat first; everything else keeps its relative order.
    return list.sort((a, b) => (a.name === 'weixin' ? 0 : 1) - (b.name === 'weixin' ? 0 : 1))
  }, [channels, instances, multiAgent, isMultiInstanceType])

  // While a channel is still settling (booting, or waiting for a scan that may
  // happen elsewhere), poll so its row flips to "live" on its own.
  const settling = rows.some((c) => pendingState(c) !== 'none')
  useEffect(() => {
    if (!settling) return
    const id = setInterval(() => void loadChannels(true), 3000)
    return () => clearInterval(id)
  }, [settling, loadChannels])

  const detailRow = detail ? rows.find((r) => r.iid === detail.iid) : undefined
  // The channel went away (disconnected elsewhere) while its dialog was open.
  useEffect(() => {
    if (detail && !loading && !detailRow) setDetail(null)
  }, [detail, detailRow, loading])

  const projectEditable = (ch: ChannelRow) => isMultiInstanceType(ch.name) && (!multiAgent || !!ch.instance_id)
  const linkBase = (addr?.public_url || lan[0] || baseUrl).replace(/\/+$/, '')
  const goToPassword = () => navigate('/settings?focus=password')
  const channelLabel = (name: string) => {
    const ch = channels.find((c) => c.name === name)
    return ch ? localizedLabel(ch.label) : name
  }

  const replaceShare = (share: GuestShare) =>
    setShares((prev) => {
      if (!prev) return prev
      const exists = prev.shares.some((s) => s.slug === share.slug)
      return { ...prev, shares: exists ? prev.shares.map((s) => (s.slug === share.slug ? share : s)) : [...prev.shares, share] }
    })

  const runShareAction = async (share: GuestShare, action: ShareAction) => {
    const ask = SHARE_CONFIRMS[action]
    if (ask && !(await askConfirm({ titleKey: ask.title, msgKey: ask.msg, okKey: ask.title, vars: { name: share.name || share.slug } })))
      return
    try {
      if (action === 'delete') {
        await apiClient.deleteGuestShare(share.slug)
        setShares((prev) => (prev ? { ...prev, shares: prev.shares.filter((s) => s.slug !== share.slug) } : prev))
      } else {
        replaceShare((await apiClient.guestShareAction(share.slug, action)).share)
      }
      notice(t(`shares_done_${action.replace('-', '_')}`))
    } catch (e) {
      notice((e as Error).message)
    }
  }

  const pickChatApi = async () => {
    setAdding(false)
    if (!(await askConfirm({ titleKey: 'config_api_enable', msgKey: 'config_api_enable_confirm', okKey: 'config_api_enable_ok', tone: 'primary' })))
      return
    try {
      const res = await apiClient.updateExternalApi('enable')
      if (res.status === 'success') {
        setApi(res)
        if (res.enabled) setApiOpen(true)
      }
    } catch (e) {
      notice((e as Error).message)
    }
  }

  const channelRow = (ch: ChannelRow) => {
    const pending = pendingState(ch)
    const sub = [ch.isInstance ? localizedLabel(ch.label) : '', accessSummary(ch)].filter(Boolean).join(' · ')
    const team = [ch.agent_id || '', ...(ch.members || [])]
      .filter((id, i, arr) => id && arr.indexOf(id) === i)
      .map((id) => agents.find((a) => a.id === id))
      .filter((a): a is NonNullable<typeof a> => !!a)
    const faces = team.length ? team : agents.filter((a) => a.id === defaultAgentId)
    const dir = ch.project_dir || ''
    return (
      <React.Fragment key={ch.iid}>
        <IntgRow
          onClick={() => setDetail({ iid: ch.iid })}
          icon={<ChannelIcon name={ch.name} />}
          title={<span className="truncate">{channelTitle(ch)}</span>}
          sub={sub}
          aside={
            <>
              {dir && (
                <Chip title={dir}>
                  <Folder size={11} className="flex-shrink-0" />
                  <span className="truncate">{dir.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || dir}</span>
                </Chip>
              )}
              {multiAgent && faces.length > 0 && (
                <Tooltip label={faces.map((a) => a.name || a.id).join(', ')} placement="bottom">
                  <span className={`inline-flex items-center ${team.length ? '' : 'opacity-50'}`}>
                    {faces.slice(0, MAX_FACES).map((a, i) => (
                      <span key={a.id} className={`rounded-full ring-2 ring-[var(--bg-surface)] ${i ? '-ml-1.5' : ''}`}>
                        <AgentAvatar agent={a} size={20} />
                      </span>
                    ))}
                  </span>
                </Tooltip>
              )}
              {pending === 'scanning' ? (
                <StateBadge tone="wait" label={t(ch.login_status === 'scanned' ? 'channels_state_scanned' : 'channels_state_login')} />
              ) : pending === 'starting' ? (
                <StateBadge tone="wait" label={t('channels_starting')} />
              ) : (
                <StateBadge tone="on" label={t('channels_state_on')} />
              )}
            </>
          }
        />
        {pending === 'scanning' && (
          <IntgNote action={{ label: t('channels_weixin_login'), onClick: () => setDetail({ iid: ch.iid, tab: 'conn' }) }}>
            {t('channels_weixin_note')}
          </IntgNote>
        )}
        {pending !== 'scanning' && ch.access_unclaimed && (
          <IntgNote action={{ label: t('channels_unclaimed_action'), onClick: () => setDetail({ iid: ch.iid, tab: 'access' }) }}>
            {t(UNCLAIMED_NOTES[ch.access_others || ''])}
          </IntgNote>
        )}
      </React.Fragment>
    )
  }

  const reason = shares?.feature?.reason
  const featureCallout =
    reason === 'public_url_required' || reason === 'web_password_required' ? (
      <div className={`${CALLOUT} mb-2`}>
        {reason === 'public_url_required' ? <Globe size={14} className="flex-shrink-0" /> : <Lock size={14} className="flex-shrink-0" />}
        <span className="flex-1">{t(reason === 'public_url_required' ? 'shares_need_public_url' : 'shares_need_console_password')}</span>
        <button
          type="button"
          onClick={reason === 'public_url_required' ? () => setTab('settings') : goToPassword}
          className="flex-shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded-md font-medium hover:bg-amber-100 dark:hover:bg-amber-500/10 cursor-pointer"
        >
          {t('shares_go_settings')}
          <ArrowRight size={12} />
        </button>
      </div>
    ) : null

  const shareList = shares?.shares || []
  const group = (title: string, count: number, body: React.ReactNode, before?: React.ReactNode) => (
    <section>
      <div className="flex items-center gap-2 mb-2.5">
        <span className="text-xs font-medium text-content-tertiary">{title}</span>
        {count > 1 && <span className="text-[11px] px-1.5 rounded bg-surface-2 text-content-tertiary">{count}</span>}
      </div>
      {before}
      <IntgList>{body}</IntgList>
    </section>
  )

  const channelsPane = loading ? (
    <div className="flex items-center justify-center py-20 text-content-tertiary">
      <Loader2 size={18} className="animate-spin mr-2" />
      {t('channels_loading')}
    </div>
  ) : loadError ? (
    <p className="text-sm text-danger text-center py-16">{t('channels_load_failed')}</p>
  ) : rows.length || shareList.length || api?.enabled ? (
    <div className="space-y-7">
      {rows.length > 0 && group(t('channels_group_im'), rows.length, rows.map(channelRow))}
      {shareList.length > 0 &&
        group(
          t('channels_group_web'),
          shareList.length,
          shareList.map((s) => (
            <GuestShareRow
              key={s.slug}
              share={s}
              base={linkBase}
              onEdit={(focus) => setEditor({ slug: s.slug, focus })}
              onEmbed={() => setEmbedSlug(s.slug)}
              onLogs={() => setLogsSlug(s.slug)}
              onAction={(a) => void runShareAction(s, a)}
              onNotice={notice}
            />
          )),
          featureCallout
        )}
      {api?.enabled &&
        group(
          t('channels_group_api'),
          0,
          <IntgRow
            onClick={() => setApiOpen(true)}
            icon={<KindIcon icon={Code2} />}
            title={t('config_api')}
            sub={<span className="font-mono">{linkBase}/v1</span>}
            aside={<StateBadge tone="on" label={t('channels_state_on')} />}
          />
        )}
    </div>
  ) : (
    <div className="rounded-card border border-default bg-surface py-14 px-4 text-center">
      <p className="text-sm text-content-secondary">{t('channels_empty')}</p>
      <p className="text-xs text-content-tertiary mt-1">{t('channels_empty_desc')}</p>
    </div>
  )

  return (
    <div className="flex-1 overflow-y-auto p-6">
      <div className="max-w-3xl mx-auto">
        <div className="flex items-start justify-between gap-4 mb-5">
          <div className="min-w-0">
            <h2 className="text-xl font-bold text-content">{t('channels_title')}</h2>
            <p className="text-sm text-content-tertiary mt-1">{t('channels_desc')}</p>
          </div>
          {tab === 'channels' && !loading && (
            <Btn variant="primary" className="flex-shrink-0" onClick={() => setAdding(true)}>
              <span className="flex items-center gap-1.5">
                <Plus size={15} />
                {t('channels_add')}
              </span>
            </Btn>
          )}
        </div>
        <div className="mb-5">
          <SegTabs
            tabs={[
              { value: 'channels' as const, label: t('channels_tab_channels') },
              { value: 'users' as const, label: t('channels_tab_contacts') },
              { value: 'settings' as const, label: t('channels_tab_settings') },
            ]}
            value={tab}
            onChange={setTab}
          />
        </div>

        {tab === 'channels' && channelsPane}
        {tab === 'users' && (
          <UsersTab channelSources={Array.from(new Set(rows.map((r) => r.name)))} sourceLabel={channelLabel} onNotice={notice} />
        )}
        {tab === 'settings' && (
          <AddressesCard
            baseUrl={baseUrl}
            state={addr}
            lan={lan}
            onApply={async (data) => {
              await applyAddr(data)
              loadShares()
            }}
            onGoToPassword={goToPassword}
            onNotice={notice}
          />
        )}
      </div>

      {adding && (
        <AddIntegrationDialog
          channels={channels}
          multiAgent={multiAgent}
          isMultiInstanceType={isMultiInstanceType}
          apiEnabled={!!api?.enabled}
          onPickGuestPage={() => {
            setAdding(false)
            setEditor({ slug: '' })
          }}
          onPickChatApi={() => void pickChatApi()}
          onConnected={(ch, hint, res) => {
            setAdding(false)
            notice(hint || tf('channels_connected_toast', { name: localizedLabel(ch.label) }))
            // A bot that answers only its admins opens straight on adding the first one.
            void loadChannels().then(() => {
              if (res?.needs_admin) setDetail({ iid: res.instance_id || ch.name, tab: 'access', claim: true })
            })
          }}
          onClose={() => setAdding(false)}
        />
      )}
      {detail && detailRow && (
        <ChannelDetailDialog
          channel={detailRow}
          multiAgent={multiAgent}
          projectEditable={projectEditable(detailRow)}
          tab={detail.tab}
          claim={detail.claim}
          onClose={() => {
            setDetail(null)
            void loadChannels(true)
          }}
          onReload={() => void loadChannels(true)}
          onNotice={notice}
        />
      )}
      {apiOpen && api?.enabled && (
        <ChatApiDialog state={api} baseUrl={linkBase} onChange={setApi} onClose={() => setApiOpen(false)} />
      )}
      <ShareEditor
        slug={editor ? editor.slug : null}
        focus={editor?.focus}
        overview={shares}
        defaultModel={defaultModel}
        onClose={() => setEditor(null)}
        onSaved={(share, text) => {
          replaceShare(share)
          if (text) {
            notice(text)
            loadShares()
          }
        }}
        onNotice={notice}
      />
      <ShareEmbedDialog
        share={embedSlug ? shareList.find((s) => s.slug === embedSlug) || null : null}
        base={linkBase}
        onClose={() => setEmbedSlug('')}
        onSaved={replaceShare}
        onNotice={notice}
      />
      <ShareLogsDialog share={logsSlug ? shareList.find((s) => s.slug === logsSlug) || null : null} onClose={() => setLogsSlug('')} />

      {toast && (
        <div className={`art-toast${toast.shown ? ' show' : ''}`} style={{ position: 'fixed', zIndex: 70 }}>
          {toast.text}
        </div>
      )}
    </div>
  )
}

export default IntegrationsPage
