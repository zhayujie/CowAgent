/* Approvals and unread task results: the header bell and its inbox, the reject
   dialog, and the light poll that keeps them (and the task board) current. These are classic scripts sharing
   one global scope; see channel/web/README.md before changing the load order. */

const APPROVAL_POLL_MS = 10000;

let approvalPending = [];
let approvalPendingCount = -1;
// Finished tasks the user has not opened yet, newest first.
let inboxResults = [];
let inboxUnreadCount = -1;
let inboxBadgeCount = 0;
let approvalSince = 0;
let approvalPollTimer = null;
let approvalDecideCtx = null;

// ---- Approval block: shared by the inbox and the task page -----------------------

function renderApprovalBlock(appr, opts) {
    opts = opts || {};
    const el = document.createElement('div');
    el.className = 'approval-block';
    el.dataset.approvalId = appr.id;
    el.dataset.pending = '1';
    // The Agent asks in its own words, so the details are prose.
    const head = `<i class="fas fa-hand"></i><span class="truncate">${escapeHtml(appr.label || '')}</span>`;
    const summary = appr.summary
        ? `<div class="approval-block-details msg-content${opts.compact ? ' is-compact' : ''}">${renderMarkdown(appr.summary)}</div>`
        : '';
    el.innerHTML = `
        <div class="approval-block-head">${head}<span class="aid">#${appr.id}</span></div>
        ${summary}
        <div class="approval-actions">
            <button class="board-btn board-btn-primary" data-act="approve"><i class="fas fa-check"></i>${escapeHtml(t('approval_approve'))}</button>
            <button class="board-btn board-btn-ghost" data-act="reject">${escapeHtml(t('approval_reject'))}</button>
        </div>`;
    el.querySelectorAll('[data-act]').forEach(btn => btn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (btn.dataset.act === 'reject') openApprovalDecide(appr, el);
        else quickApprove(appr, el);
    }));
    return el;
}

function settleApprovalBlocks(approvalId, status) {
    document.querySelectorAll(`.approval-block[data-approval-id="${approvalId}"]`).forEach(el => {
        if (el.dataset.pending !== '1') return;
        el.dataset.pending = '0';
        const actions = el.querySelector('.approval-actions');
        if (!actions) return;
        const map = {
            approved: ['is-approved', 'fa-circle-check', 'approval_state_approved'],
            rejected: ['is-rejected', 'fa-circle-xmark', 'approval_state_rejected'],
            expired:  ['is-expired', 'fa-circle-minus', 'approval_state_expired'],
            handled:  ['is-expired', 'fa-circle-check', 'approval_state_handled'],
        };
        const [cls, icon, key] = map[status] || map.handled;
        actions.innerHTML = `<span class="approval-state ${cls}"><i class="fas ${icon}"></i>${escapeHtml(t(key))}</span>`;
    });
}

function setApprovalBlockError(el, message) {
    if (!el) { alert(message); return; }
    let err = el.querySelector('.approval-block-error');
    if (!err) {
        err = document.createElement('div');
        err.className = 'approval-block-error text-xs text-red-500 mt-1.5';
        el.appendChild(err);
    }
    err.textContent = message;
}

// ---- Deciding ----------------------------------------------------------------

function postApprovalDecision(appr, payload) {
    return fetch(`/api/approvals/${appr.id}/decide`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    }).then(r => r.json()).then(data => {
        if (!data || data.status !== 'success') throw new Error((data && data.message) || t('board_action_failed'));
        settleApprovalBlocks(appr.id, data.approval && data.approval.status);
        refreshApprovals();
        if (typeof currentView !== 'undefined' && currentView === 'tasks' && tasksActiveTab === 'board') loadTaskBoard();
        if (typeof boardDetailShowing === 'function' && boardDetailShowing(appr.task_id)) refreshBoardDetail(appr.task_id);
        return data;
    });
}

