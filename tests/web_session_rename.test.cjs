const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function rename(agentId) {
    let request;
    const events = {};
    const input = {
        focus() {}, select() {}, replaceWith() {},
        addEventListener(name, fn) { events[name] = fn; },
    };
    const title = { textContent: 'Draft', replaceWith() {} };
    const row = {
        dataset: { agentId },
        querySelector: selector => selector === '.session-title' ? title : null,
    };
    const storage = { cow_active_agent: 'writer', cow_session_id: 'current' };
    const context = vm.createContext({
        Headers, defaultAgentId: 'writer',
        APPEARANCE: { name: 'CowAgent' },
        localStorage: { getItem: key => storage[key] },
        document: {
            readyState: 'complete', addEventListener() {},
            getElementById: id => ['chat-messages', 'send-btn', 'file-input', 'folder-input'].includes(id)
                ? { addEventListener() {} } : null,
            querySelector: () => row,
            createElement: tag => tag === 'input' ? input : {},
        },
        async fetch(url, options) {
            request = { url, body: JSON.parse(options.body) };
            return { json: async () => ({ status: 'success' }) };
        },
    });
    // Run the real fetch wrapper so missing fields default to the active Agent.
    context.window = context;
    for (const file of ['chat/state.js', 'views/sessions.js']) {
        vm.runInContext(fs.readFileSync(path.join(__dirname, '../channel/web/static/js', file), 'utf8'), context);
    }
    context.renameSession('other');
    input.value = 'Field notes';
    events.blur();
    return request;
}

test('a sidebar rename targets the session owner even when another Agent is active', () => {
    const { url, body } = rename('research');
    assert.deepEqual(body, { title: 'Field notes', agent_id: 'research' });
    assert.equal(url, '/api/sessions/other?agent_id=research');
});

test('a session row without an owner still uses the active Agent', () => {
    const { url, body } = rename();
    assert.equal(body.agent_id, 'writer');
    assert.equal(url, '/api/sessions/other?agent_id=writer');
});
