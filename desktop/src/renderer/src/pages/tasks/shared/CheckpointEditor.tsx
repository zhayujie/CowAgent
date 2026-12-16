import React, { useState } from 'react'
import { Hand, Plus, X } from 'lucide-react'
import { t, tf } from '../../../i18n'
import { CHECKPOINT_LIMIT, MAX_CHECKPOINTS } from '../taskFormat'

interface CheckpointEditorProps {
  value: string[]
  onChange: (value: string[]) => void
  disabled?: boolean
  /** Stack the input over its button, for a narrow side column. */
  compact?: boolean
}

/** Where a task stops for the user's go-ahead, in the user's own words; the Agent pauses at each and asks. */
const CheckpointEditor: React.FC<CheckpointEditorProps> = ({ value, onChange, disabled, compact }) => {
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')

  const add = () => {
    const text = draft.replace(/\s+/g, ' ').trim()
    if (!text) return
    if (!value.includes(text)) {
      if (value.length >= MAX_CHECKPOINTS) {
        setError(tf('ckpt_limit', { n: MAX_CHECKPOINTS }))
        return
      }
      onChange([...value, text])
    }
    setDraft('')
    setError('')
  }

  return (
    <div>
      {value.length > 0 && (
        <div className="flex flex-col gap-1.5 mb-2">
          {value.map((text, i) => (
            <div
              key={`${i}:${text}`}
              className="flex items-start gap-2 pl-2.5 pr-2 py-[7px] rounded-btn border border-default text-[13px] text-content"
            >
              <Hand size={12} className="mt-[3px] flex-shrink-0 text-warning" />
              <span className="flex-1 min-w-0 leading-normal break-words">{text}</span>
              <button
                type="button"
                disabled={disabled}
                onClick={() => onChange(value.filter((_, j) => j !== i))}
                title={t('ckpt_remove')}
                className="flex-shrink-0 px-1 leading-5 text-content-disabled hover:text-danger cursor-pointer transition-colors disabled:cursor-not-allowed"
              >
                <X size={13} />
              </button>
            </div>
          ))}
        </div>
      )}
      <div className={`flex gap-1.5 ${compact ? 'flex-col' : ''}`}>
        <input
          type="text"
          value={draft}
          maxLength={CHECKPOINT_LIMIT}
          disabled={disabled}
          placeholder={t('ckpt_placeholder')}
          onChange={(e) => {
            setDraft(e.target.value)
            setError('')
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
              e.preventDefault()
              add()
            }
          }}
          className="flex-1 min-w-0 px-2.5 py-1.5 rounded-btn border border-strong bg-inset text-[13px] text-content placeholder:text-content-tertiary placeholder:opacity-60 focus:outline-none focus:border-accent transition-colors"
        />
        <button
          type="button"
          onClick={add}
          disabled={disabled || !draft.trim()}
          className={`inline-flex items-center justify-center gap-1 flex-shrink-0 px-2.5 rounded-btn bg-accent-soft text-accent text-[12.5px] font-medium cursor-pointer transition-opacity disabled:opacity-40 disabled:cursor-not-allowed ${
            compact ? 'h-[30px]' : ''
          }`}
        >
          <Plus size={12} />
          {t('ckpt_add')}
        </button>
      </div>
      {error && <p className="mt-1.5 text-xs text-danger">{error}</p>}
    </div>
  )
}

export default CheckpointEditor
