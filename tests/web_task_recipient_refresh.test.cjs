const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../channel/web/static/js/views/tasks-modal.js'), 'utf8');

test('refreshing contacts keeps the recipient already selected', async () => {
    const elements = {};
    const element = () => ({ value: '', _ddValue: '', classList: { toggle() {} }, querySelector: () => null, addEventListener() {} });
    const ctx = vm.createContext({
        document: { getElementById: id => elements[id] ??= element() },
        t: key => key,
        initDropdown: (el, options, value) => { el._ddValue = value; },
        getDropdownValue: el => el._ddValue,
        fetch: async () => ({ json: async () => ({ status: 'success', recipients: [
            { instance_id: 'office', receiver: 'alice' },
            { instance_id: 'office', receiver: 'bob' },
        ] }) }),
    });
    vm.runInContext(source, ctx);
    vm.runInContext("selectedTaskInstanceId = 'office'", ctx);
    elements['task-edit-receiver'] = { value: 'bob' };

    ctx.refreshTaskRecipients();
    await new Promise(resolve => setImmediate(resolve));

    assert.equal(elements['task-edit-receiver'].value, 'bob');
});