function quickApprove(appr, el) {
    const buttons = el ? el.querySelectorAll('.approval-actions button') : [];
    buttons.forEach(b => { b.disabled = true; });
    postApprovalDecision(appr, { decision: 'approve' })
        .catch(err => {
            buttons.forEach(b => { b.disabled = false; });
            setApprovalBlockError(el, err.message);
        });
}

function openApprovalDecide(appr, el) {
    approvalDecideCtx = { appr, el };
    document.getElementById('approval-decide-error').classList.add('hidden');
    document.getElementById('approval-decide-note').value = '';
    document.getElementById('approval-decide-sub').textContent = `#${appr.id} · ${appr.label || ''}`;
    document.getElementById('approval-decide-modal-overlay').classList.remove('hidden');
    setTimeout(() => {
        const focus = document.getElementById('approval-decide-note');
        if (focus) focus.focus();
    }, 30);
}

function submitApprovalDecide() {
    const ctx = approvalDecideCtx;
    if (!ctx) return;
    const error = document.getElementById('approval-decide-error');
    const submit = document.getElementById('approval-decide-submit');
    submit.disabled = true;
    postApprovalDecision(ctx.appr, { decision: 'reject', note: document.getElementById('approval-decide-note').value.trim() })
        .then(() => {
            document.getElementById('approval-decide-modal-overlay').classList.add('hidden');
            approvalDecideCtx = null;
        })
        .catch(err => { error.textContent = err.message; error.classList.remove('hidden'); })
        .finally(() => { submit.disabled = false; });
}

function openApprovalSession(appr) {
    closeApprovalInbox();
    if (appr.task_id) openBoardDetail(appr.task_id);
}

// ---- Bell and inbox ------------------------------------------------------------------

function renderApprovalInbox(list) {
    approvalPending = list || [];
    const pendingIds = new Set(approvalPending.map(a => a.id));
    document.querySelectorAll('.approval-block[data-pending="1"]').forEach(el => {
        if (!pendingIds.has(+el.dataset.approvalId)) settleApprovalBlocks(el.dataset.approvalId, 'handled');
    });
    setApprovalCount(approvalPending.length);

    const listEl = document.getElementById('approval-inbox-list');
    if (!listEl) return;
    if (!approvalPending.length && !inboxResults.length) {
        listEl.innerHTML = `<div class="approval-inbox-empty"><i class="fas fa-circle-check"></i>${escapeHtml(t('inbox_empty'))}</div>`;
        return;
    }
    listEl.innerHTML = '';
    // Headings only matter once both kinds are there.
    if (approvalPending.length && inboxResults.length) listEl.appendChild(inboxSectionHead('inbox_approvals'));
    approvalPending.forEach(appr => {
        const item = document.createElement('div');
        item.className = 'inbox-item';
        item.appendChild(renderApprovalBlock(appr, { compact: true }));
        if (appr.task_id) {
            const originEl = document.createElement('div');
            originEl.className = 'inbox-item-origin';
            const origin = `${t('inbox_from_task')} #${appr.task_id}${appr.task_title ? ' · ' + appr.task_title : ''}`;
            originEl.innerHTML = `<i class="fas fa-arrow-up-right-from-square text-[9px] mr-1"></i>${escapeHtml(origin)} · ${escapeHtml(boardRelTime(appr.created_at))}`;
            originEl.addEventListener('click', () => openApprovalSession(appr));
            item.appendChild(originEl);
        }
        listEl.appendChild(item);
    });
    if (inboxResults.length) {
        const head = inboxSectionHead('inbox_results');
        const readAll = document.createElement('button');
        readAll.type = 'button';
        readAll.className = 'approval-inbox-link';
        readAll.textContent = t('inbox_mark_all_read');
        readAll.addEventListener('click', (e) => { e.stopPropagation(); markAllResultsRead(); });
        head.appendChild(readAll);
        listEl.appendChild(head);
        inboxResults.forEach(res => listEl.appendChild(inboxResultEl(res)));
    }
}

