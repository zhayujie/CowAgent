import React, { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, ExternalLink, Hourglass, Loader2 } from 'lucide-react'
import { t, getLang } from '../i18n'
import apiClient from '../api/client'
import type { ModelProvider } from '../types'
import { BasePresetChips, activeBasePreset, initialApiBase, orderedBasePresets } from './ApiBasePresets'

// CowAgent account sign-in (device authorization): the backend shows a code,
// the user approves it in the browser and the provider key is saved for them.

export interface CowAgentLoginState {
  phase: 'idle' | 'starting' | 'waiting' | 'done' | 'denied' | 'expired' | 'error'
  user_code?: string
  verification_uri_complete?: string
  account_name?: string
  message_key?: string
}

export const COWAGENT_PROVIDER_ID = 'cowagent'

const POLL_MS = 1500

function systemName(): string {
  const ua = navigator.userAgent
  if (ua.includes('Mac')) return 'macOS'
  if (ua.includes('Windows')) return 'Windows'
  if (ua.includes('Linux')) return 'Linux'
  return 'Desktop'
}

function openUrl(url?: string) {
  if (url) window.open(url, '_blank', 'noopener,noreferrer')
}

export function useCowAgentLogin(options: { apiBase?: string; useForChat?: boolean; onDone?: () => void }) {
  const [state, setState] = useState<CowAgentLoginState>({ phase: 'idle' })
  const [error, setError] = useState('')
  const timer = useRef<ReturnType<typeof setTimeout>>()
  const alive = useRef(true)
  const opened = useRef(false)
  const opts = useRef(options)
  opts.current = options
  const phase = useRef(state.phase)
  phase.current = state.phase

  const handle = useCallback((res: Record<string, unknown> & { status: string }) => {
    if (!alive.current) return
    if (res.status !== 'success') {
      setError(res.message_key ? t(res.message_key as string) : t('cowagent_login_failed'))
      setState({ phase: 'idle' })
      return
    }
    const next = res as unknown as CowAgentLoginState
    setState(next)
    if (next.phase === 'waiting' && !opened.current) {
      // Opened once per sign-in; the button reopens it if the tab was closed.
      opened.current = true
      openUrl(next.verification_uri_complete)
    }
    if (next.phase === 'starting' || next.phase === 'waiting') {
      timer.current = setTimeout(poll, POLL_MS)
      return
    }
    if (next.phase === 'done') opts.current.onDone?.()
    if (next.phase !== 'idle') {
      setError(next.phase === 'error' ? t(next.message_key || 'cowagent_login_failed') : '')
      apiClient.modelsAction({ action: 'cowagent_login_status', ack: true }).catch(() => {})
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const poll = useCallback(() => {
    apiClient
      .modelsAction({ action: 'cowagent_login_status' })
      .then(handle)
      .catch(() => alive.current && setError(t('cowagent_login_network')))
  }, [handle])

  // Leaving the panel also cancels a sign-in still waiting.
  useEffect(() => {
    alive.current = true
    poll()
    return () => {
      alive.current = false
      clearTimeout(timer.current)
      if (phase.current === 'starting' || phase.current === 'waiting') {
        apiClient.modelsAction({ action: 'cowagent_login_cancel' }).catch(() => {})
      }
    }
  }, [poll])

  const start = () => {
    clearTimeout(timer.current)
    setError('')
    opened.current = false
    setState({ phase: 'starting' })
    apiClient
      .modelsAction({
        action: 'cowagent_login_start',
        api_base: opts.current.apiBase,
        use_for_chat: !!opts.current.useForChat,
        name: `CowAgent · ${systemName()}`,
        platform: 'desktop',
      })
      .then(handle)
      .catch(() => {
        setError(t('cowagent_login_network'))
        setState({ phase: 'idle' })
      })
  }

  const cancel = () => {
    clearTimeout(timer.current)
    apiClient.modelsAction({ action: 'cowagent_login_cancel' }).then(handle).catch(() => {})
  }

  const busy = state.phase === 'starting' || state.phase === 'waiting'
  return { state, error, busy, start, cancel, reopen: () => openUrl(state.verification_uri_complete) }
}

export type CowAgentLogin = ReturnType<typeof useCowAgentLogin>

// The sign-in button, or the code and a reopen link while the browser step is pending.
export const CowAgentSignInPanel: React.FC<{ login: CowAgentLogin }> = ({ login }) => {
  const { state, error, busy } = login
  const notice =
    state.phase === 'denied' ? t('cowagent_login_denied') : state.phase === 'expired' ? t('cowagent_login_expired') : error

  return (
    <div className="space-y-3">
      {state.phase === 'waiting' && state.user_code ? (
        <div className="space-y-2.5 rounded-btn border border-default bg-inset-2 p-3.5">
          <div className="flex items-center gap-2 text-sm text-content">
            <Hourglass size={15} className="flex-shrink-0 text-accent" />
            <span role="status">{t('cowagent_login_waiting')}</span>
          </div>
          <p className="text-xs text-content-tertiary">
            {t('cowagent_login_code')} <span className="font-mono tracking-wider text-content-secondary">{state.user_code}</span>
          </p>
          <div className="flex items-center justify-between gap-2 text-xs">
            <button onClick={login.cancel} className="text-content-tertiary hover:text-content cursor-pointer">
              {t('cowagent_login_cancel')}
            </button>
            <button onClick={login.reopen} className="inline-flex items-center gap-1 text-accent hover:underline cursor-pointer">
              {t('cowagent_login_reopen')}
              <ExternalLink size={11} />
            </button>
          </div>
        </div>
      ) : (
        <button
          onClick={login.start}
          disabled={busy}
          className="w-full px-4 py-2.5 rounded-btn bg-accent text-accent-contrast hover:bg-accent-hover text-sm font-medium cursor-pointer transition-colors disabled:opacity-60 inline-flex items-center justify-center gap-2"
        >
          {busy ? <Loader2 size={15} className="animate-spin" /> : <ExternalLink size={15} />}
          {t('cowagent_login_button')}
        </button>
      )}
      {notice && (
        <p className="flex items-center gap-1.5 text-xs text-danger">
          <AlertCircle size={13} className="flex-shrink-0" />
          {notice}
        </p>
      )}
    </div>
  )
}

// The whole sign-in block with its site switch, shared by the first-run guide
// and the vendor dialog in settings.
export const CowAgentSignInCard: React.FC<{
  meta: ModelProvider | undefined
  useForChat: boolean
  onDone: () => void
}> = ({ meta, useForChat, onDone }) => {
  const presets = orderedBasePresets(meta?.api_base_presets)
  const [site, setSite] = useState(() => initialApiBase(meta))
  const login = useCowAgentLogin({ apiBase: site || undefined, useForChat, onDone })

  return (
    <div className="space-y-4 rounded-card border border-default p-4">
      <p className="text-sm text-content-secondary">{t('cowagent_login_desc')}</p>
      {/* A custom address belongs to neither site, so there is nothing to pick. */}
      {presets.length > 1 && getLang() === 'zh' && activeBasePreset(presets, site) && (
        <div className="flex items-center gap-2 text-xs text-content-tertiary">
          <span>{t('cowagent_login_site')}</span>
          <BasePresetChips presets={presets} value={site} onPick={(v) => !login.busy && setSite(v)} />
        </div>
      )}
      <CowAgentSignInPanel login={login} />
    </div>
  )
}
