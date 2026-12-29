// Dictation with an ASR provider that streams: the microphone goes to the server
// piece by piece and every answer brings the text so far. Used like Dictation.
// Mirrors chat/voice-live.js of the web console.
import { PUNCT_HEAD, spokenRest, type DictationHooks, type DictationResult } from './dictation'

const RATE = 16000
const KNOWN_MS = 300 // by now the server has usually said whether it can stream
const POST_MS = 8000 // one piece of audio
const END_MS = 60000 // the end may have to recognise a file
const RETRIES = 3
const BUSY_MS = 500 // the last words usually come sooner than this
const MIC_MS = 2000 // a microphone that takes longer is not waited for
const MIN_BYTES = 0.3 * RATE * 2

export interface LiveAnswer {
  status: string
  message?: string
  id?: string
  live?: boolean
  sentences?: { text: string; final: boolean }[]
  /** Bytes of the recording whose text is final. */
  settled?: number
}

/** Posts to /api/voice/live + `path`. */
export type LivePost = (path: string, body: Record<string, unknown>, timeoutMs: number) => Promise<LiveAnswer>

// Mono 16 kHz PCM in pieces of 100 ms. The context usually runs at that rate
// already; where the browser refuses, samples are averaged down here.
const WORKLET = `registerProcessor('live-pcm', class extends AudioWorkletProcessor {
  constructor() {
    super()
    this.step = sampleRate / ${RATE}
    this.due = this.step; this.sum = 0; this.count = 0
    this.out = new Int16Array(${RATE / 10}); this.size = 0
    this.port.onmessage = () => { this.post(); this.port.postMessage(null); }
  }
  post() {
    const piece = this.out.slice(0, this.size)
    this.size = 0
    if (piece.length) this.port.postMessage(piece.buffer, [piece.buffer])
  }
  process([input]) {
    for (const sample of input[0] || []) {
      this.sum += sample; this.count++
      if (--this.due > 0) continue
      const v = Math.max(-1, Math.min(1, this.sum / this.count))
      this.out[this.size++] = v * 32767
      this.due += this.step; this.sum = 0; this.count = 0
      if (this.size === this.out.length) this.post()
    }
    return true
  }
});`

/** Id of a new session, or null when the speech provider or the server can't stream. */
export async function openLiveSession(post: LivePost): Promise<string | null> {
  if (!window.AudioWorkletNode) return null
  try {
    const answer = await post('', {}, POST_MS)
    return (answer.status === 'success' && answer.live && answer.id) || null
  } catch {
    return null
  }
}

/** Give up a session that is not going to be used. */
export async function dropLiveSession(opening: Promise<string | null>, post: LivePost): Promise<void> {
  const id = await opening
  if (id) post(`/${id}`, { cancel: true }, POST_MS).catch(() => {})
}

function joinPcm(pieces: Uint8Array[]): Uint8Array<ArrayBuffer> {
  const all = new Uint8Array(pieces.reduce((n, p) => n + p.length, 0))
  let at = 0
  for (const p of pieces) {
    all.set(p, at)
    at += p.length
  }
  return all
}

function pcmToBase64(pcm: Uint8Array): string {
  let binary = ''
  for (let i = 0; i < pcm.length; i += 8192) binary += String.fromCharCode(...pcm.subarray(i, i + 8192))
  return btoa(binary)
}

