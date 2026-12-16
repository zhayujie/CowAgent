import React, { useEffect, useState } from 'react'
import { Play, Square } from 'lucide-react'
import apiClient from '../api/client'
import { t } from '../i18n'
import { playSpeech, stopSpeech, useSpeechPlaying, useSpeechTime } from '../lib/speech'

function fmt(s: number): string {
  if (!isFinite(s) || s < 0) s = 0
  const m = Math.floor(s / 60)
  const r = Math.floor(s % 60)
  return `${m}:${r < 10 ? '0' : ''}${r}`
}

/** A voice message as a play button, progress bar and duration. On a reply it
 *  shares playback with the speak button through the same `speechKey`.
 *  `onAccent` is for the user's own bubble, which sits on the accent color. */
const VoicePill: React.FC<{ speechKey: string; url: string; onAccent?: boolean }> = ({ speechKey, url, onAccent }) => {
  const playing = useSpeechPlaying(speechKey)
  const time = useSpeechTime(speechKey)
  const [duration, setDuration] = useState(0)

  useEffect(() => {
    const probe = new Audio()
    probe.preload = 'metadata'
    probe.onloadedmetadata = () => {
      if (isFinite(probe.duration)) setDuration(probe.duration)
    }
    probe.src = apiClient.getFileUrl(url)
    return () => {
      probe.onloadedmetadata = null
      probe.removeAttribute('src')
      probe.load()
    }
  }, [url])

  const progress = playing && duration > 0 ? Math.min(100, (time / duration) * 100) : 0

  return (
    <div
      className={`flex items-center gap-2 px-2.5 py-1.5 w-full max-w-[240px] rounded-full text-xs select-none ${
        onAccent ? 'bg-white/20 text-bubble-user-text' : 'bg-surface-2 text-content-secondary'
      }`}
    >
      <button
        type="button"
        onClick={() => (playing ? stopSpeech() : playSpeech(speechKey, url))}
        aria-label={t(playing ? 'msg_voice_stop' : 'msg_voice_play')}
        className={`flex-shrink-0 w-[22px] h-[22px] rounded-full flex items-center justify-center cursor-pointer transition-opacity hover:opacity-85 ${
          onAccent ? 'bg-white text-accent' : 'bg-accent text-accent-contrast'
        }`}
      >
        {playing ? <Square size={9} fill="currentColor" /> : <Play size={11} fill="currentColor" className="ml-px" />}
      </button>
      <div className={`flex-1 h-1 rounded-full overflow-hidden ${onAccent ? 'bg-white/30' : 'bg-surface-3'}`}>
        <div className={`h-full ${onAccent ? 'bg-white' : 'bg-accent'}`} style={{ width: `${progress}%` }} />
      </div>
      <span className="tabular-nums">{fmt(playing ? duration - time : duration)}</span>
    </div>
  )
}

export default VoicePill
