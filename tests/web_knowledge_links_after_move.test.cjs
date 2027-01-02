const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '..', 'channel/web/static/js/views/knowledge.js'), 'utf8');
const start = source.indexOf('async function dispatchKnowledgeAction');
const dispatch = source.slice(start, source.indexOf('function _setKnowledgeStatus', start));

// entities/deepseek.md is on screen while the action runs; returns what is read again.
async function run(action, payload, editing = false) {
    const opened = [];
    const context = vm.createContext({
        currentLang: 'en', _knowledgeState: {}, _knowledgeCurrentFile: 'entities/deepseek.md',
        viewingKnowledgeAgentId: () => 'default', _knowledgeResultMessage: () => '',
        _setKnowledgeStatus: () => {}, _refreshKnowledgeTree: async () => {}, _remapKnowledgeFolders: () => {},
        fetch: async () => ({ json: async () => ({ status: 'success', payload }) }),
        knowledgeEditor: { isEditing: () => editing },
        openKnowledgeFile: file => opened.push(file),
    });
    vm.runInContext(dispatch, context);
    await context.dispatchKnowledgeAction(action, {});
    return opened;
}

const rename = ['rename_category', { old_path: 'concepts', path: 'ideas' }];
const move = ['move_documents', { results: [{ path: 'concepts/moe.md', moved: true, target: 'ideas/moe.md' }] }];

test('the page on screen is read again after a rename or a move, for its new links', async () => {
    assert.deepEqual(await run(...rename), ['entities/deepseek.md']);
    assert.deepEqual(await run(...move), ['entities/deepseek.md']);
});

test('a page being edited is left alone', async () => {
    assert.deepEqual(await run(...rename, true), []);
    assert.deepEqual(await run(...move, true), []);
});

test('other actions do not read it again', async () => {
    assert.deepEqual(await run('create_category', { path: 'new' }), []);
});
