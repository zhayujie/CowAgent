/* Scheduled tasks laid out over a week: one row per hour that has something
   in it, a card for each slot with what became of it, and the empty stretches
   folded into a line that opens on click. Classic script sharing one global
   scope; see channel/web/README.md before changing the load order. */

const TASKS_VIEW_KEY = 'cow.tasks.view';
let tasksViewMode = (() => {
    // A phone shows about three of the week's days, so it starts on the list.
    const fallback = window.matchMedia('(max-width: 768px)').matches ? 'list' : 'week';
    try { return localStorage.getItem(TASKS_VIEW_KEY) || fallback; } catch (_) { return fallback; }
})();
// Slots draw as one-line entries unless the user asked for cards.
const CAL_CARDS_KEY = 'cow.tasks.week_cards';
let calCards = (() => {
    try { return localStorage.getItem(CAL_CARDS_KEY) === '1'; } catch (_) { return false; }
})();
// Weeks away from the current one.
let calWeekOffset = 0;
let calLoadSeq = 0;
let calPollTimer = null;
const CAL_POLL_MS = 30000;
const CAL_LEGEND = ['scheduled', 'running', 'waiting', 'done', 'failed', 'skipped', 'missed'];
// Hours shown when the week has nothing scheduled at all.
const CAL_IDLE_HOURS = [9, 10, 11, 12, 13, 14, 15, 16, 17, 18];
// Empty hours the user opened; they stay open until folded again.
const calOpenHours = new Set();
let calLast = null;

function calLocale() {
    if (currentLang === 'en') return 'en-US';
    return currentLang === 'zh-Hant' ? 'zh-TW' : 'zh-CN';
}

// Local midnight of this week's Monday, shifted by whole weeks.
function calWeekStart(offset) {
    const d = new Date();
    d.setHours(0, 0, 0, 0);
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7) + 7 * offset);
    return d;
}

// Eight local midnights bounding the seven days (DST-safe: built by date, not by adding hours).
function calDays(start) {
    const days = [];
    for (let i = 0; i <= 7; i += 1) {
        const d = new Date(start);
        d.setDate(start.getDate() + i);
        days.push(d);
    }
    return days;
}

function calTime(sec) {
    return new Date(sec * 1000).toLocaleTimeString(calLocale(), { hour: '2-digit', minute: '2-digit', hour12: false });
}

function calHourLabel(h) {
    return `${String(h).padStart(2, '0')}:00`;
}

function setTasksViewMode(mode) {
    tasksViewMode = mode === 'week' ? 'week' : 'list';
    try { localStorage.setItem(TASKS_VIEW_KEY, tasksViewMode); } catch (_) {}
    applyTasksViewMode();
    if (tasksViewMode === 'week') loadTasksCalendar();
    else loadTasksView();
}

function applyTasksViewMode() {
    const week = tasksViewMode === 'week';
    document.querySelectorAll('#tasks-view-seg .board-seg-btn').forEach(btn => {
        btn.classList.toggle('is-active', btn.dataset.mode === tasksViewMode);
    });
    document.getElementById('cal-nav').classList.toggle('hidden', !week);
    document.getElementById('tasks-list-wrap').classList.toggle('hidden', week);
    document.getElementById('tasks-week').classList.toggle('hidden', !week);
    syncTasksContainerWidth();
    if (week) startCalPoll(); else { stopCalPoll(); closeCalPop(); }
}

function toggleCalCards() {
    calCards = !calCards;
    try { localStorage.setItem(CAL_CARDS_KEY, calCards ? '1' : '0'); } catch (_) {}
    applyCalCardsButton();
    closeCalPop();
    rerenderTasksCalendar();
}

// The button names the other layout, the one a click switches to.
function applyCalCardsButton() {
    const btn = document.getElementById('cal-cards-btn');
    if (!btn) return;
    const key = calCards ? 'cal_show_compact' : 'cal_show_cards';
    btn.dataset.i18nTitle = key;
    btn.title = t(key);
    btn.innerHTML = `<i class="fas ${calCards ? 'fa-bars' : 'fa-table-cells-large'}"></i>`;
}

function shiftTasksWeek(step) {
    calWeekOffset += step;
    closeCalPop();
    loadTasksCalendar();
}

function calVisible() {
    return tasksViewMode === 'week' && typeof currentView !== 'undefined' && currentView === 'tasks'
        && tasksActiveTab === 'tasks' && document.visibilityState === 'visible';
}

