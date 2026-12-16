/* A scheduled task set up in a chat, or one that sent a message there, shows
   as a card the user can pause or resume it from; opening the card edits or
   deletes it.
   These are classic scripts sharing one global scope; see
   channel/web/README.md before changing the load order. */

// The link the scheduler tool's display carries (schedule_display in
// agent/tools/scheduler/scheduler_tool.py).
const SCHEDULE_DISPLAY = /\[([^\]]*)\]\(#schedule-([A-Za-z0-9]+)\)/;

// A task read this long ago is read again when another card for it is drawn,
// so an edit made elsewhere shows up without a reload.
const SCHEDULE_CARD_TTL_MS = 30000;

// task id -> { state, at }. state is the task, or null once it no longer exists.
const _scheduleCards = new Map();
const _scheduleLoads = new Map();

function scheduleCardLink(display) {
    const m = SCHEDULE_DISPLAY.exec(String(display || ''));
    return m ? { id: m[2], name: m[1] } : null;
}

// sent: the card under a message the task sent, which has nothing to show once
// the task is gone.
function scheduleCardHtml(taskId, name, sent) {
    if (!taskId) return '';
    return `<div class="msg-schedule-card is-loading${sent ? ' is-sent' : ''}" data-schedule-id="${escapeHtml(taskId)}" data-schedule-name="${escapeHtml(name || '')}">
                <i class="fas fa-clock msg-schedule-card-icon"></i>
                <div class="msg-schedule-card-main">
                    <span class="msg-schedule-card-name">${escapeHtml(name || '')}</span>
                    <span class="msg-schedule-card-meta"></span>
                </div>
                <div class="msg-schedule-card-actions"></div>
            </div>`;
}

function stepScheduleCardsHtml(steps) {
    const seen = new Set();
    return (steps || []).map(step => {
        if (step.type !== 'tool' || step.name !== 'scheduler' || step.is_error) return '';
        const link = scheduleCardLink(step.display);
        if (!link || seen.has(link.id)) return '';
        seen.add(link.id);
        return scheduleCardHtml(link.id, link.name);
    }).join('');
}

function appendScheduleCard(container, link) {
    if (!container || !link) return;
    if (container.querySelector(`.msg-schedule-card[data-schedule-id="${link.id}"]`)) return;
    container.insertAdjacentHTML('beforeend', scheduleCardHtml(link.id, link.name));
    hydrateScheduleCards(container);
}

function _scheduleIntervalText(seconds) {
    const total = Number(seconds) || 0;
    const parts = [];
    const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
    if (h) parts.push(`${h}h`);
    if (m) parts.push(`${m}m`);
    if (s || !parts.length) parts.push(`${s}s`);
    return parts.join(' ');
}

function _scheduleDescText(schedule) {
    const s = schedule || {};
    if (s.type === 'cron') {
        return (typeof describeCron === 'function' && describeCron(s.expression)) || `cron ${s.expression || ''}`;
    }
    if (s.type === 'interval') return t('schedule_card_every').replace('{n}', _scheduleIntervalText(s.seconds));
    return t('schedule_card_once');
}

function _scheduleNextText(task) {
    const d = task.next_run_at ? new Date(task.next_run_at) : null;
    if (!d || isNaN(d.getTime())) return '';
    const locale = currentLang === 'en' ? 'en-US' : (currentLang === 'zh-Hant' ? 'zh-TW' : 'zh-CN');
    const time = d.toLocaleString(locale, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
    return t('schedule_card_next').replace('{time}', time);
}

function _paintScheduleCard(card) {
    const entry = _scheduleCards.get(card.dataset.scheduleId);
    const nameEl = card.querySelector('.msg-schedule-card-name');
    const metaEl = card.querySelector('.msg-schedule-card-meta');
    const actionsEl = card.querySelector('.msg-schedule-card-actions');
    card.classList.toggle('is-loading', !entry);
    if (!entry) return;
    const task = entry.state;
    card.classList.toggle('is-gone', !task);
    card.classList.toggle('is-paused', !!task && task.enabled === false);
    if (!task) {
        metaEl.textContent = t('schedule_card_ended');
        actionsEl.innerHTML = '';
        card.removeAttribute('data-tooltip');
        return;
    }
    nameEl.textContent = task.name || card.dataset.scheduleName || task.id;
    card.setAttribute('data-tip-float', '');
    card.setAttribute('data-tooltip', t('schedule_card_edit_tip'));
    const enabled = task.enabled !== false;
    const when = enabled ? _scheduleNextText(task) : t('schedule_card_paused');
    metaEl.textContent = [_scheduleDescText(task.schedule), when].filter(Boolean).join(' · ');
    actionsEl.innerHTML = `
        <button type="button" class="msg-schedule-card-btn" data-schedule-action="${enabled ? 'pause' : 'resume'}">
            <i class="fas ${enabled ? 'fa-pause' : 'fa-play'}"></i><span>${escapeHtml(t(enabled ? 'schedule_card_pause' : 'schedule_card_resume'))}</span>
        </button>`;
}

function _paintScheduleCards(taskId, roots) {
    const cards = new Set();
    [document, ...(roots || [])].forEach(root => {
        root.querySelectorAll(`.msg-schedule-card[data-schedule-id="${taskId}"]`).forEach(c => cards.add(c));
    });
    cards.forEach(_paintScheduleCard);
}

function _setSchedule(taskId, state, roots) {
    _scheduleCards.set(taskId, { state, at: Date.now() });
    _paintScheduleCards(taskId, roots);
}

function _loadSchedule(taskId) {
    if (_scheduleLoads.has(taskId)) return _scheduleLoads.get(taskId);
    const load = fetch(`/api/scheduler?task_id=${encodeURIComponent(taskId)}`)
        .then(r => r.json())
        .then(data => {
            if (data.status !== 'success') return;
            _scheduleCards.set(taskId, { state: (data.tasks || [])[0] || null, at: Date.now() });
        })
        .catch(() => {})
        .finally(() => _scheduleLoads.delete(taskId));
    _scheduleLoads.set(taskId, load);
    return load;
}

// Fill in the cards under root, which may not be in the page yet.
function hydrateScheduleCards(root) {
    if (!root) return;
    const ids = new Set();
    root.querySelectorAll('.msg-schedule-card').forEach(card => {
        _paintScheduleCard(card);
        ids.add(card.dataset.scheduleId);
    });
    ids.forEach(id => {
        const entry = _scheduleCards.get(id);
        if (entry && Date.now() - entry.at < SCHEDULE_CARD_TTL_MS) return;
        _loadSchedule(id).then(() => _paintScheduleCards(id, [root]));
    });
}

// Read a task again after it was edited or deleted elsewhere.
function refreshScheduleCards(taskId) {
    if (!taskId || !_scheduleCards.has(taskId)) return;
    _loadSchedule(taskId).then(() => _paintScheduleCards(taskId));
}

function _scheduleCardFailed(card) {
    const metaEl = card.querySelector('.msg-schedule-card-meta');
    if (metaEl) metaEl.textContent = t('schedule_card_failed');
    setTimeout(() => _paintScheduleCard(card), 3000);
}

function _toggleSchedule(card, enabled) {
    const taskId = card.dataset.scheduleId;
    const entry = _scheduleCards.get(taskId);
    const task = entry && entry.state;
    if (!task) return;
    card.classList.add('is-busy');
    fetch('/api/scheduler/toggle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: taskId, enabled }),
    })
        .then(r => r.json())
        .then(res => {
            if (res.status !== 'success') throw new Error(res.message || '');
            _setSchedule(taskId, res.task || Object.assign({}, task, { enabled }));
        })
        .catch(() => _scheduleCardFailed(card))
        .finally(() => card.classList.remove('is-busy'));
}

document.addEventListener('click', (e) => {
    const card = e.target.closest && e.target.closest('.msg-schedule-card');
    if (!card || card.classList.contains('is-busy')) return;
    const btn = e.target.closest('[data-schedule-action]');
    if (btn) {
        e.preventDefault();
        _toggleSchedule(card, btn.dataset.scheduleAction === 'resume');
        return;
    }
    const entry = _scheduleCards.get(card.dataset.scheduleId);
    if (entry && entry.state && typeof openTaskEditModal === 'function') {
        openTaskEditModal(entry.state);
    }
});
