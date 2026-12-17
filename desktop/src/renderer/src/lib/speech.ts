import { useSyncExternalStore } from 'react'
import apiClient from '../api/client'
import type { CapabilityState } from '../types'

// One reply speaks at a time: starting another stops the one playing.
let audio: HTMLAudioElement | null = null
let playingKey = ''
const listeners = new Set<() => void>()

function settle(el: HTMLAudioElement) {
  if (audio !== el) return
  audio = null
  playingKey = ''
  listeners.forEach((l) => l())
}

/** Play a reply's audio (a backend URL such as `/uploads/...`), keyed by message id. */
export function playSpeech(key: string, url: string): void {
  stopSpeech()
  const el = new Audio(apiClient.getFileUrl(url))
  audio = el
  playingKey = key
  el.onended = () => settle(el)
  el.onpause = () => settle(el)
  el.onerror = () => settle(el)
  el.ontimeupdate = el.ondurationchange = () => {
    if (audio === el) listeners.forEach((l) => l())
  }
  listeners.forEach((l) => l())
  el.play().catch(() => settle(el))
}

export function stopSpeech(): void {
  const el = audio
  if (!el) return
  settle(el)
  el.pause()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useSpeechPlaying(key: string): boolean {
  return useSyncExternalStore(subscribe, () => playingKey === key)
}

/** Seconds played of `key`'s audio, 0 when it isn't the one playing. */
export function useSpeechTime(key: string): number {
  return useSyncExternalStore(subscribe, () => (audio && playingKey === key ? audio.currentTime : 0))
}

/** Duration of `key`'s audio while it plays, 0 until known: speech still being
 *  synthesized streams in as Infinity and gets its length when complete. */
export function useSpeechDuration(key: string): number {
  return useSyncExternalStore(subscribe, () =>
    audio && playingKey === key && isFinite(audio.duration) ? audio.duration : 0,
  )
}

/** The audio URL stored on a reply (`extras.audio.url`). */
export function speechUrlOf(extras?: Record<string, unknown>): string {
  const url = (extras?.audio as { url?: unknown } | undefined)?.url
  return typeof url === 'string' ? url : ''
}

// Every bubble and every turn asks, so the answer is shared and refreshed at
// most every 30s, or as soon as the models settings are saved.
let ttsAt = 0
let tts: Promise<CapabilityState | null> | null = null

function ttsCapability(): Promise<CapabilityState | null> {
  if (tts && Date.now() - ttsAt < 30000) return tts
  ttsAt = Date.now()
  tts = apiClient
    .getModels()
    .then((data) => data?.capabilities?.tts || null)
    .catch(() => null)
  return tts
}

export function forgetTtsState(): void {
  tts = null
}

/** True when some provider can synthesize speech (picked, or auto from a configured key). */
export function isTtsReady(): Promise<boolean> {
  return ttsCapability().then((state) => !!(state && (state.current_provider || state.suggested_provider)))
}

/** True when replies may come with speech of their own. Unknown (an older backend) counts as off. */
export function isVoiceReplyOn(): Promise<boolean> {
  return ttsCapability().then((state) => !!state?.reply_mode && state.reply_mode !== 'off')
}
