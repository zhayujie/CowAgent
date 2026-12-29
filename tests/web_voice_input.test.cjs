// Dictation in the web console: the sentence being spoken is kept up to date in
// the composer, edits are left alone, and nothing is sent unless the user sends.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// LiveDictation has its tests in desktop/tests/live-dictation.test.mjs. Here the
// browser has no AudioWorklet, so everything goes through VoiceDictation.
const SOURCE = ['voice-input.js', 'voice-live.js'].map(name => fs.readFileSync(
    path.join(__dirname, '..', 'channel/web/static/js/chat', name), 'utf8')).join('\n');

const settle = (ms = 0) => new Promise(resolve => setTimeout(resolve, ms));

function setup({ value = '', caret } = {}) {
    const listeners = {};
    const element = () => ({
        classList: { toggle() {} }, style: {}, querySelector: () => ({}), setAttribute() {}, removeAttribute() {},
        parentElement: null,
    });
    const states = [];
    const tips = [];
    const micBtn = Object.assign(element(), {
        addEventListener: (type, fn) => { listeners[type] = fn; },
        setAttribute: (name, state) => states.push(state),
    });
    const onInput = [];
    const chatInput = {
        value, selectionStart: caret ?? value.length, selectionEnd: caret ?? value.length,
        setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; },
        addEventListener: (type, fn) => onInput.push(fn), dispatchEvent() { onInput.forEach(fn => fn()); }, focus() {},
    };
    const requests = [];
    const recorders = [];
    class MediaRecorder {
        constructor() { this.state = 'inactive'; this.mimeType = 'audio/webm'; recorders.push(this); }
        start() { this.state = 'recording'; this.ondataavailable({ data: new Blob(['x'.repeat(1000)]) }); }
        stop() {
            this.state = 'inactive';
            this.ondataavailable({ data: new Blob(['x'.repeat(1000)]) });
            setTimeout(() => this.onstop(), 0);
        }
        static isTypeSupported() { return true; }
    }
    const meter = { level: 0 };
    let clock = 1000;
    let tick = null;
    const drafts = {};
    const sent = [];
    const ctx = vm.createContext({
        console: { warn: (tag, message) => tips.push(message) }, Blob, FormData, Float32Array, Promise, Math, Event, performance,
        document: { getElementById: () => micBtn, body: {}, activeElement: null, createElement: element },
        navigator: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) } },
        window: {
            MediaRecorder,
            AudioContext: class {
                createAnalyser() { return { getFloatTimeDomainData: samples => samples.fill(meter.level) }; }
                createMediaStreamSource() { return { connect() {} }; }
                close() { return Promise.resolve(); }
            },
        },
        MediaRecorder, Date: { now: () => clock },
        setTimeout: (fn) => setTimeout(fn, 0), clearTimeout,
        setInterval: (fn) => { tick = fn; return 1; }, clearInterval: () => { tick = null; },
        fetch: (url, init) => new Promise((resolve) => requests.push({
            url, body: init.body,
            reply: (data) => resolve({ json: async () => data }),
        })),
        t: key => key, chatInput, isComposing: false, activeAgentId: 'agent-1', _draftKey: 'agent-1::a',
        updateSessionDraftText: (key, rewrite) => { drafts[key] = rewrite(drafts[key] || ''); },
        sendMessage: () => sent.push(chatInput.value),
    });
    vm.runInContext(SOURCE, ctx);
    let answered = 0;
    return {
        ctx, chatInput, requests, drafts, sent, recorders, states, tips,
        voice: vm.runInContext('voiceInput', ctx),
        type: (text, caret = text.length) => {
            chatInput.value = text;
            chatInput.setSelectionRange(caret, caret);
            chatInput.dispatchEvent();
        },
        answer: async (index, text) => { requests[index].reply({ status: 'success', text }); await settle(10); },
        answerAll: async (text) => {
            while (answered < requests.length) requests[answered++].reply({ status: 'success', text });
            await settle(10);
        },
        press: (type, event) => listeners[type](event),
        click: async () => { listeners.click(); await settle(5); },
        hear: async (level, ms) => {
            meter.level = level;
            for (let i = 0; i < ms / 50 && tick; i++) { clock += 50; tick(); }
            await settle(5);
        },
    };
}

