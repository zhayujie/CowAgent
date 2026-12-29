const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ROOT = path.join(__dirname, '..');
const SEND_SRC = fs.readFileSync(path.join(ROOT, 'channel/web/static/js/chat/send.js'), 'utf8');

// With auto TTS on, `stream_end` can come up to a minute after `done`. The
// conversation is free on `done`; what follows is only the audio tail.
function setup() {
    const settled = [];
    const calls = { reset: 0, botMessages: 0, reloads: 0 };
    let source = null;
    const context = vm.createContext({
        sessionId: 'sess-a',
        activeAgentId: 'agent-1',
        sessionActiveRequest: {},
        historyEpoch: 0,
        streamBuffers: {},
        activeStreams: {},
        messagesDiv: { querySelector: () => null, innerHTML: '' },
        sessionPanelOpen: false,
        console: { log() {}, warn() {}, error() {} },
        Date,
        setTimeout: () => 0,
        EventSource: class {
            constructor(url) { this.url = url; source = this; }
            close() { this.closed = true; }
        },
        onTurnSettled: (key, outcome) => settled.push(`${key}:${outcome}`),
        updateEditButtonsState() {},
        refreshSessionStatus() {},
        notifyTaskFinished() {},
        isSchedulerRequest: () => false,
        markSessionUnread() {},
        rememberPendingVoiceAttachment() {},
        flushPendingVoiceAttachments() {},
        resetSendBtnSendMode: () => { calls.reset++; },
        addBotMessage: () => { calls.botMessages++; },
        isCancelMarker: () => false,
        localizeCancelMarker: s => s,
        refreshTimeline() {},
        renderBotSpeakerButton() {},
        stopBotSpeech() {},
        scrollChatToBottom() {},
        loadHistory: () => { calls.reloads++; },
        t: key => key,
    });
    context.runtimeSessionKey = (sid, agentId = context.activeAgentId) => `${agentId}::${sid}`;
    vm.runInContext(SEND_SRC, context);
    const key = context.runtimeSessionKey('sess-a');
    return {
        context,
        key,
        settled,
        calls,
        start(requestId = 'r1') {
            context.startSSE(requestId, null, new Date());
            return source;
        },
        emit(es, item) { es.onmessage({ data: JSON.stringify(item) }); },
    };
}

test('the conversation is free on "done", before the audio tail ends', () => {
    const env = setup();
    const es = env.start();
    assert.equal(env.context.sessionActiveRequest[env.key], 'r1');

    env.emit(es, { type: 'done', content: '', seq: 1 });
    assert.equal(env.context.sessionActiveRequest[env.key], undefined);
    assert.deepEqual(env.settled, [`${env.key}:done`]);

    env.emit(es, { type: 'stream_end', seq: 2 });
    assert.deepEqual(env.settled, [`${env.key}:done`], 'settles once');
    assert.equal(es.closed, true);
});

for (const change of ['session', 'agent']) {
    test(`a late send acknowledgement after switching ${change}s belongs to the original chat`, async () => {
        const env = setup();
        const ctx = env.context;
        const controls = [];
        let accept;
        Object.assign(ctx, {
            document: { getElementById: () => null }, sendBtn: {}, currentLang: 'en',
            dispatchingKeys: new Set(), syncTeamFromText() {}, renderComposerIdentity() {},
            addUserMessage() {}, addLoadingIndicator: () => ({ remove() {} }),
            addressedAgentId: () => '', rememberLiveSpeaker() {}, setLoadingSpeaker() {},
            setSendBtnCancelMode: id => controls.push(id),
            fetch: () => new Promise(resolve => { accept = resolve; }),
        });
        ctx.dispatchMessage('hello', []);
        if (change === 'session') ctx.sessionId = 'sess-b';
        else ctx.activeAgentId = 'agent-2';
        const current = ctx.runtimeSessionKey(ctx.sessionId);
        ctx.sessionActiveRequest[current] = 'other';
        accept({ json: async () => ({ status: 'success', stream: true, request_id: 'r1' }) });
        await new Promise(resolve => setImmediate(resolve));

        assert.equal(ctx.sessionActiveRequest[env.key], 'r1');
        assert.equal(ctx.sessionActiveRequest[current], 'other');
        assert.deepEqual(controls, []);
        assert.equal(ctx.dispatchingKeys.size, 0);
        const es = ctx.activeStreams.r1;
        env.emit(es, { type: 'error', content: 'failed', seq: 1 });
        assert.deepEqual(env.settled, [`${env.key}:failed`]);
        assert.equal(env.calls.botMessages, 0);
        assert.equal(env.calls.reset, 0);
    });
}

