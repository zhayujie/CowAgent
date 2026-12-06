import React, { useEffect, useState } from 'react'
import { ArrowUp, Folder, FolderOpen, House, Loader2 } from 'lucide-react'
import { t } from '../../i18n'
import apiClient from '../../api/client'
import { Btn, Modal } from '../settings/primitives'
import Tooltip from '../../components/Tooltip'

type DirListing = Awaited<ReturnType<typeof apiClient.browseChannelProject>>
// Windows lists its drives under this virtual path; it is not a directory to pick.
const DRIVES = '__DRIVES__'

// Browses directories on the machine CowAgent runs on, which is a remote one
// when this window operates another device, so the native picker can't serve.
export const ChannelProjectDialog: React.FC<{
  current: string
  onClose: () => void
  onSave: (path: string) => Promise<void>
}> = ({ current, onClose, onSave }) => {
  const [listing, setListing] = useState<DirListing | null>(null)
  const [selected, setSelected] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const browse = async (dir: string, fallback?: string): Promise<void> => {
    setLoading(true)
    setError('')
    try {
      const data = await apiClient.browseChannelProject(dir)
      if (data.status !== 'success') {
        if (fallback !== undefined) return browse(fallback)
        throw new Error(data.message)
      }
      setListing(data)
      setSelected('')
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : t('channels_save_error'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    // A directory that has since gone away opens the home directory instead.
    void browse(current, current ? '' : undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const submit = async (path: string) => {
    setBusy(true)
    setError('')
    try {
      await onSave(path)
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : t('channels_save_error'))
    } finally {
      setBusy(false)
    }
  }

  const isDrives = listing?.path === DRIVES
  const target = selected || (isDrives ? '' : listing?.path || '')
  const shown = selected || (isDrives ? t('channels_project_drives') : listing?.path || '')
  const toolBtn =
    'w-8 h-8 rounded-btn border border-default flex items-center justify-center text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors disabled:opacity-40 disabled:cursor-not-allowed'

  return (
    <Modal
      open
      elevated
      title={t('channels_project_label')}
      onClose={() => !busy && onClose()}
      footer={
        <>
          {current && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void submit('')}
              className="mr-auto text-xs text-content-tertiary hover:text-accent cursor-pointer transition-colors disabled:opacity-50"
            >
              {t('channels_project_reset')}
            </button>
          )}
          <Btn disabled={busy} onClick={onClose}>
            {t('cancel')}
          </Btn>
          <Btn variant="primary" disabled={busy || loading || !target} onClick={() => void submit(target)}>
            {t('channels_project_select_here')}
          </Btn>
        </>
      }
    >
      <p className="text-xs text-content-secondary leading-relaxed">{t('channels_project_hint')}</p>
      <div className="flex items-center gap-2">
        <Tooltip label={t('channels_project_up')} placement="bottom">
          <button
            type="button"
            className={toolBtn}
            disabled={loading || !listing?.parent}
            onClick={() => void browse(listing?.parent || '')}
          >
            <ArrowUp size={14} />
          </button>
        </Tooltip>
        <Tooltip label="~" placement="bottom">
          <button type="button" className={toolBtn} disabled={loading} onClick={() => void browse('~')}>
            <House size={14} />
          </button>
        </Tooltip>
        <span className="flex-1 min-w-0 text-xs font-mono text-content-tertiary truncate" title={shown}>
          {shown}
        </span>
      </div>
      <div className="h-64 overflow-y-auto rounded-btn border border-default p-1.5">
        {loading ? (
          <div className="h-full flex items-center justify-center text-content-tertiary">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : listing && listing.dirs.length > 0 ? (
          listing.dirs.map((d) => (
            <button
              type="button"
              key={d.path}
              title={d.path}
              onClick={() => setSelected(d.path)}
              onDoubleClick={() => void browse(d.path)}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-btn text-sm text-left cursor-pointer transition-colors ${
                selected === d.path ? 'bg-accent-soft text-accent' : 'text-content hover:bg-surface-2'
              }`}
            >
              <Folder size={15} className={selected === d.path ? 'text-accent' : 'text-content-tertiary'} />
              <span className="truncate">{d.name}</span>
            </button>
          ))
        ) : (
          <div className="h-full flex flex-col items-center justify-center gap-2 text-content-tertiary">
            <FolderOpen size={20} />
            <span className="text-xs">{listing ? t('channels_project_empty') : ''}</span>
          </div>
        )}
      </div>
      <p className="text-xs text-content-tertiary">{t('channels_project_pick_hint')}</p>
      {error && (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}
    </Modal>
  )
}
