import React, { useEffect, useRef, useState } from 'react'
import apiClient from '../../../api/client'
import { t } from '../../../i18n'
import { Btn, FieldTip, Modal, Toggle } from '../../settings/primitives'
import type { TaskSettings } from '../../../taskTypes'

interface BoardSettingsModalProps {
  open: boolean
  settings: TaskSettings | null
  onClose: () => void
  onSaved: (settings: TaskSettings) => void
}

const BoardSettingsModal: React.FC<BoardSettingsModalProps> = ({ open, settings, onClose, onSaved }) => {
  const [chatCreate, setChatCreate] = useState(true)
  const [concurrency, setConcurrency] = useState('5')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const edited = useRef(false)

  const fill = (s: TaskSettings) => {
    setChatCreate(s.chat_create !== false)
    setConcurrency(String(s.max_concurrency || 5))
  }

  useEffect(() => {
    if (!open) return
    setError('')
    edited.current = false
    if (settings) fill(settings)
    // The file may have changed since the board loaded; take the fresh values
    // unless the user has already started editing.
    apiClient
      .getTaskSettings()
      .then((fresh) => {
        if (fresh && !edited.current) fill(fresh)
      })
      .catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const save = async () => {
    const raw = concurrency.trim()
    const n = Number(raw)
    if (!/^\d+$/.test(raw) || n < 1 || n > 99) {
      setError(t('board_setting_concurrency_invalid'))
      return
    }
    setError('')
    setSaving(true)
    try {
      onSaved(await apiClient.saveTaskSettings({ chat_create: chatCreate, max_concurrency: n }))
    } catch (err) {
      setError((err instanceof Error && err.message) || t('board_action_failed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      title={t('board_settings_title')}
      onClose={onClose}
      footer={
        <>
          <Btn onClick={onClose}>{t('cancel')}</Btn>
          <Btn variant="primary" onClick={() => void save()} disabled={saving}>
            {t('config_save')}
          </Btn>
        </>
      }
    >
      {error && (
        <div className="rounded-btn border border-danger-border bg-danger-soft px-3 py-2 text-sm text-danger">{error}</div>
      )}
      <div className="flex items-center justify-between gap-4">
        <span className="flex items-center gap-1.5 text-sm font-medium text-content-secondary">
          {t('board_setting_chat_create')}
          <FieldTip tip={t('board_setting_chat_create_tip')} />
        </span>
        <Toggle
          checked={chatCreate}
          onChange={(v) => {
            edited.current = true
            setChatCreate(v)
          }}
        />
      </div>
      <div className="flex items-center justify-between gap-4">
        <span className="flex items-center gap-1.5 text-sm font-medium text-content-secondary">
          {t('board_setting_concurrency')}
          <FieldTip tip={t('board_setting_concurrency_tip')} />
        </span>
        <input
          type="number"
          min={1}
          max={99}
          step={1}
          value={concurrency}
          onChange={(e) => {
            edited.current = true
            setConcurrency(e.target.value)
            setError('')
          }}
          onKeyDown={(e) => e.key === 'Enter' && void save()}
          className="w-20 flex-shrink-0 px-3 py-1.5 rounded-btn border border-strong bg-inset text-sm text-content text-center focus:outline-none focus:border-accent transition-colors"
        />
      </div>
    </Modal>
  )
}

export default BoardSettingsModal
