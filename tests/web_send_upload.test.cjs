const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const CHAT = path.join(__dirname, '..', 'channel/web/static/js/chat');

// The composer with `text` and `files`, and whether a reply is running.
function setup({ text, files, busy = false, uploadingCount = 0 }) {
    const sent = [];
    const toasts = [];
    const context = vm.createContext({
        document: { getElementById: () => null },
        localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
        sessionId: 'a',
        activeAgentId: 'agent',
        sessionActiveRequest: {},
        runtimeSessionKey: sid => `agent::${sid}`,
        chatInput: { value: text },
        pendingAttachments: files,
        uploadingCount,
        inputHistory: [],
        historyIdx: -1,
        historySavedDraft: '',
        t: key => key,
        escapeHtml: s => s,
        _wsToast: msg => toasts.push(msg),
        setTimeout: () => 0,
    });
    for (const name of ['resetComposerHeight', 'renderAttachmentPreview', 'saveComposerDraft', 'updateSendBtnState']) {
        context[name] = () => {};
    }
    for (const name of ['send-queue.js', 'send.js']) {
        vm.runInContext(fs.readFileSync(path.join(CHAT, name), 'utf8'), context);
    }
    context.dispatchMessage = (message, attachments) => sent.push({ message, files: attachments.map(a => a.file_path) });
    if (busy) context.sessionActiveRequest['agent::a'] = 'req';
    return { context, sent, toasts, composer: () => [context.chatInput.value, context.pendingAttachments.length] };
}

const uploading = () => ({ file_name: 'notes.txt', file_type: 'file', _uploading: true });

test('a message waits in the composer until its file is uploaded', () => {
    const file = uploading();
    const env = setup({ text: 'Summarize this', files: [file] });
    env.context.sendMessage();
    assert.deepEqual(env.sent, []);
    assert.deepEqual(env.toasts, ['queue_uploading']);
    assert.deepEqual(env.composer(), ['Summarize this', 1]);

    delete file._uploading;
    file.file_path = '/tmp/notes.txt';
    env.context.sendMessage();
    assert.deepEqual(env.sent, [{ message: 'Summarize this', files: ['/tmp/notes.txt'] }]);
    assert.deepEqual(env.composer(), ['', 0]);
});

for (const command of ['/cancel', '/steer use the second table']) {
    test(`${command.split(' ')[0]} does not wait for an upload, which stays in the composer`, () => {
        const env = setup({ text: command, files: [uploading()], busy: true });
        env.context.sendMessage();
        assert.deepEqual(env.sent, [{ message: command, files: [] }]);
        assert.deepEqual(env.composer(), ['', 1]);
    });
}

test('an upload of another chat does not hold back a message that waits for the reply', () => {
    const env = setup({ text: 'And then?', files: [], busy: true, uploadingCount: 1 });
    env.context.sendMessage();
    assert.deepEqual(env.toasts, []);
    assert.equal(vm.runInContext("messageQueues['agent::a'].items[0].text", env.context), 'And then?');
});
