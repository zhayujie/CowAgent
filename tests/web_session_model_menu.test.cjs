const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const SRC = fs.readFileSync(
    path.join(__dirname, '..', 'channel/web/static/js/chat/session-settings.js'), 'utf8'
);

function renderMenu(model) {
    const menu = { innerHTML: '', classList: { add() {}, remove() {}, contains: () => true } };
    const context = vm.createContext({
        document: { getElementById: () => menu, addEventListener() {} },
        window: {},
        t: key => key,
        escapeHtml: s => String(s),
        localizedLabel: label => String(label),
        _wsAttr: s => String(s),
    });
    vm.runInContext(SRC, context);
    context.model = model;
    vm.runInContext('_modelMenu = () => menuEl; _sessCfg = { model };'.replace('menuEl', 'document.getElementById()'), context);
    vm.runInContext('renderModelMenu()', context);
    return [...menu.innerHTML.matchAll(/onclick="([^"]*)"/g)].map(m => m[1]);
}

const providers = [{ id: 'claudeAPI', label: 'Claude', models: ['model-a', 'model-b'] }];

test('clicking the pinned model again keeps the pin', () => {
    const clicks = renderMenu({ model: 'model-a', provider: 'claudeAPI', source: 'session', providers });
    assert.deepEqual(clicks, ['_closeComposerMenus()', "selectSessionModel('claudeAPI','model-b')"]);
});

test('clicking the inherited default pins it to the session', () => {
    const clicks = renderMenu({ model: 'model-a', provider: 'claudeAPI', source: 'global', providers });
    assert.deepEqual(clicks, [
        "selectSessionModel('claudeAPI','model-a')",
        "selectSessionModel('claudeAPI','model-b')",
    ]);
});
