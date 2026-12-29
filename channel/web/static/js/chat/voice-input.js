/* Voice input: speech is written into the composer while the user talks.
   Classic script sharing the global scope; see channel/web/README.md before
   changing the load order. The desktop client's lib/dictation.ts mirrors
   everything above createVoiceInput(), and its hooks/useDictation.ts the rest.

   The sentence being spoken is recognised again and again from its start, each
   result replacing the one before, so a half-heard phrase is corrected once the
   rest of it is known. This works with any ASR provider; one that can stream is
   used through LiveDictation (voice-live.js) instead. Nothing is sent by itself. */

const VOICE_TICK_MS = 50;
const VOICE_FIRST_MS = 1000;          // audio needed before the first result
const VOICE_REFRESH_MS = 1500;        // between results while speech goes on
const VOICE_BREATH_MS = 400;          // silence after which a result covers all that was said
const VOICE_IDLE_MS = 5000;           // silence recorded ahead of a sentence at most
const VOICE_MIN_SPEECH_MS = 150;      // less than this is a click or a cough
const VOICE_MIN_LEVEL = 0.01;         // RMS below this is silence on any mic
const VOICE_MIN_RECORDING_MS = 350;   // lets the recorder capture at least one chunk
const VOICE_MIN_BYTES = 256;          // about a container header, without any audio

const VOICE_PUNCT = '[\\s，。！？、；：,.!?;:…]';
const VOICE_PUNCT_HEAD = new RegExp(`^${VOICE_PUNCT}+`);
const VOICE_PUNCT_TAIL = new RegExp(`${VOICE_PUNCT}+$`);

/** Silence that ends a sentence of this age: the longer it is, the shorter. */
function sentencePauseMs(age) {
    if (age < 15000) return 2500;
    if (age < 20000) return 500;
    return age < 25000 ? 200 : 0;
}

/**
 * Follows speech and silence from one loudness reading (RMS, 0..1) per tick.
 * Silence is judged against the loudest recent sound, so it works for quiet
 * microphones and steady background noise alike.
 */
function createSpeechMeter(startedAt) {
    let start = startedAt;
    let lastTick = startedAt;
    let lastVoice = startedAt;
    let spokenMs = 0;
    let speechAt = startedAt; // when the sentence began, without the silence before it
    let peak = 0;
    return {
        feed(level, now) {
            peak = Math.max(level, peak * 0.995);
            // Clicks and breaths far apart don't add up to speech.
            if (spokenMs < VOICE_MIN_SPEECH_MS && now - lastVoice > VOICE_BREATH_MS) spokenMs = 0;
            if (level >= Math.max(VOICE_MIN_LEVEL, peak * 0.2)) {
                if (!spokenMs) speechAt = lastTick;
                spokenMs += now - lastTick;
                lastVoice = now;
            }
            lastTick = now;
        },
        spokenMs: () => spokenMs,
        hasSpeech: () => spokenMs >= VOICE_MIN_SPEECH_MS,
        lastVoice: () => lastVoice,
        silence: (now) => now - lastVoice,
        age: (now) => now - start,
        speechAge: (now) => now - speechAt,
        restart(now) {
            start = now;
            lastVoice = now;
            spokenMs = 0;
        },
    };
}

/** `text` with the spaces it needs between `before` and `after`; CJK needs none. */
function padSpokenText(before, text, after) {
    const tight = /[\s\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]/;
    const gap = (a, b) => (a && b && !tight.test(a) && !tight.test(b) ? ' ' : '');
    const lead = gap(before.slice(-1), text[0]);
    // Punctuation already in the composer stays attached to the word before it.
    const trail = /^[.,!?;:)\]}'"]/.test(after) ? '' : gap(text.slice(-1), after[0]);
    return lead + text + trail;
}

/** What `full` says beyond `seen`, an earlier result for the start of the same speech. */
function spokenRest(seen, full) {
    const known = seen.replace(VOICE_PUNCT_TAIL, '');
    // The wording may have changed since, so look for the last words near where
    // they were instead of relying on the length alone.
    for (let n = Math.min(6, known.length); n > 0; n--) {
        const tail = known.slice(-n);
        const expected = known.length - n;
        for (let off = 0; off <= 6; off++) {
            for (const at of [expected + off, expected - off]) {
                if (at >= 0 && full.startsWith(tail, at)) return full.slice(at + n);
            }
        }
    }
    return full.slice(known.length);
}

/**
 * The composer's text with the place of every dictated sentence in it. Results
 * replace their own sentence only; one the user has touched is theirs and is
 * never rewritten, just followed by the words it did not have yet.
 */
