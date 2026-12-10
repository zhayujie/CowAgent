const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ROOT = path.join(__dirname, '..');
const QUEUE_SRC = fs.readFileSync(
    path.join(ROOT, 'channel/web/static/js/chat/send-queue.js'), 'utf8'
);

function makeClassList(initial = []) {
    const set = new Set(initial);
    return {
        add(...names) { names.forEach(n => set.add(n)); },
        remove(...names) { names.forEach(n => set.delete(n)); },
        contains(name) { return set.has(name); },
        toggle(name, force) {
            const on = force === undefined ? !set.has(name) : !!force;
            if (on) set.add(name); else set.delete(name);
            return on;
        },
    };
}

// Pass the same `storage` to a second setup() to stand for a page reload.
function setup(storage = new Map()) {
    const queueEl = { classList: makeClassList(['message-queue', 'hidden']), innerHTML: '' };
    const dispatched = [];
    const toasts = [];
    let cancelRequests = 0;
    let quote = '';

    const context = vm.createContext({
        document: { getElementById: id => (id === 'message-queue' ? queueEl : null) },
        localStorage: {
            getItem: k => (storage.has(k) ? storage.get(k) : null),
            setItem: (k, v) => storage.set(k, String(v)),
            removeItem: k => storage.delete(k),
        },
        sessionId: 'sess-a',
        activeAgentId: 'agent-1',
        sessionActiveRequest: {},
        chatInput: { value: '', focus() {} },
        pendingAttachments: [],
        getComposerQuote: () => quote,
        setComposerQuote: text => { quote = text; return true; },
        renderAttachmentPreview() {},
        autoResizeComposer() {},
        saveComposerDraft() {},
        updateSendBtnState() {},
        t: key => key,
        escapeHtml: s => String(s),
        _wsToast: msg => toasts.push(msg),
        dispatchMessage: (text, attachments) => dispatched.push({ text, attachments }),
        requestCancel: () => { cancelRequests++; },
        setTimeout: fn => { fn(); return 1; },
    });
    context.runtimeSessionKey = (sid, agentId = context.activeAgentId) => `${agentId}::${sid}`;
    vm.runInContext(QUEUE_SRC, context);

    const key = context.runtimeSessionKey('sess-a');
    const queue = () => vm.runInContext(`messageQueues[${JSON.stringify(key)}] || null`, context);
    return {
        context,
        key,
        queue,
        queueEl,
        dispatched,
        toasts,
        storage,
        quote: () => quote,
        cancelRequests: () => cancelRequests,
        setBusy(on) {
            if (on) context.sessionActiveRequest[key] = 'req-running';
            else delete context.sessionActiveRequest[key];
        },
    };
}

test('messages wait only while the conversation is busy; stop and steer never wait', () => {
    const env = setup();
    assert.equal(env.context.shouldQueueMessage('hello'), false);

    env.setBusy(true);
    assert.equal(env.context.shouldQueueMessage('hello'), true);
    assert.equal(env.context.shouldQueueMessage('/help'), true);
    assert.equal(env.context.shouldQueueMessage('/cancel'), false);
    assert.equal(env.context.shouldQueueMessage('  /CANCEL '), false);
    assert.equal(env.context.shouldQueueMessage('/steer focus on tests'), false);
    // Not a server fast path, so it is an ordinary message.
    assert.equal(env.context.shouldQueueMessage('/cancel now'), true);
});

test('a normal finish posts the waiting messages one at a time, in order', () => {
    const env = setup();
    env.setBusy(true);
    assert.equal(env.context.enqueueMessage('first', []), true);
    assert.equal(env.context.enqueueMessage('second', [{ file_path: '/tmp/a.png' }]), true);
    assert.equal(env.queueEl.classList.contains('hidden'), false);
    assert.equal(env.dispatched.length, 0);

    env.setBusy(false);
    env.context.dispatchMessage = (text, attachments) => {
        env.dispatched.push({ text, attachments });
        env.setBusy(true);
    };
    env.context.onTurnSettled(env.key, 'done');
    assert.deepEqual(env.dispatched.map(d => d.text), ['first']);
    assert.equal(env.queue().items.length, 1);

    env.setBusy(false);
    env.context.onTurnSettled(env.key, 'done');
    assert.deepEqual(env.dispatched.map(d => d.text), ['first', 'second']);
    assert.equal(env.dispatched[1].attachments[0].file_path, '/tmp/a.png');
    assert.equal(env.queue(), null);
    assert.equal(env.queueEl.classList.contains('hidden'), true);
});

for (const outcome of ['stopped', 'failed']) {
    test(`a ${outcome} reply pauses the list until the user resumes`, () => {
        const env = setup();
        env.setBusy(true);
        env.context.enqueueMessage('next', []);
        env.setBusy(false);

        env.context.onTurnSettled(env.key, outcome);
        assert.equal(env.dispatched.length, 0);
        assert.equal(env.queue().paused, true);

        env.context.resumeMessageQueue();
        assert.deepEqual(env.dispatched.map(d => d.text), ['next']);
    });
}

test('a reply that ends in a conversation not on screen pauses that conversation only', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('later', []);
    env.setBusy(false);

    env.context.sessionId = 'sess-b';
    env.context.onTurnSettled(env.key, 'done');
    assert.equal(env.dispatched.length, 0);

    env.context.sessionId = 'sess-a';
    assert.equal(env.queue().paused, true);
    env.context.scheduleQueueDrain();
    assert.equal(env.dispatched.length, 0);
});