function startCalPoll() {
    if (calPollTimer) return;
    calPollTimer = setInterval(() => { if (calVisible() && !calPopEl) loadTasksCalendar(true); }, CAL_POLL_MS);
}

function stopCalPoll() {
    if (calPollTimer) clearInterval(calPollTimer);
    calPollTimer = null;
}

function loadTasksCalendar(quiet) {
    const host = document.getElementById('tasks-week');
    if (!host) return;
    const days = calDays(calWeekStart(calWeekOffset));
    renderCalRange(days);
    const seq = ++calLoadSeq;
    if (!quiet && !host.firstChild) {
        host.innerHTML = `<div class="flex items-center justify-center py-20 text-slate-400"><i class="fas fa-spinner fa-spin mr-2"></i>${escapeHtml(t('cal_loading'))}</div>`;
    }
    const bounds = days.map(d => Math.floor(d.getTime() / 1000)).join(',');
    const rosterReady = agentCatalog.length ? Promise.resolve() : loadAgentCatalog();
    Promise.resolve(rosterReady).catch(() => {})
        .then(() => fetch(`/api/scheduler/calendar?agent_id=&bounds=${bounds}`))
        .then(r => r.json())
        .then(data => {
            if (seq !== calLoadSeq) return;
            if (!data || data.status !== 'success') throw new Error((data && data.message) || 'error');
            calLast = { days, data };
            renderTasksCalendar(host, days, data);
        })
        .catch(() => {
            if (seq !== calLoadSeq || quiet) return;
            host.innerHTML = `<div class="flex items-center justify-center py-20 text-slate-400">${escapeHtml(t('cal_load_failed'))}</div>`;
        });
}

function rerenderTasksCalendar() {
    const host = document.getElementById('tasks-week');
    if (host && calLast) renderTasksCalendar(host, calLast.days, calLast.data);
}

function renderCalRange(days) {
    const first = days[0];
    const last = new Date(days[7].getTime() - 1);
    const fmt = { year: 'numeric', month: 'short', day: 'numeric' };
    const tail = last.getFullYear() === first.getFullYear() ? { month: 'short', day: 'numeric' } : fmt;
    document.getElementById('cal-range').textContent =
        `${first.toLocaleDateString(calLocale(), fmt)} – ${last.toLocaleDateString(calLocale(), tail)}`;
}

function calZoneLabel() {
    const off = -new Date().getTimezoneOffset();
    const h = Math.trunc(Math.abs(off) / 60);
    const m = Math.abs(off) % 60;
    return `GMT${off < 0 ? '-' : '+'}${h}${m ? ':' + String(m).padStart(2, '0') : ''}`;
}

// The rows to draw: every hour with a slot or opened by the user, one fold
// for each run of two or more hours with neither.
function calRows(busyHours) {
    const shown = new Set([...busyHours, ...calOpenHours]);
    if (!busyHours.size) CAL_IDLE_HOURS.forEach(h => shown.add(h));
    const rows = [];
    let h = 0;
    while (h < 24) {
        if (shown.has(h)) { rows.push({ hour: h }); h += 1; continue; }
        let end = h;
        while (end < 24 && !shown.has(end)) end += 1;
        if (end - h === 1) rows.push({ hour: h });
        else rows.push({ fold: [h, end] });
        h = end;
    }
    return rows;
}