test('a sentence is corrected while it is spoken, and is not sent', async () => {
    const env = setup();
    await env.click();
    await env.hear(0.1, 1000);
    assert.equal(env.requests.length, 1);
    assert.equal(env.requests[0].body.get('transient'), '1');
    await env.hear(0.1, 1500);
    assert.equal(env.requests.length, 1, 'one interim request at a time');
    await env.answer(0, '新的语音的。');
    assert.equal(env.chatInput.value, '新的语音的', 'an unfinished sentence has no full stop yet');

    await env.hear(0.1, 100);
    await env.answer(1, '新的语音的逻辑？');
    assert.equal(env.chatInput.value, '新的语音的逻辑');

    await env.hear(0, 450);
    await env.answer(2, '新的语音的逻辑是什么？');
    await env.hear(0, 2500);
    assert.equal(env.chatInput.value, '新的语音的逻辑是什么？');
    assert.equal(env.requests.length, 3, 'the last interim result is used as the final one');
    assert.equal(env.recorders.at(-1).state, 'recording');

    await env.click();
    assert.equal(env.requests.length, 3, 'the silent tail is not recognised');
    assert.deepEqual(env.sent, []);
});

test('a mouse press opens the microphone, and the click that follows does not stop it', async () => {
    const env = setup();
    env.press('pointerdown', { pointerType: 'mouse', button: 0 });
    assert.equal(env.states.at(-1), 'mic_starting_title');
    await env.click();
    assert.equal(env.recorders.length, 1);
    assert.equal(env.states.at(-1), 'mic_recording_title');
    env.press('pointerdown', { pointerType: 'mouse', button: 0 });
    await env.click();
    assert.equal(env.recorders.length, 1);
    assert.equal(env.recorders[0].state, 'inactive', 'the next press stops it');
});

test('sentences keep their order when results do not', async () => {
    const env = setup();
    await env.click();
    await env.hear(0.1, 1000);
    await env.hear(0, 2600);           // first sentence ends, unanswered
    await env.hear(0.1, 1000);
    const [first, second] = [env.requests.length - 2, env.requests.length - 1];
    await env.answer(second, '第二句');
    assert.equal(env.chatInput.value, '第二句');
    await env.answer(0, '第一句。');
    await env.answer(first, '第一句。');
    assert.equal(env.chatInput.value, '第一句。第二句');
});

test('a sentence the user edits is kept, and the words after it are added', async () => {
    const env = setup();
    await env.click();
    await env.hear(0.1, 1000);
    await env.answer(0, '我在测试语音');
    await env.hear(0.1, 500);          // said, but not in any result yet
    env.type('我再测试语音', 2);
    await settle(10);
    await env.answer(1, '我在测试语音功能。');
    assert.equal(env.chatInput.value, '我再测试语音功能。');
    await env.hear(0.1, 1000);
    await env.answer(2, '下一句');
    assert.equal(env.chatInput.value, '我再测试语音功能。下一句');
});

test('typing elsewhere does not stop the sentence from being corrected', async () => {
    const env = setup({ value: 'Note: \n-- me', caret: 6 });
    await env.click();
    await env.hear(0.1, 1000);
    await env.answer(0, 'buy');
    assert.equal(env.chatInput.value, 'Note: buy\n-- me');
    env.type('My note: buy\n-- me', 3);
    await env.hear(0.1, 1500);
    await env.answer(1, 'bye milk');
    assert.equal(env.chatInput.value, 'My note: bye milk\n-- me');
    assert.equal(env.chatInput.selectionStart, 3, 'the caret stays where the user put it');
});

test('a recording too quiet to be heard as speech is recognised whole', async () => {
    const env = setup();
    await env.click();
    await env.hear(0.004, 30000);
    assert.equal(env.requests.length, 0);
    await env.click();
    assert.equal(env.requests.length, 1);
});

test('sending mid-dictation waits for the rest of the words', async () => {
    const env = setup({ value: 'Note:' });
    await env.click();
    await env.hear(0.1, 800);
    assert.equal(env.voice.deferSend(), true);
    await settle(10);
    assert.deepEqual(env.sent, []);
    await env.answer(0, 'buy milk');
    assert.deepEqual(env.sent, ['Note: buy milk']);
    assert.equal(env.voice.deferSend(), false);
});

test('a failed interim result is retried in full, a failed final one is not sent', async () => {
    const env = setup({ value: 'Note:' });
    await env.click();
    await env.hear(0.1, 1000);
    env.requests[0].reply({ status: 'error', message: 'busy' });
    await env.hear(0.1, 3000);
    assert.equal(env.requests.length, 1);
    env.voice.deferSend();
    await settle(10);
    assert.equal(env.requests.length, 2);
    env.requests[1].reply({ status: 'error', message: 'no balance' });
    await settle(10);
    assert.deepEqual(env.sent, []);
    assert.equal(env.chatInput.value, 'Note:');
});

