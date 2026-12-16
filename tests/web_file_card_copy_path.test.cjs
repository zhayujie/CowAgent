const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ROOT = path.join(__dirname, '..');
const SRC = fs.readFileSync(
    path.join(ROOT, 'channel/web/static/js/workspace.js'), 'utf8'
);

function setup(opts = {}) {
    const toasts = [];
    const copied = [];
    const docListeners = {};
    const doc = {
        readyState: 'complete',
        addEventListener(name, fn) { (docListeners[name] ||= []).push(fn); },
        getElementById() { return null; },
        querySelectorAll() { return []; },
        createElement() {
            return {
                style: {},
                classList: { add() {}, remove() {}, toggle() {} },
                appendChild() {}, remove() {},
            };
        },
        body: { appendChild() {}, style: {} },
    };
    const context = vm.createContext({
        document: doc,
        window: { addEventListener() {}, document: doc },
        localStorage: { getItem() { return null; }, setItem() {} },
        CSS: { escape: s => s },
        t: k => k,
        escapeHtml: s => String(s),
        console,
        _wsToast: msg => toasts.push(msg),
        copyToClipboard: text => {
            if (opts.copyRejects) return Promise.reject(new Error('denied'));
            copied.push(text);
            return Promise.resolve();
        },
        openInPreview() {},
        sessionId: 'sess-1',
        activeAgentId: 'agent-1',
        fetch: async () => ({
            json: async () => ({
                status: 'success',
                file: { abs_path: opts.resolvedAbs || '' },
            }),
        }),
    });
    vm.runInContext(SRC, context);
    return { context, toasts, copied, docListeners };
}

function cardEvent(action, meta) {
    const card = {
        dataset: { file: JSON.stringify(meta) },
        closest: () => null,
    };
    const actionNode = { dataset: { action } };
    const target = {
        closest(sel) {
            if (sel === '.file-card') return card;
            if (sel === '[data-action]') return actionNode;
            return null;
        },
    };
    return { target, preventDefault() {} };
}

test('a file card renders a copy-full-path button beside its other actions', () => {
    const env = setup();
    const html = env.context.renderFileCard({
        file_name: 'make_bilingual_receipt.py',
        rel_path: 'tasks/FDH-DOWNLOAD-20261214/make_bilingual_receipt.py',
        abs_path: 'C:\\Users\\Shinemind\\cow\\agents\\executor\\tasks\\FDH-DOWNLOAD-20261214\\make_bilingual_receipt.py',
        kind: 'code',
        size: 9318,
    });
    assert.match(html, /data-action="copy-path"/);
    assert.match(html, /fa-copy/);
    assert.match(html, /data-action="preview"/);
    assert.match(html, /data-action="download"/);
    assert.match(html, /data-action="artifacts"/);
});

test('clicking copy-path copies the stored absolute path and confirms it', async () => {
    const env = setup();
    const abs = 'C:\\Users\\Shinemind\\cow\\agents\\executor\\tasks\\FDH-DOWNLOAD-20261214\\make_bilingual_receipt.py';
    const ev = cardEvent('copy-path', { file_name: 'make_bilingual_receipt.py', rel_path: 'tasks/x/make_bilingual_receipt.py', abs_path: abs });
    await env.docListeners.click[0](ev);
    assert.deepEqual(env.copied, [abs]);
    assert.deepEqual(env.toasts, ['ws_path_copied']);
});

test('without a stored abs_path the card resolves it before copying', async () => {
    const resolved = 'C:\\workspace\\report.md';
    const env = setup({ resolvedAbs: resolved });
    const ev = cardEvent('copy-path', { file_name: 'report.md', rel_path: 'report.md', abs_path: '' });
    await env.docListeners.click[0](ev);
    assert.deepEqual(env.copied, [resolved]);
    assert.deepEqual(env.toasts, ['ws_path_copied']);
});

test('a path that cannot be resolved or copied reports failure instead of doing nothing', async () => {
    const env = setup({ resolvedAbs: '' });
    const ev = cardEvent('copy-path', { file_name: 'gone.md', rel_path: 'gone.md', abs_path: '' });
    await env.docListeners.click[0](ev);
    assert.deepEqual(env.copied, []);
    assert.deepEqual(env.toasts, ['ws_copy_path_failed']);

    const env2 = setup({ copyRejects: true });
    const ev2 = cardEvent('copy-path', { file_name: 'a.md', rel_path: 'a.md', abs_path: '/tmp/a.md' });
    await env2.docListeners.click[0](ev2);
    assert.deepEqual(env2.toasts, ['ws_copy_path_failed']);
});