function renderTasksCalendar(host, days, data) {
    const schedules = {};
    (data.schedules || []).forEach(s => { schedules[s.id] = s; });
    const week = days.slice(0, 7);
    const cells = week.map(() => ({}));
    const busy = new Set();
    (data.items || []).forEach(it => {
        if (!cells[it.day]) return;
        const h = new Date(it.at * 1000).getHours();
        busy.add(h);
        (cells[it.day][h] = cells[it.day][h] || []).push(it);
    });
    const frequent = week.map(() => []);
    (data.summaries || []).forEach(s => { if (frequent[s.day]) frequent[s.day].push(s); });

    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const dayClass = (day) => day.getTime() === today.getTime() ? ' is-today' : (day < today ? ' is-past' : '');
    const now = new Date();

    const cal = document.createElement('div');
    cal.className = calCards ? 'cal' : 'cal is-compact';
    const scroll = document.createElement('div');
    scroll.className = 'cal-scroll';
    const top = document.createElement('div');
    top.className = 'cal-top';
    const head = document.createElement('div');
    head.className = 'cal-row cal-head';
    head.innerHTML = `<div class="cal-gutter cal-zone">${escapeHtml(calZoneLabel())}</div>` + week.map(day => `
        <div class="cal-head-day${dayClass(day)}">
            <span class="cal-wd">${escapeHtml(day.toLocaleDateString(calLocale(), { weekday: 'short' }))}</span>
            <span class="cal-date">${day.getDate()}</span>
        </div>`).join('');
    top.appendChild(head);
    if (frequent.some(list => list.length)) {
        const row = document.createElement('div');
        row.className = 'cal-row cal-frequent';
        row.innerHTML = `<div class="cal-gutter cal-row-label">${escapeHtml(t('cal_frequent'))}</div>`;
        frequent.forEach((list, i) => {
            const cell = document.createElement('div');
            cell.className = 'cal-frequent-cell' + dayClass(week[i]);
            list.forEach(s => cell.appendChild(calSummaryEl(s)));
            row.appendChild(cell);
        });
        top.appendChild(row);
    }
    scroll.appendChild(top);

    calRows(busy).forEach(r => {
        const row = document.createElement('div');
        if (r.fold) {
            const [from, to] = r.fold;
            row.className = 'cal-row cal-fold';
            row.setAttribute('role', 'button');
            row.tabIndex = 0;
            row.innerHTML = `<div class="cal-gutter cal-row-label">${calHourLabel(from)}</div>
                <div class="cal-fold-body" title="${escapeHtml(t('cal_fold_tip'))} ${calHourLabel(from)} – ${calHourLabel(to)}"><i class="fas fa-chevron-down"></i></div>`;
            row.setAttribute('aria-label', `${t('cal_fold_tip')} ${calHourLabel(from)} – ${calHourLabel(to)}`);
            const open = () => { for (let h = from; h < to; h += 1) calOpenHours.add(h); rerenderTasksCalendar(); };
            row.addEventListener('click', open);
            row.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
            scroll.appendChild(row);
            return;
        }
        const h = r.hour;
        row.className = 'cal-row cal-hour-row' + (busy.has(h) ? '' : ' is-empty');
        row.innerHTML = `<div class="cal-gutter cal-row-label">${calHourLabel(h)}</div>`;
        week.forEach((day, i) => {
            const cell = document.createElement('div');
            const list = (cells[i][h] || []).sort((a, b) => a.at - b.at);
            cell.className = 'cal-cell' + dayClass(day) + (list.length ? ' has-items' : '');
            list.forEach(it => cell.appendChild((calCards ? calCardEl : calLineEl)(it, schedules[it.schedule_id])));
            if (day.getTime() === today.getTime() && now.getHours() === h) {
                const line = document.createElement('div');
                line.className = 'cal-now';
                line.style.top = `${(now.getMinutes() / 60) * 100}%`;
                cell.appendChild(line);
            }
            if (!list.length) {
                const add = document.createElement('button');
                add.type = 'button';
                add.className = 'cal-add';
                add.title = t('cal_new_title');
                add.innerHTML = '<i class="fas fa-plus"></i>';
                add.addEventListener('click', (e) => {
                    e.stopPropagation();
                    openCalCreatePop(add, day, h);
                });
                cell.appendChild(add);
            }
            row.appendChild(cell);
        });
        scroll.appendChild(row);
    });
    cal.appendChild(scroll);

    const foot = document.createElement('div');
    foot.className = 'cal-foot';
    foot.innerHTML = `<div class="cal-legend">${CAL_LEGEND.map(s =>
        `<span class="cal-legend-item"><span class="cal-swatch is-${s}"></span>${escapeHtml(t('cal_status_' + s))}</span>`).join('')}</div>`;
    const opened = [...calOpenHours].some(h => !busy.has(h));
    if (opened) {
        const fold = document.createElement('button');
        fold.type = 'button';
        fold.className = 'cal-fold-btn';
        fold.textContent = t('cal_fold_empty');
        fold.addEventListener('click', () => { calOpenHours.clear(); rerenderTasksCalendar(); });
        foot.appendChild(fold);
    }

    const old = host.querySelector('.cal-scroll');
    const keep = old && old.clientHeight ? old.scrollTop : 0;
    host.replaceChildren(cal, foot);
    scroll.scrollTop = keep;
}

