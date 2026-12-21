const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ROOT = path.join(__dirname, '..');

function makeClassList(initial = []) {
    const set = new Set(initial);
    return {
        add(...names) { names.forEach(n => set.add(n)); },
        remove(...names) { names.forEach(n => set.delete(n)); },
        contains(name) { return set.has(name); },
        toggle(name, force) {
            if (force === undefined) {
                if (set.has(name)) { set.delete(name); return false; }
                set.add(name); return true;
            }
            if (force) set.add(name); else set.delete(name);
            return force;
        },
    };
}

function makeElement(tag, { id = '', classes = [], matches = [] } = {}) {
    const listeners = {};
    const children = [];
    const el = {
        tagName: tag.toUpperCase(),
        nodeType: 1,
        id,
        className: classes.join(' '),
        classList: makeClassList(classes),
        style: {},
        innerHTML: '',
        textContent: '',
        offsetWidth: 88,
        offsetHeight: 32,
        children,
        parentElement: null,
        addEventListener(name, fn) {
            (listeners[name] ||= []).push(fn);
        },
        dispatch(name, event = {}) {
            for (const fn of listeners[name] || []) fn(event);
        },
        appendChild(child) {
            child.parentElement = el;
            children.push(child);
            return child;
        },
        contains(target) {
            if (target === el) return true;
            return children.some(c => c.contains && c.contains(target));
        },
        closest(selector) {
            const tokens = selector.split(',').map(s => s.trim());
            let cur = el;
            while (cur) {
                if (tokens.some(tok => {
                    if (tok.startsWith('.')) return cur.classList && cur.classList.contains(tok.slice(1));
                    if (tok.startsWith('#')) return cur.id === tok.slice(1);
                    return cur.tagName && cur.tagName.toLowerCase() === tok.toLowerCase();
                })) {
                    return cur;
                }
                cur = cur.parentElement;
            }
            return null;
        },
        querySelector(sel) {
            if (sel === 'span') return { set textContent(v) { el._label = v; }, get textContent() { return el._label || ''; } };
            return null;
        },
        _matches: matches,
    };
    return el;
}

function setup() {
    const docListeners = {};
    const winListeners = {};
    const messagesDiv = makeElement('div', { id: 'chat-messages' });
    const botMsg = makeElement('div', { classes: ['msg-content'] });
    const answerNode = { nodeType: 3, parentElement: botMsg };
    messagesDiv.appendChild(botMsg);

    const welcomeScreen = makeElement('div', { id: 'welcome-screen' });
    const welcomeText = makeElement('p', { classes: ['msg-content'] });
    welcomeScreen.appendChild(welcomeText);
    messagesDiv.appendChild(welcomeScreen);

    const quotePreview = makeElement('div', { id: 'quote-preview', classes: ['quote-preview', 'hidden'] });
    const body = makeElement('body');
    const chatInput = {
        value: '',
        focused: false,
        focus() { this.focused = true; },
    };
    const sendBtn = { disabled: true };
    const sentRequests = [];
    const addedUserMessages = [];
    let currentSelection = null;
    let selectionCleared = false;
    let sendBtnUpdates = 0;

    const document = {
        body,
        getElementById(id) {
            if (id === 'chat-messages') return messagesDiv;
            if (id === 'quote-preview') return quotePreview;
            if (id === 'quote-selection-popover') {
                return body.children.find(c => c.id === 'quote-selection-popover') || null;
            }
            return null;
        },
        createElement(tag) {
            return makeElement(tag);
        },
        addEventListener(name, fn) {
            (docListeners[name] ||= []).push(fn);
        },
        dispatch(name, event = {}) {
            for (const fn of docListeners[name] || []) fn(event);
        },
    };

    const windowObj = {
        innerWidth: 1024,
        getSelection() { return currentSelection; },
        addEventListener(name, fn) {
            (winListeners[name] ||= []).push(fn);
        },
        dispatch(name, event = {}) {
            for (const fn of winListeners[name] || []) fn(event);
        },
    };

    const context = vm.createContext({
        window: windowObj,
        document,
        messagesDiv,
        chatInput,
        sendBtn,
        sessionId: 'sess-quote-1', activeAgentId: 'default',
        currentLang: 'en',
        pendingAttachments: [],
        inputHistory: [],
        historyIdx: -1,
        historySavedDraft: '',
        loadingContainers: {},
        t: key => ({ quote_selection: 'Quote', quote_clear: 'Remove quote', error_send: 'Send error' }[key] || key),
        escapeHtml: s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])),
        updateSendBtnState() {
            sendBtnUpdates++;
            const hasQuote = typeof context.getComposerQuote === 'function' && !!context.getComposerQuote();
            sendBtn.disabled = !chatInput.value.trim() && !hasQuote && context.pendingAttachments.length === 0;
        },
        syncTeamFromText() {},
        renderComposerIdentity() {},
        addUserMessage(text) { addedUserMessages.push(text); },
        addLoadingIndicator() { return { remove() {} }; },
        resetComposerHeight() {},
        renderAttachmentPreview() {},
        saveComposerDraft() {},
        addressedAgentId: () => '',
        rememberLiveSpeaker() {},
        setLoadingSpeaker() {},
        setSendBtnCancelMode() {},
        resetSendBtnSendMode() {},
        startSSE() {},
        // chat/send-queue.js: nothing is running, so every message posts at once.
        shouldQueueMessage: () => false,
        dispatchingKeys: new Set(),
        onTurnSettled() {},
        onDispatchFailed() {},
        runtimeSessionKey: sid => `default::${sid}`,
        addBotMessage() {},
        fetch(url, options) {
            sentRequests.push({ url, body: JSON.parse(options.body) });
            return Promise.resolve({ json: async () => ({ status: 'success', request_id: 'req-1', inline_reply: 'ok' }) });
        },
        setTimeout: fn => { fn(); return 1; },
        Date,
        console: { log() {}, warn() {}, error() {} },
    });

    const loadChatScript = name => {
        const src = fs.readFileSync(path.join(ROOT, 'channel/web/static/js/chat', name), 'utf8');
        vm.runInContext(src, context);
    };
    loadChatScript('quote-selection.js');
    loadChatScript('send.js');

    function setSelection({ text, startContainer = answerNode, endContainer = answerNode, isCollapsed = false, rect = { left: 200, top: 160, bottom: 180, width: 120, height: 20 } }) {
        selectionCleared = false;
        currentSelection = {
            isCollapsed,
            rangeCount: isCollapsed ? 0 : 1,
            toString: () => text,
            getRangeAt: () => ({
                startContainer,
                endContainer,
                getBoundingClientRect: () => rect,
            }),
            removeAllRanges() { selectionCleared = true; },
        };
    }

    return {
        context,
        messagesDiv,
        botMsg,
        welcomeText,
        quotePreview,
        body,
        chatInput,
        sendBtn,
        document,
        windowObj,
        sentRequests,
        addedUserMessages,
        setSelection,
        wasSelectionCleared: () => selectionCleared,
        getSendBtnUpdates: () => sendBtnUpdates,
    };
}

