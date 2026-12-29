/* Voice input with an ASR provider that streams: the microphone goes to the
   server piece by piece and every answer brings the text so far.
   Classic script sharing the global scope; see channel/web/README.md before
   changing the load order. The desktop client's lib/liveDictation.ts mirrors it.

   LiveDictation is used like VoiceDictation (voice-input.js) by the mic button. */

const LIVE_RATE = 16000;
const LIVE_KNOWN_MS = 300;       // by now the server has usually said whether it can stream
const LIVE_POST_MS = 8000;       // one piece of audio
const LIVE_END_MS = 60000;       // the end may have to recognise a file
const LIVE_RETRIES = 3;
const LIVE_BUSY_MS = 500;        // the last words usually come sooner than this
const LIVE_MIC_MS = 2000;        // a microphone that takes longer is not waited for
const LIVE_MIN_BYTES = 0.3 * LIVE_RATE * 2;

// Mono 16 kHz PCM in pieces of 100 ms. The context usually runs at that rate
// already; where the browser refuses, samples are averaged down here.
const LIVE_WORKLET = `registerProcessor('live-pcm', class extends AudioWorkletProcessor {
    constructor() {
        super();
        this.step = sampleRate / ${LIVE_RATE};
        this.due = this.step; this.sum = 0; this.count = 0;
        this.out = new Int16Array(${LIVE_RATE / 10}); this.size = 0;
        this.port.onmessage = () => { this.post(); this.port.postMessage(null); };
    }
    post() {
        const piece = this.out.slice(0, this.size);
        this.size = 0;
        if (piece.length) this.port.postMessage(piece.buffer, [piece.buffer]);
    }
    process([input]) {
        for (const sample of input[0] || []) {
            this.sum += sample; this.count++;
            if (--this.due > 0) continue;
            const v = Math.max(-1, Math.min(1, this.sum / this.count));
            this.out[this.size++] = v * 32767;
            this.due += this.step; this.sum = 0; this.count = 0;
            if (this.size === this.out.length) this.post();
        }
        return true;
    }
});`;

/** Id of a new session, or null when the speech provider or the server can't stream. */
async function openLiveSession(post) {
    if (!window.AudioWorkletNode) return null;
    try {
        const answer = await post('', {}, LIVE_POST_MS);
        return answer.status === 'success' && answer.live ? answer.id : null;
    } catch (e) {
        return null;
    }
}

/** Give up a session that is not going to be used. */
async function dropLiveSession(opening, post) {
    const id = await opening;
    if (id) post(`/${id}`, { cancel: true }, LIVE_POST_MS).catch(() => {});
}

function joinPcm(pieces) {
    const all = new Uint8Array(pieces.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of pieces) { all.set(p, at); at += p.length; }
    return all;
}

function pcmToBase64(pcm) {
    let binary = '';
    for (let i = 0; i < pcm.length; i += 8192) binary += String.fromCharCode(...pcm.subarray(i, i + 8192));
    return btoa(binary);
}

function pcmToWav(pcm) {
    const head = new DataView(new ArrayBuffer(44));
    const tag = (at, text) => [...text].forEach((c, i) => head.setUint8(at + i, c.charCodeAt(0)));
    tag(0, 'RIFF'); head.setUint32(4, 36 + pcm.length, true); tag(8, 'WAVEfmt ');
    head.setUint32(16, 16, true); head.setUint16(20, 1, true); head.setUint16(22, 1, true);
    head.setUint32(24, LIVE_RATE, true); head.setUint32(28, LIVE_RATE * 2, true);
    head.setUint16(32, 2, true); head.setUint16(34, 16, true);
    tag(36, 'data'); head.setUint32(40, pcm.length, true);
    return new Blob([head.buffer, pcm], { type: 'audio/wav' });
}

class LiveDictation {
    /**
     * Records right away, even if the session from openLiveSession() is still on
     * its way, and resolves once sound comes in: a microphone can take a while
     * to open, and what is said before that is lost. `since` is when the user
     * asked for it. Null when there is none, or the audio can't be captured this way;
     * the stream is free for another recorder then.
     */
    static async open(stream, opening, post, hooks, since = performance.now()) {
        if (!window.AudioWorkletNode) return null;
        const run = new LiveDictation(stream, opening, post, hooks);
        run.since = since;
        const heard = new Promise(resolve => { run.wake = resolve; });
        try {
            await run.capture();
        } catch (e) {
            console.warn('[mic] live capture unavailable', e);
            run.closeAudio();
            dropLiveSession(opening, post);
            return null;
        }
        const late = new Promise(resolve => setTimeout(resolve, LIVE_KNOWN_MS, true));
        if (!await Promise.race([opening, late])) {
            run.closeAudio();
            return null;
        }
        await Promise.race([heard, new Promise(resolve => setTimeout(resolve, LIVE_MIC_MS))]);
        hooks.onState('recording');
        run.sending = run.send();
        return run;
    }

    constructor(stream, opening, post, hooks) {
        this.stream = stream;
        this.opening = opening;
        this.post = post;
        this.hooks = hooks;
        this.pieces = [];      // audio the server has not settled yet
        this.settled = 0;      // where `pieces` starts in the recording, in bytes
        this.recorded = 0;
        this.sent = 0;
        this.ended = false;
        this.wake = () => {};
        this.finals = 0;       // sentences finished so far
        this.splits = 0;
        this.latest = '';      // text of the sentence being spoken
        this.cut = null;       // { index, seen } of a sentence the user took over
        this.shown = '';
        this.writes = [];
        this.wrote = false;
        this.failed = false;
    }

    get currentId() { return this.finals + this.splits; }