test('a conversation the user left has its draft corrected', async () => {
    const env = setup();
    await env.click();
    await env.hear(0.1, 1000);
    await env.answer(0, 'four');
    await env.hear(0.1, 500);
    env.voice.stop();
    env.drafts['agent-1::a'] = env.chatInput.value;
    env.ctx._draftKey = 'agent-1::b';
    env.type('other');
    await settle(10);
    await env.answer(1, 'for a.');
    assert.equal(env.chatInput.value, 'other');
    assert.deepEqual(env.drafts, { 'agent-1::a': 'for a.' });
});

test('thinking before speaking does not cut the first sentence short', async () => {
    const env = setup();
    await env.click();
    await env.hear(0.001, 30000);
    await env.hear(0.1, 1000);
    await env.hear(0, 1000);
    assert.equal(env.recorders.length, 1);
});

for (const [name, pause] of [['during a short pause', 1000], ['after a long pause', 4000]]) {
    test(`stopping ${name} is immediate once the text is there`, async () => {
        const env = setup();
        await env.click();
        await env.hear(0.1, 900);
        await env.hear(0, 450);
        await env.answerAll('写好了。');
        await env.hear(0, 450);
        await env.answerAll('写好了。');
        await env.hear(0, pause);
        await env.hear(0.1, 100);      // the click itself
        const before = env.requests.length;
        await env.click();
        assert.equal(env.requests.length, before);
        assert.deepEqual(env.states, ['mic_idle_title', 'mic_starting_title', 'mic_recording_title', 'mic_idle_title']);
        assert.equal(env.chatInput.value, '写好了。');
        assert.deepEqual(env.tips, []);
    });
}

test('another composer has its own dictation, for its own Agent', async () => {
    const env = setup({ value: 'chat draft' });
    const listeners = {};
    const onInput = [];
    const task = { id: 7, agent: 'agent-2', sent: [] };
    const input = {
        value: '', selectionStart: 0, selectionEnd: 0,
        setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; },
        addEventListener: (type, fn) => onInput.push(fn), dispatchEvent() { onInput.forEach(fn => fn()); }, focus() {},
    };
    const voice = vm.runInContext('createVoiceInput', env.ctx)({
        micBtn: {
            classList: { toggle() {} }, style: {}, querySelector: () => ({}), setAttribute() {}, removeAttribute() {},
            addEventListener: (type, fn) => { listeners[type] = fn; }, parentElement: null,
        },
        input, key: () => task.id, agentId: () => task.agent, isComposing: () => false,
        send: () => { if (!voice.deferSend()) task.sent.push(input.value); },
    });
    listeners.click();
    await settle(5);
    await env.hear(0.1, 1000);
    assert.match(env.requests[0].url, /agent_id=agent-2/);
    await env.answer(0, '再加一张图');
    assert.equal(input.value, '再加一张图');
    assert.equal(env.chatInput.value, 'chat draft');
    assert.equal(env.voice.deferSend(), false, 'the chat is not dictated to');

    // Sent mid-sentence: goes out once the last words are in.
    await env.hear(0.1, 300);
    assert.equal(voice.deferSend(), true);
    await settle(10);
    for (const r of env.requests.slice(1)) r.reply({ status: 'success', text: '再加一张图表' });
    await settle(20);
    assert.deepEqual(task.sent, ['再加一张图表']);

    // Another task opened meanwhile: its text is left alone.
    const before = env.requests.length;
    input.value = '';
    listeners.click();
    await settle(5);
    await env.hear(0.1, 1000);
    voice.stop();
    task.id = 8;
    await settle(10);
    for (const r of env.requests.slice(before)) r.reply({ status: 'success', text: '不该出现' });
    await settle(20);
    assert.equal(input.value, '');
    assert.equal(task.sent.length, 1);
});

test('noise after the last sentence raises no error', async () => {
    const env = setup();
    await env.click();
    await env.hear(0.1, 900);
    await env.hear(0, 450);
    await env.answerAll('写好了。');
    await env.hear(0, 3000);
    await env.answerAll('写好了。');
    await env.hear(0.1, 300);
    await env.click();
    await env.answerAll('');
    assert.equal(env.chatInput.value, '写好了。');
    assert.deepEqual(env.tips, []);
});
