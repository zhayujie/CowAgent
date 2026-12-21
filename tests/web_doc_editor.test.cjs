const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../channel/web/static/js/doc-editor.js'), 'utf8');

function setup() {
    let textarea, confirm;
    const writes = [];
    const ctx = vm.createContext({
        document: { createElement: () => ({ addEventListener() {}, focus() {}, setSelectionRange() {} }) },
        t: key => key, _wsToast() {},
        showConfirmDialog: options => { confirm = options.onConfirm; },
    });
    vm.runInContext(source, ctx);
    const editor = ctx.createDocEditor({
        body: () => ({
            appendChild: el => { textarea = el; },
            querySelector: () => textarea,
        }),
        buttons: () => ({}),
        render: () => { textarea = null; },
        read: async doc => ({ editable: true, content: doc.content, mtime: doc.mtime }),
        write: (doc, content, mtime) => new Promise(resolve => writes.push({ doc, content, mtime, resolve })),
    });
    return {
        editor, writes, confirm: () => confirm(),
        async open(content, mtime) {
            editor.open({ content, mtime });
            await editor.start();
            return textarea;
        },
    };
}

test('the Save button keeps edits made during the write and advances the revision', async () => {
    const { editor, writes, open } = setup();
    const ta = await open('original', 1);
    ta.value = 'A';
    const first = editor.save();
    ta.value = 'AB';
    writes[0].resolve({ status: 'success', mtime: 2 });
    await first;

    assert.equal(editor.current().content, 'A');
    assert.equal(editor.isEditing(), true);
    assert.equal(editor.isDirty(), true);
    assert.equal(ta.value, 'AB');
    const second = editor.save();
    assert.equal(writes[1].content, 'AB');
    assert.equal(writes[1].mtime, 2);
    writes[1].resolve({ status: 'success', mtime: 3 });
    await second;
    assert.equal(editor.isEditing(), false);
    assert.equal(editor.current().content, 'AB');
});

test('an earlier save cannot close a replacement editor or change its revision', async () => {
    const { editor, writes, open } = setup();
    const first = await open('first', 1);
    first.value = 'edited';
    const pending = editor.save();
    const next = await open('second', 7);
    next.value = 'draft';
    writes[0].resolve({ status: 'success', mtime: 2 });
    await pending;
    assert.equal(editor.isDirty(), true);
    const save = editor.save({ keepEditing: true });
    assert.equal(writes[1].mtime, 7);
    writes[1].resolve({ status: 'success', mtime: 8 });
    await save;
    assert.equal(editor.isEditing(), true);
    assert.equal(editor.isDirty(), false);
});

test('a stale overwrite confirmation cannot force-save the next document', async () => {
    const { editor, writes, open, confirm } = setup();
    const first = await open('first', 1);
    first.value = 'edited';
    const pending = editor.save();
    writes[0].resolve({ code: 'conflict' });
    await pending;
    const next = await open('second', 7);
    next.value = 'draft';
    confirm();
    assert.equal(writes.length, 1);
});
