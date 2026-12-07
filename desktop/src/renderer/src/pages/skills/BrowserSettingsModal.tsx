import React, { useEffect, useState } from 'react'
import { t } from '../../i18n'
import apiClient from '../../api/client'
import type { BrowserSettings } from '../../types'
import { Btn, Field, Modal, TextInput } from '../settings/primitives'

interface BrowserSettingsModalProps {
  /** Current settings while open; `null` keeps the dialog closed. */
  settings: BrowserSettings | null
  onClose: () => void
  onSaved: (settings: BrowserSettings) => void
}

const minutes = (seconds: number): string => String(+(seconds / 60).toFixed(2))

const BrowserSettingsModal: React.FC<BrowserSettingsModalProps> = ({ settings, onClose, onSaved }) => {
  const open = settings !== null
  const [tabs, setTabs] = useState('')
  const [idle, setIdle] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!settings) return
    setTabs(String(settings.max_tabs))
    setIdle(minutes(settings.idle_timeout))
    setError('')
    setSaving(false)
  }, [settings])

  if (!settings) return null
  const { limits, defaults } = settings
  const invalidText = t('browser_settings_invalid')
    .replace('{tabs}', String(limits.max_tabs))
    .replace('{idle}', String(Math.floor(limits.idle_timeout / 60)))

  // A value equal to the deployment default, or an empty field, is saved as
  // "use the default" so it keeps following the deployment.
  const read = (): { max_tabs: number | null; idle_timeout: number | null } | null => {
    const tabText = tabs.trim()
    const idleText = idle.trim()
    const maxTabs = tabText === '' ? null : Number(tabText)
    const idleMinutes = idleText === '' ? null : Number(idleText)
    if (maxTabs !== null && (!Number.isInteger(maxTabs) || maxTabs < 1 || maxTabs > limits.max_tabs)) return null
    if (idleMinutes !== null && (!Number.isFinite(idleMinutes) || idleMinutes < 0 || idleMinutes * 60 > limits.idle_timeout)) {
      return null
    }
    const idleSeconds = idleMinutes === null ? null : Math.round(idleMinutes * 60)
    return {
      max_tabs: maxTabs === defaults.max_tabs ? null : maxTabs,
      idle_timeout: idleSeconds === defaults.idle_timeout ? null : idleSeconds,
    }
  }

  const parsed = read()
  const effectiveTabs = parsed?.max_tabs ?? defaults.max_tabs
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
      <Field label={t('browser_settings_max_tabs')} labelTip={t('browser_settings_max_tabs_hint')}>
        <TextInput
          type="number"
          min={1}
          max={limits.max_tabs}
          step={1}
          value={tabs}
          placeholder={String(defaults.max_tabs)}
          onChange={(e) => {
            setTabs(e.target.value)
            setError('')
          }}
        />
      </Field>
      <Field label={t('browser_settings_idle')} labelTip={t('browser_settings_idle_hint')}>
        <TextInput
          type="number"
          min={0}
          step="any"
          value={idle}
          placeholder={minutes(defaults.idle_timeout)}
          onChange={(e) => {
            setIdle(e.target.value)
            setError('')
          }}
        />
      </Field>
      {containerWarn && <p className="text-xs text-amber-600 dark:text-amber-400">{t('browser_settings_container_warn')}</p>}
      {error && <p className="text-sm text-danger">{error}</p>}
    </Modal>
  )
}

export default BrowserSettingsModal
