// Files picked or pasted into a task's text box, uploaded as they arrive.
import React, { useState } from 'react'
import { File as FileIcon, X } from 'lucide-react'
import { t } from '../../../i18n'
import apiClient from '../../../api/client'
import type { Attachment } from '../../../types'

export function useAttachments(sessionId?: string) {
  const [files, setFiles] = useState<Attachment[]>([])
  const [uploading, setUploading] = useState(0)
  const [uploadError, setUploadError] = useState('')

  const upload = async (picked: File[]) => {
    if (!picked.length) return
    setUploadError('')
    setUploading((n) => n + picked.length)
    for (const file of picked) {
      try {
        const res = await apiClient.uploadFile(file, sessionId)
        if (res.status !== 'success') throw new Error(res.message || 'unknown error')
        const att: Attachment = {
          file_path: res.file_path,
          file_name: res.file_name,
          file_type: res.file_type as Attachment['file_type'],
          preview_url: res.preview_url,
        }
        setFiles((prev) => [...prev, att])
      } catch (err) {
        setUploadError(`${t('upload_failed')} — ${file.name}: ${(err as Error).message}`)
      } finally {
        setUploading((n) => n - 1)
      }
    }
  }

  const onPaste = (e: React.ClipboardEvent) => {
    const pasted = Array.from(e.clipboardData?.items || [])
      .filter((item) => item.kind === 'file')
      .map((item) => item.getAsFile())
      .filter((f): f is File => !!f)
    if (!pasted.length) return
    e.preventDefault()
    void upload(pasted)
  }

  return { files, setFiles, uploading, uploadError, setUploadError, upload, onPaste }
}

const AttachmentChips: React.FC<{ files: Attachment[]; onRemove: (index: number) => void }> = ({ files, onRemove }) => {
  if (!files.length) return null
  return (
    <div className="flex items-center gap-2 px-3 pt-2.5 overflow-x-auto">
      {files.map((att, i) => (
        <div key={`${att.file_path}-${i}`} className="relative shrink-0">
          {att.file_type === 'image' && att.preview_url ? (
            <img
              src={apiClient.getFileUrl(att.preview_url)}
              alt={att.file_name}
              className="w-8 h-8 rounded-lg object-cover border border-default"
            />
          ) : (
            <div className="flex items-center gap-1.5 pl-2 pr-5 py-1 bg-surface border border-default rounded-lg text-[11px] text-content-secondary max-w-[160px]">
              <FileIcon size={11} className="shrink-0" />
              <span className="truncate" title={att.file_path}>{att.file_name}</span>
            </div>
          )}
          <button
            type="button"
            onClick={() => onRemove(i)}
            className="absolute top-0 right-0 w-3.5 h-3.5 rounded-full bg-danger text-white flex items-center justify-center cursor-pointer ring-1 ring-surface leading-none"
          >
            <X size={8} strokeWidth={2.5} />
          </button>
        </div>
      ))}
    </div>
  )
}

export default AttachmentChips
