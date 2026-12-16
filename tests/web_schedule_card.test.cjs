const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const ROOT = path.join(__dirname, '..');
const SRC = fs.readFileSync(path.join(ROOT, 'channel/web/static/js/chat/schedule-card.js'), 'utf8');

function fakeEl() {
    const classes = new Set();
    return {
        textContent: '',
        innerHTML: '',
        attrs: {},
        classList: {
            toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
            add: c => classes.add(c),
            remove: c => classes.delete(c),
            contains: c => classes.has(c),
        },
        setAttribute(k, v) { this.attrs[k] = v; },
        removeAttribute(k) { delete this.attrs[k]; },
    };
}

function fakeCard(id, name) {
    const card = fakeEl();
    card.dataset = { scheduleId: id, scheduleName: name };
    const parts = {
        '.msg-schedule-card-name': fakeEl(),
        '.msg-schedule-card-meta': fakeEl(),
        '.msg-schedule-card-actions': fakeEl(),
    };
    card.querySelector = sel => parts[sel];
    card.parts = parts;
    return card;
}

function setup(responses) {
    const fetched = [];
    const context = vm.createContext({
        document: { addEventListener() {}, querySelectorAll: () => [] },
        fetch: (url) => {
            fetched.push(url);
            return Promise.resolve({ json: () => Promise.resolve(responses[url]) });
        },
        escapeHtml: s => String(s),
        t: key => key,
        currentLang: 'en',
        describeCron: expr => (expr === '0 9 * * *' ? 'every day at 09:00' : ''),
        Date,
        Map,
        Set,
        setTimeout,
    });
    vm.runInContext(SRC, context);
    return { context, fetched };
}

test('a scheduler link names the task the card is for', () => {
    const { context } = setup({});
    assert.deepEqual(
        { ...context.scheduleCardLink('Scheduled task created: [Daily brief](#schedule-ab12cd34)') },
        { id: 'ab12cd34', name: 'Daily brief' },
    );
    assert.equal(context.scheduleCardLink('Running in the background: [#3 t](#task-3)'), null);
    assert.equal(context.scheduleCardLink(undefined), null);
});

test('one card per task, only for successful scheduler steps', () => {
    const { context } = setup({});
    const step = (display, extra) => ({ type: 'tool', name: 'scheduler', display, ...extra });
    const html = context.stepScheduleCardsHtml([
        step('Scheduled task created: [a](#schedule-t1)'),
        step('Scheduled task updated: [a](#schedule-t1)'),
        step('Scheduled task created: [b](#schedule-t2)', { is_error: true }),
        { type: 'tool', name: 'task', display: '[x](#schedule-t3)' },
    ]);
    assert.equal((html.match(/msg-schedule-card"|msg-schedule-card is-loading/g) || []).length, 1);
    assert.match(html, /data-schedule-id="t1"/);
    assert.doesNotMatch(html, /is-sent/);
    assert.match(context.scheduleCardHtml('t9', '', true), /class="msg-schedule-card is-loading is-sent"/);
});

test('the card paints the task it loaded, paused, ended and deleted', async () => {
    const task = { id: 't1', name: 'Daily brief', enabled: true,
        schedule: { type: 'cron', expression: '0 9 * * *' }, next_run_at: '2026-12-14T09:00:00' };
    const responses = { '/api/scheduler?task_id=t1': { status: 'success', tasks: [task] },
        '/api/scheduler?task_id=t2': { status: 'success', tasks: [] } };
    const { context, fetched } = setup(responses);
    const card = fakeCard('t1', 'Daily brief');
    const gone = fakeCard('t2', 'Old');
    const root = { querySelectorAll: () => [card, gone] };

    context.hydrateScheduleCards(root);
    assert.ok(card.classList.contains('is-loading'));
    await new Promise(r => setTimeout(r, 10));

    assert.deepEqual(fetched.sort(), ['/api/scheduler?task_id=t1', '/api/scheduler?task_id=t2']);
    assert.match(card.parts['.msg-schedule-card-meta'].textContent, /^every day at 09:00 · schedule_card_next$/);
    assert.match(card.parts['.msg-schedule-card-actions'].innerHTML, /data-schedule-action="pause"/);
    assert.doesNotMatch(card.parts['.msg-schedule-card-actions'].innerHTML, /cancel|delete/);
    assert.equal(gone.parts['.msg-schedule-card-meta'].textContent, 'schedule_card_ended');
    assert.equal(gone.parts['.msg-schedule-card-actions'].innerHTML, '');

    context._setSchedule('t1', { ...task, enabled: false }, [root]);
    context._paintScheduleCard(card);
    assert.equal(card.parts['.msg-schedule-card-meta'].textContent, 'every day at 09:00 · schedule_card_paused');
    assert.match(card.parts['.msg-schedule-card-actions'].innerHTML, /data-schedule-action="resume"/);

    // Read recently: drawing another card for it does not fetch again.
    context.hydrateScheduleCards({ querySelectorAll: () => [fakeCard('t1', '')] });
    assert.equal(fetched.length, 2);

    // Deleted from the edit dialog: the card reads it again and shows it ended.
    responses['/api/scheduler?task_id=t1'] = { status: 'success', tasks: [] };
    context.refreshScheduleCards('t1');
    await new Promise(r => setTimeout(r, 10));
    context._paintScheduleCard(card);
    assert.equal(fetched.length, 3);
    assert.equal(card.parts['.msg-schedule-card-meta'].textContent, 'schedule_card_ended');
    assert.ok(card.classList.contains('is-gone'));
});