function inboxSectionHead(key) {
    const el = document.createElement('div');
    el.className = 'inbox-section-head';
    el.innerHTML = `<span>${escapeHtml(t(key))}</span>`;
    return el;
}

function inboxResultEl(res) {
    const failed = res.status === 'failed';
    const el = document.createElement('div');
    el.className = 'inbox-result' + (failed ? ' is-failed' : '');
    el.setAttribute('role', 'button');
    el.tabIndex = 0;
    el.innerHTML = `
        <i class="fas ${failed ? 'fa-circle-xmark' : 'fa-circle-check'} inbox-result-icon"></i>
        <div class="inbox-result-body">
            <div class="inbox-result-top">
                <span class="inbox-result-title">#${res.id} ${escapeHtml(res.title || '')}</span>
                <span class="inbox-result-time">${escapeHtml(boardRelTime(res.finished_at))}</span>
            </div>
            ${res.preview ? `<div class="inbox-result-preview">${escapeHtml(res.preview)}</div>` : ''}
        </div>`;
    const open = () => { closeApprovalInbox(); openBoardDetail(res.id); };
    el.addEventListener('click', open);
    el.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
    return el;
}

// The bell counts both what waits on the user and what finished unseen; the
// board tab counts approvals only.
function setApprovalCount(count) {
    approvalPendingCount = count;
    if (typeof updateBoardTabBadge === 'function') updateBoardTabBadge(count);
    updateInboxBadge();
}

function updateInboxBadge() {
    const total = Math.max(approvalPendingCount, 0) + Math.max(inboxUnreadCount, 0);
    const badge = document.getElementById('approval-bell-badge');
    const btn = document.getElementById('approval-bell-btn');
    if (badge) {
        badge.textContent = total > 99 ? '99+' : String(total);
        badge.classList.toggle('hidden', !total);
    }
    if (btn) {
        // Re-trigger the nudge only when something new arrives.
        if (total > inboxBadgeCount) {
            btn.classList.remove('has-pending');
            void btn.offsetWidth;
            btn.classList.add('has-pending');
        } else if (!total) {
            btn.classList.remove('has-pending');
        }
    }
    inboxBadgeCount = total;
}

function refreshApprovals() {
    const read = (url) => fetch(url).then(r => r.json()).catch(() => null);
    return Promise.all([read('/api/approvals?status=pending&agent_id='), read('/api/tasks/inbox?agent_id=')])
        .then(([approvals, inbox]) => {
            if (inbox && inbox.status === 'success') {
                inboxResults = inbox.results || [];
                inboxUnreadCount = inbox.unread || 0;
            }
            if (approvals && approvals.status === 'success') renderApprovalInbox(approvals.approvals || []);
            else if (inbox && inbox.status === 'success') renderApprovalInbox(approvalPending);
        });
}

// Opening a finished task reads its result. Only while the page is in view:
// a detail left open in a background tab has not been seen.
const taskReadMarked = new Set();
function markTaskResultRead(task) {
    if (!task || document.hidden) return;
    if (task.status !== 'done' && task.status !== 'failed') return;
    if ((task.read_at || 0) >= (task.finished_at || 0)) return;
    const key = `${task.id}:${task.finished_at}`;
    if (taskReadMarked.has(key)) return;
    taskReadMarked.add(key);
    fetch(`/api/tasks/${task.id}/read`, { method: 'POST' })
        .then(() => refreshApprovals())
        .catch(() => taskReadMarked.delete(key));
}

function markAllResultsRead() {
    fetch('/api/tasks/inbox', { method: 'POST' })
        .then(() => refreshApprovals())
        .catch(() => {});
}

function toggleApprovalInbox(event) {
    if (event) { event.preventDefault(); event.stopPropagation(); }
    const inbox = document.getElementById('approval-inbox');
    if (!inbox) return;
    if (!inbox.classList.contains('hidden')) { closeApprovalInbox(); return; }
    inbox.classList.remove('hidden');
    // The bell's tooltip would sit on top of the panel's own header.
    const btn = document.getElementById('approval-bell-btn');
    if (btn) btn.removeAttribute('data-tooltip');
    refreshApprovals();
}

