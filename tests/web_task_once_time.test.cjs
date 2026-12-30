const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../channel/web/static/js/views/tasks-modal.js'), 'utf8');

const ctx = vm.createContext({ document: { getElementById: () => ({ addEventListener() {} }) } });
vm.runInContext(source, ctx);

test('a stored time without seconds still fills the editor', () => {
    assert.equal(ctx.formatTaskDateTimeLocal('2030-06-03T09:30', ''), '2030-06-03T09:30:00');
});

test('seconds are kept when the stored time has them', () => {
    assert.equal(ctx.formatTaskDateTimeLocal('2030-06-03T09:30:15', ''), '2030-06-03T09:30:15');
});