function createSpokenText(initial, caret) {
    let value = initial;
    let point = caret;            // where the next sentence goes
    const items = new Map();      // sentence id -> { start, end, seen, frozen, done }

    /** Take over edits made outside put(). */
    const sync = (next) => {
        if (next === value) return;
        const max = Math.min(value.length, next.length);
        let from = 0;
        while (from < max && value[from] === next[from]) from++;
        let same = 0;
        while (same < max - from && value[value.length - 1 - same] === next[next.length - 1 - same]) same++;
        const to = value.length - same;
        const delta = next.length - value.length;
        const typed = from === to;
        items.forEach((it) => {
            if (typed ? from > it.start && from <= it.end : from < it.end && to > it.start) it.frozen = true;
            const end = it.end >= to ? it.end + delta : Math.min(it.end, to + delta);
            it.start = it.start >= to ? it.start + delta : Math.min(it.start, from);
            it.end = Math.max(it.start, end);
        });
        point = point >= to ? point + delta : Math.min(point, to + delta);
        value = next;
    };

    /** Write a sentence's text; null when there is nothing to change. */
    const put = (id, text, final) => {
        const item = items.get(id);
        if (item && (item.done || (item.frozen && !final))) return null;
        let start = point;
        let end = point;
        if (item && !item.frozen) {
            ({ start, end } = item);
        } else {
            // Results may come out of order: stay ahead of later sentences.
            items.forEach((it, other) => { if (other > id) start = end = Math.min(start, it.start); });
        }
        const before = value.slice(0, start);
        if (item && item.frozen) {
            item.done = true;
            text = spokenRest(item.seen, text);
            if (!before || VOICE_PUNCT_TAIL.test(before)) text = text.replace(VOICE_PUNCT_HEAD, '');
            if (!text.replace(VOICE_PUNCT_HEAD, '')) return null;
        }
        const after = value.slice(end);
        const piece = padSpokenText(before, text, after);
        const delta = piece.length - (end - start);
        items.forEach((it, other) => {
            if (other <= id) return;
            it.start += delta;
            it.end += delta;
        });
        if (point >= end) point += delta;
        items.set(id, { start, end: start + piece.length, seen: text, frozen: false, done: final });
        value = before + piece + after;
        return { value, move: (pos) => (pos >= end ? pos + delta : Math.min(pos, start + piece.length)) };
    };

    return { sync, put, isFrozen: (id) => !!items.get(id)?.frozen };
}

/**
 * One dictation, from an open microphone stream until its last sentence is
 * recognised. Hooks: transcribe(blob) -> text, onText(id, text, final),
 * onState('recording' | 'busy' | 'idle'), onError(error).
 */
class VoiceDictation {
    /** Throws when the stream can't be recorded; the caller still owns it then. */
    constructor(stream, hooks) {
        this.stream = stream;
        this.hooks = hooks;
        this.mimeType = [
            'audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4',
        ].find(m => window.MediaRecorder.isTypeSupported?.(m)) || '';
        this.startedAt = Date.now();
        this.meter = createSpeechMeter(this.startedAt);
        this.finals = [];
        this.wrote = false;
        this.failed = false;
        this.settling = 0; // sentences whose final text is on its way
        this.nextId = 1;
        this.sentence = this.record();
        this.watchLevel();
        hooks.onState('recording');
    }

    get currentId() { return this.sentence.id; }

    /** Stop recording; resolves once everything said has been written. */
    finish() {
        if (!this.finishing) this.finishing = this.runFinish();
        return this.finishing;
    }

    /** End the current sentence here; what is said next starts a new one. */
    split() {
        if (!this.finishing && this.meter.hasSpeech()) this.nextSentence(true);
    }

    async runFinish() {
        const wait = VOICE_MIN_RECORDING_MS - (Date.now() - this.startedAt);
        if (wait > 0) await new Promise(resolve => setTimeout(resolve, wait));
        this.stopWatching();
        const sentence = this.sentence;
        const covered = this.isCovered(sentence);
        // A silent tail is dropped, but a recording never heard as speech still
        // goes out whole.
        const wanted = this.meter.hasSpeech() || !this.finals.length;
        // With all the text already written there is nothing to wait for.
        const waiting = this.settling > 0 || (wanted && !(covered && !sentence.asking));
        if (sentence.recorder.state !== 'inactive') sentence.recorder.stop();
        if (waiting) this.hooks.onState('busy');
        const blob = await sentence.ended;
        this.release();
        if (blob.size >= VOICE_MIN_BYTES && wanted) {
            this.finals.push(this.settle(sentence, covered));
        }
        await Promise.all(this.finals);
        this.hooks.onState('idle');
        return { heard: this.finals.length > 0, wrote: this.wrote, failed: this.failed };
    }

