import React from 'react'
import { Loader2, Mic, Square } from 'lucide-react'
import { t } from '../i18n'
import { micSupported, type DictationControl } from '../hooks/useDictation'
import Tooltip from './Tooltip'

/** Starts and stops the voice input of a composer. */
const MicButton: React.FC<{ dictation: DictationControl }> = ({ dictation }) => {
  const { state } = dictation
  if (!micSupported) return null
  return (
    <Tooltip
      label={
        state === 'recording'
          ? t('mic_recording_title')
          : state === 'busy'
            ? t('mic_busy_title')
            : state === 'starting'
              ? t('mic_starting_title')
              : t('mic_idle_title')
      }
    >
      <button
        type="button"
        onPointerDown={dictation.onPointerDown}
        onClick={dictation.onClick}
        disabled={state === 'busy'}
        className={`shrink-0 w-8 h-8 flex items-center justify-center rounded-btn cursor-pointer transition-colors disabled:cursor-not-allowed ${
          state === 'recording'
            ? 'text-red-500 animate-pulse hover:text-red-600'
            : state !== 'idle'
              ? 'text-accent'
              : 'text-content-tertiary hover:text-accent hover:bg-accent-soft'
        }`}
      >
        {state === 'recording' ? (
          <Square size={12} className="fill-current" />
        ) : state !== 'idle' ? (
          <Loader2 size={16} className="animate-spin" />
        ) : (
          <Mic size={16} />
        )}
      </button>
    </Tooltip>
  )
}

/** Transient error tip above the input, inside its `relative` wrapper. */
export const ComposerTip: React.FC<{ text: string }> = ({ text }) =>
  text ? (
    <div className="absolute right-3 bottom-full mb-2 px-2 py-1 rounded-md text-xs text-white bg-black/80 dark:bg-white/20 shadow-md pointer-events-none whitespace-nowrap z-10">
      {text}
    </div>
  ) : null

export default MicButton
