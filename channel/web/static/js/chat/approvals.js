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

// People know an approval by its task; A5 is one without a task.
function approvalNumber(appr) {
    return appr.task_id || `A${appr.id}`;
}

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
    const toggle = appr.summary
        ? `<button type="button" class="approval-block-more hidden" title="${escapeHtml(t('approval_more'))}" aria-label="${escapeHtml(t('approval_more'))}"><i class="fas fa-chevron-down"></i></button>`
        : '';
    // Options the Agent offers stand in for the plain approve; reject stays.
    const options = Array.isArray(appr.options) ? appr.options : [];
    const approveButtons = options.length
        ? options.map((label, i) => `<button class="board-btn ${i === 0 ? 'board-btn-primary' : 'board-btn-ghost'}" data-act="approve" data-choice="${i}">${i === 0 ? '<i class="fas fa-check"></i>' : ''}${escapeHtml(label)}</button>`).join('')
        : `<button class="board-btn board-btn-primary" data-act="approve"><i class="fas fa-check"></i>${escapeHtml(t('approval_approve'))}</button>`;
    // A sync conflict is decided from its diff, which the card has no room for.
    const viewDiff = appr.kind === 'asset_conflict' && typeof openAssetsConflict === 'function'
        ? `<button class="board-btn board-btn-ghost" data-view="diff"><i class="fas fa-code-compare"></i>${escapeHtml(t('assets_conflict_view'))}</button>`
        : '';
    const hint = appr.note_hint || t('approval_note_placeholder');
    // Everyone may read it; only its approvers get the buttons.
    const who = (appr.approvers || []).map(p => p.name).join(', ');
    const whoLine = who ? `<div class="approval-approvers">${escapeHtml(t('board_field_approver'))}: ${escapeHtml(who)}</div>` : '';
    el.innerHTML = `
        <div class="approval-block-head">${head}<span class="aid">#${approvalNumber(appr)}</span></div>
        ${summary}
        ${whoLine}
        <textarea class="approval-note" rows="1" placeholder="${escapeHtml(hint)}"></textarea>
        <div class="approval-block-foot">
            <div class="approval-actions">
                ${viewDiff}${approveButtons}
                <button class="board-btn board-btn-ghost" data-act="reject">${escapeHtml(t('approval_reject'))}</button>
            </div>
            ${toggle}
        </div>`;
    const noteBox = el.querySelector('.approval-note');
    if (appr.can_decide === false) {
        noteBox.classList.add('hidden');
        el.querySelectorAll('.approval-actions [data-act]').forEach(btn => btn.remove());
    }
    noteBox.addEventListener('click', (e) => e.stopPropagation());
    noteBox.addEventListener('input', () => {
        noteBox.style.height = 'auto';
        noteBox.style.height = `${Math.min(noteBox.scrollHeight, 160)}px`;
    });
    el.querySelectorAll('[data-act]').forEach(btn => btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const note = noteBox.value.trim();
        if (btn.dataset.act === 'approve') decideInline(appr, el, 'approve', note, btn.dataset.choice);
        else if (note) decideInline(appr, el, 'reject', note);
        else openApprovalDecide(appr, el);
    }));
    const view = el.querySelector('[data-view="diff"]');
    if (view) view.addEventListener('click', (e) => {
        e.stopPropagation();
        closeApprovalInbox();
        openAssetsConflict(appr);
    });
    const details = el.querySelector('.approval-block-details');
    const more = el.querySelector('.approval-block-more');
    if (details && more) {
        more.addEventListener('click', (e) => {
            e.stopPropagation();
            const open = details.classList.toggle('is-open');
            more.classList.toggle('is-open', open);
            const tip = t(open ? 'approval_less' : 'approval_more');
            more.title = tip;
            more.setAttribute('aria-label', tip);
        });
        // Measurable only once the block is on the page and showing (the
        // inbox may build it while closed), so check whenever its size settles.
        const fit = () => {
            if (details.classList.contains('is-open')) return;
            more.classList.toggle('hidden', details.scrollHeight <= details.clientHeight + 4);
        };
        if (typeof ResizeObserver === 'function') new ResizeObserver(fit).observe(details);
        else requestAnimationFrame(fit);
    }
    return el;
}

