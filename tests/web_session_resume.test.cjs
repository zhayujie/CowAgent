const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const JS = path.join(__dirname, '..', 'channel/web/static/js');
const read = file => fs.readFileSync(path.join(JS, file), 'utf8');
const between = (src, from, to) => {
    const start = src.indexOf(from);
    const end = src.indexOf(to, start);
    assert.ok(start >= 0 && end > start, `${from} not found`);
    return src.slice(start, end);
};

// A page reloaded mid-reply only streams what came after the stored steps.
// Leaving that conversation and coming back must not lose those steps.
function setup() {
    const sources = [];
    const settled = [];
    const removed = [];
    const drawn = [];
    const calls = { reset: 0, cancel: [] };
    let answerHistory;
    const node = () => ({
        dataset: {}, style: {}, children: [],
        classList: { add() {}, remove() {}, toggle() {} },
        appendChild(el) { this.children.push(el); },
        insertBefore() {}, remove() {}, querySelector: () => node(), querySelectorAll: () => [],
        insertAdjacentHTML() {},
    });
    const context = vm.createContext({
        sessionId: 'a', activeAgentId: 'agent', defaultAgentId: 'agent',
        sessionActiveRequest: {}, streamBuffers: {}, activeStreams: {}, expiredResumes: new Map(),
        historyLoading: false, historyEpoch: 0, historyPage: 0, historyHasMore: false,
        historyPinToken: 0, historyPinSession: '', _autoScrollEnabled: true, _sessCfg: {},
        messagesDiv: {
            ...node(),
            querySelectorAll: sel => [{ remove: () => removed.push(sel) }],
        },
        document: {
            getElementById: () => null, createElement: node,
            createDocumentFragment: () => ({ appendChild: el => drawn.push(el), querySelector: () => null }),
        },
        CSS: { escape: s => s },
        console: { log() {}, warn() {}, error() {} },
        setTimeout: () => 0, requestAnimationFrame: () => 0, cancelAnimationFrame() {},
        EventSource: class {
            constructor(url) { this.url = url; sources.push(this); }
            close() { this.closed = true; }
        },
        fetch: () => new Promise(resolve => {
            answerHistory = data => resolve({ json: async () => ({ status: 'success', has_more: false, ...data }) });
        }),
        createUserMessageEl: node,
        createBotMessageEl: (content, ts, id, msg) => ({ ...node(), msg }),
        splitAssistantTurn: msg => [{ msg }],
        onTurnSettled: (key, outcome) => settled.push(outcome),
        resetSendBtnSendMode: () => { calls.reset++; },
        setSendBtnCancelMode: id => calls.cancel.push(id),
        t: key => key,
    });
    for (const name of ['updateEditButtonsState', 'refreshSessionStatus', 'notifyTaskFinished', 'markSessionUnread',
        'pruneLazyStepBodies', 'flushPendingVoiceAttachments', 'refreshTimeline', 'renderComposerIdentity',
        'scrollChatToBottom', 'refreshChatScrollControls', 'addLoadingIndicator', 'stopBotSpeech']) {
        context[name] = () => {};
    }
    context.isSchedulerRequest = () => false;
    context.runtimeSessionKey = (sid, agentId = 'agent') => `${agentId}::${sid}`;
    vm.runInContext(read('chat/send.js'), context);
    vm.runInContext(between(read('views/sessions.js'), 'function detachLocalStream', 'function switchSession'), context);
    vm.runInContext(between(read('chat/render.js'), 'function loadHistory', 'function addLoadingIndicator'), context);
    const running = {
        messages: [
            { role: 'user', content: 'q', _seq: 1 },
            { role: 'assistant', content: '', _seq: 9, run_state: 'running', steps: [{}, {}, {}] },
        ],
        active_request: { request_id: 'r1', after_seq: 40 },
    };
    return {
        context, sources, settled, removed, drawn, calls, running, key: 'agent::a',
        async load(data) {
            const loading = context.loadHistory(1);
            await new Promise(resolve => setImmediate(resolve));
            return {
                async answer(d = data) { answerHistory(d); await loading; },
            };
        },
        /** Leave for another conversation and return, up to the history request. */
        async comeBack() {
            context.historyEpoch++;
            context.historyLoading = false;
            const request = await this.load(running);
            context._reattachStream('a');
            return request;
        },
    };
}

async function reloaded() {
    const env = setup();
    await (await env.load(env.running)).answer();
    env.drawn.length = 0;
    return env;
}

test('coming back to a resumed reply shows its stored steps and streams on from them', async () => {
    const env = await reloaded();
    assert.equal(env.sources.length, 1);
    assert.match(env.sources[0].url, /after_seq=40$/);

    const request = await env.comeBack();
    assert.equal(env.sources.length, 1, 'the partial buffer is not replayed');
    assert.notEqual(env.sources[0].closed, true, 'the stream stays up until the history is in');

    await request.answer({ ...env.running, active_request: { request_id: 'r1', after_seq: 55 } });
    assert.equal(env.drawn.at(-1).msg.steps.length, 3);
    assert.equal(env.sources[0].closed, true);
    assert.equal(env.sources.length, 2);
    assert.match(env.sources[1].url, /after_seq=55$/);
    assert.equal(env.context.sessionActiveRequest[env.key], 'r1');
    assert.deepEqual(env.settled, []);
});

test('a resumed reply can be left and reopened any number of times', async () => {
    const env = await reloaded();
    for (let i = 2; i <= 4; i++) {
        await (await env.comeBack()).answer();
        assert.equal(env.sources.length, i);
        assert.equal(env.sources.filter(s => !s.closed).length, 1);
    }
});

test('a resumed reply that ended meanwhile frees the conversation', async () => {
    const env = await reloaded();
    const request = await env.comeBack();
    await request.answer({ messages: [{ role: 'assistant', content: 'done', _seq: 12 }] });

    assert.equal(env.context.sessionActiveRequest[env.key], undefined);
    assert.equal(env.sources[0].closed, true);
    assert.equal(env.sources.length, 1);
    assert.equal(env.calls.reset, 1);
    assert.deepEqual(env.settled, ['background']);
});

test('a reply streamed here from its start is still rebuilt from its events', async () => {
    const env = setup();
    env.context.startSSE('r1', null, new Date());
    const request = await env.comeBack();
    assert.equal(env.sources.length, 2);
    assert.equal(env.sources[0].closed, true);

    await request.answer();
    assert.ok(!env.drawn.some(el => el.msg), 'its stored copy stays out');
    assert.equal(env.sources.length, 2);
    assert.deepEqual(env.removed, []);
});

test('a stored point the event log has dropped is not resumed again until it moves on', async () => {
    const env = await reloaded();
    env.context.reloadHistoryView = () => {};
    env.sources[0].onmessage({ data: JSON.stringify({ type: 'resync_required' }) });

    await (await env.load(env.running)).answer();
    assert.equal(env.sources.length, 1);

    await (await env.load(env.running)).answer({ ...env.running, active_request: { request_id: 'r1', after_seq: 90 } });
    assert.equal(env.sources.length, 2);
});
