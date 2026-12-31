const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const read = file => fs.readFileSync(path.join(__dirname, '..', 'channel/web/static/js', file), 'utf8');
const between = (src, from, to) => {
    const start = src.indexOf(from);
    const end = src.indexOf(to, start);
    assert.ok(start >= 0 && end > start, `${from} not found`);
    return src.slice(start, end);
};

// The writer's conversation is open, with an unsaved edit in the preview panel.
function setup() {
    const page = { dirty: true, dialog: null, invited: [], stored: {} };
    const node = () => ({
        dataset: {}, style: {}, classList: { add() {}, remove() {}, toggle() {} },
        appendChild() {}, querySelectorAll: () => [],
    });
    const context = vm.createContext({
        sessionId: 'open', activeAgentId: 'writer', defaultAgentId: 'writer',
        sessionActiveRequest: {}, historyEpoch: 0, currentView: 'chat', sessionPanelOpen: true,
        messagesDiv: node(), appConfig: {}, APPEARANCE: { name: 'CowAgent' },
        localStorage: { setItem: (key, value) => { page.stored[key] = value; } },
        document: { getElementById: node, createElement: node, querySelectorAll: () => [] },
        enabledAgents: () => [{ id: 'writer' }, { id: 'research' }],
        activeSessionStorageKey: () => 'session', runtimeSessionKey: sid => sid,
        generateSessionId: () => 'fresh', escapeHtml: s => s, t: key => key,
        mdEditorGuard: () => true,
        wsEditorDirty: () => page.dirty,
        wsDiscardEditState: () => { page.dirty = false; },
        showConfirmDialog: options => { page.dialog = options; },
        setTeamMembers: async ids => { page.invited.push([context.sessionId, ...ids]); },
    });
    for (const name of ['swapComposerDraft', 'updateEditButtonsState', 'refreshWorkspaceSelector',
        'refreshSessionSettings', 'stopBotSpeech', 'resetChatScrollForSession', 'loadHistory', 'startPolling',
        'resetSendBtnSendMode', '_isMobileView', 'renderComposerIdentity', 'clearViewingUnread',
        'refreshModelSetup', 'loadSessionList', 'navigateTo']) {
        context[name] = () => {};
    }
    vm.runInContext(between(read('workspace.js'), 'function wsGuardUnsaved', '/**'), context);
    vm.runInContext(between(read('views/sessions.js'), 'function switchSession', '// In-place rename'), context);
    vm.runInContext(between(read('views/agents.js'), 'function startChatWithAgent', 'function conversationHasMessages'), context);
    vm.runInContext(read('chat/new-chat.js'), context);
    return { page, context };
}

const ways = {
    'opening a conversation from the list': { start: c => c.switchSession('other', 'research'), opens: 'other' },
    'a new chat with another Agent': { start: c => c.startSoloChat('research'), opens: 'fresh' },
    'Chat on the Agents page': { start: c => c.startChatWithAgent('research'), opens: 'fresh' },
    'a new team chat': {
        start: c => {
            vm.runInContext("_teamChatPicks = ['research', 'writer']", c);
            c.startTeamChat();
        },
        opens: 'fresh', invited: [['fresh', 'writer']],
    },
};

for (const [name, { start, opens, invited = [] }] of Object.entries(ways)) {
    test(`${name} leaves the open one alone until its unsaved edit is settled`, () => {
        const { page, context } = setup();
        start(context);
        assert.ok(page.dialog, 'asks about the unsaved edit');
        assert.equal(context.sessionId, 'open');
        assert.equal(context.activeAgentId, 'writer');
        assert.deepEqual(page.stored, {});
        assert.deepEqual(page.invited, []);

        page.dialog.onConfirm();
        assert.equal(context.sessionId, opens);
        assert.equal(context.activeAgentId, 'research');
        assert.equal(page.stored.cow_active_agent, 'research');
        assert.deepEqual(page.invited, invited);
    });
}