function calCardEl(item, schedule) {
    const el = document.createElement('div');
    el.className = `cal-card is-${item.status}`;
    el.setAttribute('role', 'button');
    el.tabIndex = 0;
    const agent = (multiAgentMode() && item.agent_id) ? findAgent(item.agent_id) : null;
    let note = '';
    if (item.made_up_at) note = `${t('cal_made_up')} ${calTime(item.made_up_at)}`;
    else if (item.trigger === 'manual') note = t('records_trigger_manual');
    const meta = agent || note
        ? `<div class="cal-card-meta">${agent ? `<span class="cal-card-agent">${agentAvatarHTML(agent, 15)}<span>${escapeHtml(agent.name || agent.id)}</span></span>` : ''}${note ? `<span>${escapeHtml(note)}</span>` : ''}</div>`
        : '';
    el.innerHTML = `
        <div class="cal-card-top"><span class="cal-card-time">${calTime(item.at)}</span><span class="cal-card-status">${escapeHtml(t('cal_status_' + item.status))}</span></div>
        <div class="cal-card-name">${escapeHtml(item.name || item.schedule_id || '--')}</div>
        ${meta}`;
    el.title = calItemTitle(item);
    bindCalItem(el, item, schedule);
    return el;
}

// The compact entry: a status dot, the time and the name on one line.
function calLineEl(item, schedule) {
    const el = document.createElement('div');
    el.className = `cal-line is-${item.status}`;
    el.setAttribute('role', 'button');
    el.tabIndex = 0;
    el.innerHTML = `<span class="cal-line-dot"></span><span class="cal-line-time">${calTime(item.at)}</span><span class="cal-line-name">${escapeHtml(item.name || item.schedule_id || '--')}</span>`;
    el.title = calItemTitle(item, true);
    bindCalItem(el, item, schedule);
    return el;
}

function bindCalItem(el, item, schedule) {
    const open = () => {
        if (item.board_task_id) openBoardDetail(item.board_task_id, 'tasks');
        else if (item.run) openRunDetail(item.run, 'tasks');
        else openCalPop(el, item, schedule);
    };
    el.addEventListener('click', (e) => { e.stopPropagation(); open(); });
    el.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
}

// ``withAgent`` adds who runs it, which the compact entry does not show.
function calItemTitle(item, withAgent) {
    const parts = [`${calTime(item.at)} ${item.name || ''}`, t('cal_status_' + item.status)];
    const agent = withAgent && multiAgentMode() && item.agent_id ? findAgent(item.agent_id) : null;
    if (agent) parts.push(agent.name || agent.id);
    if (item.trigger === 'manual' && !item.made_up_at) parts.push(t('records_trigger_manual'));
    if (item.made_up_at) parts.push(`${t('cal_made_up')} ${calTime(item.made_up_at)}`);
    if (item.status === 'skipped') parts.push(t('cal_skipped_tip'));
    if (item.status === 'missed') parts.push(t('cal_missed_tip'));
    return parts.join('\n');
}

function calSummaryEl(summary) {
    const el = document.createElement('div');
    const counts = summary.counts || {};
    el.className = 'cal-chip' + (counts.failed ? ' has-failed' : '');
    el.setAttribute('role', 'button');
    el.tabIndex = 0;
    el.innerHTML = `<span class="cal-chip-name">${escapeHtml(summary.name || summary.schedule_id || '--')}</span><span class="cal-chip-count">${escapeHtml(t('cal_times').replace('{n}', summary.count))}</span>`;
    el.title = [summary.name || '', ...CAL_LEGEND.filter(s => counts[s]).map(s => `${t('cal_status_' + s)} ${counts[s]}`)].join('\n');
    const open = () => switchTasksTab('records');
    el.addEventListener('click', open);
    el.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
    return el;
}

// ---- Popover for a slot with nothing to open yet (scheduled, missed, skipped) ----

let calPopEl = null;
let calPopAnchor = null;

function closeCalPop() {
    if (calPopEl) calPopEl.remove();
    calPopEl = null;
    if (calPopAnchor) calPopAnchor.classList.remove('is-active');
    calPopAnchor = null;
}

