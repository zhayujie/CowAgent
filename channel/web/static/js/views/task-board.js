/* Background task board: lanes by state, the create dialog with where a
   task reports and what it asks about first, and the board's settings. Lives in the Tasks view next to the scheduled-task
   list. These are classic scripts sharing one global scope; see
   channel/web/README.md before changing the load order. */

// Whether the instance has the board; one too old for it answers 404. Cached
// so a reload can draw the board tab before the first summary arrives;
// approvals.js keeps it current.
var taskFeatureEnabled = localStorage.getItem('cow_task_enabled') !== '0';

const BOARD_LANES = [
    { key: 'queued',  statuses: ['queued'],              label: 'board_lane_queued',  dot: 'dot-queued' },
    { key: 'running', statuses: ['running', 'stopping'], label: 'board_lane_running', dot: 'dot-running' },
    { key: 'waiting', statuses: ['waiting'],             label: 'board_lane_waiting', dot: 'dot-waiting' },
    { key: 'done',    statuses: ['done'],                label: 'board_lane_done',    dot: 'dot-done',   days: 7 },
    { key: 'failed',  statuses: ['failed', 'cancelled'], label: 'board_lane_failed',  dot: 'dot-failed', days: 30 },
];
// Finished lanes grow forever. The board keeps the recent end of them (a
// failure stays on longer than a success, it still wants a look) and the
// all-tasks list holds the rest.
const BOARD_FINISHED_LIMIT = 30;
// Same limits as agent/task/checkpoints.py.
const BOARD_MAX_CHECKPOINTS = 10;
const BOARD_CHECKPOINT_LIMIT = 200;

let boardTasks = [];
let boardCounts = {};
let boardApprovals = [];
let boardSettings = null;
let boardLoading = false;
let boardLoaded = false;
let boardRefreshTimer = null;

function setTaskFeatureEnabled(enabled) {
    enabled = !!enabled;
    const changed = enabled !== taskFeatureEnabled;
    taskFeatureEnabled = enabled;
    try {
        localStorage.setItem('cow_task_enabled', enabled ? '1' : '0');
    } catch (_) { /* private mode */ }
    const tab = document.getElementById('tasks-tab-board');
    if (tab) tab.classList.toggle('hidden', !enabled);
    const bell = document.getElementById('approval-bell');
    if (bell) bell.classList.toggle('hidden', !enabled);
    relabelTasksView(enabled);
    if (!changed || typeof currentView === 'undefined' || currentView !== 'tasks') return;
    if (!enabled && tasksActiveTab === 'board') switchTasksTab('tasks');
    // Landed before we knew the board exists: on /scheduler/board, or on the
    // view itself with no tab named and the board picked last (or nothing
    // picked yet), the board is where it should have opened.
    if (enabled && tasksActiveTab !== 'board') {
        const named = typeof _routeParse === 'function' ? _routeParse(location.pathname).tab : '';
        if ((named || rememberedTasksTab() || 'board') === 'board') switchTasksTab('board');
    }
}

// Off, the Tasks view is the scheduler it always was; on, it holds the board
// as well, and its menu entry, title and tabs say so.
function relabelTasksView(enabled) {
    const relabel = (el, key) => {
        if (!el) return;
        el.dataset.i18n = key;
        el.textContent = t(key);
    };
    MENU_BUILTINS.tasks.icon = enabled ? 'fa-list-check' : 'fa-clock';
    MENU_BUILTINS.tasks.label = enabled ? 'menu_tasks_all' : 'menu_tasks';
    VIEW_META.tasks.page = MENU_BUILTINS.tasks.label;
    if (currentView === 'tasks') relabel(document.getElementById('breadcrumb-page'), VIEW_META.tasks.page);
    document.querySelectorAll('.sidebar-item[data-view="tasks"]').forEach(item => {
        const icon = item.querySelector('.item-icon');
        // A user-picked icon stays.
        if (icon && (icon.classList.contains('fa-clock') || icon.classList.contains('fa-list-check'))) {
            icon.classList.toggle('fa-clock', !enabled);
            icon.classList.toggle('fa-list-check', enabled);
        }
        relabel(item.querySelector('[data-i18n]'), MENU_BUILTINS.tasks.label);
    });
    relabel(document.getElementById('tasks-title'), enabled ? 'tasks_title_all' : 'tasks_title');
    relabel(document.querySelector('#tasks-tab-tasks [data-i18n]'), enabled ? 'tasks_tab_scheduled' : 'tasks_tab_tasks');
    if (typeof syncSidebarTips === 'function') syncSidebarTips();
}

// ---- Data -----------------------------------------------------------------

function boardFetchJSON(url, options) {
    return fetch(url, options).then(r => r.json().catch(() => {
        throw new Error(`HTTP ${r.status}`);
    })).then(data => {
        if (!data || data.status !== 'success') throw new Error((data && data.message) || 'request failed');
        return data;
    });
}