function pcmToWav(pcm: Uint8Array<ArrayBuffer>): Blob {
  const head = new DataView(new ArrayBuffer(44))
  const tag = (at: number, text: string) => [...text].forEach((c, i) => head.setUint8(at + i, c.charCodeAt(0)))
  tag(0, 'RIFF')
  head.setUint32(4, 36 + pcm.length, true)
  tag(8, 'WAVEfmt ')
  head.setUint32(16, 16, true)
  head.setUint16(20, 1, true)
  head.setUint16(22, 1, true)
  head.setUint32(24, RATE, true)
  head.setUint32(28, RATE * 2, true)
  head.setUint16(32, 2, true)
  head.setUint16(34, 16, true)
  tag(36, 'data')
  head.setUint32(40, pcm.length, true)
  return new Blob([head.buffer, pcm], { type: 'audio/wav' })
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

export class LiveDictation {
  private id: string | null = null
  private audioCtx: AudioContext | null = null
  private node: AudioWorkletNode | null = null
  private flushed: () => void = () => {}
  private pieces: Uint8Array[] = [] // audio the server has not settled yet
  private settled = 0 // where `pieces` starts in the recording, in bytes
  private recorded = 0
  private since = 0
  private micMs = 0 // how long the microphone took to open, for the server's log
  private sent = 0
  private ended = false
  private wake: () => void = () => {}
  private sending: Promise<void> | null = null
  private finals = 0 // sentences finished so far
  private splits = 0
  private latest = '' // text of the sentence being spoken
  private cut: { index: number; seen: string } | null = null // a sentence the user took over
  private shown = ''
  private readonly writes: (void | Promise<void>)[] = []
  private wrote = false
  private failed = false
  private finishing: Promise<DictationResult> | null = null

  /**
   * Records right away, even if the session from openLiveSession() is still on
   * its way, and resolves once sound comes in: a microphone can take a while
   * to open, and what is said before that is lost. `since` is when the user
   * asked for it. Null when there is none, or the audio can't be captured this way;
   * the stream is free for another recorder then.
   */
  static async open(
    stream: MediaStream,
    opening: Promise<string | null>,
    post: LivePost,
    hooks: DictationHooks,
    since = performance.now()
  ): Promise<LiveDictation | null> {
    if (!window.AudioWorkletNode) return null
    const run = new LiveDictation(stream, opening, post, hooks)
    run.since = since
    const heard = new Promise<void>((resolve) => {
      run.wake = resolve
    })
    try {
      await run.capture()
    } catch (e) {
      console.warn('[mic] live capture unavailable', e)
      run.closeAudio()
      void dropLiveSession(opening, post)
      return null
    }
    if (!(await Promise.race([opening, sleep(KNOWN_MS).then(() => true)]))) {
      run.closeAudio()
      return null
    }
    await Promise.race([heard, sleep(MIC_MS)])
    hooks.onState('recording')
    run.sending = run.send()
    return run
  }

  private constructor(
    private readonly stream: MediaStream,
    private readonly opening: Promise<string | null>,
    private readonly post: LivePost,
    private readonly hooks: DictationHooks
  ) {}

  get currentId(): number {
    return this.finals + this.splits
  }

  /** The user edited the sentence being spoken: what it still gets goes into a new one. */
  split(): void {
    this.cut = { index: this.finals, seen: this.latest }
    this.splits++
    this.shown = ''
  }

  /** Stop recording; resolves once everything said has been written. */
  finish(): Promise<DictationResult> {
    if (!this.finishing) this.finishing = this.runFinish()
    return this.finishing
  }

  private async runFinish(): Promise<DictationResult> {
    this.hooks.onState('idle')
    const busy = setTimeout(() => this.hooks.onState('busy'), BUSY_MS)
    await this.flush()
    this.closeAudio()
    this.stream.getTracks().forEach((track) => track.stop())
    this.ended = true
    this.wake()
    await this.sending
    await Promise.all(this.writes)
    clearTimeout(busy)
    this.hooks.onState('idle')
    return { heard: this.recorded >= MIN_BYTES, wrote: this.wrote, failed: this.failed }
  }

  private async capture(): Promise<void> {
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }))
    try {
      const ctx = (this.audioCtx = new AudioContext({ sampleRate: RATE }))
      const source = ctx.createMediaStreamSource(this.stream)
      await ctx.audioWorklet.addModule(url)
      const node = (this.node = new AudioWorkletNode(ctx, 'live-pcm', {
        numberOfOutputs: 0,
        channelCount: 1,
        channelCountMode: 'explicit',
      }))
      node.port.onmessage = (ev: MessageEvent<ArrayBuffer | null>) => {
        if (ev.data) this.add(new Uint8Array(ev.data))
        else this.flushed()
      }
      source.connect(node)
      await Promise.race([ctx.resume(), sleep(1000)])
      if (ctx.state !== 'running') throw new Error('audio is suspended')
    } finally {
      URL.revokeObjectURL(url)
    }
  }

  private add(piece: Uint8Array): void {
    if (!this.recorded) this.micMs = Math.max(1, Math.round(performance.now() - this.since - piece.length / 32))
    this.pieces.push(piece)
    this.recorded += piece.length
    this.wake()
  }

  /** Have the worklet hand over the piece it has begun. */
  private flush(): Promise<void> {
    return new Promise((resolve) => {
      this.flushed = resolve
      setTimeout(resolve, 100)
      this.node?.port.postMessage(null)
    })
  }

  private closeAudio(): void {
    this.audioCtx?.close().catch(() => {})
    this.audioCtx = null
  }

  /** The audio from byte `from` of the recording on, which is where a piece begins. */
  private audioFrom(from: number): Uint8Array<ArrayBuffer> {
    let at = this.settled
    return joinPcm(this.pieces.filter((p) => (at += p.length) > from))
  }

  private async send(): Promise<void> {
    try {
      this.id = await this.opening
      if (!this.id) throw new Error('no session')
      for (;;) {
        if (this.sent === this.recorded && !this.ended) {
          await new Promise<void>((resolve) => {
            this.wake = resolve
          })
        }
        const end = this.ended
        const audio = this.audioFrom(this.sent)
        const body = { offset: this.sent, audio: pcmToBase64(audio), end, mic_ms: end ? this.micMs : undefined }
        const answer = await this.deliver(body, end)
        this.sent += audio.length
        this.show(answer.sentences ?? [])
        this.settle(answer.settled ?? 0)
        if (end) return
      }
    } catch (e) {
      console.warn('[mic] live transcription lost', e)
    }
    await this.recogniseRest()
  }

  private async deliver(body: Record<string, unknown>, end: boolean): Promise<LiveAnswer> {
    for (let attempt = 1; ; attempt++) {
      let answer: LiveAnswer
      try {
        answer = await this.post(`/${this.id}`, body, end ? END_MS : POST_MS)
      } catch (e) {
        if (attempt > RETRIES) throw e
        await sleep(300 * attempt)
        continue
      }
      if (answer.status !== 'success') throw new Error(answer.message)
      return answer
    }
  }

  /** Forget audio whose text is final. */
  private settle(upTo: number): void {
    while (this.pieces.length && this.settled + this.pieces[0].length <= Math.min(upTo, this.sent)) {
      this.settled += this.pieces.shift()!.length
    }
  }

  private show(sentences: { text: string; final: boolean }[]): void {
    for (let i = this.finals; i < sentences.length; i++) this.write(sentences[i].text, sentences[i].final)
    if (sentences.length === this.finals && this.shown) {
      // It turned out to be a mere "um", or no speech at all.
      this.shown = ''
      void this.hooks.onText(this.currentId, '', false)
    }
  }

  private write(full: string, final: boolean): void {
    let text = full
    if (this.cut?.index === this.finals) text = spokenRest(this.cut.seen, full).replace(PUNCT_HEAD, '')
    // The closing punctuation of an unfinished sentence is a guess.
    if (!final) text = text.replace(/[。！？.!?]+$/, '')
    this.latest = full
    if (text && (final || text !== this.shown)) {
      this.shown = text
      const written = this.hooks.onText(this.currentId, text, final)
      if (final) {
        this.wrote = true
        this.writes.push(written)
      }
    }
    if (!final) return
    this.finals++
    this.latest = ''
    this.shown = ''
  }

  /** Without the session, what has no final text yet is recognised as a file. */
  private async recogniseRest(): Promise<void> {
    while (!this.ended) {
      await new Promise<void>((resolve) => {
        this.wake = resolve
      })
    }
    const audio = this.audioFrom(this.settled)
    if (audio.length < MIN_BYTES) return
    try {
      const text = await this.hooks.transcribe(pcmToWav(audio))
      if (text) this.write(text, true)
    } catch (e) {
      this.failed = true
      this.hooks.onError(e as Error)
    }
  }
}