    record() {
        const chunks = [];
        const recorder = this.mimeType
            ? new window.MediaRecorder(this.stream, { mimeType: this.mimeType })
            : new window.MediaRecorder(this.stream);
        recorder.ondataavailable = (ev) => {
            if (ev.data && ev.data.size > 0) chunks.push(ev.data);
        };
        const audio = () => new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
        const ended = new Promise(resolve => { recorder.onstop = () => resolve(audio()); });
        // Chunks every 250ms: what is recorded so far can be recognised without
        // stopping, and very short taps aren't lost.
        recorder.start(250);
        return {
            id: this.nextId++, recorder, audio, ended,
            // The last interim request: when, up to which sound, its answer.
            asking: false, askedAt: 0, askedVoice: 0, askedSpokenMs: 0, askedAll: false, answer: null,
            interim: true, done: false,
        };
    }

    nextSentence(keep) {
        const previous = this.sentence;
        // Nobody is waiting here, so even a short sound is checked for a word.
        const covered = this.isCovered(previous) && previous.askedVoice === this.meter.lastVoice();
        // The next recorder runs before this one stops, so no sound is lost.
        this.sentence = this.record();
        this.meter.restart(Date.now());
        if (keep) this.finals.push(this.settle(previous, covered));
        if (previous.recorder.state !== 'inactive') previous.recorder.stop();
    }

    tick(level) {
        const now = Date.now();
        const { meter, sentence } = this;
        meter.feed(level, now);
        const age = meter.age(now);
        if (!meter.hasSpeech()) {
            // Until something was heard the meter may be what fails, so silence
            // is only dropped once it has proven to work.
            if (this.finals.length && age >= VOICE_IDLE_MS) this.nextSentence(false);
        } else if (meter.silence(now) >= sentencePauseMs(meter.speechAge(now))) {
            this.nextSentence(true);
        } else if (sentence.interim && !sentence.asking && meter.speechAge(now) >= VOICE_FIRST_MS && !this.isCovered(sentence)
            && (meter.silence(now) >= VOICE_BREATH_MS || now - sentence.askedAt >= VOICE_REFRESH_MS)) {
            this.ask(sentence, now);
        }
    }

    /**
     * The last interim request already has everything said in this sentence. A
     * sound too short for speech, like the click that stops the recording, is
     * not worth another one.
     */
    isCovered(sentence) {
        return sentence.askedAll && sentence.interim
            && this.meter.spokenMs() - sentence.askedSpokenMs < VOICE_MIN_SPEECH_MS;
    }

    ask(sentence, now) {
        const blob = sentence.audio();
        if (blob.size < VOICE_MIN_BYTES) return;
        sentence.asking = true;
        sentence.askedAt = now;
        sentence.askedVoice = this.meter.lastVoice();
        sentence.askedSpokenMs = this.meter.spokenMs();
        sentence.askedAll = this.meter.silence(now) >= VOICE_BREATH_MS;
        sentence.answer = this.hooks.transcribe(blob).then((text) => {
            sentence.asking = false;
            // The closing punctuation of an unfinished sentence is a guess.
            const shown = text.replace(/[。！？.!?]+$/, '');
            if (shown && !sentence.done) this.hooks.onText(sentence.id, shown, false);
            return text;
        }, () => {
            // Left to the final request to try again and report.
            sentence.asking = false;
            sentence.interim = false;
            return null;
        });
    }

    async settle(sentence, covered) {
        this.settling++;
        try {
            let text = covered ? await sentence.answer : null;
            if (text === null) text = await this.hooks.transcribe(await sentence.ended);
            sentence.done = true;
            if (!text) return;
            this.wrote = true;
            await this.hooks.onText(sentence.id, text, true);
        } catch (error) {
            sentence.done = true;
            this.failed = true;
            this.hooks.onError(error);
        } finally {
            this.settling--;
        }
    }

