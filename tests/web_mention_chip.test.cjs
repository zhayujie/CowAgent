const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'channel/web/static/js/views/agents.js'), 'utf8');
const between = (from, to) => {
    const start = SRC.indexOf(from);
    const end = SRC.indexOf(to, start);
    assert.ok(start >= 0 && end > start, `${from} not found`);
    return SRC.slice(start, end);
};

// Just enough DOM for a bubble: nested elements holding text nodes.
function element(className, ...children) {
    const el = {
        className, childNodes: [], parentElement: null,
        appendChild(node) { this.insertBefore(node, null); },
        insertBefore(node, ref) {
            const at = ref ? this.childNodes.indexOf(ref) : this.childNodes.length;
            const added = node.fragment ? node.childNodes : [node];
            added.forEach(n => { n.parentElement = n.parentNode = this; });
            this.childNodes.splice(at, 0, ...added);
        },
        replaceChild(node, old) {
            this.insertBefore(node, old);
            this.childNodes.splice(this.childNodes.indexOf(old), 1);
        },
        closest(selector) {
            const wanted = selector.split(',').map(s => s.trim().replace('.', ''));
            for (let e = this; e; e = e.parentElement) if (wanted.includes(e.className)) return e;
            return null;
        },
    };
    children.forEach(child => el.appendChild(child));
    return el;
}
const textNode = nodeValue => ({ nodeValue });
const textNodes = el => el.childNodes.flatMap(n => (n.childNodes ? textNodes(n) : [n]));

const ROSTER = [{ id: 'main', name: 'CowAgent' }, { id: 'hermes', name: 'Hermes' }, { id: 'ops', name: 'Hermes Ops' }];

function setup(roster = ROSTER) {
    const context = vm.createContext({
        sessionRoster: () => roster,
        agentAvatarHTML: () => '',
        escapeHtml: s => s,
        NodeFilter: { SHOW_TEXT: 4, FILTER_ACCEPT: 1, FILTER_REJECT: 2 },
        document: {
            createElement: () => element(''),
            createTextNode: textNode,
            createDocumentFragment: () => Object.assign(element(''), { fragment: true }),
            createTreeWalker: (root, what, filter) => {
                const nodes = textNodes(root).filter(n => filter.acceptNode(n) === 1);
                return { nextNode: () => nodes.shift() || null };
            },
        },
    });
    vm.runInContext(between('const MENTION_BOUNDARY', 'function findAgent'), context);
    vm.runInContext(between('function highlightMentions', 'function renderComposerIdentity'), context);
    vm.runInContext(between('function sessionRoster() {', 'function currentTeamIds').replace(/^[\s\S]*?\r?\n}\r?\n/, ''), context);
    return context;
}

/** The bubble as drawn, with every chip written as [name]. */
function draw(text, { roster, attachments = [] } = {}) {
    const context = setup(roster);
    const root = element('msg-content',
        element('user-msg-attachments', ...attachments.map(name => element('user-msg-file', textNode(name)))),
        textNode('\n  '),
        element('p', textNode(text.trim())));
    context.highlightMentions(root, text);
    const show = node => {
        if (!node.childNodes) return node.nodeValue;
        if (node.className === 'mention-tag') return `[${node.innerHTML.replace(/<[^>]+>/g, '')}]`;
        return node.childNodes.map(show).join('');
    };
    return {
        shown: show(root).trim(),
        addressed: context.addressedAgentId(text),
        addressedIds: Array.from(context.addressedAgentIds(text)),
    };
}

test('only the mentions that receive the message become chips', () => {
    assert.deepEqual(draw('@CowAgent say hi @Hermes hello'),
        { shown: '[CowAgent] say hi @Hermes hello', addressed: 'main', addressedIds: ['main'] });
    assert.deepEqual(draw('@Hermes @CowAgent hello'),
        { shown: '[Hermes] [CowAgent] hello', addressed: 'hermes', addressedIds: ['hermes', 'main'] });
});

test('multi-@ leading chains support separators, deduplication, and stop on clause terminators', () => {
    assert.deepEqual(draw('@Hermes, @CowAgent: please review'),
        { shown: '[Hermes], [CowAgent]: please review', addressed: 'hermes', addressedIds: ['hermes', 'main'] });
    assert.deepEqual(draw('@Hermes、@ops 查一下'),
        { shown: '[Hermes]、[Hermes Ops] 查一下', addressed: 'hermes', addressedIds: ['hermes', 'ops'] });
    assert.deepEqual(draw('@Hermes @CowAgent @Hermes status'),
        { shown: '[Hermes] [CowAgent] [Hermes] status', addressed: 'hermes', addressedIds: ['hermes', 'main'] });
    // Colon ends the addressing prefix so "@CowAgent" is body text, not a second addressee.
    assert.deepEqual(draw('@Hermes: @CowAgent is down'),
        { shown: '[Hermes]: @CowAgent is down', addressed: 'hermes', addressedIds: ['hermes'] });
    // Unknown mention ends the chain cleanly.
    assert.deepEqual(draw('@Hermes @nobody check'),
        { shown: '[Hermes] @nobody check', addressed: 'hermes', addressedIds: ['hermes'] });
});

test('a message that names somebody mid-sentence shows no chip', () => {
    assert.deepEqual(draw('ask @Hermes about it'), { shown: 'ask @Hermes about it', addressed: '', addressedIds: [] });
});

test('a leading mention is a chip by name, by id and in any case', () => {
    assert.equal(draw('@Hermes Ops, restart it').shown, '[Hermes Ops], restart it');
    assert.equal(draw('  @ops restart it').shown, '[Hermes Ops] restart it');
    assert.equal(draw('@hermes').shown, '[Hermes]');
});

test('an attachment name is never taken for the mention', () => {
    assert.equal(draw('@Hermes read this', { attachments: ['@Hermes notes.txt'] }).shown.replace(/\s+/g, ' '),
        '@Hermes notes.txt [Hermes] read this');
});

test('a solo conversation shows no chip', () => {
    assert.equal(draw('@CowAgent hello', { roster: ROSTER.slice(0, 1) }).shown, '@CowAgent hello');
});
