import React, { useEffect, useState } from 'react'
import { Download, Play, Square } from 'lucide-react'
import apiClient from '../api/client'
import { t } from '../i18n'
import Tooltip from './Tooltip'
import { playSpeech, stopSpeech, useSpeechDuration, useSpeechPlaying, useSpeechTime } from '../lib/speech'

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
  const playingDuration = useSpeechDuration(speechKey)
  const [duration, setDuration] = useState(0)
  const [gone, setGone] = useState(false)

  // Speech still being synthesized has no duration until it completes, which
  // the playing audio learns first.
  useEffect(() => {
    if (playingDuration > 0) setDuration(playingDuration)
  }, [playingDuration])

  useEffect(() => {
    const probe = new Audio()
    probe.preload = 'metadata'
    probe.onloadedmetadata = () => {
      if (isFinite(probe.duration)) setDuration(probe.duration)
    }
    // Recordings are only kept for a while; the text next to the pill stays.
    probe.onerror = () => setGone(true)
    probe.src = apiClient.getFileUrl(url)
    return () => {
      probe.onloadedmetadata = null
      probe.onerror = null
      probe.removeAttribute('src')
      probe.load()
    }
  }, [url])

  const progress = playing && duration > 0 ? Math.min(100, (time / duration) * 100) : 0

  // Fetched as a blob, like the logs download, so the save keeps the file's name.
  const download = async () => {
    try {
      const res = await fetch(apiClient.getFileUrl(url))
      if (!res.ok) return
      const href = URL.createObjectURL(await res.blob())
      const a = document.createElement('a')
      a.href = href
      a.download = url.split('?')[0].split('/').pop() || 'voice.wav'
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(href)
    } catch {
      /* nothing to save */
    }
  }

  if (gone) return null

  return (
    <div
      className={`flex items-center gap-2 px-2.5 py-1.5 w-full max-w-[260px] rounded-full text-xs select-none ${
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
      <div
        className={`flex-1 min-w-[70px] h-1 rounded-full overflow-hidden ${onAccent ? 'bg-white/30' : ''}`}
        style={onAccent ? undefined : { background: 'color-mix(in srgb, var(--text-tertiary) 30%, transparent)' }}
      >
        <div className={`h-full ${onAccent ? 'bg-white' : 'bg-accent'}`} style={{ width: `${progress}%` }} />
      </div>
      <span className="tabular-nums">{fmt(playing ? (duration > 0 ? duration - time : time) : duration)}</span>
      <Tooltip label={t('msg_voice_download')}>
        <button
          type="button"
          onClick={download}
          aria-label={t('msg_voice_download')}
          className="flex-shrink-0 flex items-center justify-center w-5 h-5 cursor-pointer opacity-70 hover:opacity-100 transition-opacity"
        >
          <Download size={13} />
        </button>
      </Tooltip>
    </div>
  )
}

export default VoicePill
