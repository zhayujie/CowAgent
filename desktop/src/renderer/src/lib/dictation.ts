// Dictation: speech is handed over as text while the user is still talking.
//
// The sentence being spoken is recognised again and again from its start, each
// result replacing the one before, so a half-heard phrase is corrected once the
// rest of it is known. This works with any ASR provider; one that can stream is
// used through liveDictation.ts instead.
// Mirrors chat/voice-input.js of the web console.

const TICK_MS = 50
const FIRST_MS = 1000 // audio needed before the first result
const REFRESH_MS = 1500 // between results while speech goes on
const BREATH_MS = 400 // silence after which a result covers all that was said
const IDLE_MS = 5000 // silence recorded ahead of a sentence at most
const MIN_SPEECH_MS = 150 // less than this is a click or a cough
const MIN_LEVEL = 0.01 // RMS below this is silence on any mic
const MIN_RECORDING_MS = 350 // lets the recorder capture at least one chunk
const MIN_BLOB_BYTES = 256 // about a container header, without any audio

const PUNCT = '[\\s，。！？、；：,.!?;:…]'
export const PUNCT_HEAD = new RegExp(`^${PUNCT}+`)
const PUNCT_TAIL = new RegExp(`${PUNCT}+$`)

/** Silence that ends a sentence of this age: the longer it is, the shorter. */
function sentencePauseMs(age: number): number {
  if (age < 15000) return 2500
  if (age < 20000) return 500
  return age < 25000 ? 200 : 0
}

/**
 * Follows speech and silence from one loudness reading (RMS, 0..1) per tick.
 * Silence is judged against the loudest recent sound, so it works for quiet
 * microphones and steady background noise alike.
 */
function createSpeechMeter(startedAt: number) {
  let start = startedAt
  let lastTick = startedAt
  let lastVoice = startedAt
  let spokenMs = 0
  let speechAt = startedAt // when the sentence began, without the silence before it
  let peak = 0
  return {
    feed(level: number, now: number): void {
      peak = Math.max(level, peak * 0.995)
      // Clicks and breaths far apart don't add up to speech.
      if (spokenMs < MIN_SPEECH_MS && now - lastVoice > BREATH_MS) spokenMs = 0
      if (level >= Math.max(MIN_LEVEL, peak * 0.2)) {
        if (!spokenMs) speechAt = lastTick
        spokenMs += now - lastTick
        lastVoice = now
      }
      lastTick = now
    },
    spokenMs: () => spokenMs,
    hasSpeech: () => spokenMs >= MIN_SPEECH_MS,
    lastVoice: () => lastVoice,
    silence: (now: number) => now - lastVoice,
    age: (now: number) => now - start,
    speechAge: (now: number) => now - speechAt,
    restart(now: number): void {
      start = now
      lastVoice = now
      spokenMs = 0
    },
  }
}

/** `text` with the spaces it needs between `before` and `after`; CJK needs none. */
export function padSpokenText(before: string, text: string, after: string): string {
  const tight = /[\s\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]/
  const gap = (a: string | undefined, b: string | undefined) =>
    a && b && !tight.test(a) && !tight.test(b) ? ' ' : ''
  const lead = gap(before.slice(-1), text[0])
  // Punctuation already in the composer stays attached to the word before it.
  const trail = /^[.,!?;:)\]}'"]/.test(after) ? '' : gap(text.slice(-1), after[0])
  return lead + text + trail
}

/** What `full` says beyond `seen`, an earlier result for the start of the same speech. */
export function spokenRest(seen: string, full: string): string {
  const known = seen.replace(PUNCT_TAIL, '')
  // The wording may have changed since, so look for the last words near where
  // they were instead of relying on the length alone.
  for (let n = Math.min(6, known.length); n > 0; n--) {
    const tail = known.slice(-n)
    const expected = known.length - n
    for (let off = 0; off <= 6; off++) {
      for (const at of [expected + off, expected - off]) {
        if (at >= 0 && full.startsWith(tail, at)) return full.slice(at + n)
      }
    }
  }
  return full.slice(known.length)
}