    // Without a level meter the recording is recognised in one go when it stops.
    watchLevel() {
        try {
            this.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
            const analyser = this.audioCtx.createAnalyser();
            analyser.fftSize = 2048;
            this.audioCtx.createMediaStreamSource(this.stream).connect(analyser);
            const samples = new Float32Array(analyser.fftSize);
            this.timer = setInterval(() => {
                analyser.getFloatTimeDomainData(samples);
                let sum = 0;
                for (const v of samples) sum += v * v;
                try {
                    this.tick(Math.sqrt(sum / samples.length));
                } catch (e) {
                    console.warn('[mic] tick failed', e);
                }
            }, VOICE_TICK_MS);
        } catch (e) {
            console.warn('[mic] level meter unavailable', e);
        }
    }

    stopWatching() {
        clearInterval(this.timer);
        this.timer = null;
    }

    release() {
        this.stopWatching();
        if (this.audioCtx) this.audioCtx.close().catch(() => {});
        this.audioCtx = null;
        this.stream.getTracks().forEach(track => track.stop());
    }
}

/**
 * Voice input for one composer: `micBtn` starts and stops it, `input` is the
 * textarea it writes into. The rest of the host:
 *   key()                what the composer is writing for; it may change meanwhile
 *   agentId()            the Agent being talked to
 *   isComposing()        an IME composition is going on
 *   send()               sends the composer
 *   onWrite()            optional: dictated text was written into it
 *   writeElsewhere(key, rewrite)  optional: the composer has moved on from `key`,
 *                        whose text is `rewrite(text)` now
 */
