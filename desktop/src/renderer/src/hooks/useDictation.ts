// Voice input for a composer: what is said is written into its textarea while
// the user talks, to be edited or sent. Shared by the chat and the task page.
import React, { useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { t } from '../i18n'
import apiClient from '../api/client'
import { Dictation, createSpokenText, type DictationHooks, type DictationState, type SpokenText } from '../lib/dictation'
import { LiveDictation, dropLiveSession, openLiveSession, type LivePost } from '../lib/liveDictation'

// Voice input needs MediaRecorder + getUserMedia; hide the mic when absent.
export const micSupported =
  typeof navigator !== 'undefined' &&
  !!navigator.mediaDevices?.getUserMedia &&
  typeof window.MediaRecorder !== 'undefined'

// Dispatched on window to start or stop voice input from outside the input.
export const VOICE_TOGGLE_EVENT = 'cow:toggle-voice'

/** A dictation, from the click that starts it until its last sentence is written. */
interface DictationSession {
  key: string
  text: SpokenText
  run: Dictation | LiveDictation | null
  stopped: boolean
  sendAfter: boolean
}

export interface DictationHost {
  textareaRef: React.RefObject<HTMLTextAreaElement>
  /** What the composer is writing for; it may change during a dictation. */
  key: () => string
  /** An IME composition is going on. */
  isComposing: () => boolean
  setText: (text: string) => void
  send: () => void
  /** Dictated text was written into the composer. */
  onWrite?: () => void
  /** The composer has moved on from `key`, whose text is `rewrite(text)` now. */
  writeElsewhere?: (key: string, rewrite: (text: string) => string) => void
}

const post: LivePost = (path, body, timeoutMs) => apiClient.voiceLive(path, body, timeoutMs)

const transcribe = async (audio: Blob) => {
  const res = await apiClient.voiceAsr(audio)
  if (res.status !== 'success') throw new Error(res.message || t('mic_error'))
  return (res.text || '').trim()
}

export function useDictation(host: DictationHost) {
  const [state, setState] = useState<DictationState>('idle')
  const [error, setError] = useState('')
  const errorTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const sessionRef = useRef<DictationSession | null>(null)
  // A dictation outlives the render that started it.
  const hostRef = useRef(host)
  hostRef.current = host

  const flashError = (msg: string) => {
    setError(msg)
    if (errorTimerRef.current) clearTimeout(errorTimerRef.current)
    errorTimerRef.current = setTimeout(() => setError(''), 2500)
  }

  const onScreen = (session: DictationSession) =>
    hostRef.current.key() === session.key ? hostRef.current.textareaRef.current : null

  // Write a result for one sentence, over the one before it.
  const write = async (session: DictationSession, id: number, spoken: string, final: boolean) => {
    // Changing the text in the middle of an IME composition breaks it. An
    // interim result can be skipped, a final one has to wait.
    while (hostRef.current.isComposing()) {
      if (!final) return
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    const el = onScreen(session)
    if (!el) {
      hostRef.current.writeElsewhere?.(session.key, (text) => {
        session.text.sync(text)
        return session.text.put(id, spoken, final)?.value ?? text
      })
      return
    }
    session.text.sync(el.value)
    const change = session.text.put(id, spoken, final)
    if (!change) return
    const start = change.move(el.selectionStart)
    const end = change.move(el.selectionEnd)
    hostRef.current.onWrite?.()
    // Flushed so the caret can be put back.
    flushSync(() => hostRef.current.setText(change.value))
    el.setSelectionRange(start, end)
    if (start === el.value.length) el.scrollTop = el.scrollHeight
  }

  const start = async () => {
    const el = hostRef.current.textareaRef.current
    const session: DictationSession = {
      key: hostRef.current.key(),
      text: createSpokenText(el?.value ?? '', el?.selectionEnd ?? 0),
      run: null,
      stopped: false,
      sendAfter: false,
    }
    sessionRef.current = session
    const since = performance.now()
    setState('starting')
    const opening = openLiveSession(post)
    let stream: MediaStream
    try {
      const granted = await window.electronAPI?.requestMicAccess?.()
      if (granted === false) {
        sessionRef.current = null
        setState('idle')
        void dropLiveSession(opening, post)
        flashError(t('mic_permission_denied'))
        return
      }
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (e) {
      // Surface the concrete failure name so a denied/missing-device/insecure
      // context can be told apart instead of always blaming permissions.
      sessionRef.current = null
      setState('idle')
      void dropLiveSession(opening, post)
      flashError(`${t('mic_permission_denied')} (${(e as Error).name || 'Error'})`)
      return
    }
    // Sent, or left the composer, while the permission prompt was open.
    if (session.stopped) {
      stream.getTracks().forEach((track) => track.stop())
      sessionRef.current = null
      setState('idle')
      void dropLiveSession(opening, post)
      if (session.sendAfter && onScreen(session)) hostRef.current.send()
      return
    }
    try {
      const hooks: DictationHooks = {
        transcribe,
        onText: (id, spoken, final) => write(session, id, spoken, final),
        onState: setState,
        onError: (e) => flashError(e.message || t('mic_error')),
      }
      session.run = (await LiveDictation.open(stream, opening, post, hooks, since)) || new Dictation(stream, hooks)
      // Stopped while the microphone was being connected.
      if (session.stopped) void finish(session)
    } catch (e) {
      stream.getTracks().forEach((track) => track.stop())
      sessionRef.current = null
      setState('idle')
      flashError(`${t('mic_error')}: ${(e as Error).message}`)
    }
  }

  const stop = async () => {
    const session = sessionRef.current
    if (!session || session.stopped) return
    session.stopped = true
    if (session.run) await finish(session)
  }

  const finish = async (session: DictationSession) => {
    if (!session.run) return
    const { heard, wrote, failed } = await session.run.finish()
    sessionRef.current = null
    if (!heard) flashError(t('mic_too_short'))
    else if (!wrote && !failed) flashError(t('mic_no_speech'))
    // Switched away or unmounted meanwhile.
    const el = onScreen(session)
    if (!el) return
    if (session.sendAfter && !failed) hostRef.current.send()
    // Leave the focus alone if the user has moved on to another field.
    else if (!document.activeElement?.matches('input, textarea, [contenteditable="true"]')) el.focus()
  }

  const toggle = () => {
    if (sessionRef.current) void stop()
    else void start()
  }
  const toggleRef = useRef(toggle)
  toggleRef.current = toggle

  // A mouse opens the microphone as the button goes down, not up: every bit
  // counts for the first word. The click that follows is part of that press.
  const pressedRef = useRef(false)
  const onPointerDown = (e: React.PointerEvent) => {
    pressedRef.current = e.pointerType === 'mouse' && e.button === 0 && !sessionRef.current
    if (pressedRef.current) toggle()
  }
  const onClick = () => {
    if (!pressedRef.current) toggle()
    pressedRef.current = false
  }

  // The app menu's Voice Input shortcut.
  useEffect(() => {
    if (!micSupported) return
    const onToggle = () => toggleRef.current()
    window.addEventListener(VOICE_TOGGLE_EVENT, onToggle)
    return () => window.removeEventListener(VOICE_TOGGLE_EVENT, onToggle)
  }, [])

  // Release the mic and timers with the composer; what was said last is still
  // written, through writeElsewhere.
  useEffect(() => {
    return () => {
      void stop()
      if (errorTimerRef.current) clearTimeout(errorTimerRef.current)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return {
    state,
    error,
    flashError,
    stop,
    onPointerDown,
    onClick,
    /** Call when the user changes the text. */
    onEdit: (value: string) => {
      const session = sessionRef.current
      if (!session?.run || session.key !== hostRef.current.key()) return
      session.text.sync(value)
      // The user took over the sentence being spoken: go on in a new one.
      if (session.text.isFrozen(session.run.currentId)) session.run.split()
    },
    /** True when sending has to wait for words still being recognised; it is sent after them. */
    deferSend: () => {
      const session = sessionRef.current
      if (!session || session.key !== hostRef.current.key()) return false
      session.sendAfter = true
      void stop()
      return true
    },
  }
}

export type DictationControl = ReturnType<typeof useDictation>
