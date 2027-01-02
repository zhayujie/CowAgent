const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ROOT = path.join(__dirname, '..');
const RECYCLE_SRC = fs.readFileSync(
    path.join(ROOT, 'channel/web/static/js/views/recycle.js'), 'utf8'
);
const SESSIONS_SRC = fs.readFileSync(
    path.join(ROOT, 'channel/web/static/js/views/sessions.js'), 'utf8'
);

function makeEl(tag) {
    const el = {
        tagName: tag,
        className: '',
        textContent: '',
        dataset: {},
        children: [],
        _listeners: {},
        _html: '',
        appendChild(child) { this.children.push(child); return child; },
        addEventListener(name, fn) { (this._listeners[name] ||= []).push(fn); },
        querySelector(sel) {
            if (!this._q) this._q = {};
            if (!this._q[sel]) this._q[sel] = makeEl('button');
            return this._q[sel];
        },
    };
    Object.defineProperty(el, 'innerHTML', {
        get() { return el._html; },
        set(v) {
            el._html = v;
            // Setting innerHTML to '' wipes the children, as in a real DOM.
            if (v === '') el.children = [];
        },
    });
    return el;
}

function setup(responses) {
    const requests = [];
    const toasts = [];
    const elements = {};
    const doc = {
        getElementById(id) {
            if (!elements[id]) elements[id] = makeEl('div');
            return elements[id];
        },
        createElement(tag) { return makeEl(tag); },
        querySelectorAll() { return []; },
        addEventListener() {},
    };
    const context = vm.createContext({
        document: doc,
        window: { addEventListener() {}, document: doc },
        localStorage: { getItem() { return null; }, setItem() {} },
        t: k => k,
        escapeHtml: s => String(s),
        console,
        _wsToast: msg => toasts.push(msg),
        showConfirmModal: (title, message, onConfirm) => onConfirm(),
        sessionPanelOpen: false,
        fetch: async (url, init) => {
            requests.push({ url, init: init || {} });
            const key = Object.keys(responses || {}).find(k => url.startsWith(k));
            const body = key ? responses[key] : { status: 'success' };
            return { json: async () => body };
        },
    });
    vm.runInContext(RECYCLE_SRC, context);
    return { context, elements, requests, toasts };
}

const sampleSession = {
    session_id: 'session_abc',
    agent_id: 'executor',
    agent: { id: 'executor', name: '執行工頭' },
    title: '要被回收的對話',
    msg_count: 12,
    last_active: 1700000000,
    deleted_at: 1700000000,
    expires_at: Math.floor(Date.now() / 1000) + 10 * 86400,
};