function settleApprovalBlocks(approvalId, status, choice) {
    document.querySelectorAll(`.approval-block[data-approval-id="${approvalId}"]`).forEach(el => {
        if (el.dataset.pending !== '1') return;
        el.dataset.pending = '0';
        const noteBox = el.querySelector('.approval-note');
        if (noteBox) noteBox.remove();
        const actions = el.querySelector('.approval-actions');
        if (!actions) return;
        const map = {
            approved: ['is-approved', 'fa-circle-check', 'approval_state_approved'],
            rejected: ['is-rejected', 'fa-circle-xmark', 'approval_state_rejected'],
            expired:  ['is-expired', 'fa-circle-minus', 'approval_state_expired'],
            handled:  ['is-expired', 'fa-circle-check', 'approval_state_handled'],
        };
        const [cls, icon, key] = map[status] || map.handled;
        const picked = choice ? ` · ${choice}` : '';
        actions.innerHTML = `<span class="approval-state ${cls}"><i class="fas ${icon}"></i>${escapeHtml(t(key) + picked)}</span>`;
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

// ---- Under a reply -------------------------------------------------------------

const APPROVAL_REF_TASK = /(?:(?:任务|审批)\s*\[?#|\b(?:task|approval)\s*\[?#|\/task\/|#task-)(\d+)/gi;

// The buttons of a pending approval, under a reply about its task. The same
// block as in the inbox, without the details, so settling one settles all.
function attachPendingApprovals(botEl) {
    if (!botEl) return;
    let prev = botEl.previousElementSibling;
    while (prev && !prev.classList.contains('user-message-group')) prev = prev.previousElementSibling;
    const answer = botEl.querySelector('.answer-content');
    const text = `${(answer && answer.dataset.rawMd) || ''}\n${prev ? prev.textContent : ''}`;
    const tasks = new Set(Array.from(text.matchAll(APPROVAL_REF_TASK), m => +m[1]));
    if (!tasks.size) return;
    refreshApprovals().then(() => {
        const host = botEl.querySelector('.media-content');
        if (!host) return;
        approvalPending
            .filter(a => tasks.has(a.task_id))
            .slice(0, 3)
            .forEach(a => {
                if (host.querySelector(`.approval-block[data-approval-id="${a.id}"]`)) return;
                const label = `#${a.task_id} ${a.task_title || ''}`;
                const block = renderApprovalBlock({ ...a, summary: '', label }, { compact: true });
                // The task's number is the only one shown here.
                block.querySelector('.aid').remove();
                host.appendChild(block);
            });
        scrollChatToBottom();
    });
}

// ---- Deciding ----------------------------------------------------------------

function postApprovalDecision(appr, payload) {
    return fetch(`/api/approvals/${appr.id}/decide`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    }).then(r => r.json()).then(data => {
        if (!data || data.status !== 'success') throw new Error((data && data.message) || t('board_action_failed'));
        settleApprovalBlocks(appr.id, data.approval && data.approval.status, data.approval && data.approval.choice);
        refreshApprovals();
        if (typeof currentView !== 'undefined' && currentView === 'tasks' && tasksActiveTab === 'board') loadTaskBoard();
        if (typeof boardDetailShowing === 'function' && boardDetailShowing(appr.task_id)) refreshBoardDetail(appr.task_id);
        return data;
    });
}

function quickApprove(appr, el) {
    decideInline(appr, el, 'approve', '');
}

// Approve, or reject with a note already written in the card.
function decideInline(appr, el, decision, note, choice) {
    const buttons = el ? el.querySelectorAll('.approval-actions button') : [];
    buttons.forEach(b => { b.disabled = true; });
    const payload = note ? { decision, note } : { decision };
    if (choice !== undefined && choice !== '') payload.choice = Number(choice);
    postApprovalDecision(appr, payload)
        .catch(err => {
            buttons.forEach(b => { b.disabled = false; });
            setApprovalBlockError(el, err.message);
        });
}

function openApprovalDecide(appr, el) {
    approvalDecideCtx = { appr, el };
    document.getElementById('approval-decide-error').classList.add('hidden');
    document.getElementById('approval-decide-note').value = '';
    document.getElementById('approval-decide-sub').textContent = `#${approvalNumber(appr)} · ${appr.label || ''}`;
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
        if (appr.task_id) item.appendChild(inboxTaskHead(appr));
        item.appendChild(renderApprovalBlock(appr, { compact: true }));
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

// The task an approval belongs to, heading its card; opens the task.
function inboxTaskHead(appr) {
    const head = document.createElement('button');
    head.type = 'button';
    head.className = 'inbox-task-head';
    head.innerHTML = `
        <i class="fas fa-list-check inbox-task-icon"></i>
        <span class="inbox-task-title">#${appr.task_id} ${escapeHtml(appr.task_title || t('inbox_from_task'))}</span>
        <span class="inbox-task-time">${escapeHtml(boardRelTime(appr.created_at))}</span>
        <span class="inbox-task-open">${escapeHtml(t('inbox_open_task'))}<i class="fas fa-chevron-right"></i></span>`;
    head.addEventListener('click', () => openApprovalSession(appr));
    return head;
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