test('formatQuotedMessage formats single-line, multi-line, and quote-only follow-ups', () => {
    const { context } = setup();
    assert.equal(
        context.formatQuotedMessage('Line 1\n\nLine 2', 'Why is this?'),
        '> Line 1\n>\n> Line 2\n\nWhy is this?'
    );
    assert.equal(context.formatQuotedMessage('  Single excerpt  ', ''), '> Single excerpt');
    assert.equal(context.formatQuotedMessage('   ', 'Plain question'), 'Plain question');
});

test('normalizeQuotedText collapses excessive blank lines and truncates overly long excerpts', () => {
    const { context } = setup();
    assert.equal(context.normalizeQuotedText('A\r\n\r\n\r\n\r\nB  \n'), 'A\n\nB');
    const longText = 'x'.repeat(2500);
    const normalized = context.normalizeQuotedText(longText);
    assert.equal(normalized.length, 2001);
    assert.ok(normalized.endsWith('…'));
});

test('selecting text inside a message bubble shows popover and clicking it populates composer quote', () => {
    const env = setup();
    env.setSelection({ text: 'Important explanation' });
    env.messagesDiv.dispatch('mouseup');

    const popover = env.document.getElementById('quote-selection-popover');
    assert.ok(popover, 'floating quote popover should be created');
    assert.equal(popover.classList.contains('hidden'), false);
    assert.equal(popover.style.left, '216px');
    assert.equal(popover.style.top, '120px');

    popover.dispatch('click', { preventDefault() {}, stopPropagation() {} });
    assert.equal(env.context.getComposerQuote(), 'Important explanation');
    assert.equal(env.quotePreview.classList.contains('hidden'), false);
    assert.ok(env.quotePreview.innerHTML.includes('Important explanation'));
    assert.equal(env.chatInput.focused, true);
    assert.equal(env.sendBtn.disabled, false);
    assert.equal(env.wasSelectionCleared(), true);
    assert.equal(popover.classList.contains('hidden'), true);
});

test('selections outside message bubbles or inside welcome screen do not show popover', () => {
    const env = setup();
    env.setSelection({ text: 'Welcome text', startContainer: env.welcomeText, endContainer: env.welcomeText });
    env.messagesDiv.dispatch('mouseup');
    assert.equal(env.document.getElementById('quote-selection-popover'), null);

    env.setSelection({ text: '   ', isCollapsed: false });
    env.messagesDiv.dispatch('mouseup');
    assert.equal(env.document.getElementById('quote-selection-popover'), null);
});

test('sendMessage prepends the quoted excerpt as Markdown blockquote and clears quote preview', async () => {
    const env = setup();
    env.context.setComposerQuote('Step 2 runs asynchronously.');
    env.chatInput.value = 'Can we add a timeout here?';

    env.context.sendMessage();
    await new Promise(r => setImmediate(r));

    assert.equal(env.sentRequests.length, 1);
    assert.equal(
        env.sentRequests[0].body.message,
        '> Step 2 runs asynchronously.\n\nCan we add a timeout here?'
    );
    assert.equal(env.addedUserMessages[0], '> Step 2 runs asynchronously.\n\nCan we add a timeout here?');
    assert.deepEqual(Array.from(env.context.inputHistory), ['Can we add a timeout here?']);
    assert.equal(env.context.getComposerQuote(), '');
    assert.equal(env.quotePreview.classList.contains('hidden'), true);
});

test('scroll, Escape, and clearComposerQuote hide popover and reset quote state', () => {
    const env = setup();
    env.setSelection({ text: 'Check scroll hide' });
    env.messagesDiv.dispatch('mouseup');
    const popover = env.document.getElementById('quote-selection-popover');
    assert.equal(popover.classList.contains('hidden'), false);

    env.messagesDiv.dispatch('scroll');
    assert.equal(popover.classList.contains('hidden'), true);

    env.context.setComposerQuote('Keep then clear');
    assert.equal(env.quotePreview.classList.contains('hidden'), false);
    env.context.clearComposerQuote();
    assert.equal(env.context.getComposerQuote(), '');
    assert.equal(env.quotePreview.classList.contains('hidden'), true);
    assert.equal(env.sendBtn.disabled, true);
});
