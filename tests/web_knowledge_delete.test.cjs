const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function setup(timer = setTimeout) {
    const nodes = {};
    const element = () => ({
        classList: {add() {}, remove() {}, toggle() {}}, children: [],
        append(...children) { this.children.push(...children); },
        addEventListener(type, callback) { this[type] = callback; },
        removeEventListener(type) { delete this[type]; },
    });
    const requests = [], deletes = [];
    let respond;
    const context = vm.createContext({
        document: {createElement: element, getElementById: id => nodes[id] ||= element()},
        localStorage: {getItem: () => 'bravo'}, activeAgentId: 'alpha', currentView: 'knowledge',
        createDocEditor: () => ({guard: () => true}), t: key => key,
        AbortController, setTimeout: timer, clearTimeout,
        fetch(url, opts) {
            requests.push(JSON.parse(opts.body));
            return new Promise((resolve, reject) => {
                respond = data => resolve({json: async () => data});
                opts.signal.addEventListener('abort', () => reject(new Error('aborted')));
            });
        },
    });
    for (const file of ['core/confirm.js', 'views/knowledge.js']) {
        vm.runInContext(fs.readFileSync(path.join(__dirname, '../channel/web/static/js', file), 'utf8'), context);
    }
    context.dispatchKnowledgeAction = (action, payload) => deletes.push([action, payload.paths[0]]);
    context.deleteKnowledgeDocument('guide.md');
    return {
        context, requests, deletes, ok: nodes['confirm-dialog-ok'], cancel: nodes['confirm-dialog-cancel'],
        message: nodes['confirm-dialog-message'],
        async answer(data) { respond(data); await new Promise(resolve => setImmediate(resolve)); },
    };
}

test('check the viewed Agent before enabling the existing delete action', async () => {
    const ui = setup();
    assert.deepEqual(ui.requests, [{action: 'document_references', agent_id: 'bravo', payload: {path: 'guide.md'}}]);
    assert.equal(ui.ok.disabled, true);
    ui.ok.click();
    assert.deepEqual(ui.deletes, []);
    await ui.answer({status: 'success', payload: {paths: ['notes/<draft>.md'], count: 1, complete: true}});
    assert.match(JSON.stringify(ui.message), /notes\/<draft>.md/);
    assert.equal(ui.ok.disabled, false);
    assert.deepEqual(ui.deletes, []);
    ui.ok.click();
    assert.deepEqual(ui.deletes, [['delete_documents', 'guide.md']]);
});

test('a cancelled check cannot enable or update the next dialog', async () => {
    const ui = setup();
    const first = ui.answer({status: 'success', payload: {paths: ['old.md'], count: 1, complete: true}});
    ui.cancel.click();
    ui.context.deleteKnowledgeDocument('next.md');
    await first;
    assert.equal(ui.ok.disabled, true);
    assert.doesNotMatch(JSON.stringify(ui.message), /old\.md/);
    await ui.answer({status: 'success', payload: {paths: [], count: 0, complete: true}});
    assert.equal(ui.ok.disabled, false);
    ui.cancel.click();
    assert.deepEqual(ui.deletes, []);
});

test('failed checks are visible and a changed Agent cannot delete the old target', async () => {
    const ui = setup();
    await ui.answer({status: 'error'});
    assert.match(JSON.stringify(ui.message), /knowledge_references_incomplete/);
    assert.equal(ui.ok.disabled, false);
    vm.runInContext("knowledgeAgentId = 'charlie'", ui.context);
    ui.ok.click();
    assert.deepEqual(ui.deletes, []);
});

test('a partial result shows the known pages and an explicit warning', async () => {
    const ui = setup();
    const paths = ['a.md', 'b.md', 'c.md', 'd.md', 'e.md'];
    await ui.answer({status: 'success', payload: {paths, count: 7, complete: false}});
    const details = ui.message.children[0];
    assert.equal(details.textContent, 'knowledge_references_partial');
    assert.deepEqual(details.children.slice(0, 5).map(node => node.textContent), paths);
    assert.equal(details.children[5], 'knowledge_references_more');
    assert.equal(details.children[6].textContent, 'knowledge_references_incomplete');
    ui.cancel.click();
    assert.deepEqual(ui.deletes, []);
});

test('a timeout allows an explicit confirmation without initiating deletion', async () => {
    let expire;
    const ui = setup(callback => { expire = callback; });
    expire();
    await new Promise(resolve => setImmediate(resolve));
    assert.match(JSON.stringify(ui.message), /knowledge_references_incomplete/);
    assert.equal(ui.ok.disabled, false);
    assert.deepEqual(ui.deletes, []);
    ui.ok.click();
    assert.deepEqual(ui.deletes, [['delete_documents', 'guide.md']]);
});

test('opening a different document invalidates a pending confirmation', async () => {
    const ui = setup();
    vm.runInContext('_knowledgeDocumentRequest = {}', ui.context);
    await ui.answer({status: 'success', payload: {paths: [], count: 0, complete: true}});
    assert.equal(ui.ok.click, undefined);
    assert.deepEqual(ui.deletes, []);
});

test('replacing a preview with an ordinary confirmation restores its controls', async () => {
    const ui = setup();
    let confirmed = false;
    ui.context.showConfirmDialog({message: 'Continue?', onConfirm: () => { confirmed = true; }});
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(ui.message.textContent, 'Continue?');
    assert.equal(ui.ok.disabled, false);
    ui.ok.click();
    assert.equal(confirmed, true);
    assert.deepEqual(ui.deletes, []);
});