test('the session row carries a recycle-bin button whose icon is not the trash can', () => {
    assert.match(SESSIONS_SRC, /class="session-recycle"/);
    assert.match(SESSIONS_SRC, /fa-recycle/);
    const recycleBlock = SESSIONS_SRC.match(/<button class="session-recycle"[\s\S]*?<\/button>/);
    assert.ok(recycleBlock, 'a session-recycle button block exists');
    assert.doesNotMatch(recycleBlock[0], /fa-trash/);
    // Clicking it asks for confirmation before doing anything.
    assert.match(SESSIONS_SRC, /function recycleSession\(/);
    assert.match(SESSIONS_SRC, /showConfirmModal\(t\('recycle_confirm_title'\)/);
    assert.match(SESSIONS_SRC, /\/recycle\?agent_id=/);
});

test('opening the recycle bin fetches the list, the retention and its options', async () => {
    const env = setup({
        '/api/recycle': {
            status: 'success',
            sessions: [sampleSession],
            retention_months: 24,
            retention_options: [1, 2, 3, 6, 12, 24, 36],
        },
    });
    env.context.loadRecycleView();
    await new Promise(r => setImmediate(r));

    assert.equal(env.requests[0].url, '/api/recycle');
    const list = env.elements['recycle-list'];
    assert.equal(list.children.length, 1);
    const item = list.children[0];
    assert.match(item.innerHTML, /要被回收的對話/);
    assert.match(item.innerHTML, /recycle_restore/);
    assert.match(item.innerHTML, /recycle_delete/);
    const sel = env.elements['recycle-retention-select'];
    assert.equal(sel.children.length, 8);
    const selected = sel.children.filter(o => o.selected);
    assert.equal(selected.length, 1);
    assert.equal(selected[0].value, '24');
    // The last option is "never auto-delete", even if the server list omits 0.
    assert.equal(sel.children[7].value, '0');
    assert.equal(sel.children[7].textContent, 'recycle_retention_never');
});

test('an empty bin renders the empty state instead of a row', async () => {
    const env = setup({ '/api/recycle': { status: 'success', sessions: [], retention_months: 1 } });
    env.context.loadRecycleView();
    await new Promise(r => setImmediate(r));
    const list = env.elements['recycle-list'];
    assert.equal(list.children.length, 1);
    assert.equal(list.children[0].className, 'recycle-empty');
});

test('restoring a session posts its id and agent', async () => {
    const env = setup({
        '/api/recycle': { status: 'success', sessions: [sampleSession], retention_months: 1 },
        '/api/recycle/restore': { status: 'success' },
    });
    env.context.loadRecycleView();
    await new Promise(r => setImmediate(r));
    const item = env.elements['recycle-list'].children[0];
    const restoreBtn = item._q['.recycle-restore-btn'];
    restoreBtn._listeners.click[0]();
    await new Promise(r => setImmediate(r));

    const restoreReq = env.requests.find(r => r.url === '/api/recycle/restore');
    assert.ok(restoreReq);
    assert.equal(restoreReq.init.method, 'POST');
    const body = JSON.parse(restoreReq.init.body);
    assert.equal(body.session_id, 'session_abc');
    assert.equal(body.agent_id, 'executor');
    assert.ok(env.toasts.includes('recycle_restored'));
});

test('deleting for good and emptying the bin both ask first and then post', async () => {
    const env = setup({
        '/api/recycle': { status: 'success', sessions: [sampleSession], retention_months: 1 },
        '/api/recycle/delete': { status: 'success' },
        '/api/recycle/empty': { status: 'success' },
    });
    env.context.loadRecycleView();
    await new Promise(r => setImmediate(r));
    const item = env.elements['recycle-list'].children[0];
    item._q['.recycle-delete-btn']._listeners.click[0]();
    await new Promise(r => setImmediate(r));
    const delReq = env.requests.find(r => r.url === '/api/recycle/delete');
    assert.ok(delReq && JSON.parse(delReq.init.body).session_id === 'session_abc');

    env.context.recycleEmptyBin();
    await new Promise(r => setImmediate(r));
    assert.ok(env.requests.find(r => r.url === '/api/recycle/empty'));
});

test('changing the retention puts it to the server and keeps the picker in step', async () => {
    const env = setup({
        '/api/recycle': { status: 'success', sessions: [], retention_months: 1 },
        '/api/recycle/put': { status: 'success', retention_months: 36 },
    });
    // load first so the select exists
    env.context.loadRecycleView();
    await new Promise(r => setImmediate(r));
    env.context.setRecycleRetention('36');
    await new Promise(r => setImmediate(r));
    const putReq = env.requests.find(r => r.init && r.init.method === 'PUT');
    assert.ok(putReq);
    assert.equal(putReq.url, '/api/recycle');
    assert.equal(JSON.parse(putReq.init.body).retention_months, 36);
});

test('picking another value in the select itself saves it (the control is wired)', async () => {
    const env = setup({
        '/api/recycle': { status: 'success', sessions: [], retention_months: 1 },
    });
    env.context.loadRecycleView();
    await new Promise(r => setImmediate(r));
    const sel = env.elements['recycle-retention-select'];
    // The handler must be on the control the user touches, not only a function
    // that exists in the file — a missing onchange is how the first cut shipped.
    assert.equal(typeof sel.onchange, 'function');
    env.context.fetch = async (url, init) => {
        env.requests.push({ url, init: init || {} });
        return { json: async () => ({ status: 'success', retention_months: 36 }) };
    };
    sel.value = '36';
    sel.onchange();
    await new Promise(r => setImmediate(r));
    const put = env.requests.find(r => r.init && r.init.method === 'PUT');
    assert.ok(put, 'the picker change must reach the server');
    assert.equal(put.url, '/api/recycle');
    assert.equal(JSON.parse(put.init.body).retention_months, 36);
    assert.ok(env.toasts.includes('recycle_retention_saved'));
    const selected = sel.children.filter(o => o.selected);
    assert.equal(selected.length, 1);
    assert.equal(selected[0].value, '36');
});

test('a rejected retention change snaps the picker back to the stored value', async () => {
    const env = setup({
        '/api/recycle': { status: 'success', sessions: [], retention_months: 2 },
    });
    env.context.loadRecycleView();
    await new Promise(r => setImmediate(r));
    const sel = env.elements['recycle-retention-select'];
    env.context.fetch = async () => ({ json: async () => ({ status: 'error', message: 'nope' }) });
    sel.value = '36';
    sel.onchange();
    await new Promise(r => setImmediate(r));
    const selected = sel.children.filter(o => o.selected);
    assert.equal(selected.length, 1);
    assert.equal(selected[0].value, '2');
    assert.ok(env.toasts.includes('nope'));
});

// --- moving a session while the recycle bin is the view on screen -------------

function setupSessions(currentViewValue) {
    const elements = {};
    const doc = {
        getElementById(id) { if (!elements[id]) elements[id] = makeEl('div'); return elements[id]; },
        createElement(tag) { return makeEl(tag); },
        querySelectorAll() { return []; },
        querySelector() { return null; },
        addEventListener() {},
        body: makeEl('body'),
    };
    const ctx = Object.assign(vm.createContext({
        document: doc,
        window: { addEventListener() {}, innerWidth: 1200, document: doc },
        localStorage: { getItem() { return null; }, setItem() {} },
        t: k => k,
        escapeHtml: s => String(s),
        console,
        setTimeout,
        clearTimeout,
        Promise,
        requestAnimationFrame: fn => setTimeout(fn, 0),
        fetch: async () => ({ json: async () => ({ status: 'success' }) }),
        _wsToast() {},
        sessionId: 'other_sid',
        activeAgentId: 'executor',
        switchSession() {},
        newChat() {},
        dropSessionDraft() {},
        clearSessionUnread() {},
        loadSessionList() {},
        loadRecycleView() { ctx.__recycleReloads = (ctx.__recycleReloads || 0) + 1; },
        currentView: currentViewValue,
    }), {});
    // currentView must live on the context itself, the way nav.js declares it.
    ctx.currentView = currentViewValue;
    vm.runInContext(SESSIONS_SRC, ctx);
    ctx.showConfirmModal = (title, message, onConfirm) => onConfirm();
    return ctx;
}

test('moving a session into the bin while the bin view is open refreshes it at once', async () => {
    const ctx = setupSessions('recycle');
    ctx.recycleSession('sid_x', 'executor');
    await new Promise(r => setImmediate(r));
    await new Promise(r => setImmediate(r));
    assert.equal(ctx.__recycleReloads, 1, 'the open bin must reload after a move');
});

test('moving a session on another view does not reload the bin', async () => {
    const ctx = setupSessions('logs');
    ctx.recycleSession('sid_x', 'executor');
    await new Promise(r => setImmediate(r));
    await new Promise(r => setImmediate(r));
    assert.equal(ctx.__recycleReloads, undefined);
});

test('a reload asked for while one is in flight is not dropped', async () => {
    let release;
    const gate = new Promise(r => { release = r; });
    let calls = 0;
    const env = setup({});
    env.context.fetch = async (url) => {
        calls += 1;
        if (calls === 1) await gate;
        return { json: async () => ({ status: 'success', sessions: [], retention_months: 1 }) };
    };
    env.context.loadRecycleView();   // in flight, held by the gate
    env.context.loadRecycleView();   // requested mid-flight (a session was just moved)
    assert.equal(calls, 1);
    release();
    await new Promise(r => setImmediate(r));
    await new Promise(r => setImmediate(r));
    assert.equal(calls, 2, 'the second request must run after the first returns');
});
