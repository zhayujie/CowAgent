const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(
    path.join(__dirname, '..', 'channel/web/static/js/chat/workspace-selector.js'), 'utf8');
const start = source.indexOf('function _wsToast');
const end = source.indexOf('// Refresh the selector state', start);
assert.ok(start >= 0 && end > start, '_wsToast not found');

test('a toast never takes clicks meant for the composer under it', () => {
    let toast = null;
    let fade = null;
    const context = vm.createContext({
        document: {
            getElementById: () => toast,
            createElement: () => ({ style: {} }),
            body: { appendChild: el => { toast = el; } },
        },
        clearTimeout() {},
        setTimeout: fn => { fade = fn; },
    });
    vm.runInContext(source.slice(start, end), context);

    context._wsToast('Saved');
    assert.equal(toast.textContent, 'Saved');
    assert.equal(toast.style.opacity, '1');
    assert.match(toast.style.cssText, /pointer-events:\s*none/);

    // Fading only hides it: the element stays in the page, over the composer.
    fade();
    assert.equal(toast.style.opacity, '0');
});
