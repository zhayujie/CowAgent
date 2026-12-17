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