function openCalPop(anchor, item, schedule) {
    closeCalPop();
    anchor.classList.add('is-active');
    calPopAnchor = anchor;
    const when = new Date(item.at * 1000).toLocaleDateString(calLocale(), { month: 'short', day: 'numeric', weekday: 'short' });
    const tip = item.status === 'missed' ? t('cal_missed_tip') : (item.status === 'skipped' ? t('cal_skipped_tip') : '');
    const agent = (multiAgentMode() && item.agent_id) ? findAgent(item.agent_id) : null;
    const pop = document.createElement('div');
    pop.className = 'cal-pop';
    pop.innerHTML = `
        <div class="cal-pop-title"><span class="cal-swatch is-${item.status}"></span><span>${escapeHtml(item.name || item.schedule_id || '--')}</span></div>
        <div class="cal-pop-meta">${escapeHtml(when)} ${calTime(item.at)} · ${escapeHtml(t('cal_status_' + item.status))}</div>
        ${tip ? `<div class="cal-pop-tip">${escapeHtml(tip)}</div>` : ''}
        ${agent ? `<div class="cal-pop-agent">${agentAvatarHTML(agent, 16)}<span>${escapeHtml(agent.name || agent.id)}</span></div>` : ''}
        ${schedule && schedule.creator_name ? `<div class="cal-pop-tip">${escapeHtml(t('board_meta_creator'))} ${escapeHtml(schedule.creator_name)}</div>` : ''}
        ${schedule ? `<div class="cal-pop-actions">
            <button type="button" class="cal-pop-btn" data-act="edit">${escapeHtml(t('cal_edit'))}</button>
            ${item.status === 'missed' ? `<button type="button" class="cal-pop-btn is-primary" data-act="run">${escapeHtml(t('task_run_now'))}</button>` : ''}
        </div>` : ''}`;
    pop.addEventListener('click', (e) => e.stopPropagation());
    pop.querySelector('[data-act="edit"]')?.addEventListener('click', () => { closeCalPop(); openTaskEditModal(schedule); });
    const runBtn = pop.querySelector('[data-act="run"]');
    if (runBtn) {
        runBtn.addEventListener('click', () => {
            runTaskNow(schedule, runBtn, () => { closeCalPop(); setTimeout(() => loadTasksCalendar(true), 1500); });
        });
    }
    document.body.appendChild(pop);
    calPopEl = pop;
    placeCalPop(pop, anchor.getBoundingClientRect());
}

// Creating from an empty slot: repeating at that hour. A one-time task is a
// schedule type in the form.
function openCalCreatePop(anchor, day, hour) {
    closeCalPop();
    const time = calHourLabel(hour);
    const weekday = day.toLocaleDateString(calLocale(), { weekday: currentLang === 'en' ? 'long' : 'short' });
    const options = [
        { label: t('cal_new_weekly').replace('{day}', weekday).replace('{time}', time), cron: `0 ${hour} * * ${day.getDay()}` },
        { label: t('cal_new_weekdays').replace('{time}', time), cron: `0 ${hour} * * 1-5` },
        { label: t('cal_new_daily').replace('{time}', time), cron: `0 ${hour} * * *` },
    ];
    const pop = document.createElement('div');
    pop.className = 'cal-pop cal-pop-new';
    pop.innerHTML = `<div class="cal-pop-title"><span>${escapeHtml(t('cal_new_title'))}</span></div>`;
    const list = document.createElement('div');
    list.className = 'cal-pop-opts';
    options.forEach(opt => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'cal-pop-opt';
        btn.textContent = opt.label;
        btn.addEventListener('click', () => { closeCalPop(); openTaskCreateModal({ cron: opt.cron }); });
        list.appendChild(btn);
    });
    pop.appendChild(list);
    pop.addEventListener('click', (e) => e.stopPropagation());
    document.body.appendChild(pop);
    calPopEl = pop;
    placeCalPop(pop, anchor.getBoundingClientRect());
}

function placeCalPop(pop, a) {
    const w = pop.offsetWidth;
    const h = pop.offsetHeight;
    let left = a.right + 8;
    if (left + w > window.innerWidth - 8) left = Math.max(8, a.left - w - 8);
    const top = Math.min(Math.max(8, a.top), window.innerHeight - h - 8);
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
}

document.addEventListener('click', closeCalPop);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeCalPop(); });
window.addEventListener('resize', closeCalPop);
document.addEventListener('scroll', closeCalPop, true);

applyCalCardsButton();
applyTasksViewMode();
