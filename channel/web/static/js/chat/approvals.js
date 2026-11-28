/* Approvals: the header bell and its inbox, the reject dialog, the inline
   card under a gated tool call, and the light poll that keeps them (and the
   task board) current. These are classic scripts sharing
   one global scope; see channel/web/README.md before changing the load order. */

const APPROVAL_POLL_MS = 10000;

let approvalPending = [];
let approvalPendingCount = -1;
let approvalSince = 0;
let approvalPollTimer = null;
let approvalDecideCtx = null;

// ---- Approval block: shared by the inbox, the task page and the chat stream -------

function renderApprovalBlock(appr, opts) {
    opts = opts || {};
    const el = document.createElement('div');
    el.className = 'approval-block';
    el.dataset.approvalId = appr.id;
    el.dataset.pending = '1';
    // A checkpoint is the Agent asking in its own words, so its details are
    // prose; an action shows the call it is held at.
    const checkpoint = appr.kind === 'checkpoint';
    if (checkpoint) el.classList.add('is-checkpoint');
    const head = `<i class="fas ${checkpoint ? 'fa-hand' : 'fa-shield-halved'}"></i><span class="truncate">${escapeHtml(appr.label || appr.tool_name || t('approval_kind_action'))}</span>`;
    let summary = '';
    if (appr.summary && checkpoint) summary = `<div class="approval-block-details msg-content${opts.compact ? ' is-compact' : ''}">${renderMarkdown(appr.summary)}</div>`;
    else if (appr.summary) summary = `<div class="approval-block-summary">${escapeHtml(appr.summary)}</div>`;
    // "Don't ask again" drops this kind of action from the task's list.
    const always = !checkpoint && appr.task_id && appr.rule_id ? `
        <button class="board-btn board-btn-link" data-act="always" title="${escapeHtml(t('approval_always_tip'))}">
            ${escapeHtml(t(opts.compact ? 'approval_always_short' : 'approval_always'))}
        </button>` : '';
    el.innerHTML = `
        <div class="approval-block-head">${head}<span class="aid">#${appr.id}</span></div>
        ${summary}
        <div class="approval-actions">
            <button class="board-btn board-btn-primary" data-act="approve"><i class="fas fa-check"></i>${escapeHtml(t('approval_approve'))}</button>
            <button class="board-btn board-btn-ghost" data-act="reject">${escapeHtml(t('approval_reject'))}</button>
            <span class="grow"></span>
            ${always}
        </div>`;
    el.querySelectorAll('[data-act]').forEach(btn => btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const act = btn.dataset.act;
        if (act === 'reject') openApprovalDecide(appr, el);
        else quickApprove(appr, el, act === 'always');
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

function quickApprove(appr, el, always) {
    const buttons = el ? el.querySelectorAll('.approval-actions button') : [];
    buttons.forEach(b => { b.disabled = true; });
    postApprovalDecision(appr, { decision: 'approve', always_auto: !!always })
        .catch(err => {
            buttons.forEach(b => { b.disabled = false; });
            setApprovalBlockError(el, err.message);
        });
}

function openApprovalDecide(appr, el) {
    approvalDecideCtx = { appr, el };
    document.getElementById('approval-decide-error').classList.add('hidden');
    document.getElementById('approval-decide-note').value = '';
    document.getElementById('approval-decide-sub').textContent = `#${appr.id} · ${appr.label || appr.tool_name || ''}`;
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

// ---- Inline card in a chat turn -----------------------------------------------

function appendInlineApproval(toolEl, item) {
    if (!toolEl || !toolEl.parentElement || !item.approval_id) return;
    const icon = toolEl.querySelector('.tool-icon');
    if (icon) icon.className = 'fas fa-hand text-amber-500 flex-shrink-0 tool-icon';
    if (toolEl.parentElement.querySelector(`.approval-block[data-approval-id="${item.approval_id}"]`)) return;
    const wrap = document.createElement('div');
    wrap.className = 'approval-inline';
    const appr = {
        id: item.approval_id,
        kind: 'action',
        label: item.approval_label || item.tool || '',
        tool_name: item.tool || '',
        summary: item.approval_summary || '',
    };
    const block = renderApprovalBlock(appr, {});
    wrap.appendChild(block);
    toolEl.parentElement.insertBefore(wrap, toolEl.nextElementSibling);
    // The task and kind it belongs to come with the stored approval.
    const known = approvalPending.find(a => a.id === appr.id);
    if (known) Object.assign(appr, known);
    else refreshApprovals().then(() => {
        const fresh = approvalPending.find(a => a.id === appr.id);
        if (fresh) Object.assign(appr, fresh);
    });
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
    if (!approvalPending.length) {
        listEl.innerHTML = `<div class="approval-inbox-empty"><i class="fas fa-circle-check"></i>${escapeHtml(t('inbox_empty'))}</div>`;
        return;
    }
    listEl.innerHTML = '';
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
}

function setApprovalCount(count) {
    const badge = document.getElementById('approval-bell-badge');
    const btn = document.getElementById('approval-bell-btn');
    if (badge) {
        badge.textContent = count > 99 ? '99+' : String(count);
        badge.classList.toggle('hidden', !count);
    }
    if (btn) {
        // Re-trigger the nudge only when something new arrives.
        if (count > Math.max(approvalPendingCount, 0)) {
            btn.classList.remove('has-pending');
            void btn.offsetWidth;
            btn.classList.add('has-pending');
        } else if (!count) {
            btn.classList.remove('has-pending');
        }
    }
    approvalPendingCount = count;
    if (typeof updateBoardTabBadge === 'function') updateBoardTabBadge(count);
}

function refreshApprovals() {
    return fetch('/api/approvals?status=pending&agent_id=')
        .then(r => r.json())
        .then(data => {
            if (data && data.status === 'success') renderApprovalInbox(data.approvals || []);
        })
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
        .then(r => r.json())
        .then(data => {
            if (!data || data.status !== 'success') return;
            setTaskFeatureEnabled(data.enabled);
            if (!data.enabled) {
                approvalSince = data.now || 0;
                return;
            }
            const events = data.events || [];
            events.forEach(notifyTaskEvent);
            if (events.length || data.pending_approvals !== approvalPendingCount) {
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
    });
    window.addEventListener('load', () => requestAuthGatedStart(pollTaskSummary));
})();