function loadTaskBoard() {
    if (!taskFeatureEnabled || boardLoading) return;
    boardLoading = true;
    const lanes = document.getElementById('board-lanes');
    if (lanes && !boardLoaded) {
        lanes.classList.add('is-loading');
        lanes.innerHTML = `<div class="board-loading"><i class="fas fa-spinner fa-spin"></i>${escapeHtml(t('board_loading'))}</div>`;
    }
    Promise.all([
        boardFetchJSON('/api/tasks?agent_id=&limit=300'),
        boardFetchJSON('/api/approvals?status=pending&agent_id='),
        boardSettings ? Promise.resolve({ settings: boardSettings }) : boardFetchJSON('/api/tasks/settings?agent_id=').catch(() => ({ settings: null })),
        // Cards fall back to the default face without the roster.
        agentCatalog.length ? Promise.resolve() : loadAgentCatalog().catch(() => {}),
    ]).then(([taskData, apprData, settingsData]) => {
        boardLoaded = true;
        if (lanes) lanes.classList.remove('is-loading');
        boardTasks = taskData.tasks || [];
        boardCounts = taskData.counts || {};
        boardApprovals = apprData.approvals || [];
        if (settingsData.settings) boardSettings = settingsData.settings;
        if (!taskData.enabled) { setTaskFeatureEnabled(false); return; }
        renderTaskBoard();
        if (typeof renderApprovalInbox === 'function') renderApprovalInbox(boardApprovals);
    }).catch(() => {
        if (lanes && !boardLoaded) {
            lanes.innerHTML = `<div class="board-loading">${escapeHtml(t('board_load_failed'))}</div>`;
        }
    }).finally(() => {
        boardLoading = false;
        scheduleBoardRefresh();
    });
}

// Live while the board is on screen: running cards move on their own.
function scheduleBoardRefresh() {
    clearTimeout(boardRefreshTimer);
    if (typeof currentView === 'undefined' || currentView !== 'tasks' || tasksActiveTab !== 'board') return;
    const busy = boardTasks.some(task => ['running', 'queued', 'stopping'].includes(task.status));
    boardRefreshTimer = setTimeout(() => {
        if (currentView === 'tasks' && tasksActiveTab === 'board' && !document.hidden) loadTaskBoard();
        else scheduleBoardRefresh();
    }, busy ? 4000 : 15000);
}

// ---- Rendering --------------------------------------------------------------

function boardRelTime(sec) {
    if (!sec) return '';
    const diff = Math.max(0, Date.now() / 1000 - sec);
    if (diff < 60) return t('board_time_now');
    if (diff < 3600) return t('board_time_min').replace('{n}', Math.floor(diff / 60));
    if (diff < 86400) return t('board_time_hour').replace('{n}', Math.floor(diff / 3600));
    return new Date(sec * 1000).toLocaleDateString();
}

function boardDuration(start, end) {
    if (!start) return '';
    const s = Math.max(0, Math.round((end || Date.now() / 1000) - start));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m ${s % 60}s`;
    return `${Math.floor(m / 60)}h ${m % 60}m`;
}

const BOARD_SOURCES = {
    manual:   ['fa-hand-pointer', 'board_source_manual'],
    chat:     ['fa-comment-dots', 'board_source_chat'],
    schedule: ['fa-clock', 'board_source_schedule'],
    task:     ['fa-sitemap', 'board_source_task'],
};

function boardSourceChip(task) {
    const [icon, key] = BOARD_SOURCES[task.source] || BOARD_SOURCES.manual;
    return `<span class="board-chip"><i class="fas ${icon}"></i>${escapeHtml(t(key))}</span>`;
}

function boardSourceInline(task) {
    const [icon, key] = BOARD_SOURCES[task.source] || BOARD_SOURCES.manual;
    // With several people it says who, and the icon alone says how.
    const who = task.creator && task.creator.name;
    return `<i class="fas ${icon}" title="${escapeHtml(t(key))}"></i><span class="board-card-who">${escapeHtml(who || t(key))}</span>`;
}

// Who does the work. Shown on every card, a single-Agent install included:
// the face is what tells a task apart from a scheduled message at a glance.
function boardOwner(agentId) {
    const agent = findAgent(agentId) || findAgent(defaultAgentId);
    const name = agent ? (agent.name || agent.id) : (agentId || '');
    return `<span class="board-card-owner">${agentAvatarHTML(agent, 20)}<span>${escapeHtml(name)}</span></span>`;
}

function renderTaskBoard() {
    const lanesEl = document.getElementById('board-lanes');
    if (!lanesEl) return;
    const approvalsByTask = {};
    boardApprovals.forEach(appr => {
        if (appr.task_id) (approvalsByTask[appr.task_id] = approvalsByTask[appr.task_id] || []).push(appr);
    });
    const conflicts = boardApprovals.filter(isBoardConflict);

    lanesEl.innerHTML = '';
    BOARD_LANES.forEach(lane => {
        let items = boardTasks.filter(task => lane.statuses.includes(task.status));
        if (lane.key === 'queued') items = items.slice().reverse();  // oldest runs first
        const finished = !!lane.days;
        if (finished) {
            const since = Date.now() / 1000 - lane.days * 86400;
            items = items.filter(task => (task.finished_at || task.updated_at) >= since);
        }
        const extra = lane.key === 'waiting' ? conflicts : [];
        const total = items.length + extra.length;
        const shown = finished ? items.slice(0, BOARD_FINISHED_LIMIT) : items;
        const allTime = finished ? lane.statuses.reduce((n, st) => n + (boardCounts[st] || 0), 0) : 0;

        const laneEl = document.createElement('section');
        laneEl.className = 'board-lane';
        laneEl.innerHTML = `
            <header class="board-lane-head">
                <span class="board-lane-dot ${lane.dot}"></span>
                <span class="board-lane-title">${escapeHtml(t(lane.label))}</span>
                <span class="board-lane-count${lane.key === 'waiting' && total ? ' is-alert' : ''}">${total}</span>
            </header>
            <div class="board-lane-body"></div>`;
        const body = laneEl.querySelector('.board-lane-body');
        extra.forEach(appr => body.appendChild(renderBoardConflictCard(appr)));
        shown.forEach(task => body.appendChild(renderBoardCard(task, approvalsByTask[task.id] || [])));
        if (!total) {
            body.innerHTML = `<div class="board-lane-empty">${escapeHtml(t('board_lane_empty_' + lane.key))}</div>`;
        }
        if (finished && allTime > shown.length) {
            const more = document.createElement('button');
            more.className = 'board-lane-more';
            more.innerHTML = `${escapeHtml(t('board_view_all').replace('{n}', allTime))}<i class="fas fa-arrow-right"></i>`;
            more.addEventListener('click', () => openBoardHistory(lane.statuses.join(',')));
            body.appendChild(more);
        }
        lanesEl.appendChild(laneEl);
    });
    renderBoardSummary();
    updateBoardTabBadge();
}

function renderBoardSummary() {
    const el = document.getElementById('board-summary');
    if (!el || !boardSettings) return;
    const running = boardTasks.filter(task => task.status === 'running').length;
    el.innerHTML = `
        <span class="board-summary-item"><span class="board-lane-dot dot-running"></span>${escapeHtml(t('board_summary_running'))} <b>${running} / ${boardSettings.max_concurrency}</b></span>
        <span class="board-summary-link is-quiet ml-auto" onclick="openBoardHistory()"><i class="fas fa-list-ul text-[10px]"></i>${escapeHtml(t('board_all_tasks'))}</span>`;
}

function updateBoardTabBadge(count) {
    const badge = document.getElementById('board-tab-badge');
    if (!badge) return;
    const n = typeof count === 'number' ? count : boardApprovals.length;
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.classList.toggle('hidden', !n);
}

function boardStatusMarker(status) {
    if (status === 'running') return '<span class="board-card-pulse"></span>';
    const lane = BOARD_LANES.find(l => l.statuses.includes(status)) || BOARD_LANES[0];
    return `<span class="board-card-dot ${status === 'cancelled' ? 'dot-cancelled' : lane.dot}"></span>`;
}

function boardCardSub(task) {
    const sub = [`<span class="board-card-id">#${task.id}</span>`, boardSourceInline(task)];
    if (task.run_count > 1) sub.push(`<span>${escapeHtml(t('board_round').replace('{n}', task.run_count))}</span>`);
    if (task.status === 'cancelled') sub.push(`<span>${escapeHtml(t('board_status_cancelled'))}</span>`);
    return sub;
}

