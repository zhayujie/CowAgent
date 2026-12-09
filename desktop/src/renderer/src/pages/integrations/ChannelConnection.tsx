import React, { useState } from 'react'
import { CircleCheck, KeyRound, Loader2, QrCode } from 'lucide-react'
import { t } from '../../i18n'
import apiClient from '../../api/client'
import type { ChannelInfo } from '../../types'
import { Btn } from '../settings/primitives'
import QrScanPanel from '../../components/QrScanPanel'
import { FieldRow, MASK_RE, ModeTab, pendingState } from './channelUi'

// Channels that connect via QR scanning rather than credential fields.
const QR_PROVIDERS: Record<string, 'weixin' | 'feishu'> = { weixin: 'weixin', feishu: 'feishu' }

/**
 * How a channel connects: WeChat's QR, Feishu's scan-or-credentials, or the
 * credential fields every other channel has. `adding` is the add dialog, which
 * connects a new channel; otherwise this edits a connected one.
 */
const ChannelConnection: React.FC<{
  channel: ChannelInfo
  multiAgent: boolean
  adding?: boolean
  // Connect always mints a new instance rather than editing the existing one.
  newInstance?: boolean
  onConnected: (notice?: string) => void
  onSaved?: () => void
}> = ({ channel, multiAgent, adding = false, newInstance = false, onConnected, onSaved }) => {
  const qrProvider = QR_PROVIDERS[channel.name]
  const fields = channel.fields || []
  // Feishu can be connected either by scanning a QR (which creates the app for
  // the user) or by pasting credentials, so it gets a tab switcher.
  const dualMode = !!qrProvider && fields.length > 0
  const pending = pendingState(channel)
  // A QR session for a new channel, or one replacing this channel's login.
  const scanNew = multiAgent && (newInstance || !channel.instance_id)

  // Feishu's scan creates a brand new app, so it stays behind a button.
  const [feishuScanning, setFeishuScanning] = useState(false)
  // Stored credentials mean the user most likely wants to edit them.
  const [mode, setMode] = useState<'scan' | 'manual'>(() =>
    fields.some((f) => (f.type === 'text' || f.type === 'secret') && !!f.value) ? 'manual' : 'scan'
  )
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.key, f.value != null ? String(f.value) : '']))
  )
  // Which secret fields still hold the server-provided mask.
  const [masked, setMasked] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(fields.map((f) => [f.key, f.type === 'secret' && !!f.value && MASK_RE.test(String(f.value))]))
  )
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<{ text: string; ok?: boolean } | null>(null)

  // Only send fields the user filled in; masked secrets are skipped so the
  // backend keeps the stored value.
  const buildConfig = (): Record<string, unknown> => {
    const cfg: Record<string, unknown> = {}
    fields.forEach((f) => {
      const v = values[f.key]
      if (f.type === 'secret' && masked[f.key]) return
      if (v == null || (v === '' && f.key !== 'feishu_owner_open_ids')) return
      cfg[f.key] = f.type === 'number' ? Number(v) : v
    })
    return cfg
  }

  // `undefined` keeps the legacy per-type path; an empty string creates a new
  // instance; a real id edits that bot.
  const instanceIdArg = (): string | undefined => {
    if (!multiAgent) return undefined
    if (newInstance) return ''
    return channel.instance_id || undefined
  }

  const submit = async () => {
    const action = adding ? 'connect' : 'save'
    const failed = t(adding ? 'channels_connect_error' : 'channels_save_error')
    setBusy(true)
    setStatus(null)
    try {
      const res = await apiClient.channelAction(action, channel.name, buildConfig(), instanceIdArg())
      if (res.status !== 'success') {
        setStatus({ text: (res.message as string) || failed })
        return
      }
      if (adding) {
        // Feishu fetches its SDK bundle in the background on first enable.
        onConnected(res.downloading ? t('feishu_sdk_downloading_hint') : undefined)
        return
      }
      setStatus({ text: t('channels_save_ok'), ok: true })
      setTimeout(() => setStatus(null), 1600)
      onSaved?.()
    } catch {
      setStatus({ text: failed })
    } finally {
      setBusy(false)
    }
  }

  const fieldEditor = (
    <div className="space-y-3">
      {fields.map((f) => (
        <FieldRow
          key={f.key}
          field={f}
          value={values[f.key] ?? ''}
          onChange={(v) => setValues((p) => ({ ...p, [f.key]: v }))}
          onFocusSecret={() => {
            if (f.type === 'secret' && masked[f.key]) {
              setValues((p) => ({ ...p, [f.key]: '' }))
              setMasked((p) => ({ ...p, [f.key]: false }))
            }
          }}
        />
      ))}
      <div className="flex items-center justify-end gap-3 pt-1">
        {status && <span className={`text-xs ${status.ok ? 'text-accent' : 'text-danger'}`}>{status.text}</span>}
        <Btn variant="primary" onClick={() => void submit()} disabled={busy}>
          {adding ? (busy ? t('channels_connecting') : t('channels_connect_btn')) : t('channels_save')}
        </Btn>
      </div>
    </div>
  )

  if (qrProvider === 'weixin') {
    if (adding || pending === 'scanning') {
      return (
        <QrScanPanel provider="weixin" onConnected={() => onConnected()} newInstance={scanNew} instanceId={channel.instance_id} />
      )
    }
    if (pending === 'starting') {
      return (
        <p className="flex items-center gap-2 text-sm text-content-tertiary">
          <Loader2 size={14} className="animate-spin" />
          {t('channels_starting')}
        </p>
      )
    }
    return (
      <div className="flex items-center gap-2.5 px-3 py-2.5 rounded-btn bg-accent-soft text-sm text-content-secondary">
        <CircleCheck size={15} className="text-accent flex-shrink-0" />
        {t('channels_weixin_logged_in')}
      </div>
    )
  }

  if (dualMode) {
    return (
      <div>
        <div className="flex items-center gap-1 bg-inset-2 rounded-btn p-0.5 mb-4">
          <ModeTab icon={QrCode} label={t('feishu_mode_scan')} active={mode === 'scan'} onClick={() => setMode('scan')} />
          <ModeTab
            icon={KeyRound}
            label={t('feishu_mode_manual')}
            active={mode === 'manual'}
            onClick={() => {
              setMode('manual')
              // Drop the pending scan so coming back doesn't silently start a
              // second app registration.
              setFeishuScanning(false)
            }}
          />
        </div>
        {mode !== 'scan' ? (
          fieldEditor
        ) : feishuScanning ? (
          <QrScanPanel provider="feishu" onConnected={() => onConnected()} newInstance={scanNew} />
        ) : (
          <div className="flex flex-col items-center py-3">
            <p className="text-sm text-content-secondary mb-4 text-center max-w-sm leading-relaxed">
              {adding ? t('feishu_scan_panel_desc') : t('feishu_scan_replace_desc')}
            </p>
            <Btn variant="primary" onClick={() => setFeishuScanning(true)}>
              <span className="flex items-center gap-1.5">
                <QrCode size={15} />
                {t('feishu_scan_btn')}
              </span>
            </Btn>
          </div>
        )}
      </div>
    )
  }

  if (!fields.length) {
    // QR-login channels the desktop can't scan for are connected from the web console.
    return <p className="text-sm text-content-tertiary">{adding ? t('channels_qr_hint') : t('channels_no_fields')}</p>
  }
  return fieldEditor
}

export default ChannelConnection
