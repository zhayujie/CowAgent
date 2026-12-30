const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const JS = path.join(__dirname, '..', 'channel/web/static/js');

function load(file, name) {
    const src = fs.readFileSync(path.join(JS, file), 'utf8');
    const start = src.indexOf(`function ${name}(`);
    assert.notEqual(start, -1, `${name} not found in ${file}`);
    const context = vm.createContext({
        _toWebUrl: p => `/api/file?path=${encodeURIComponent(p)}`,
        _buildImageHtml: url => `<img src="${url}">`,
        _buildVideoHtml: url => `<video src="${url}"></video>`,
        escapeHtml: s => String(s),
    });
    vm.runInContext(src.slice(start, src.indexOf('\n}\n', start) + 3), context);
    return context[name];
}

for (const [type, file] of [['image', '/w/a.png'], ['video', '/w/a.mp4'], ['file', 'https://x.test/a.zip']]) {
    test(`a sent ${type} is marked as a sent file in the replayed steps`, () => {
        const render = load('chat/render.js', '_renderSentFileFromToolResult');
        const html = render({ result: JSON.stringify({ type: 'file_to_send', file_type: type, path: file }) });
        assert.match(html, /^<div class="agent-step agent-sent-file">/);
    });
}

test('a tool result that sent nothing renders no file', () => {
    const render = load('chat/render.js', '_renderSentFileFromToolResult');
    assert.equal(render({ result: '{"output": "ok"}' }), '');
});

test('the task page moves sent files, in order, out of the folded steps', () => {
    const lift = load('views/task-detail.js', 'liftSentFiles');
    const node = id => ({ id, removed: [], classList: { remove(c) { this.owner.removed.push(c); } } });
    const files = ['one', 'two'].map(node);
    files.forEach(f => { f.classList.owner = f; });
    const media = { children: ['card'], appendChild(el) { this.children.push(el.id); } };
    lift({
        querySelector: sel => (sel === '.media-content' ? media : null),
        querySelectorAll: sel => (sel === '.agent-steps > .agent-sent-file' ? files : []),
    });
    assert.deepEqual(media.children, ['card', 'one', 'two']);
    assert.deepEqual(files.map(f => f.removed), [['agent-step'], ['agent-step']]);
});

test('every replayed reply on the task page goes through it', () => {
    const src = fs.readFileSync(path.join(JS, 'views/task-detail.js'), 'utf8');
    const body = src.slice(src.indexOf('function boardAgentItem('), src.indexOf('function liftSentFiles('));
    assert.match(body, /liftSentFiles\(box\)/);
});