function createVoiceInput(host) {
    const inactive = { stop() {}, deferSend: () => false };
    const { micBtn, input } = host;
    if (!micBtn || !input) return inactive;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia ||
        typeof window.MediaRecorder === 'undefined') {
        micBtn.style.display = 'none';
        return inactive;
    }

    // The dictation in progress, from the click that starts it until its last
    // sentence is written.
    let session = null;

    const setState = (state) => {
        micBtn.classList.toggle('text-red-500', state === 'recording');
        micBtn.classList.toggle('animate-pulse', state === 'recording');
        const waiting = state === 'busy' || state === 'starting';
        micBtn.classList.toggle('text-primary-500', waiting);
        micBtn.classList.toggle('text-slate-400', state === 'idle');
        micBtn.querySelector('i').className = state === 'recording' ? 'fas fa-stop text-sm'
            : waiting ? 'fas fa-spinner fa-spin text-sm' : 'fas fa-microphone text-sm';
        // The custom CSS tooltip: the native title has a ~1.5s hover delay and
        // is not i18n-aware.
        micBtn.setAttribute('data-tooltip', t(`mic_${state}_title`));
        micBtn.removeAttribute('title');
    };

    let tipTimer = null;
    const flashError = (msg) => {
        console.warn('[mic]', msg);
        // A small bubble above the mic, hung off its relatively positioned wrapper.
        const wrapper = micBtn.parentElement;
        if (!wrapper) return;
        let tip = wrapper.querySelector('.mic-tip');
        if (!tip) {
            tip = document.createElement('div');
            tip.className = 'mic-tip absolute right-1 bottom-full mb-2 px-2 py-1 rounded-md '
                + 'text-xs text-white bg-slate-800/90 dark:bg-slate-700/90 shadow-md '
                + 'pointer-events-none whitespace-nowrap z-10';
            wrapper.appendChild(tip);
        }
        tip.textContent = msg;
        tip.style.opacity = '1';
        if (tipTimer) clearTimeout(tipTimer);
        tipTimer = setTimeout(() => {
            tip.style.opacity = '0';
            tip.style.transition = 'opacity 200ms';
            setTimeout(() => tip.remove(), 250);
        }, 2000);
    };

    const transcribe = async (blob, agentId) => {
        // Map mime -> extension so the server picks the right file suffix.
        const ext = {
            'audio/ogg': 'ogg', 'audio/mp4': 'm4a', 'audio/mpeg': 'mp3', 'audio/wav': 'wav',
        }[(blob.type || '').split(';')[0]] || 'webm';
        const fd = new FormData();
        fd.append('file', blob, `recording.${ext}`);
        fd.append('transient', '1');
        const query = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : '';
        const resp = await fetch(`/api/voice/asr${query}`, { method: 'POST', body: fd });
        const data = await resp.json();
        if (data.status !== 'success') throw new Error(data.message || t('mic_error'));
        return (data.text || '').trim();
    };

    const post = async (path, body, timeoutMs) => {
        const abort = new AbortController();
        const timer = setTimeout(() => abort.abort(), timeoutMs);
        try {
            const resp = await fetch(`/api/voice/live${path}`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body), signal: abort.signal,
            });
            return await resp.json();
        } finally {
            clearTimeout(timer);
        }
    };

    const write = async (s, id, text, final) => {
        // Changing the textarea in the middle of an IME composition breaks it.
        // An interim result can be skipped, a final one has to wait.
        while (host.isComposing()) {
            if (!final) return;
            await new Promise(resolve => setTimeout(resolve, 100));
        }
        if (s.key !== host.key()) {
            host.writeElsewhere?.(s.key, (draft) => {
                s.text.sync(draft);
                return s.text.put(id, text, final)?.value ?? draft;
            });
            return;
        }
        s.text.sync(input.value);
        const change = s.text.put(id, text, final);
        if (!change) return;
        const start = change.move(input.selectionStart);
        const end = change.move(input.selectionEnd);
        input.value = change.value;
        input.setSelectionRange(start, end);
        host.onWrite?.();
        input.dispatchEvent(new Event('input', { bubbles: true }));
        if (start === input.value.length) input.scrollTop = input.scrollHeight;
    };

    const start = async () => {
        const agentId = host.agentId();
        const since = performance.now();
        setState('starting');
        const s = session = {
            key: host.key(),
            text: createSpokenText(input.value, input.selectionEnd),
            run: null, stopping: false, sendAfter: false,
        };
        const opening = openLiveSession(post);
        let stream;
        try {
            stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (e) {
            session = null;
            setState('idle');
            dropLiveSession(opening, post);
            flashError(t('mic_permission_denied'));
            return;
        }
        // Sent, or left the conversation, while the permission prompt was open.
        if (s.stopping) {
            stream.getTracks().forEach(track => track.stop());
            session = null;
            setState('idle');
            dropLiveSession(opening, post);
            if (s.sendAfter && s.key === host.key()) host.send();
            return;
        }
        try {
            const hooks = {
                transcribe: blob => transcribe(blob, agentId),
                onText: (id, text, final) => write(s, id, text, final),
                onState: setState,
                onError: e => flashError(e.message || t('mic_error')),
            };
            s.run = await LiveDictation.open(stream, opening, post, hooks, since)
                || new VoiceDictation(stream, hooks);
            // Stopped while the microphone was being connected.
            if (s.stopping) finish(s);
        } catch (e) {
            stream.getTracks().forEach(track => track.stop());
            session = null;
            setState('idle');
            flashError(t('mic_error') + ': ' + e.message);
        }
    };

    const stop = async () => {
        const s = session;
        if (!s || s.stopping) return;
        s.stopping = true;
        if (s.run) await finish(s);
    };

    const finish = async (s) => {
        const { heard, wrote, failed } = await s.run.finish();
        session = null;
        if (!heard) flashError(t('mic_too_short'));
        else if (!wrote && !failed) flashError(t('mic_no_speech'));
        if (s.key !== host.key()) return;
        if (s.sendAfter && !failed) host.send();
        // Leave the focus alone if the user has moved on to another field.
        else if ([null, document.body, micBtn].includes(document.activeElement)) {
            input.focus({ preventScroll: true });
        }
    };

    // A mouse opens the microphone as the button goes down, not up: every bit
    // counts for the first word. The click that follows is part of that press.
    let pressed = false;
    micBtn.addEventListener('pointerdown', (e) => {
        pressed = e.pointerType === 'mouse' && e.button === 0 && !session;
        if (pressed) start();
    });
    micBtn.addEventListener('click', () => {
        if (pressed) pressed = false;
        else if (session) stop();
        else start();
    });
    input.addEventListener('input', () => {
        if (!session || !session.run || session.key !== host.key()) return;
        session.text.sync(input.value);
        // The user took over the sentence being spoken: go on in a new one.
        if (session.text.isFrozen(session.run.currentId)) session.run.split();
    });
    setState('idle');

    return {
        stop,
        /** Sending mid-dictation waits for the words still being recognised. */
        deferSend() {
            if (!session || session.key !== host.key()) return false;
            session.sendAfter = true;
            stop();
            return true;
        },
    };
}

// Whether the composer holds dictated text, which decides if the reply is
// spoken under "reply with voice to voice".
let composerSpoken = false;
chatInput.addEventListener('input', () => { if (!chatInput.value) composerSpoken = false; });

const voiceInput = createVoiceInput({
    micBtn: document.getElementById('mic-btn'),
    input: chatInput,
    key: () => _draftKey,
    agentId: () => activeAgentId,
    isComposing: () => isComposing,
    send: () => sendMessage(),
    onWrite: () => { composerSpoken = true; },
    writeElsewhere: (key, rewrite) => updateSessionDraftText(key, rewrite),
});
