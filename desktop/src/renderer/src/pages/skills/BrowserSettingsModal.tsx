import React, { useEffect, useState } from 'react'
import { t } from '../../i18n'
import apiClient from '../../api/client'
import type { BrowserSettings } from '../../types'
import { Btn, Field, Modal, TextInput } from '../settings/primitives'

/** "closes after 30 min idle" / "never closes when idle", for the card and the dialog. */
export function browserIdleText(seconds: number): string {
  if (!seconds) return t('browser_settings_never')
  return t('browser_settings_idle_after').replace('{n}', String(+(seconds / 60).toFixed(1)))
}

export function browserSummary(settings: BrowserSettings): string {
  return t('browser_settings_summary')
    .replace('{tabs}', String(settings.max_tabs))
    .replace('{idle}', browserIdleText(settings.idle_timeout))
}

interface BrowserSettingsModalProps {
  /** Current settings while open; `null` keeps the dialog closed. */
  settings: BrowserSettings | null
  onClose: () => void
  onSaved: (settings: BrowserSettings) => void
}

const BrowserSettingsModal: React.FC<BrowserSettingsModalProps> = ({ settings, onClose, onSaved }) => {
  const open = settings !== null
  const [tabs, setTabs] = useState('')
  const [idle, setIdle] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!settings) return
    // Only configured values fill the inputs; empty means "use the default".
    setTabs(settings.configured.max_tabs ? String(settings.max_tabs) : '')
    setIdle(settings.configured.idle_timeout ? String(+(settings.idle_timeout / 60).toFixed(2)) : '')
    setError('')
    setSaving(false)
  }, [settings])

  if (!settings) return null
  const limits = settings.limits
  const invalidText = t('browser_settings_invalid')
    .replace('{tabs}', String(limits.max_tabs))
    .replace('{idle}', String(Math.floor(limits.idle_timeout / 60)))

  const read = (): { max_tabs: number | null; idle_timeout: number | null } | null => {
    const tabText = tabs.trim()
    const idleText = idle.trim()
    const maxTabs = tabText === '' ? null : Number(tabText)
    const idleMinutes = idleText === '' ? null : Number(idleText)
    if (maxTabs !== null && (!Number.isInteger(maxTabs) || maxTabs < 1 || maxTabs > limits.max_tabs)) return null
    if (idleMinutes !== null && (!Number.isFinite(idleMinutes) || idleMinutes < 0 || idleMinutes * 60 > limits.idle_timeout)) {
      return null
    }
    return { max_tabs: maxTabs, idle_timeout: idleMinutes === null ? null : Math.round(idleMinutes * 60) }
  }

  const parsed = read()
  const effectiveTabs = parsed?.max_tabs ?? settings.defaults.max_tabs
  const containerWarn = settings.runtime === 'container' && effectiveTabs > 1

  const save = async () => {
    if (saving) return
    if (!parsed) {
      setError(invalidText)
      return
    }
    setSaving(true)
    try {
      const res = await apiClient.saveBrowserSettings(parsed)
      if (res.status !== 'success') throw new Error(res.message || t('browser_settings_error'))
      onSaved(res)
    } catch (err) {
      setError((err as Error).message || t('browser_settings_error'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      title={t('browser_settings_title')}
      onClose={onClose}
      footer={
        <>
          <div className="flex-1" />
          <Btn onClick={onClose}>{t('browser_settings_cancel')}</Btn>
          <Btn variant="primary" onClick={() => void save()} disabled={saving}>
            {t('browser_settings_save')}
          </Btn>
        </>
      }
    >
      <div className="space-y-1 text-xs text-content-tertiary">
        <p>{t('browser_settings_scope')}</p>
        <p>{t(settings.runtime === 'container' ? 'browser_settings_runtime_container' : 'browser_settings_runtime_local')}</p>
      </div>
      <Field label={t('browser_settings_max_tabs')} hint={t('browser_settings_max_tabs_hint')}>
        <TextInput
          type="number"
          min={1}
          max={limits.max_tabs}
          step={1}
          value={tabs}
          placeholder={t('browser_settings_default').replace('{n}', String(settings.defaults.max_tabs))}
          onChange={(e) => {
            setTabs(e.target.value)
            setError('')
          }}
        />
      </Field>
      <Field label={t('browser_settings_idle')} hint={t('browser_settings_idle_hint')}>
        <TextInput
          type="number"
          min={0}
          step="any"
          value={idle}
          placeholder={t('browser_settings_default').replace('{n}', String(+(settings.defaults.idle_timeout / 60).toFixed(1)))}
          onChange={(e) => {
            setIdle(e.target.value)
            setError('')
          }}
        />
      </Field>
      <p className="text-xs text-content-tertiary">{t('browser_settings_apply')}</p>
      {containerWarn && <p className="text-xs text-amber-600 dark:text-amber-400">{t('browser_settings_container_warn')}</p>}
      {error && <p className="text-sm text-danger">{error}</p>}
    </Modal>
  )
}

export default BrowserSettingsModal