interface SpokenItem {
  start: number
  end: number
  /** Text last written for the sentence. */
  seen: string
  /** Edited by the user. */
  frozen: boolean
  done: boolean
}

export interface SpokenChange {
  value: string
  /** Where a caret position of the old text is in the new one. */
  move: (pos: number) => number
}

export interface SpokenText {
  sync: (next: string) => void
  put: (id: number, text: string, final: boolean) => SpokenChange | null
  isFrozen: (id: number) => boolean
}

/**
 * The input's text with the place of every dictated sentence in it. Results
 * replace their own sentence only; one the user has touched is theirs and is
 * never rewritten, just followed by the words it did not have yet.
 */
export function createSpokenText(initial: string, caret: number): SpokenText {
  let value = initial
  let point = caret // where the next sentence goes
  const items = new Map<number, SpokenItem>()

  /** Take over edits made outside put(). */
  const sync = (next: string): void => {
    if (next === value) return
    const max = Math.min(value.length, next.length)
    let from = 0
    while (from < max && value[from] === next[from]) from++
    let same = 0
    while (same < max - from && value[value.length - 1 - same] === next[next.length - 1 - same]) same++
    const to = value.length - same
    const delta = next.length - value.length
    const typed = from === to
    items.forEach((it) => {
      if (typed ? from > it.start && from <= it.end : from < it.end && to > it.start) it.frozen = true
      const end = it.end >= to ? it.end + delta : Math.min(it.end, to + delta)
      it.start = it.start >= to ? it.start + delta : Math.min(it.start, from)
      it.end = Math.max(it.start, end)
    })
    point = point >= to ? point + delta : Math.min(point, to + delta)
    value = next
  }

  /** Write a sentence's text; null when there is nothing to change. */
  const put = (id: number, text: string, final: boolean): SpokenChange | null => {
    const item = items.get(id)
    if (item && (item.done || (item.frozen && !final))) return null
    let start = point
    let end = point
    if (item && !item.frozen) {
      ;({ start, end } = item)
    } else {
      // Results may come out of order: stay ahead of later sentences.
      items.forEach((it, other) => {
        if (other > id) start = end = Math.min(start, it.start)
      })
    }
    const before = value.slice(0, start)
    if (item?.frozen) {
      item.done = true
      text = spokenRest(item.seen, text)
      if (!before || PUNCT_TAIL.test(before)) text = text.replace(PUNCT_HEAD, '')
      if (!text.replace(PUNCT_HEAD, '')) return null
    }
    const after = value.slice(end)
    const piece = padSpokenText(before, text, after)
    const delta = piece.length - (end - start)
    items.forEach((it, other) => {
      if (other <= id) return
      it.start += delta
      it.end += delta
    })
    if (point >= end) point += delta
    items.set(id, { start, end: start + piece.length, seen: text, frozen: false, done: final })
    value = before + piece + after
    return { value, move: (pos) => (pos >= end ? pos + delta : Math.min(pos, start + piece.length)) }
  }

  return { sync, put, isFrozen: (id) => !!items.get(id)?.frozen }
}

export type DictationState = 'idle' | 'starting' | 'recording' | 'busy'

export interface DictationResult {
  /** Something was recorded and handed to the recogniser. */
  heard: boolean
  /** At least one sentence produced text. */
  wrote: boolean
  /** At least one sentence could not be recognised. */
  failed: boolean
}

export interface DictationHooks {
  transcribe: (audio: Blob) => Promise<string>
  /** Text of sentence `id`, replacing what was given for it before. */
  onText: (id: number, text: string, final: boolean) => void | Promise<void>
  onState: (state: DictationState) => void
  onError: (error: Error) => void
}

