const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ROOT = path.join(__dirname, '..');
const read = rel => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const STATUS_SRC = read('channel/web/static/js/chat/session-status.js');
const NOTIFY_SRC = read('channel/web/static/js/chat/scheduler-notify.js');

function setup() {
    const store = {};
    const noop = () => {};
    const context = vm.createContext({
        sessionId: 'open',
        activeAgentId: 'agent-1',
        currentView: 'chat',
        sessionActiveRequest: {},
        pendingAttachments: [],
        chatInput: { value: '', addEventListener: noop },
        window: { addEventListener: noop },
        document: { hidden: false, hasFocus: () => true, addEventListener: noop, querySelectorAll: () => [] },
        localStorage: {
            getItem: k => (k in store ? store[k] : null),
            setItem: (k, v) => { store[k] = String(v); },
        },
        Date,
        JSON,
        Math,
        setTimeout: () => 0,
        clearTimeout: noop,
        renderAttachmentPreview: noop,
        updateSendBtnState: noop,
        autoResizeComposer: noop,
        claimScheduledRunNotify: () => true,
        forceScheduledNotification: noop,
        sessionTitleOf: () => '',
        firstLineSnippet: s => s,
        _someTabOwnsManualRun: () => false,
        _manualRunOrigin: {},
        t: key => key,
    });
    context.runtimeSessionKey = (sid, agentId = context.activeAgentId) => `${agentId}::${sid}`;
    vm.runInContext(STATUS_SRC, context);
    vm.runInContext(NOTIFY_SRC, context);
    vm.runInContext('refreshSessionStatus = () => {};', context);
    const status = sid => vm.runInContext(`sessionStatusOf(${JSON.stringify(sid)}, 'agent-1')`, context);
    const notify = run => vm.runInContext(`maybeNotifyScheduledRun(${JSON.stringify(run)})`, context);
    const open = sid => vm.runInContext(`sessionId = ${JSON.stringify(sid)}; clearViewingUnread();`, context);
    const mark = sid => vm.runInContext(`markSessionUnread(${JSON.stringify(sid)}, 'agent-1')`, context);
    return { status, notify, open, mark };
}

const now = () => Math.floor(Date.now() / 1000);

test('a finished run the poll returns again does not mark its chat unread again', () => {
    const { status, notify, open } = setup();
    const run = { run_id: 'r1', session_id: 'other', agent_id: 'agent-1', status: 'done', ended_at: now() - 5 };
    notify(run);
    assert.equal(status('other'), 'unread');
    open('other');
    open('open');
    notify(run);
    assert.equal(status('other'), '');
});

test('a result that ended before the chat was opened does not bring the dot back', () => {
    const { status, notify, open, mark } = setup();
    mark('other');
    assert.equal(status('other'), 'unread');
    open('other');
    open('open');
    notify({ run_id: 'r2', session_id: 'other', agent_id: 'agent-1', status: 'done', ended_at: now() - 5 });
    assert.equal(status('other'), '');
});

test('a result that ends after the chat was last opened marks it unread', () => {
    const { status, notify, open } = setup();
    open('other');
    open('open');
    notify({ run_id: 'r3', session_id: 'other', agent_id: 'agent-1', status: 'done', ended_at: now() + 5 });
    assert.equal(status('other'), 'unread');
});