// A card says what the task is, where it stands and who has it. Deciding an
// approval takes the detail dialog or the inbox; a card only flags it.
function renderBoardCard(task, approvals) {
    const card = document.createElement('article');
    const status = task.status;
    const active = ['queued', 'running', 'waiting', 'stopping'].includes(status);
    card.className = 'board-card'
        + (status === 'running' ? ' is-running' : '')
        + (status === 'cancelled' ? ' is-muted' : '');
    card.dataset.taskId = task.id;

    const marker = boardStatusMarker(status);
    const sub = boardCardSub(task);

    let callout = '';
    if (status === 'stopping') {
        callout = `<div class="board-card-callout is-stopping"><i class="fas fa-spinner fa-spin"></i><span>${escapeHtml(t('board_status_stopping'))}</span></div>`;
    } else if (status === 'waiting' && !(task.awaiting_approval ?? approvals.length)) {
        callout = `<div class="board-card-callout is-wait"><i class="fas fa-hand"></i><span>${escapeHtml(t('board_status_stopped'))}</span></div>`;
    } else if (status === 'waiting') {
        const what = approvals.map(a => a.label).filter(Boolean).join('、');
        const label = `<b class="callout-key">${escapeHtml(t('board_wait_approval'))}</b>${what ? ` · ${escapeHtml(what)}` : ''}`;
        callout = `<div class="board-card-callout is-wait"><i class="fas fa-shield-halved"></i><span>${label}</span></div>`;
    } else if (status === 'failed' && task.error) {
        callout = `<div class="board-card-callout is-error"><i class="fas fa-circle-exclamation"></i><span>${escapeHtml(task.error)}</span></div>`;
    }

    let right;
    if (status === 'running') {
        right = `<span class="board-card-time is-live">${escapeHtml(boardDuration(task.started_at))}</span>`;
    } else if (status === 'waiting' && approvals.length > 1) {
        right = `<span class="board-card-pill">${escapeHtml(t('board_pending_n').replace('{n}', approvals.length))}</span>`;
    } else {
        const when = active ? (task.started_at || task.created_at) : (task.finished_at || task.updated_at);
        right = `<span class="board-card-time">${escapeHtml(boardRelTime(when))}</span>`;
    }

    card.innerHTML = `
        <button class="board-card-action${status === 'stopping' || task.can_manage === false ? ' hidden' : ''}" title="${escapeHtml(t(active ? 'board_cancel_task' : 'board_delete'))}">
            <i class="fas ${active ? 'fa-xmark' : 'fa-trash-can'}"></i>
        </button>
        <div class="board-card-head">${marker}<div class="board-card-title">${escapeHtml(task.title || '')}</div></div>
        <div class="board-card-sub">${sub.join('<span class="sep">·</span>')}</div>
        ${callout}
        <div class="board-card-foot">${boardOwner(task.agent_id)}${right}</div>`;
    card.querySelector('.board-card-action').addEventListener('click', (e) => {
        e.stopPropagation();
        boardTaskAction(active ? 'cancel' : 'delete', task);
    });
    card.addEventListener('click', () => openBoardDetail(task.id));
    return card;
}

// A sync conflict belongs to no task, yet waits on the user like one.
function isBoardConflict(appr) {
    return appr.kind === 'asset_conflict' && !appr.task_id;
}