interface Sentence {
  id: number
  recorder: MediaRecorder
  /** What has been recorded so far. */
  audio: () => Blob
  ended: Promise<Blob>
  // The last interim request: when, up to which sound, its answer.
  asking: boolean
  askedAt: number
  askedVoice: number
  askedSpokenMs: number
  askedAll: boolean
  answer: Promise<string | null> | null
  /** Interim results are worth asking for. */
  interim: boolean
  done: boolean
}

function pickMimeType(): string {
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']
  return candidates.find((m) => window.MediaRecorder.isTypeSupported?.(m)) || ''
}

/** One dictation, from an open microphone stream until its last sentence is recognised. */
export class Dictation {
  private readonly mimeType = pickMimeType()
  private readonly startedAt = Date.now()
  private readonly meter = createSpeechMeter(this.startedAt)
  private audioCtx: AudioContext | null = null
  private timer: ReturnType<typeof setInterval> | null = null
  private readonly finals: Promise<void>[] = []
  private wrote = false
  private failed = false
  private settling = 0 // sentences whose final text is on its way
  private nextId = 1
  private sentence: Sentence
  private finishing: Promise<DictationResult> | null = null

  /** Throws when the stream can't be recorded; the caller still owns it then. */
  constructor(
    private readonly stream: MediaStream,
    private readonly hooks: DictationHooks
  ) {
    this.sentence = this.record()
    this.watchLevel()
    hooks.onState('recording')
  }

  get currentId(): number {
    return this.sentence.id
  }

  /** Stop recording; resolves once everything said has been written. */
  finish(): Promise<DictationResult> {
    if (!this.finishing) this.finishing = this.runFinish()
    return this.finishing
  }

  /** End the current sentence here; what is said next starts a new one. */
  split(): void {
    if (!this.finishing && this.meter.hasSpeech()) this.nextSentence(true)
  }

