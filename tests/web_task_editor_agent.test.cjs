const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../channel/web/static/js/views/tasks-modal.js'), 'utf8');

function agentFor(picker, ownAgent) {
    const ctx = vm.createContext({
        document: { getElementById: id => id === 'task-edit-agent'
            ? picker : { classList: { contains: () => false }, addEventListener() {} } },
        getDropdownValue: el => el._ddValue,
        agentCatalog: [{ id: 'main' }, { id: 'helper' }],
        activeAgentId: 'main',
        defaultAgentId: 'main',
    });
    vm.runInContext(source, ctx);
    ctx.task = { agent_id: ownAgent, action: { channel_type: 'web', receiver: '' } };
    vm.runInContext('currentEditingTask = task', ctx);
    return ctx.taskConsoleAgentId();
}

test('a picker left over from the previous task does not override the task Agent', () => {
    assert.equal(agentFor({ dataset: {}, _ddValue: 'main' }, 'helper'), 'helper');
});

test('a choice made in the filled picker still wins', () => {
    assert.equal(agentFor({ dataset: { ready: '1' }, _ddValue: 'main' }, 'helper'), 'main');
});