test('a reply stopped by the user settles as stopped on its trailing "done"', () => {
    const env = setup();
    const es = env.start();
    // In the background, so no bubble is drawn.
    env.context.sessionId = 'sess-b';
    env.emit(es, { type: 'cancelled', seq: 1 });
    env.emit(es, { type: 'done', content: '', seq: 2 });
    assert.deepEqual(env.settled, [`${env.key}:stopped`]);
});

test('a stop asked for by "send now" frees the conversation at once', () => {
    const env = setup();
    env.context.takesOverAfterStop = key => key === env.key;
    const es = env.start();
    env.context.sessionId = 'sess-b';
    env.emit(es, { type: 'cancelled', seq: 1 });
    assert.equal(env.context.sessionActiveRequest[env.key], undefined);
    assert.deepEqual(env.settled, [`${env.key}:stopped`]);

    // The next message is streaming; the stopped turn winding down leaves it alone.
    env.context.sessionId = 'sess-a';
    env.context.sessionActiveRequest[env.key] = 'r2';
    const resets = env.calls.reset;
    env.emit(es, { type: 'done', content: '', seq: 2 });
    env.emit(es, { type: 'error', content: 'late', seq: 3 });
    assert.equal(env.calls.reset, resets);
    assert.equal(env.calls.botMessages, 0);
    assert.equal(env.context.sessionActiveRequest[env.key], 'r2');
    assert.deepEqual(env.settled, [`${env.key}:stopped`]);
});

test('after "send now", the second "cancelled" leaves the next turn\'s stop button alone', () => {
    const env = setup();
    const node = () => ({
        dataset: {},
        classList: { add() {}, remove() {} },
        querySelector: () => null,
        insertAdjacentHTML() {},
    });
    const bubble = { ...node(), querySelector: () => node() };
    Object.assign(env.context, {
        takesOverAfterStop: key => key === env.key,
        document: { createElement: () => bubble },
        liveSpeakerAgent: () => null,
        sharedConversation: () => false,
        escapeHtml: s => s,
        agentAvatarHTML: () => '',
        formatTime: () => '',
        currentLang: 'en',
        refreshChatScrollControls() {},
        replyStatusHtml: () => '',
    });
    env.context.messagesDiv.appendChild = () => {};
    const es = env.start();

    // The /cancel endpoint's own event hands the conversation over.
    env.emit(es, { type: 'cancelled', seq: 1 });
    assert.deepEqual(env.settled, [`${env.key}:stopped`]);

    // The next message is streaming when the stopped run reports its own stop.
    env.context.sessionActiveRequest[env.key] = 'r2';
    const resets = env.calls.reset;
    env.emit(es, { type: 'cancelled', seq: 2 });
    assert.equal(env.calls.reset, resets);
    assert.equal(env.context.sessionActiveRequest[env.key], 'r2');
});

test('a conversation in the background is freed on "done" too', () => {
    const env = setup();
    const es = env.start();
    env.context.sessionId = 'sess-b';
    env.emit(es, { type: 'done', content: '', seq: 1 });
    assert.equal(env.context.sessionActiveRequest[env.key], undefined);
    assert.deepEqual(env.settled, [`${env.key}:done`]);
});