test('a manual pause holds the list even after a normal finish', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('held', []);
    env.context.pauseMessageQueue();
    env.setBusy(false);

    env.context.onTurnSettled(env.key, 'done');
    assert.equal(env.dispatched.length, 0);
});

test('send now moves the message to the front and stops the reply without pausing', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('a', []);
    env.context.enqueueMessage('b', []);
    const idB = env.queue().items[1].id;

    env.context.sendQueuedMessageNow(idB);
    assert.equal(env.cancelRequests(), 1);
    assert.deepEqual(Array.from(env.queue().items, i => i.text), ['b', 'a']);
    assert.equal(env.context.takesOverAfterStop(env.key), true);

    env.setBusy(false);
    env.context.onTurnSettled(env.key, 'stopped');
    assert.deepEqual(env.dispatched.map(d => d.text), ['b']);
    assert.equal(env.context.takesOverAfterStop(env.key), false);
});

test('send now on an idle conversation posts straight away', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('only', []);
    env.context.pauseMessageQueue();
    env.setBusy(false);

    env.context.sendQueuedMessageNow(env.queue().items[0].id);
    assert.equal(env.cancelRequests(), 0);
    assert.deepEqual(env.dispatched.map(d => d.text), ['only']);
});

test('a failed post pauses the list and frees the conversation', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('retry me', []);
    env.setBusy(false);
    vm.runInContext(`dispatchingKeys.add(${JSON.stringify(env.key)})`, env.context);

    env.context.onDispatchFailed(env.key);
    assert.equal(env.context.isConversationBusy(env.key), false);
    assert.equal(env.queue().paused, true);
});

test('the list is capped, and removing or clearing it hides it', () => {
    const env = setup();
    env.setBusy(true);
    for (let i = 0; i < 5; i++) assert.equal(env.context.enqueueMessage(`m${i}`, []), true);
    assert.equal(env.context.enqueueMessage('overflow', []), false);
    assert.deepEqual(env.toasts, ['queue_full']);

    env.context.removeQueuedMessage(env.queue().items[0].id);
    assert.equal(env.queue().items.length, 4);
    env.context.clearMessageQueue();
    assert.equal(env.queue(), null);
    assert.equal(env.queueEl.classList.contains('hidden'), true);
});

test('waiting messages survive a reload, held until the user resumes them', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('first', [{ file_path: '/tmp/a.png' }]);
    env.context.enqueueMessage('second', []);

    const reloaded = setup(env.storage);
    assert.deepEqual(Array.from(reloaded.queue().items, i => i.text), ['first', 'second']);
    assert.equal(reloaded.queue().items[0].attachments[0].file_path, '/tmp/a.png');
    assert.equal(reloaded.queue().paused, true);
    assert.equal(reloaded.queueEl.classList.contains('hidden'), true, 'renders once the page asks');

    // New messages keep fresh ids next to the restored ones.
    reloaded.setBusy(true);
    reloaded.context.enqueueMessage('third', []);
    const ids = Array.from(reloaded.queue().items, i => i.id);
    assert.equal(new Set(ids).size, 3);

    reloaded.setBusy(false);
    reloaded.context.resumeMessageQueue();
    assert.deepEqual(reloaded.dispatched.map(d => d.text), ['first']);
});

test('an emptied list leaves nothing behind, and bad stored data is ignored', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('only', []);
    assert.ok(env.storage.has('cow_message_queues'));
    env.context.clearMessageQueue();
    assert.equal(env.storage.has('cow_message_queues'), false);

    const broken = setup(new Map([['cow_message_queues', '{not json']]));
    assert.equal(broken.queue(), null);
    const odd = setup(new Map([['cow_message_queues', JSON.stringify({ x: { items: [{ id: 'a' }, null] } })]]));
    assert.equal(vm.runInContext('Object.keys(messageQueues).length', odd.context), 0);
});

test('editing a quoted message puts the quote back as a quote, not as markdown', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('> picked line\n\nwhy?', [], { raw: 'why?', quote: 'picked line' });
    env.context.enqueueMessage('plain', [], { raw: 'plain', quote: '' });

    const [quoted, plain] = env.queue().items;
    env.context.editQueuedMessage(quoted.id);
    assert.equal(env.context.chatInput.value, 'why?');
    assert.equal(env.quote(), 'picked line');

    env.context.chatInput.value = '';
    env.context.setComposerQuote('');
    env.context.editQueuedMessage(plain.id);
    assert.equal(env.context.chatInput.value, 'plain');
    assert.equal(env.quote(), '');
});

test('deleting a conversation drops its waiting messages', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('orphan', []);
    env.context.dropMessageQueue('sess-a', 'agent-1');
    assert.equal(env.queue(), null);
    assert.equal(env.storage.has('cow_message_queues'), false);
});

test('waiting lists are kept per conversation', () => {
    const env = setup();
    env.setBusy(true);
    env.context.enqueueMessage('for a', []);

    env.context.sessionId = 'sess-b';
    env.context.renderMessageQueue();
    assert.equal(env.queueEl.classList.contains('hidden'), true);
    assert.equal(env.context.shouldQueueMessage('idle here'), false);

    env.context.sessionId = 'sess-a';
    env.context.renderMessageQueue();
    assert.equal(env.queueEl.classList.contains('hidden'), false);
});