  private async runFinish(): Promise<DictationResult> {
    const wait = MIN_RECORDING_MS - (Date.now() - this.startedAt)
    if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait))
    this.stopWatching()
    const sentence = this.sentence
    const covered = this.isCovered(sentence)
    // A silent tail is dropped, but a recording never heard as speech still
    // goes out whole.
    const wanted = this.meter.hasSpeech() || !this.finals.length
    // With all the text already written there is nothing to wait for.
    const waiting = this.settling > 0 || (wanted && !(covered && !sentence.asking))
    if (sentence.recorder.state !== 'inactive') sentence.recorder.stop()
    if (waiting) this.hooks.onState('busy')
    const blob = await sentence.ended
    this.release()
    if (blob.size >= MIN_BLOB_BYTES && wanted) {
      this.finals.push(this.settle(sentence, covered))
    }
    await Promise.all(this.finals)
    this.hooks.onState('idle')
    return { heard: this.finals.length > 0, wrote: this.wrote, failed: this.failed }
  }

  private record(): Sentence {
    const chunks: Blob[] = []
    const recorder = this.mimeType
      ? new MediaRecorder(this.stream, { mimeType: this.mimeType })
      : new MediaRecorder(this.stream)
    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) chunks.push(ev.data)
    }
    const audio = () => new Blob(chunks, { type: recorder.mimeType || 'audio/webm' })
    const ended = new Promise<Blob>((resolve) => {
      recorder.onstop = () => resolve(audio())
    })
    // Chunks every 250ms: what is recorded so far can be recognised without
    // stopping, and very short taps aren't lost.
    recorder.start(250)
    return {
      id: this.nextId++,
      recorder,
      audio,
      ended,
      asking: false,
      askedAt: 0,
      askedVoice: 0,
      askedSpokenMs: 0,
      askedAll: false,
      answer: null,
      interim: true,
      done: false,
    }
  }

  private nextSentence(keep: boolean): void {
    const previous = this.sentence
    // Nobody is waiting here, so even a short sound is checked for a word.
    const covered = this.isCovered(previous) && previous.askedVoice === this.meter.lastVoice()
    // The next recorder runs before this one stops, so no sound is lost.
    this.sentence = this.record()
    this.meter.restart(Date.now())
    if (keep) this.finals.push(this.settle(previous, covered))
    if (previous.recorder.state !== 'inactive') previous.recorder.stop()
  }

  private tick(level: number): void {
    const now = Date.now()
    const { meter, sentence } = this
    meter.feed(level, now)
    const age = meter.age(now)
    if (!meter.hasSpeech()) {
      // Until something was heard the meter may be what fails, so silence is
      // only dropped once it has proven to work.
      if (this.finals.length && age >= IDLE_MS) this.nextSentence(false)
    } else if (meter.silence(now) >= sentencePauseMs(meter.speechAge(now))) {
      this.nextSentence(true)
    } else if (
      sentence.interim &&
      !sentence.asking &&
      meter.speechAge(now) >= FIRST_MS &&
      !this.isCovered(sentence) &&
      (meter.silence(now) >= BREATH_MS || now - sentence.askedAt >= REFRESH_MS)
    ) {
      this.ask(sentence, now)
    }
  }

  /**
   * The last interim request already has everything said in this sentence. A
   * sound too short for speech, like the click that stops the recording, is
   * not worth another one.
   */
  private isCovered(sentence: Sentence): boolean {
    return sentence.askedAll && sentence.interim
      && this.meter.spokenMs() - sentence.askedSpokenMs < MIN_SPEECH_MS
  }

  private ask(sentence: Sentence, now: number): void {
    const blob = sentence.audio()
    if (blob.size < MIN_BLOB_BYTES) return
    sentence.asking = true
    sentence.askedAt = now
    sentence.askedVoice = this.meter.lastVoice()
    sentence.askedSpokenMs = this.meter.spokenMs()
    sentence.askedAll = this.meter.silence(now) >= BREATH_MS
    sentence.answer = this.hooks.transcribe(blob).then(
      (text) => {
        sentence.asking = false
        // The closing punctuation of an unfinished sentence is a guess.
        const shown = text.replace(/[。！？.!?]+$/, '')
        if (shown && !sentence.done) void this.hooks.onText(sentence.id, shown, false)
        return text
      },
      () => {
        // Left to the final request to try again and report.
        sentence.asking = false
        sentence.interim = false
        return null
      }
    )
  }

  private async settle(sentence: Sentence, covered: boolean): Promise<void> {
    this.settling++
    try {
      let text = covered ? await sentence.answer : null
      if (text === null) text = await this.hooks.transcribe(await sentence.ended)
      sentence.done = true
      if (!text) return
      this.wrote = true
      await this.hooks.onText(sentence.id, text, true)
    } catch (error) {
      sentence.done = true
      this.failed = true
      this.hooks.onError(error as Error)
    } finally {
      this.settling--
    }
  }

  // Without a level meter the recording is recognised in one go when it stops.
  private watchLevel(): void {
    try {
      this.audioCtx = new AudioContext()
      const analyser = this.audioCtx.createAnalyser()
      analyser.fftSize = 2048
      this.audioCtx.createMediaStreamSource(this.stream).connect(analyser)
      const samples = new Float32Array(analyser.fftSize)
      this.timer = setInterval(() => {
        analyser.getFloatTimeDomainData(samples)
        let sum = 0
        for (const v of samples) sum += v * v
        try {
          this.tick(Math.sqrt(sum / samples.length))
        } catch (e) {
          console.warn('[mic] tick failed', e)
        }
      }, TICK_MS)
    } catch (e) {
      console.warn('[mic] level meter unavailable', e)
    }
  }

  private stopWatching(): void {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
  }

  private release(): void {
    this.stopWatching()
    this.audioCtx?.close().catch(() => {})
    this.audioCtx = null
    this.stream.getTracks().forEach((track) => track.stop())
  }
}