test('the audio tail does not touch the next turn that took over the composer', () => {
    const env = setup();
    const es = env.start();
    env.emit(es, { type: 'done', content: '', seq: 1 });
    const resetsAtDone = env.calls.reset;

    // The next waiting message is streaming now.
    env.context.sessionActiveRequest[env.key] = 'r2';
    env.emit(es, { type: 'error', content: 'tts failed', seq: 2 });
    assert.equal(env.calls.reset, resetsAtDone);
    assert.equal(env.calls.botMessages, 0);
    assert.equal(env.context.sessionActiveRequest[env.key], 'r2');
    assert.deepEqual(env.settled, [`${env.key}:done`]);
});

test('with no next turn, a resync after "done" still reloads the history', () => {
    const env = setup();
    const es = env.start();
    env.emit(es, { type: 'done', content: '', seq: 1 });
    env.emit(es, { type: 'resync_required', seq: 2 });
    assert.equal(env.calls.reloads, 1);

    const next = setup();
    const es2 = next.start();
    next.emit(es2, { type: 'done', content: '', seq: 1 });
    next.context.sessionActiveRequest[next.key] = 'r2';
    next.emit(es2, { type: 'resync_required', seq: 2 });
    assert.equal(next.calls.reloads, 0, 'the next turn keeps its live bubble');
});

test('an error before "done" still fails the turn and resets the composer', () => {
    const env = setup();
    const es = env.start();
    env.emit(es, { type: 'error', content: 'boom', seq: 1 });
    assert.deepEqual(env.settled, [`${env.key}:failed`]);
    assert.equal(env.calls.botMessages, 1);
    assert.ok(env.calls.reset >= 1);
});

test('voice retry and automatic title keep the original agent after a switch', async () => {
    const { context: ctx, calls } = setup();
    const requests = [], titles = [];
    let retry;
    vm.runInContext(fs.readFileSync(path.join(ROOT, 'channel/web/static/js/chat/message-actions.js'), 'utf8'), ctx);
    Object.assign(ctx, {
        inputHistory: [], currentLang: 'en', document: { getElementById: () => ({ remove() {} }) },
        addUserVoiceMessage() {}, addLoadingIndicator: () => ({ remove() {} }),
        rememberLiveSpeaker() {}, setLoadingSpeaker() {}, generateSessionTitle: (...args) => titles.push(args),
        setTimeout(fn) { retry = fn; },
        async fetch(url, init) {
            requests.push({ url, body: JSON.parse(init.body) });
            if (requests.length === 1) throw new Error('offline');
            return { json: async () => ({ status: 'success', stream: true, request_id: 'voice' }) };
        },
    });
    ctx.sendVoiceMessage('hello', 'voice.wav');
    await new Promise(resolve => setImmediate(resolve));
    ctx.activeAgentId = 'agent-2';
    retry();
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(requests[1], requests[0]);
    assert.equal(requests[1].body.agent_id, 'agent-1');
    assert.equal(requests[1].body.is_voice, true);
    assert.deepEqual(titles, [['sess-a', 'hello', '', 'agent-1']]);
    assert.equal(ctx.sessionActiveRequest['agent-1::sess-a'], 'voice');
    assert.equal(calls.reset, 0);
});

test('a stopped reply is not announced as finished, a finished one is', () => {
    for (const stopped of [true, false]) {
        const env = setup();
        const announced = [];
        env.context.notifyTaskFinished = (sid, kind) => announced.push(kind);
        env.context.markSessionUnread = () => announced.push('unread');
        const es = env.start();
        env.context.sessionId = 'sess-b';
        if (stopped) env.emit(es, { type: 'cancelled', seq: 1 });
        env.emit(es, { type: 'done', content: '_(Cancelled)_', seq: 2 });
        assert.deepEqual(announced, stopped ? [] : ['done', 'unread']);
    }
});

test('a new reply takes down the unread dot of the one before it', () => {
    const env = setup();
    const cleared = [];
    env.context.clearSessionUnread = (...args) => cleared.push(args);
    env.start();
    assert.deepEqual(cleared, [['sess-a', 'agent-1']]);
});
