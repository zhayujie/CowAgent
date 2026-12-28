const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const JS = path.join(__dirname, '..', 'channel/web/static/js');
const read = file => fs.readFileSync(path.join(JS, file), 'utf8');
const functionIn = (file, name) => read(file).match(new RegExp(`^function ${name}\\([^]*?^\\}`, 'm'))[0];

const IMAGE = { file_path: 'C:\\cow\\tmp\\web_1.png', file_name: 'receipt.png', file_type: 'image', preview_url: '/uploads/web_1.png' };
const REPORT = { file_path: '/root/cow/tmp/web_2.pdf', file_name: 'report.pdf', file_type: 'file' };
const paths = files => files.map(file => `${file.file_type} ${file.file_path}`);

// A conversation of one question and its answer. The console's own scripts draw
// the question; only the DOM and the server are stand-ins.
function setup(content, files) {
    const bubbles = [];
    const sent = [];
    const element = (className = '') => {
        const at = step => bubbles[bubbles.indexOf(el) + step] || null;
        const el = {
            className, dataset: {}, classList: { contains: name => el.className.split(' ').includes(name) },
            get parentNode() { return bubbles.includes(el) ? list : null; },
            get previousElementSibling() { return at(-1); },
            get nextElementSibling() { return at(1); },
            querySelector: () => null,
            remove() { list.removeChild(el); },
        };
        return el;
    };
    const list = {
        appendChild(el) { bubbles.push(el); },
        removeChild(el) { bubbles.splice(bubbles.indexOf(el), 1); },
    };
    const context = vm.createContext({
        window: {}, document: { addEventListener() {}, createElement: () => element() },
        messagesDiv: list, chatInput: { value: '', dispatchEvent() {}, focus() {} }, pendingAttachments: [],
        attachmentPreview: { classList: { add() {}, remove() {} }, innerHTML: '' },
        sessionId: 's1', activeAgentId: 'agent-a', currentLang: 'en', loadingContainers: {}, Event: class {}, console,
        fetch: async (url, options) => {
            if (url.startsWith('/message')) sent.push(JSON.parse(options.body));
            return { ok: true, json: async () => ({ status: 'success', inline_reply: 'ok' }) };
        },
        escapeHtml: text => String(text).replace(/"/g, '&quot;'), t: key => key, formatTime: () => '', addressedAgentId: () => '',
        isCurrentSessionConversationActive: () => false,
    });
    for (const file of ['core/markdown.js', 'chat/render.js', 'chat/message-actions.js', 'chat/send.js']) {
        vm.runInContext(read(file), context);
    }
    vm.runInContext(functionIn('chat/state.js', 'renderAttachmentPreview'), context);
    context.addLoadingIndicator = () => ({ remove() {} });
    for (const name of ['highlightMentions', 'scrollChatToBottom', '_updateScrollToBottomBtn', 'updateSendBtnState',
        'rememberLiveSpeaker', 'setLoadingSpeaker', 'addBotMessage']) {
        context[name] = () => {};
    }
    context.addUserMessage(content, new Date(), files);
    bubbles.push(element('bot-message-group'));
    return {
        context, sent,
        edit: () => context.editUserMessage(bubbles[0]),
        async regenerate() {
            await context.regenerateResponse(bubbles[1]);
            bubbles.push(element('bot-message-group'));
        },
    };
}

const QUESTIONS = {
    'just sent': ['Add these up', [IMAGE, REPORT]],
    // After a reload only the markers in the stored text tell about the files.
    'loaded from history': [`Add these up\n[Image: ${IMAGE.file_path}]\n[File: ${REPORT.file_path}]`],
};

for (const [origin, question] of Object.entries(QUESTIONS)) {
    test(`regenerating a question ${origin} sends its files again, each time`, async () => {
        const s = setup(...question);
        await s.regenerate();
        await s.regenerate();
        assert.deepEqual(s.sent.map(body => body.message), ['Add these up', 'Add these up']);
        for (const body of s.sent) assert.deepEqual(paths(body.attachments), paths([IMAGE, REPORT]));
    });

    test(`editing a question ${origin} puts its files back in the composer`, async () => {
        const s = setup(...question);
        await s.edit();
        assert.equal(s.context.chatInput.value, 'Add these up');
        assert.deepEqual(paths(s.context.pendingAttachments), paths([IMAGE, REPORT]));
        const src = question[1] ? IMAGE.preview_url : `/api/file?path=${encodeURIComponent(IMAGE.file_path)}`;
        assert.ok(s.context.attachmentPreview.innerHTML.includes(`<img src="${src}"`));
    });
}

test('a question that is only a file can be regenerated and edited', async () => {
    const s = setup('', [IMAGE]);
    await s.regenerate();
    assert.deepEqual(paths(s.sent[0].attachments), paths([IMAGE]));
    await s.edit();
    assert.deepEqual(paths(s.context.pendingAttachments), paths([IMAGE]));
});

test('a question without files is sent and edited as before', async () => {
    const s = setup('Hello');
    await s.regenerate();
    assert.equal('attachments' in s.sent[0], false);
    await s.edit();
    assert.deepEqual(s.context.pendingAttachments, []);
});

test('editing keeps the files already waiting in the composer, each once', async () => {
    const s = setup('Add these up', [IMAGE, REPORT]);
    s.context.pendingAttachments.push({ file_name: 'big.zip', file_type: 'file', _uploading: true }, REPORT);
    await s.edit();
    assert.deepEqual(s.context.pendingAttachments.map(file => file.file_name), ['big.zip', 'report.pdf', 'receipt.png']);
});
