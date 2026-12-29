const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'channel/web/static/js/workspace.js'), 'utf8');

function setup() {
    const doc = { readyState: 'complete', addEventListener() {}, getElementById() { return null; } };
    const context = vm.createContext({
        document: doc,
        window: { addEventListener() {}, document: doc },
        localStorage: { getItem() { return null; }, setItem() {} },
        t: k => k,
        escapeHtml: s => String(s),
    });
    vm.runInContext(SRC, context);
    return context;
}

const { injectFileChips } = setup();
/** The paths a rendered reply offers as chips. */
const chips = html => [...injectFileChips(html).matchAll(/data-path="([^"]*)"/g)].map(m => m[1]);

test('a path becomes one whole chip in every supported alphabet', () => {
    for (const file of [
        'отчёты/итоги.md',
        '/home/anna/Документы/2026/report.md',
        'C:\\Users\\Müller\\Berichte\\bericht.docx',
        'informes/año_2026.pdf',
        'αναφορές/σύνοψη.md',
        'báo_cáo/tổng_kết.md',
        '보고서/요약.md',
    ]) {
        assert.deepEqual(chips(`<li>Saved: ${file}</li>`), [file]);
        // macOS hands out names with their accents and jamo decomposed.
        assert.deepEqual(chips(`<p>(${file.normalize('NFD')}), done</p>`), [file.normalize('NFD')]);
    }
});

test('a word right behind the path stays outside the chip', () => {
    assert.deepEqual(chips('<p>보고서/요약.md에 저장했습니다</p>'), ['보고서/요약.md']);
});

test('the end of a URL with such letters is not a path', () => {
    assert.deepEqual(chips('<p>https://пример.рф/документы/2026/a.pdf</p>'), []);
});

test('Latin and Chinese paths, glued words and prose are read as before', () => {
    assert.deepEqual(chips('<p>已保存到 报告/总结.md，另见 ~/cow/a-v3.html</p>'), ['报告/总结.md', '~/cow/a-v3.html']);
    assert.deepEqual(chips('<p>ファイルはreports/summary.mdに保存しました</p>'), ['reports/summary.md']);
    assert.deepEqual(chips('<p>حفظته في reports/a.md وreports/b.md</p>'), ['reports/a.md', 'reports/b.md']);
    assert.deepEqual(chips('<p>открой отчёт.md, и/или 12/05/2026, версия 1.2/1.3</p>'), []);
    assert.deepEqual(chips('<pre>отчёты/итоги.md</pre><code>отчёты/итоги.md</code>'), []);
});