function renderBoardConflictCard(appr) {
    const card = document.createElement('article');
    card.className = 'board-card';
    const path = (appr.payload && appr.payload.path) || appr.label || '';
    const summary = (appr.summary || '').replace(/`/g, '');
    const label = t('assets_conflict_title') + (summary ? ` · ${summary}` : '');
    card.innerHTML = `
        <div class="board-card-head"><span class="board-card-dot dot-waiting"></span><div class="board-card-title">${escapeHtml(path)}</div></div>
        <div class="board-card-sub"><i class="fas fa-rotate"></i><span>${escapeHtml(t('sync_title'))}</span><span class="sep">·</span><span>${escapeHtml(boardRelTime(appr.created_at))}</span></div>
        <div class="board-card-callout is-wait"><i class="fas fa-code-compare"></i><span>${escapeHtml(label)}</span></div>`;
    card.addEventListener('click', () => {
        if (typeof openAssetsConflict === 'function') openAssetsConflict(appr);
    });
    return card;
}

// ---- All tasks ------------------------------------------------------------------

const BOARD_HISTORY_STATUSES = [
    { key: '', label: 'board_filter_all' },
    { key: 'done', label: 'board_lane_done' },
    { key: 'failed,cancelled', label: 'board_lane_failed' },
];
const BOARD_HISTORY_PAGE = 50;
let boardHistory = { status: '', source: '', items: [], total: 0 };
let boardHistorySeq = 0;

function openBoardHistory(status) {
    boardHistory = { status: status || '', source: '', items: [], total: 0 };
    renderBoardHistoryFilters();
    document.getElementById('board-history-list').innerHTML =
        `<div class="py-10 text-center text-slate-400 text-sm"><i class="fas fa-spinner fa-spin mr-2"></i>${escapeHtml(t('board_loading'))}</div>`;
    boardModal('board-history-modal-overlay').classList.remove('hidden');
    loadBoardHistory(true);
}

function boardHistoryIsOpen() {
    const overlay = boardModal('board-history-modal-overlay');
    return overlay && !overlay.classList.contains('hidden');
}

function renderBoardHistoryFilters() {
    const seg = (el, options, current, field) => {
        el.innerHTML = options.map(o =>
            `<button class="board-seg-btn${o.key === current ? ' is-active' : ''}" data-key="${o.key}">${escapeHtml(t(o.label))}</button>`).join('');
        el.querySelectorAll('.board-seg-btn').forEach(btn => btn.addEventListener('click', () => {
            if (boardHistory[field] === btn.dataset.key) return;
            boardHistory[field] = btn.dataset.key;
            renderBoardHistoryFilters();
            loadBoardHistory(true);
        }));
    };
    const sources = [{ key: '', label: 'board_filter_all_sources' }]
        .concat(Object.keys(BOARD_SOURCES).map(key => ({ key, label: BOARD_SOURCES[key][1] })));
    seg(document.getElementById('board-history-state'), BOARD_HISTORY_STATUSES, boardHistory.status, 'status');
    seg(document.getElementById('board-history-source'), sources, boardHistory.source, 'source');
}

function loadBoardHistory(reset) {
    const seq = ++boardHistorySeq;
    const params = new URLSearchParams({
        agent_id: '', limit: String(BOARD_HISTORY_PAGE), offset: String(reset ? 0 : boardHistory.items.length),
        status: boardHistory.status, source: boardHistory.source,
    });
    const moreBtn = document.getElementById('board-history-more');
    if (moreBtn) moreBtn.disabled = true;
    boardFetchJSON(`/api/tasks?${params}`).then(data => {
        if (seq !== boardHistorySeq) return;
        boardHistory.items = (reset ? [] : boardHistory.items).concat(data.tasks || []);
        boardHistory.total = data.total || 0;
        renderBoardHistoryList();
    }).catch(err => {
        if (seq !== boardHistorySeq) return;
        document.getElementById('board-history-list').innerHTML =
            `<div class="bd-box is-error">${escapeHtml(err.message || t('board_load_failed'))}</div>`;
    });
}

function renderBoardHistoryList() {
    const list = document.getElementById('board-history-list');
    document.getElementById('board-history-count').textContent = t('board_history_count').replace('{n}', boardHistory.total);
    if (!boardHistory.items.length) {
        list.innerHTML = `<div class="board-lane-empty mt-2">${escapeHtml(t('board_history_empty'))}</div>`;
        return;
    }
    list.innerHTML = '';
    boardHistory.items.forEach(task => {
        const active = ['queued', 'running', 'waiting', 'stopping'].includes(task.status);
        const when = active ? (task.started_at || task.created_at) : (task.finished_at || task.updated_at);
        const took = !active && task.started_at ? boardDuration(task.started_at, task.finished_at || task.updated_at) : '';
        const row = document.createElement('div');
        row.className = 'board-hrow';
        row.innerHTML = `
            ${boardStatusMarker(task.status)}
            <div class="board-hrow-main">
                <div class="board-hrow-title">${escapeHtml(task.title || '')}</div>
                <div class="board-card-sub">${boardCardSub(task).join('<span class="sep">·</span>')}</div>
            </div>
            <div class="board-hrow-owner">${boardOwner(task.agent_id)}</div>
            <div class="board-hrow-time"><div>${escapeHtml(boardRelTime(when))}</div>${took ? `<div>${escapeHtml(took)}</div>` : ''}</div>`;
        row.addEventListener('click', () => openBoardDetail(task.id));
        list.appendChild(row);
    });
    if (boardHistory.items.length < boardHistory.total) {
        list.insertAdjacentHTML('beforeend',
            `<div class="flex justify-center pt-3"><button id="board-history-more" class="board-btn board-btn-link">${escapeHtml(t('board_load_more'))}</button></div>`);
        document.getElementById('board-history-more').addEventListener('click', () => loadBoardHistory(false));
    }
}

// ---- Create -----------------------------------------------------------------

function boardModal(id) { return document.getElementById(id); }

function closeBoardModal(id) {
    const overlay = boardModal(id);
    if (overlay) overlay.classList.add('hidden');
}

// Files added to the task being written; uploaded as they are picked.
let boardCreateFiles = [];

function renderBoardCreateFiles() {
    const box = document.getElementById('board-task-files');
    box.classList.toggle('hidden', !boardCreateFiles.length);
    box.innerHTML = boardFileChipsHtml(boardCreateFiles);
}

function uploadBoardCreateFiles(files) {
    for (const file of files) {
        const entry = { file_name: file.name || 'image.png', file_type: 'file', _uploading: true };
        boardCreateFiles.push(entry);
        const form = new FormData();
        form.append('file', file, entry.file_name);
        fetch('/upload', { method: 'POST', body: form }).then(r => r.json()).then(data => {
            if (!data || data.status !== 'success') throw new Error(data && data.message);
            Object.assign(entry, {
                file_path: data.file_path, file_name: data.file_name, file_type: data.file_type, preview_url: data.preview_url,
            });
            delete entry._uploading;
        }).catch(err => {
            console.warn('[TaskBoard] upload failed:', err);
            boardCreateFiles = boardCreateFiles.filter(f => f !== entry);
            document.getElementById('board-task-status').textContent = t('board_action_failed');
        }).finally(renderBoardCreateFiles);
    }
    renderBoardCreateFiles();
}

(function wireBoardCreateFiles() {
    const input = document.getElementById('board-task-file-input');
    if (!input) return;
    document.getElementById('board-task-attach').addEventListener('click', () => input.click());
    input.addEventListener('change', () => {
        uploadBoardCreateFiles(Array.from(input.files || []));
        input.value = '';
    });
    document.getElementById('board-task-prompt').addEventListener('paste', (e) => {
        const files = Array.from(e.clipboardData?.items || []).filter(i => i.kind === 'file').map(i => i.getAsFile()).filter(Boolean);
        if (!files.length) return;
        e.preventDefault();
        uploadBoardCreateFiles(files);
    });
    document.getElementById('board-task-files').addEventListener('click', (e) => {
        const btn = e.target.closest('.att-remove');
        if (!btn) return;
        boardCreateFiles.splice(Number(btn.dataset.idx), 1);
        renderBoardCreateFiles();
    });
})();

function openBoardTaskModal(prefill) {
    if (!taskFeatureEnabled) return;
    const overlay = boardModal('board-task-modal-overlay');
    document.getElementById('board-task-prompt').value = (prefill && prefill.prompt) || '';
    document.getElementById('board-task-title').value = (prefill && prefill.title) || '';
    document.getElementById('board-task-status').textContent = '';
    boardCreateFiles = [];
    renderBoardCreateFiles();
    initBoardCreateFields();
    const agentWrap = document.getElementById('board-task-agent-wrap');
    const picker = document.getElementById('board-task-agent');
    const agents = (agentCatalog || []).filter(a => a.enabled !== false);
    if (multiAgentMode() && agents.length > 1) {
        const current = agents.some(a => a.id === activeAgentId) ? activeAgentId
            : (agents.some(a => a.id === defaultAgentId) ? defaultAgentId : agents[0].id);
        initDropdown(picker, agents.map(a => ({ value: a.id, label: a.name || a.id, agent: a })),
            current, () => {}, { withAvatar: true });
        agentWrap.classList.remove('hidden');
    } else {
        picker._ddValue = '';
        agentWrap.classList.add('hidden');
    }
    overlay.classList.remove('hidden');
    setTimeout(() => document.getElementById('board-task-prompt').focus(), 30);
}

// ---- Where a task reports, and where it stops to ask ----------------------------

const BOARD_TARGET_STORE = 'cow_task_target';
let boardTargetsCache = null;
let boardCreateTarget = null;
let boardCreateCheckpoints = null;

function loadBoardTargets(force) {
    if (boardTargetsCache && !force) return Promise.resolve(boardTargetsCache);
    return boardFetchJSON('/api/tasks/targets').then(data => {
        boardTargetsCache = { bots: data.bots || [], people: data.people || [] };
        return boardTargetsCache;
    });
}

// Chat avatars from the contact directory, fetched apart from the targets so
// the picker shows at once and the faces fill in when they arrive.
let boardAvatarsPromise = null;
function loadBoardAvatars(force) {
    if (!boardAvatarsPromise || force) {
        boardAvatarsPromise = boardFetchJSON('/api/tasks/targets?avatars=1')
            .then(data => data.avatars || {})
            .catch(() => ({}));
    }
    return boardAvatarsPromise;
}

// "@<id>" is a member, reached in the chat they last used; anything else is a
// bot's chat.
function boardTargetKey(target) {
    if (target && target.member_id) return `@${target.member_id}`;
    return target && target.receiver ? `${target.instance_id || ''}\n${target.receiver}` : '';
}

function boardTargetFromKey(key) {
    if (!key) return null;
    if (key.startsWith('@')) return { member_id: key.slice(1) };
    const [instance_id, receiver] = key.split('\n');
    return { instance_id, receiver };
}

function refreshBoardTargetsButton(btn, then) {
    const icon = btn && btn.querySelector('i');
    if (icon) icon.classList.add('fa-spin');
    then().finally(() => { if (icon) icon.classList.remove('fa-spin'); });
}

// A new task reports where the last one did, while that chat is still there.
function initBoardCreateFields() {
    const targetBox = document.getElementById('board-task-target');
    targetBox.innerHTML = '';
    boardCreateTarget = null;
    boardCreateCheckpoints = mountCheckpointEditor(document.getElementById('board-task-checkpoints'), [], () => {});
    const approver = document.getElementById('board-task-approver');
    approver._approvers = [];
    document.getElementById('board-task-approver-wrap').classList.add('hidden');
    let remembered = '';
    try { remembered = localStorage.getItem(BOARD_TARGET_STORE) || ''; } catch (_) { /* private mode */ }
    const mount = (current) => { boardCreateTarget = mountTargetPicker(targetBox, current, () => {}); };
    loadBoardTargets(true).then(cache => {
        const chats = [].concat(...cache.bots.map(b => b.chats), cache.people.map(p => ({ member_id: p.id })));
        document.getElementById('board-task-approver-wrap').classList.toggle('hidden', !cache.people.length);
        mountApproverPicker(approver, []);
        mount(chats.find(c => boardTargetKey(c) === remembered) || null);
    }).catch(() => mount(null));
    mountBoardModelPicker(document.getElementById('board-task-model'));
}

function boardPersonOptions(people) {
    return people.map(p => ({
        value: p.id, label: p.name, hint: p.channel_label || t('board_target_inbox'),
        ...boardChatGlyph(false),
    }));
}

// Who settles what the task asks, any one of them. None ticked leaves it to
// whoever set it up. ``el._approvers`` holds the ticked ids.
function mountApproverPicker(el, values, onChange, readOnly) {
    el._approvers = (values || []).filter(Boolean);
    loadBoardTargets().then(cache => {
        el.innerHTML = cache.people.map(p => `<label class="approver-option">
            <input type="checkbox" value="${escapeHtml(p.id)}"${el._approvers.includes(p.id) ? ' checked' : ''}${readOnly ? ' disabled' : ''}>
            <span>${escapeHtml(p.name)}</span></label>`).join('');
        el.onchange = () => {
            el._approvers = Array.from(el.querySelectorAll('input:checked'), box => box.value);
            if (onChange) onChange(el._approvers);
        };
    }).catch(() => {});
}

// Empty runs the task on its Agent's own model; otherwise "<provider>\n<model>".
// A picked model the catalog no longer lists stays shown.
function mountBoardModelPicker(el, value = '') {
    if (!el) return;
    const fallback = [{ value: '', label: t('board_model_agent'), hint: '' }];
    const paint = (options, picked) => {
        if (picked && !options.some(o => o.value === picked)) {
            options = options.concat([{ value: picked, label: picked.split('\n')[1] || picked, hint: '' }]);
        }
        initDropdown(el, options, picked, () => {});
    };
    paint(fallback, value);
    boardFetchJSON('/api/tasks/models').then(data => {
        const options = fallback.slice();
        (data.providers || []).forEach(p => (p.models || []).forEach(m => options.push({
            value: `${p.id}\n${m}`,
            label: (p.labels && p.labels[m]) || m,
            hint: localizedLabel(p.label),
        })));
        paint(options, getDropdownValue(el) || value);
    }).catch(() => {});
}

function boardDropdownHtml(cls) {
    return `<div class="cfg-dropdown ${cls}" tabindex="0">
        <div class="cfg-dropdown-selected"><span class="cfg-dropdown-text">--</span><i class="fas fa-chevron-down cfg-dropdown-arrow"></i></div>
        <div class="cfg-dropdown-menu"></div>
    </div>`;
}

function boardChatLabel(chat) {
    const kind = t(chat.is_group ? 'board_target_group' : 'board_target_direct');
    return chat.name ? `${kind} · ${chat.name}` : kind;
}

function boardChatGlyph(isGroup) {
    return isGroup ? { glyph: 'fa-users', glyphTone: 'is-group' } : { glyph: 'fa-user' };
}

// Chats come most recent first; a direct chat is the safer default than a group.
function boardDefaultChat(bot) {
    const chats = (bot && bot.chats) || [];
    return chats.find(c => !c.is_group) || chats[0] || null;
}

// Where a task reports, picked in two steps: which bot, then which of the
// chats it has had; a member takes one step. `current` is the saved target
// ({instance_id, receiver, label} or {member_id}) or null for the console
// only; onChange gets the same shape.
function mountTargetPicker(box, current, onChange) {
    if (!box) return null;
    box.innerHTML = `<div class="tp-row">${boardDropdownHtml('tp-bot')}${boardDropdownHtml('tp-chat hidden')}</div><p class="tp-hint hidden"></p>`;
    const botEl = box.querySelector('.tp-bot');
    const chatEl = box.querySelector('.tp-chat');
    const hintEl = box.querySelector('.tp-hint');
    let bots = [];
    let avatars = {};
    let key = boardTargetKey(current);
    let botId = key.startsWith('@') ? key : current && current.receiver ? (current.instance_id || '') : '';
    const findBot = id => bots.find(b => b.instance_id === id);
    // Only what needs doing shows under the picker; how it works is in the
    // field's tooltip.
    const say = (icon, text, cls) => {
        hintEl.className = `tp-hint${cls ? ' ' + cls : ''}${text ? '' : ' hidden'}`;
        hintEl.innerHTML = text ? `${icon ? `<i class="fas ${icon}"></i>` : ''}<span>${escapeHtml(text)}</span>` : '';
    };
    const pick = (newKey) => {
        if (newKey === key) return;
        key = newKey;
        onChange(boardTargetFromKey(key));
    };

    const paintChats = () => {
        if (botId.startsWith('@')) {
            chatEl.classList.add('hidden');
            say('', '');
            return;
        }
        if (!botId) {
            chatEl.classList.add('hidden');
            say('fa-circle-info', bots.length ? '' : t('board_target_no_bots'));
            return;
        }
        const bot = findBot(botId);
        if (!bot) {
            chatEl.classList.add('hidden');
            say('fa-triangle-exclamation', t('board_target_bot_off'), 'is-warn');
            return;
        }
        if (!key && bot.chats.length) pick(boardTargetKey(boardDefaultChat(bot)));
        const options = bot.chats.map(c => ({
            value: boardTargetKey(c),
            label: boardChatLabel(c),
            hint: c.last_seen_at ? t('board_target_seen').replace('{t}', boardRelTime(c.last_seen_at)) : '',
            ...boardChatGlyph(c.is_group),
            icon: avatars[boardTargetKey(c)] || '',
            iconRound: true,
        }));
        // A chat the directory has since forgotten stays selectable as saved.
        if (key && !options.some(o => o.value === key)) {
            options.unshift({ value: key, label: (current && current.label) || t('board_target_direct'), hint: '', ...boardChatGlyph(false) });
        }
        if (!options.length) {
            chatEl.classList.add('hidden');
            say('fa-circle-info', t('board_target_no_chat').replace('{bot}', bot.label), 'is-warn');
            return;
        }
        chatEl.classList.remove('hidden');
        initDropdown(chatEl, options, key, pick);
        say('', '');
    };

    const draw = (force) => loadBoardTargets(force).then(cache => {
        bots = cache.bots;
        const options = [{ value: '', label: t('board_target_console'), hint: t('board_target_console_hint') }]
            .concat(boardPersonOptions(cache.people).map(o => ({ ...o, value: `@${o.value}` })))
            .concat(bots.map(b => ({ value: b.instance_id, label: b.label, hint: t('board_target_bot_hint').replace('{n}', b.chats.length) })));
        if (botId && !options.some(o => o.value === botId)) {
            options.push({ value: botId, label: (current && current.label) || botId, hint: t('board_target_bot_off_short') });
        }
        initDropdown(botEl, options, botId, (id) => {
            if (id === botId) return;
            botId = id;
            const chat = id && !id.startsWith('@') ? boardDefaultChat(findBot(id)) : null;
            pick(id.startsWith('@') ? id : boardTargetKey(chat));
            paintChats();
        });
        paintChats();
        loadBoardAvatars(force).then(found => {
            if (!Object.keys(found).length) return;
            avatars = found;
            paintChats();
        });
    }).catch(() => {
        initDropdown(botEl, [{ value: '', label: t('board_target_console'), hint: '' }], '', () => {});
        say('fa-circle-exclamation', t('board_load_failed'), 'is-warn');
    });
    draw(false);
    return { refresh: () => draw(true), target: () => boardTargetFromKey(key) };
}

// Where a task stops for the user's go-ahead, in the user's own words; the
// Agent pauses at each and asks. onChange gets { checkpoints }.
function mountCheckpointEditor(box, initial, onChange) {
    if (!box) return null;
    const checkpoints = (initial || []).slice();
    box.innerHTML = `
        <div class="ckpt-list"></div>
        <div class="ckpt-add">
            <input type="text" class="ckpt-input" maxlength="${BOARD_CHECKPOINT_LIMIT}" placeholder="${escapeHtml(t('ckpt_placeholder'))}">
            <button type="button" class="ckpt-add-btn" disabled><i class="fas fa-plus"></i><span>${escapeHtml(t('ckpt_add'))}</span></button>
        </div>`;
    const listEl = box.querySelector('.ckpt-list');
    const input = box.querySelector('.ckpt-input');
    const addBtn = box.querySelector('.ckpt-add-btn');
    const emit = () => onChange({ checkpoints: checkpoints.slice() });

    const paint = () => {
        listEl.innerHTML = checkpoints.length ? checkpoints.map((text, i) => `
            <div class="ckpt-item">
                <i class="fas fa-hand ckpt-item-icon"></i>
                <span class="ckpt-item-text">${escapeHtml(text)}</span>
                <button type="button" class="ckpt-remove" data-cp="${i}" title="${escapeHtml(t('ckpt_remove'))}"><i class="fas fa-xmark"></i></button>
            </div>`).join('') : '';
        listEl.classList.toggle('hidden', !checkpoints.length);
        listEl.querySelectorAll('.ckpt-remove').forEach(btn => btn.addEventListener('click', () => {
            checkpoints.splice(+btn.dataset.cp, 1);
            paint();
            emit();
        }));
    };
    const addCustom = () => {
        const text = input.value.replace(/\s+/g, ' ').trim();
        if (!text) return;
        if (!checkpoints.includes(text)) {
            if (checkpoints.length >= BOARD_MAX_CHECKPOINTS) {
                input.setCustomValidity(t('ckpt_limit').replace('{n}', BOARD_MAX_CHECKPOINTS));
                input.reportValidity();
                return;
            }
            checkpoints.push(text);
            emit();
        }
        input.value = '';
        addBtn.disabled = true;
        paint();
        input.focus();
    };
    let composing = false;
    input.addEventListener('compositionstart', () => { composing = true; });
    input.addEventListener('compositionend', () => { composing = false; });
    input.addEventListener('input', () => {
        input.setCustomValidity('');
        addBtn.disabled = !input.value.trim();
    });
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !composing && !e.isComposing) { e.preventDefault(); addCustom(); }
    });
    addBtn.addEventListener('click', addCustom);
    paint();
    return { value: () => checkpoints.slice() };
}

function submitBoardTask() {
    const prompt = document.getElementById('board-task-prompt').value.trim();
    const status = document.getElementById('board-task-status');
    if (!prompt) {
        status.textContent = t('board_prompt_required');
        document.getElementById('board-task-prompt').focus();
        return;
    }
    if (boardCreateFiles.some(f => f._uploading)) return;
    const btn = document.getElementById('board-task-submit');
    btn.disabled = true;
    const agentId = getDropdownValue(document.getElementById('board-task-agent')) || activeAgentId || defaultAgentId || '';
    const [provider, model] = (getDropdownValue(document.getElementById('board-task-model')) || '').split('\n');
    boardFetchJSON('/api/tasks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            prompt,
            attachments: boardCreateFiles.map(f => ({ file_path: f.file_path, file_name: f.file_name, file_type: f.file_type })),
            title: document.getElementById('board-task-title').value.trim(),
            target: boardCreateTarget ? boardCreateTarget.target() : null,
            checkpoints: boardCreateCheckpoints ? boardCreateCheckpoints.value() : [],
            approvers: document.getElementById('board-task-approver')._approvers || [],
            agent_id: agentId,
            model: model || '',
            provider: model ? provider : '',
        }),
    }).then(() => {
        const target = boardCreateTarget ? boardCreateTarget.target() : null;
        try { localStorage.setItem(BOARD_TARGET_STORE, boardTargetKey(target)); } catch (_) { /* private mode */ }
        closeBoardModal('board-task-modal-overlay');
        loadTaskBoard();
    }).catch(err => {
        status.textContent = err.message || t('board_action_failed');
    }).finally(() => { btn.disabled = false; });
}

// ---- Settings ---------------------------------------------------------------

function openBoardSettingsModal() {
    const overlay = boardModal('board-settings-modal-overlay');
    if (!overlay) return;
    const status = document.getElementById('board-settings-status');
    status.textContent = '';
    const chatCreate = document.getElementById('board-setting-chat-create');
    const concurrency = document.getElementById('board-setting-concurrency');
    const fill = (settings) => {
        chatCreate.checked = settings.chat_create !== false;
        concurrency.value = settings.max_concurrency || 5;
    };
    const shown = () => `${chatCreate.checked}|${concurrency.value}`;
    if (boardSettings) fill(boardSettings);
    const before = shown();
    overlay.classList.remove('hidden');
    // The file may have changed since the board loaded; take the fresh values
    // unless the user has already started editing.
    boardFetchJSON('/api/tasks/settings?agent_id=').then(data => {
        boardSettings = data.settings;
        if (shown() === before) fill(boardSettings);
    }).catch(() => {});
}

function saveBoardSettings() {
    const status = document.getElementById('board-settings-status');
    const btn = document.getElementById('board-settings-save');
    const raw = document.getElementById('board-setting-concurrency').value.trim();
    const concurrency = Number(raw);
    if (!/^\d+$/.test(raw) || concurrency < 1 || concurrency > 99) {
        status.textContent = t('board_setting_concurrency_invalid');
        return;
    }
    status.textContent = '';
    btn.disabled = true;
    boardFetchJSON('/api/tasks/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            chat_create: document.getElementById('board-setting-chat-create').checked,
            max_concurrency: concurrency,
        }),
    }).then(data => {
        boardSettings = data.settings;
        closeBoardModal('board-settings-modal-overlay');
        renderBoardSummary();
        loadTaskBoard();
    }).catch(err => {
        status.textContent = err.message || t('board_action_failed');
    }).finally(() => { btn.disabled = false; });
}

function boardTaskAction(action, target) {
    const task = target || boardDetailTask;
    if (!task) return;
    const run = () => boardFetchJSON(`/api/tasks/${task.id}/${action}`, { method: 'POST' })
        .then(() => {
            const showing = boardDetailShowing(task.id);
            if (showing && action === 'cancel') haltBoardDetailStream();
            if (showing && action === 'delete') navigateTo('tasks', taskFeatureEnabled ? 'board' : undefined);
            else if (showing) refreshBoardDetail(task.id);
            loadTaskBoard();
            if (boardHistoryIsOpen()) loadBoardHistory(true);
        })
        .catch(err => alert(err.message || t('board_action_failed')));
    if (action === 'retry') { run(); return; }
    showConfirmDialog({
        title: t(action === 'delete' ? 'board_delete_confirm_title' : 'board_cancel_confirm_title'),
        message: t(action === 'delete' ? 'board_delete_confirm_msg' : 'board_cancel_confirm_msg'),
        okText: t(action === 'delete' ? 'board_delete' : 'board_cancel_task'),
        onConfirm: run,
    });
}

// ---- Wiring ------------------------------------------------------------------------

(function wireTaskBoard() {
    ['board-task-modal-overlay', 'board-history-modal-overlay', 'board-settings-modal-overlay',
        'approval-decide-modal-overlay'].forEach(id => {
        const overlay = document.getElementById(id);
        if (!overlay) return;
        overlay.querySelectorAll('.board-modal-close').forEach(btn => btn.addEventListener('click', () => closeBoardModal(id)));
        overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) closeBoardModal(id); });
    });
    const submit = document.getElementById('board-task-submit');
    if (submit) submit.addEventListener('click', submitBoardTask);
    const saveSettings = document.getElementById('board-settings-save');
    if (saveSettings) saveSettings.addEventListener('click', saveBoardSettings);
    const prompt = document.getElementById('board-task-prompt');
    if (prompt) prompt.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submitBoardTask();
    });
    const refresh = document.getElementById('board-task-target-refresh');
    if (refresh) refresh.addEventListener('click', () => {
        if (boardCreateTarget) refreshBoardTargetsButton(refresh, boardCreateTarget.refresh);
    });
    setTaskFeatureEnabled(taskFeatureEnabled);
})();