    /** The user edited the sentence being spoken: what it still gets goes into a new one. */
    split() {
        this.cut = { index: this.finals, seen: this.latest };
        this.splits++;
        this.shown = '';
    }

    /** Stop recording; resolves once everything said has been written. */
    finish() {
        if (!this.finishing) this.finishing = this.runFinish();
        return this.finishing;
    }

    async runFinish() {
        this.hooks.onState('idle');
        const busy = setTimeout(() => this.hooks.onState('busy'), LIVE_BUSY_MS);
        await this.flush();
        this.closeAudio();
        this.stream.getTracks().forEach(track => track.stop());
        this.ended = true;
        this.wake();
        await this.sending;
        await Promise.all(this.writes);
        clearTimeout(busy);
        this.hooks.onState('idle');
        return { heard: this.recorded >= LIVE_MIN_BYTES, wrote: this.wrote, failed: this.failed };
    }

    async capture() {
        const Context = window.AudioContext || window.webkitAudioContext;
        const url = URL.createObjectURL(new Blob([LIVE_WORKLET], { type: 'text/javascript' }));
        const connect = async (options) => {
            this.audioCtx = new Context(options);
            const source = this.audioCtx.createMediaStreamSource(this.stream);
            await this.audioCtx.audioWorklet.addModule(url);
            this.node = new window.AudioWorkletNode(this.audioCtx, 'live-pcm', {
                numberOfOutputs: 0, channelCount: 1, channelCountMode: 'explicit',
            });
            this.node.port.onmessage = (ev) => {
                if (ev.data) this.add(new Uint8Array(ev.data));
                else this.flushed?.();
            };
            source.connect(this.node);
            await Promise.race([this.audioCtx.resume(), new Promise(resolve => setTimeout(resolve, 1000))]);
            if (this.audioCtx.state !== 'running') throw new Error('audio is suspended');
        };
        try {
            await connect({ sampleRate: LIVE_RATE }).catch(() => {
                // Firefox only connects a microphone to a context of the same rate.
                this.closeAudio();
                return connect();
            });
        } finally {
            URL.revokeObjectURL(url);
        }
    }

    add(piece) {
        if (!this.recorded) this.micMs = Math.max(1, Math.round(performance.now() - this.since - piece.length / 32));
        this.pieces.push(piece);
        this.recorded += piece.length;
        this.wake();
    }

    /** Have the worklet hand over the piece it has begun. */
    flush() {
        return new Promise((resolve) => {
            this.flushed = resolve;
            setTimeout(resolve, 100);
            this.node.port.postMessage(null);
        });
    }

    closeAudio() {
        if (this.audioCtx) this.audioCtx.close().catch(() => {});
        this.audioCtx = null;
    }

    /** The audio from byte `from` of the recording on, which is where a piece begins. */
    audioFrom(from) {
        let at = this.settled;
        return joinPcm(this.pieces.filter(p => (at += p.length) > from));
    }

    async send() {
        try {
            this.id = await this.opening;
            if (!this.id) throw new Error('no session');
            for (;;) {
                if (this.sent === this.recorded && !this.ended) {
                    await new Promise(resolve => { this.wake = resolve; });
                }
                const end = this.ended;
                const audio = this.audioFrom(this.sent);
                const answer = await this.deliver({ offset: this.sent, audio: pcmToBase64(audio), end, mic_ms: end ? this.micMs : undefined });
                this.sent += audio.length;
                this.show(answer.sentences);
                this.settle(answer.settled);
                if (end) return;
            }
        } catch (e) {
            console.warn('[mic] live transcription lost', e);
        }
        await this.recogniseRest();
    }

    async deliver(body) {
        for (let attempt = 1; ; attempt++) {
            let answer;
            try {
                answer = await this.post(`/${this.id}`, body, body.end ? LIVE_END_MS : LIVE_POST_MS);
            } catch (e) {
                if (attempt > LIVE_RETRIES) throw e;
                await new Promise(resolve => setTimeout(resolve, 300 * attempt));
                continue;
            }
            if (answer.status !== 'success') throw new Error(answer.message);
            return answer;
        }
    }

    /** Forget audio whose text is final. */
    settle(upTo) {
        while (this.pieces.length && this.settled + this.pieces[0].length <= Math.min(upTo, this.sent)) {
            this.settled += this.pieces.shift().length;
        }
    }

    show(sentences) {
        for (let i = this.finals; i < sentences.length; i++) this.write(sentences[i].text, sentences[i].final);
        if (sentences.length === this.finals && this.shown) {
            // It turned out to be a mere "um", or no speech at all.
            this.shown = '';
            this.hooks.onText(this.currentId, '', false);
        }
    }

    write(full, final) {
        let text = full;
        if (this.cut && this.cut.index === this.finals) {
            text = spokenRest(this.cut.seen, full).replace(VOICE_PUNCT_HEAD, '');
        }
        // The closing punctuation of an unfinished sentence is a guess.
        if (!final) text = text.replace(/[。！？.!?]+$/, '');
        this.latest = full;
        if (text && (final || text !== this.shown)) {
            this.shown = text;
            const written = this.hooks.onText(this.currentId, text, final);
            if (final) {
                this.wrote = true;
                this.writes.push(written);
            }
        }
        if (!final) return;
        this.finals++;
        this.latest = '';
        this.shown = '';
    }

    /** Without the session, what has no final text yet is recognised as a file. */
    async recogniseRest() {
        while (!this.ended) await new Promise(resolve => { this.wake = resolve; });
        const audio = this.audioFrom(this.settled);
        if (audio.length < LIVE_MIN_BYTES) return;
        try {
            const text = await this.hooks.transcribe(pcmToWav(audio));
            if (text) this.write(text, true);
        } catch (e) {
            this.failed = true;
            this.hooks.onError(e);
        }
    }
}