function closeApprovalInbox() {
    const inbox = document.getElementById('approval-inbox');
    if (!inbox || inbox.classList.contains('hidden')) return;
    inbox.classList.add('hidden');
    const btn = document.getElementById('approval-bell-btn');
    if (btn) btn.setAttribute('data-tooltip', t('inbox_title'));
}

function openTaskBoardFromInbox() {
    closeApprovalInbox();
    navigateTo('tasks');
    if (taskFeatureEnabled && tasksActiveTab !== 'board') switchTasksTab('board');
}

document.addEventListener('click', (e) => {
    const inbox = document.getElementById('approval-inbox');
    if (!inbox || inbox.classList.contains('hidden')) return;
    // A decision dialog opened from the inbox sits outside it.
    if (e.target.closest('#approval-bell') || e.target.closest('#approval-decide-modal-overlay')) return;
    closeApprovalInbox();
});
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeApprovalInbox();
});

// ---- Poll -------------------------------------------------------------------------------

function notifyTaskEvent(ev) {
    if (typeof forceScheduledNotification !== 'function') return;
    if (ev.type === 'approval') {
        // Already in front of the user as an inline card.
        if (!document.hidden && document.querySelector(`.approval-block[data-approval-id="${ev.id}"]`)) return;
        const title = t('notify_approval_title');
        forceScheduledNotification(title, [ev.label, ev.summary].filter(Boolean).join(' · ').slice(0, 120), null, null);
    } else if (ev.type === 'task_done') {
        // Scheduled runs announce themselves through the schedule's delivery,
        // and a web conversation's result arrives there as a pushed reply.
        if (ev.source === 'schedule' || ev.notify_level !== 'all' || ev.origin_channel === 'web') return;
        forceScheduledNotification(t('notify_task_done_title').replace('{id}', ev.id), ev.title || '', null, null);
    } else if (ev.type === 'task_failed') {
        forceScheduledNotification(t('notify_task_failed_title').replace('{id}', ev.id), ev.title || '', null, null);
    }
}

function pollTaskSummary() {
    clearTimeout(approvalPollTimer);
    fetch(`/api/tasks/summary?since=${approvalSince}&agent_id=`)
        // An instance without background tasks has no such route.
        .then(r => (r.status === 404 ? { status: 'success', enabled: false } : r.json()))
        .then(data => {
            if (!data || data.status !== 'success') return;
            setTaskFeatureEnabled(data.enabled);
            if (!data.enabled) {
                approvalSince = data.now || 0;
                return;
            }
            const events = data.events || [];
            events.forEach(notifyTaskEvent);
            if (events.length || data.pending_approvals !== approvalPendingCount
                    || data.unread_results !== inboxUnreadCount) {
                refreshApprovals();
                if (currentView === 'tasks' && tasksActiveTab === 'board') loadTaskBoard();
            }
            approvalSince = data.now || approvalSince;
        })
        .catch(() => {})
        .finally(() => {
            clearTimeout(approvalPollTimer);
            // Switched off there is nothing to watch; saving the config asks again.
            if (!taskFeatureEnabled) return;
            approvalPollTimer = setTimeout(pollTaskSummary, document.hidden ? APPROVAL_POLL_MS * 3 : APPROVAL_POLL_MS);
        });
}

(function wireApprovals() {
    const submit = document.getElementById('approval-decide-submit');
    if (submit) submit.addEventListener('click', submitApprovalDecide);
    const note = document.getElementById('approval-decide-note');
    if (note) note.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submitApprovalDecide();
    });
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && approvalSince && taskFeatureEnabled) pollTaskSummary();
        if (!document.hidden && typeof boardDetailTask !== 'undefined' && boardDetailTask
                && currentView === 'task') markTaskResultRead(boardDetailTask);
    });
    // The first poll waits for /config (see initConfigView): an instance
    // without the feature gets no task request at all.
})();
