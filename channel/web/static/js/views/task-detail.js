/* Task page: one background task as a ticket. Its description sits under
   the title; below it, what happened (each round's reply with its trace
   folded under it, the user's follow-ups and every approval, in order), a
   composer to add to it, and the task's properties alongside. Classic script
   sharing the console's global scope; loads after task-board.js and the chat
   scripts it renders with. */

let boardDetailTask = null;
let boardDetailLoad = 0;
let boardDetailStream = null;
let boardDetailPollTimer = null;
let boardDetailSending = false;
// The task the composer writes to; stays put while the task itself reloads.
let boardDetailComposerTask = 0;
let boardDetailVoice = null;
// Files for the next follow-up, as the chat keeps them; `_uploading` until /upload answers.
let boardDetailFiles = [];
let boardDetailRounds = 0;
// The follow-up just sent, until the transcript has it: a scheduled task's
// round stores its message only with the first step, after the run took it
// off the task, so neither source shows it in between.
let boardDetailSentReply = null;
// Traces the user unfolded stay unfolded when the page redraws.
const boardDetailOpenTraces = new Set();
// Runs the user stopped (request id -> task id). The page lets go of them at
// once, while the run may take a moment to reach a point where it can stop.
const boardDetailHalted = new Map();
// A stopped run is still winding down: keep reading until it is stored.
let boardDetailHaltWaiting = false;

const BOARD_DETAIL_POLL_MS = 3000;
// A queued round is picked up within a second; catch its stream as it starts.
const BOARD_DETAIL_QUEUED_POLL_MS = 1000;
const BOARD_DETAIL_PAGE = 100;
// A decision's line in the transcript (agent/task/approval.py, and the
// "已通过审批 #N" of earlier versions); the approval entry already says it,
// so the line itself is not shown again.
const BOARD_DECISION_LINE = /^(?:(?:已通过|已驳回)(?:审批)? ?|(?:Approved|Rejected) )#\d+/;

const BOARD_STATUS_META = {
    queued:    { icon: 'fa-hourglass-half', tint: 'bg-slate-100 dark:bg-white/10', color: 'text-slate-500', label: 'board_lane_queued' },
    running:   { icon: 'fa-spinner fa-spin', tint: 'bg-sky-50 dark:bg-sky-500/10', color: 'text-sky-500', label: 'board_lane_running' },
    waiting:   { icon: 'fa-hand', tint: 'bg-amber-50 dark:bg-amber-500/10', color: 'text-amber-500', label: 'board_lane_waiting' },
    done:      { icon: 'fa-circle-check', tint: 'bg-primary-50 dark:bg-primary-900/20', color: 'text-primary-500', label: 'board_lane_done' },
    failed:    { icon: 'fa-circle-xmark', tint: 'bg-red-50 dark:bg-red-500/10', color: 'text-red-500', label: 'board_status_failed' },
    cancelled: { icon: 'fa-ban', tint: 'bg-slate-100 dark:bg-white/10', color: 'text-slate-400', label: 'board_status_cancelled' },
    stopping:  { icon: 'fa-spinner fa-spin', tint: 'bg-slate-100 dark:bg-white/10', color: 'text-slate-500', label: 'board_status_stopping' },
};

function boardDetailEl(id) { return document.getElementById(`board-detail-${id}`); }

function boardDetailShowing(taskId) {
    return typeof currentView !== 'undefined' && currentView === 'task'
        && !!boardDetailTask && boardDetailTask.id === taskId;
}

// Waiting with no approval open: the user stopped its reply, and it waits
// for them to carry on.
function boardTaskStopped(task) {
    if (task.status !== 'waiting') return false;
    if (typeof task.awaiting_approval === 'boolean') return !task.awaiting_approval;
    const list = task._approvals;
    return !!list && !list.some(a => a.status === 'pending');
}

function boardStatusText(task) {
    if (task.status === 'waiting') {
        // A related task (parent or split-off) comes without its approvals.
        if (!task._approvals) return t('board_lane_waiting');
        return t(boardTaskStopped(task) ? 'board_status_stopped' : 'board_wait_approval');
    }
    return t((BOARD_STATUS_META[task.status] || BOARD_STATUS_META.queued).label);
}

function setBoardDetailIcon(meta, icon) {
    const el = boardDetailEl('icon');
    el.className = `td-head-icon ${meta.tint}`;
    el.innerHTML = `<i class="fas ${icon || meta.icon} ${meta.color}"></i>`;
}

function stopBoardDetailLive() {
    if (boardDetailPollTimer) { clearTimeout(boardDetailPollTimer); boardDetailPollTimer = null; }
    if (boardDetailStream) { boardDetailStream.stop(); boardDetailStream = null; }
    boardDetailHaltWaiting = false;
}

// Ends the reply on the page right away, shown as stopped.
function haltBoardDetailStream() {
    const live = boardDetailStream;
    if (!live) return;
    boardDetailHalted.set(live.requestId, boardDetailTask && boardDetailTask.id);
    live.halt();
}

function boardTaskAgent(task) {
    return findAgent(task && task.agent_id) || findAgent(defaultAgentId);
}

// ---- Open -------------------------------------------------------------------------

// Every way into a task (a board card, the inbox, a link in a chat) lands on
// its page, so Back returns to wherever the user was.
// The Tasks tab Back leads to; the board unless the opener names another.
let taskPageReturnTab = '';

function openBoardDetail(taskId, returnTab) {
    if (!taskId) return;
    if (typeof boardHistoryIsOpen === 'function' && boardHistoryIsOpen()) closeBoardModal('board-history-modal-overlay');
    taskPageReturnTab = returnTab || '';
    navigateTo('task', String(taskId));
}

// Called by navigateTo for /task/<id>.
function showTaskPage(taskId) {
    if (!taskId) { navigateTo('tasks'); return; }
    const backLabel = document.querySelector('#task-page-back [data-i18n]');
    if (backLabel) {
        backLabel.dataset.i18n = { tasks: 'task_page_back_schedules', records: 'task_page_back_records' }[taskPageReturnTab] || 'task_page_back';
        backLabel.textContent = t(backLabel.dataset.i18n);
    }
    if (boardDetailTask && boardDetailTask.id === taskId) { refreshBoardDetail(taskId); return; }
    stopBoardDetailLive();
    if (boardDetailVoice) boardDetailVoice.stop();
    boardDetailComposerTask = taskId;
    boardDetailTask = null;
    taskSideOpenOnPhone = false;
    applyTaskSide();
    boardDetailRounds = 0;
    setBoardDetailIcon(BOARD_STATUS_META.queued, 'fa-spinner fa-spin');
    boardDetailEl('title').textContent = `#${taskId}`;
    boardDetailEl('sub').innerHTML = '';
    boardDetailEl('post').innerHTML = '';
    boardDetailEl('chat').innerHTML = boardDetailNotice(`<i class="fas fa-spinner fa-spin mr-2"></i>${escapeHtml(t('board_loading'))}`);
    boardDetailEl('chat').dataset.taskId = '';
    boardDetailEl('side').innerHTML = '';
    boardDetailEl('side').dataset.taskId = '';
    boardDetailEl('composer').classList.add('hidden');
    boardDetailEl('actions').classList.add('hidden');
    boardDetailFiles = [];
    renderBoardDetailFiles();
    document.getElementById('task-page-scroll').scrollTop = 0;
    closeTaskFilePreview();
    const rosterReady = (typeof agentCatalog !== 'undefined' && agentCatalog.length) ? Promise.resolve() : loadAgentCatalog();
    Promise.resolve(rosterReady).catch(() => {}).then(() => refreshBoardDetail(taskId));
}

function leaveTaskPage() {
    stopBoardDetailLive();
    if (boardDetailVoice) boardDetailVoice.stop();
    boardDetailLoad += 1;
    boardDetailTask = null;
    closeTaskFilePreview();
}

// ---- File preview: the chat's workspace panel lives in the chat view, so the
// task page opens its files in a pane of its own, with the same viewers.

let taskFilePreviewToken = 0;
let taskFilePreviewMeta = null;

// The properties column and a file preview never share the page: a preview
// hides the column, and closing it brings back whatever the user chose.
const TASK_SIDE_HIDDEN_KEY = 'cow_task_side_hidden';

// On phones the properties take the activity's place, so they start closed.
const TASK_PHONE = window.matchMedia('(max-width: 768px)');
let taskSideOpenOnPhone = false;

function applyTaskSide() {
    const page = document.getElementById('task-page');
    const pane = document.getElementById('task-file-preview');
    if (!page || !pane) return;
    const wanted = TASK_PHONE.matches ? taskSideOpenOnPhone : localStorage.getItem(TASK_SIDE_HIDDEN_KEY) !== '1';
    const shown = wanted && pane.classList.contains('hidden');
    page.classList.toggle('side-hidden', !shown);
    const toggle = document.getElementById('task-side-toggle');
    toggle.classList.toggle('is-active', shown);
    toggle.setAttribute('aria-pressed', String(shown));
}

function toggleTaskSide() {
    const previewOpen = !document.getElementById('task-file-preview').classList.contains('hidden');
    if (TASK_PHONE.matches) taskSideOpenOnPhone = previewOpen || !taskSideOpenOnPhone;
    else if (previewOpen || localStorage.getItem(TASK_SIDE_HIDDEN_KEY) === '1') localStorage.removeItem(TASK_SIDE_HIDDEN_KEY);
    else localStorage.setItem(TASK_SIDE_HIDDEN_KEY, '1');
    if (previewOpen) closeTaskFilePreview();
    applyTaskSide();
}

async function openTaskFilePreview(target) {
    const token = ++taskFilePreviewToken;
    const pane = document.getElementById('task-file-preview');
    const body = document.getElementById('task-file-body');
    if (!pane || !body) return;
    body.querySelectorAll('video, audio').forEach(m => { try { m.pause(); } catch (_) {} });
    const stage = document.createElement('div');
    stage.className = 'art-preview-stage';
    stage.innerHTML = '<div class="workspace-empty"><i class="fas fa-spinner fa-spin"></i></div>';
    body.replaceChildren(stage);
    pane.classList.remove('hidden');
    pane.setAttribute('aria-hidden', 'false');
    applyTaskSide();
    let meta = null;
    try {
        meta = await wsResolveMeta(typeof target === 'string' ? { path: target } : target);
    } catch (_) { /* reported below */ }
    if (token !== taskFilePreviewToken) return;
    taskFilePreviewMeta = meta;
    const name = meta ? (meta.file_name || meta.name || '') : (typeof target === 'string' ? target.split(/[\\/]/).pop() : '');
    document.getElementById('task-file-name').textContent = name;
    const pathEl = document.getElementById('task-file-path');
    const relPath = meta ? (meta.rel_path || meta.path || '') : '';
    pathEl.textContent = relPath === name ? '' : relPath;
    pathEl.title = meta ? (meta.abs_path || '') : '';
    ['task-file-external', 'task-file-download'].forEach(id => document.getElementById(id).classList.toggle('hidden', !meta));
    if (!meta || meta.is_dir) {
        stage.innerHTML = `<div class="workspace-empty"><i class="fas fa-file-circle-xmark"></i><span>${escapeHtml(t('artifacts_missing'))}</span></div>`;
        return;
    }
    Promise.resolve(wsRenderPreview(meta, stage)).catch(() => {
        if (token === taskFilePreviewToken) {
            stage.innerHTML = `<div class="workspace-empty"><i class="fas fa-triangle-exclamation"></i><span>${escapeHtml(t('ws_preview_failed'))}</span></div>`;
        }
    });
}

function closeTaskFilePreview() {
    const pane = document.getElementById('task-file-preview');
    if (!pane || pane.classList.contains('hidden')) return;
    taskFilePreviewToken += 1;
    taskFilePreviewMeta = null;
    pane.classList.add('hidden');
    pane.setAttribute('aria-hidden', 'true');
    document.getElementById('task-file-body').innerHTML = '';
    applyTaskSide();
}

function leaveTaskPageToBoard() {
    const tab = taskPageReturnTab || (taskFeatureEnabled ? 'board' : undefined);
    taskPageReturnTab = '';
    navigateTo('tasks', tab);
}

// A task linked from a chat (its result, or the step that started it).
document.addEventListener('click', (e) => {
    const link = e.target.closest('a.task-link');
    if (!link) return;
    e.preventDefault();
    const taskId = parseInt(link.dataset.taskId, 10);
    if (taskId) openBoardDetail(taskId);
});

// ---- Load -------------------------------------------------------------------------

// The task and, when its run moved on, the activity. A live stream owns the
// activity while it runs, so only the properties are redrawn under it.
function refreshBoardDetail(taskId) {
    const load = ++boardDetailLoad;
    return boardFetchJSON(`/api/tasks/${taskId}`).then(data => {
        if (load !== boardDetailLoad) return;
        const prev = boardDetailTask && boardDetailTask.id === data.task.id ? boardDetailTask : null;
        const task = data.task;
        const approvals = data.approvals || [];
        task._approvals = approvals;
        boardDetailTask = task;
        if (typeof markTaskResultRead === 'function') markTaskResultRead(task);
        renderBoardDetailHead(task);
        renderBoardDetailPost(task);
        renderBoardDetailSide(task);
        renderBoardDetailComposer(task);
        if (boardDetailStream) return;
        // A running task with no stream yet is about to have one, or runs
        // without the console; reading the stored transcript catches both.
        const moved = !prev || prev.status !== task.status || prev.run_count !== task.run_count
            || (prev.pending_display || '') !== (task.pending_display || '')
            || task.status === 'running' || boardDetailHaltWaiting || boardApprovalsChanged(prev, approvals);
        if (moved) return loadBoardTranscript(task, approvals, load);
        scheduleBoardDetailPoll(task);
    }).catch(err => {
        if (load !== boardDetailLoad) return;
        boardDetailEl('chat').innerHTML = `<div class="bd-box is-error">${escapeHtml(err.message || t('board_load_failed'))}</div>`;
    });
}

function boardApprovalsChanged(prev, approvals) {
    const sig = list => (list || []).map(a => `${a.id}:${a.status}`).join(',');
    return !prev || sig(prev._approvals) !== sig(approvals);
}

function scheduleBoardDetailPoll(task) {
    if (boardDetailPollTimer) clearTimeout(boardDetailPollTimer);
    boardDetailPollTimer = null;
    if (!['queued', 'running', 'waiting', 'stopping'].includes(task.status) && !boardDetailHaltWaiting) return;
    boardDetailPollTimer = setTimeout(() => {
        boardDetailPollTimer = null;
        if (boardDetailShowing(task.id) && !boardDetailStream) refreshBoardDetail(task.id);
    }, ['queued', 'stopping'].includes(task.status) ? BOARD_DETAIL_QUEUED_POLL_MS : BOARD_DETAIL_POLL_MS);
}

// What the user wrote, without the lines that only record a decision.
function boardUserText(text) {
    return String(text || '').split(/\n{2,}/).filter(p => !BOARD_DECISION_LINE.test(p.trim())).join('\n\n').trim();
}

function loadBoardTranscript(task, approvals, load) {
    const params = new URLSearchParams({
        session_id: task.session_id, page: '1', page_size: String(BOARD_DETAIL_PAGE), agent_id: task.agent_id || '',
    });
    return fetch(`/api/history?${params}`).then(r => r.json()).then(data => {
        if (load !== boardDetailLoad) return;
        let messages = (data && data.status === 'success') ? (data.messages || []) : [];
        // A schedule keeps one session across its firings; show this one's.
        if (!/^task_\d+$/.test(task.session_id || '')) {
            const since = (task.created_at || 0) - 2;
            messages = messages.filter(m => (m.created_at || 0) >= since);
        }
        let active = data && data.active_request;
        // A stopped run of this task that has ended needs no remembering.
        boardDetailHalted.forEach((taskId, requestId) => {
            if (taskId === task.id && (!active || active.request_id !== requestId)) boardDetailHalted.delete(requestId);
        });
        // A task being stopped is not followed: what it still does is dropped.
        const halted = !!active && (boardDetailHalted.has(active.request_id) || task.status === 'stopping');
        if (halted) active = null;
        boardDetailHaltWaiting = halted;
        const chat = boardDetailEl('chat');
        const scroller = document.getElementById('task-page-scroll');
        const sameTask = chat.dataset.taskId === String(task.id);
        const scrollTop = scroller.scrollTop;
        // Whoever was following the end keeps seeing it as the redraw adds to it.
        const stick = sameTask && boardDetailNearBottom();
        chat.dataset.taskId = String(task.id);
        chat.innerHTML = '';

        // Rounds start at each user message; the first one is the task's own
        // brief, which the description above already shows.
        const rounds = [];
        let round = null;
        let lastUserText = '';
        messages.forEach(msg => {
            if (msg.role === 'user') {
                lastUserText = boardUserText(msg.display || msg.content);
                round = { start: msg.created_at || 0, user: rounds.length ? boardUserText(msg.display || msg.content) : '', userAt: msg.created_at, replies: [], approvals: [] };
                rounds.push(round);
                return;
            }
            if (!round) { round = { start: 0, user: '', replies: [], approvals: [] }; rounds.push(round); }
            const hasSteps = msg.steps && msg.steps.length > 0;
            if (!(msg.content && msg.content.trim()) && !hasSteps && !msg.run_state) return;
            round.replies.push(msg);
        });
        if (!rounds.length) rounds.push({ start: 0, user: '', replies: [], approvals: [] });
        approvals.forEach(appr => {
            let at = 0;
            rounds.forEach((r, i) => { if (r.start <= (appr.created_at || 0) + 1) at = i; });
            rounds[at].approvals.push(appr);
        });
        boardDetailRounds = rounds.length;

        let liveEl = null;
        let lastReply = null;
        let lastShownUser = '';
        const replies = (task.replies || []).slice();
        rounds.forEach((r, ri) => {
            if (r.user && r.user !== lastShownUser) {
                boardUserParts(r.user, replies, new Date((r.userAt || 0) * 1000)).forEach(p =>
                    chat.appendChild(boardUserItem(p.text, p.ts, false, null, p.by)));
                lastShownUser = r.user;
            }
            r.replies.forEach(msg => {
                if (halted && msg.run_state === 'running') msg = Object.assign({}, msg, { run_state: 'cancelled' });
                const ts = new Date((msg.created_at || 0) * 1000);
                const parts = splitAssistantTurn(msg);
                parts.forEach((part, i) => {
                    const isLast = i === parts.length - 1;
                    const partMsg = msg.run_state && !isLast ? Object.assign({}, part.msg, { run_state: null }) : part.msg;
                    const el = boardAgentItem(partMsg, ts, part.peer, task, rounds.length > 1 ? ri + 1 : 0, `${task.id}:${ri}:${msg.id || msg.created_at}:${i}`);
                    if (msg.run_state === 'running' && isLast && !part.peer) liveEl = el;
                    if (!part.peer) lastReply = el;
                    chat.appendChild(el);
                });
            });
            r.approvals.forEach(appr => chat.appendChild(boardApprovalItem(appr, task)));
        });
        // Input still waiting for a round. The task is read just before its
        // history, so a round that took it in between already shows it.
        const pendingText = boardUserText(task.pending_display);
        // History and pending_display can briefly both carry the same follow-up
        // when a round takes it; show it once.
        let sent = boardDetailSentReply && boardDetailSentReply.taskId === task.id ? boardDetailSentReply : null;
        if (sent && lastUserText.includes(sent.text)) sent = boardDetailSentReply = null;
        if (pendingText && pendingText !== lastShownUser && pendingText !== lastUserText) {
            boardUserParts(pendingText, replies, new Date()).forEach(p =>
                chat.appendChild(boardUserItem(p.text, p.ts, true, null, p.by)));
        } else if (sent) {
            chat.appendChild(boardUserItem(sent.text, sent.at, false, sent.files, task.me));
        }
        if (task.status === 'done' && lastReply) markBoardResult(lastReply);
        // The run in progress reads as in a chat: its reply so far with dots
        // at the end, or the Agent's face with dots until it has one. One the
        // user stopped is not waited on.
        const going = (task.status === 'queued' || task.status === 'running') && !halted;
        if (liveEl) {
            liveEl.querySelectorAll('.agent-status-step').forEach(s => s.remove());
            if (going) liveEl.querySelector('.msg-content').insertAdjacentHTML('beforeend', boardTypingDots());
        } else if (going) {
            chat.appendChild(boardPendingItem(task));
        }
        renderBoardActivityTail(task);
        if (stick) scroller.scrollTop = scroller.scrollHeight;
        else if (sameTask) scroller.scrollTop = scrollTop;
        if (active && active.request_id) {
            boardDetailStream = followBoardStream(task, active.request_id, active.after_seq || 0, liveEl);
            updateBoardDetailSend();
        } else {
            scheduleBoardDetailPoll(task);
        }
    }).catch(() => {
        if (load !== boardDetailLoad) return;
        boardDetailEl('chat').innerHTML = boardDetailNotice(escapeHtml(t('board_load_failed')));
    });
}

function boardTypingDots() {
    return `<div class="td-typing">${'<span class="w-2 h-2 rounded-full bg-primary-400 animate-pulse-dot"></span>'.repeat(3)}</div>`;
}

// The Agent about to reply: its face and the typing dots, as in a chat.
function boardPendingItem(task) {
    const agent = boardTaskAgent(task);
    const el = document.createElement('div');
    el.className = 'td-item is-agent td-pending';
    el.innerHTML = `
        <div class="td-avatar">${agentAvatarHTML(agent, 32)}</div>
        <div class="td-item-main">
            ${boardItemHead(agent ? (agent.name || agent.id) : 'Agent', '', '')}
            <div class="td-card msg-content">${boardTypingDots()}</div>
        </div>`;
    return el;
}

// How the run ended, or that it is stopping, after the last entry.
function renderBoardActivityTail(task) {
    const chat = boardDetailEl('chat');
    if (task.status === 'stopping') {
        chat.insertAdjacentHTML('beforeend', boardEventHtml('fa-spinner fa-spin', 'is-running',
            escapeHtml(t('board_status_stopping')), '', task.updated_at));
    } else if (boardTaskStopped(task)) {
        chat.insertAdjacentHTML('beforeend', boardEventHtml('fa-hand', 'is-pending',
            escapeHtml(t('task_event_stopped')), '', task.updated_at));
    } else if (task.status === 'failed') {
        const reason = task.error ? `<div class="bd-box is-error mt-1.5">${escapeHtml(task.error)}</div>` : '';
        const fix = task.error_kind === 'step_limit'
            ? `<button type="button" class="td-error-action" onclick="openConfigField('config-agent-card', 'cfg-max-steps')">
                   <i class="fas fa-sliders"></i>${escapeHtml(t('board_adjust_max_steps'))}</button>`
            : '';
        chat.insertAdjacentHTML('beforeend', boardEventHtml('fa-circle-xmark', 'is-rejected',
            escapeHtml(t('task_event_failed')), reason + fix, task.finished_at || task.updated_at));
    } else if (task.status === 'cancelled') {
        chat.insertAdjacentHTML('beforeend', boardEventHtml('fa-ban', 'is-expired',
            escapeHtml(t('task_event_cancelled')), '', task.finished_at || task.updated_at));
    }
    if (!chat.children.length) chat.innerHTML = boardDetailNotice(escapeHtml(t('board_no_transcript')));
}

function boardDetailNotice(html) {
    return `<div class="td-notice">${html}</div>`;
}

// ---- Entries ---------------------------------------------------------------------

function boardItemHead(who, what, when, extra) {
    return `<div class="td-item-head">
        <span class="td-item-who">${escapeHtml(who)}</span>
        ${what ? `<span class="td-item-what">${escapeHtml(what)}</span>` : ''}
        <span class="td-item-time">${escapeHtml(when)}</span>
        ${extra || ''}
    </div>`;
}

// What was sent, one entry per person: follow-ups that arrive together reach
// the Agent as one message. ``replies`` is used up as they are found.
function boardUserParts(text, replies, ts) {
    const parts = [];
    let rest = text;
    while (rest) {
        const at = replies.findIndex(r => boardReplyLength(rest, r));
        if (at < 0) break;
        const reply = replies.splice(at, 1)[0];
        parts.push({ text: boardUserText(reply.text), by: reply.by, ts: new Date(reply.created_at * 1000) });
        rest = rest.slice(boardReplyLength(rest, reply)).trim();
    }
    if (rest) parts.push({ text: rest, by: null, ts });
    return parts;
}

// How much of ``text`` this reply is, from its start; 0 when it is not there.
function boardReplyLength(text, reply) {
    const said = boardUserText(reply.text);
    const found = [said, `${(reply.by || {}).name}: ${said}`]
        .find(s => said && (text === s || text.startsWith(`${s}\n\n`)));
    return found ? found.length : 0;
}

/** ``by`` is who wrote it, null when not known. Without members it is "you". */
function boardUserItem(text, ts, queued, attachments, by) {
    const el = document.createElement('div');
    el.className = 'td-item is-user' + (queued ? ' is-queued' : '');
    const known = by && by.name;
    const tag = queued ? `<span class="td-queued-tag"><i class="far fa-clock"></i>${escapeHtml(t('board_reply_waiting'))}</span>` : '';
    let body = text;
    if (!attachments) {
        const parsed = parseAttachmentMarkers(text);
        body = parsed.text;
        attachments = parsed.attachments;
    }
    el.innerHTML = `
        <div class="td-avatar is-user">${known ? memberAvatarHTML(by, 32) : '<i class="fas fa-user"></i>'}</div>
        <div class="td-item-main">
            ${boardItemHead(known ? by.name : t(boardDetailMe() ? 'task_someone' : 'task_you'), t('task_followup'), formatTime(ts), tag)}
            <div class="td-card msg-content">${userAttachmentsHtml(attachments)}${body ? renderMarkdown(body) : ''}</div>
        </div>`;
    el.querySelector('.td-card').dataset.rawText = text;
    applyHighlighting(el);
    return el;
}

/** Whoever is looking at the task; null while the instance has a single user. */
function boardDetailMe() {
    return (boardDetailTask && boardDetailTask.me) || null;
}

function boardLastUserText() {
    const cards = boardDetailEl('chat').querySelectorAll('.td-item.is-user .td-card');
    if (!cards.length) return '';
    return boardUserText(cards[cards.length - 1].dataset.rawText || cards[cards.length - 1].textContent);
}

// A reply reads as a comment: what the Agent concluded, with how it got
// there folded under a toggle. The chat's own bubble supplies the body, so
// the steps, files and live stream look the same as in a conversation.
function boardAgentItem(msg, ts, peer, task, roundNo, traceKey) {
    const bubble = createBotMessageEl((msg && msg.content) || '', ts, null, msg, peer);
    const box = bubble.querySelector('.msg-content');
    box.classList.add('td-card');
    liftSentFiles(box);
    const speaker = peer ? (findAgent(peer.id) || peer) : boardTaskAgent(task);
    const el = document.createElement('div');
    el.className = 'td-item is-agent bot-message-group';
    if (speaker && speaker.id) el.dataset.speakerAgent = speaker.id;
    const what = roundNo ? t('task_round_n').replace('{n}', roundNo) : '';
    el.innerHTML = `
        <div class="td-avatar">${agentAvatarHTML(speaker, 32)}</div>
        <div class="td-item-main">
            ${boardItemHead(speaker ? (speaker.name || speaker.id) : 'Agent', what, formatTime(ts), `
                <span class="td-badge hidden"><i class="fas fa-flag-checkered"></i>${escapeHtml(t('board_section_result'))}</span>
                <span class="grow"></span>
                <button type="button" class="td-trace-btn hidden"><span></span><i class="fas fa-chevron-down"></i></button>
                <button type="button" class="copy-msg-btn td-icon-btn" title="${escapeHtml(t('board_copy'))}"><i class="fas fa-copy"></i></button>`)}
        </div>`;
    el.querySelector('.td-item-main').appendChild(box);
    if (traceKey) el.dataset.traceKey = traceKey;
    // With no answer of its own (stopped, cut off) the trace is all there is.
    const answer = box.querySelector('.answer-content');
    const bare = !(answer && answer.textContent.trim());
    if (bare || boardDetailOpenTraces.has(traceKey)) el.classList.add('show-trace');
    if (bare) el.querySelector('.copy-msg-btn').style.display = 'none';
    el.querySelector('.td-trace-btn').addEventListener('click', () => {
        const open = el.classList.toggle('show-trace');
        if (el.dataset.traceKey) {
            if (open) boardDetailOpenTraces.add(el.dataset.traceKey);
            else boardDetailOpenTraces.delete(el.dataset.traceKey);
        }
    });
    syncBoardTrace(el);
    return el;
}

// Files the run sent are part of its answer, and the steps are folded here:
// show them below the text, where the live stream puts them too.
function liftSentFiles(box) {
    const media = box.querySelector('.media-content');
    if (!media) return;
    box.querySelectorAll('.agent-steps > .agent-sent-file').forEach(el => {
        el.classList.remove('agent-step');
        media.appendChild(el);
    });
}

function syncBoardTrace(el) {
    const btn = el.querySelector('.td-trace-btn');
    const steps = el.querySelector('.agent-steps');
    if (!btn || !steps || !steps.children.length) { if (btn) btn.classList.add('hidden'); return; }
    const tools = steps.querySelectorAll('.agent-tool-step').length;
    btn.querySelector('span').textContent = tools
        ? t('task_trace_n').replace('{n}', tools)
        : t('task_trace');
    btn.classList.remove('hidden');
}

function markBoardResult(el) {
    el.classList.add('is-result');
    el.id = 'td-result';
    const badge = el.querySelector('.td-badge');
    if (badge) badge.classList.remove('hidden');
}

const BOARD_APPROVAL_OUTCOME = {
    approved: ['is-approved', 'fa-circle-check', 'approval_state_approved'],
    rejected: ['is-rejected', 'fa-circle-xmark', 'approval_state_rejected'],
    expired:  ['is-expired', 'fa-circle-minus', 'approval_state_expired'],
};

function boardViaLabel(via) {
    if (!via) return '';
    const key = `task_via_${via}`;
    const text = t(key);
    return text === key ? via : text;
}

function boardEventHtml(icon, tone, line, body, when) {
    return `<div class="td-event">
        <span class="td-event-icon ${tone}"><i class="fas ${icon}"></i></span>
        <div class="td-event-main">
            <div class="td-event-line">${line}<span class="td-item-time">${escapeHtml(boardRelTime(when))}</span></div>
            ${body || ''}
        </div>
    </div>`;
}

// An approval where it happened: what was asked and, once decided, the answer.
function boardApprovalItem(appr, task) {
    const agent = boardTaskAgent(task);
    const line = `<b>${escapeHtml(agent ? (agent.name || agent.id) : 'Agent')}</b>
        <span>${escapeHtml(t('task_event_asked'))}</span>`;
    const wrap = document.createElement('div');
    if (appr.status === 'pending') {
        wrap.innerHTML = boardEventHtml('fa-hand', 'is-pending', line, '', appr.created_at);
        wrap.querySelector('.td-event-main').appendChild(renderApprovalBlock(appr));
        return wrap.firstElementChild;
    }
    const [cls, icon, key] = BOARD_APPROVAL_OUTCOME[appr.status] || BOARD_APPROVAL_OUTCOME.expired;
    const title = `<div class="td-event-title">${escapeHtml(appr.label || '')}</div>`;
    const summary = appr.summary ? `<div class="td-event-details msg-content">${renderMarkdown(appr.summary)}</div>` : '';
    const outcome = [t(key), appr.choice || '', appr.decided_by || '', boardViaLabel(appr.decided_via), appr.decided_at ? boardRelTime(appr.decided_at) : '']
        .filter(Boolean).map(escapeHtml).join(' · ');
    const note = appr.decision_note ? `<div class="td-event-note">${escapeHtml(appr.decision_note)}</div>` : '';
    wrap.innerHTML = boardEventHtml('fa-hand', cls, line, `
        <div class="td-event-card">
            ${title}${summary}
            <div class="td-event-outcome ${cls}"><i class="fas ${icon}"></i>${outcome}</div>
            ${note}
        </div>`, appr.created_at);
    return wrap.firstElementChild;
}

function boardDetailNearBottom() {
    const scroller = document.getElementById('task-page-scroll');
    return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120;
}

function scrollBoardDetailToEnd(force) {
    const scroller = document.getElementById('task-page-scroll');
    if (force || boardDetailNearBottom()) scroller.scrollTop = scroller.scrollHeight;
}

// ---- Live run: the chat's stream protocol, rendered into an entry here ----------

function followBoardStream(task, requestId, afterSeq, resumeEl) {
    const view = boardStreamView(task, resumeEl);
    let lastSeq = afterSeq;
    let retries = 0;
    let es = null;
    let stopped = false;
    const live = {
        requestId,
        stop() {
            stopped = true;
            if (es) es.close();
        },
        halt() {
            if (stopped) return;
            view.handle({ type: 'cancelled' });
            finish();
        },
    };
    const finish = () => {
        if (stopped) return;
        live.stop();
        view.settle();
        if (boardDetailStream === live) {
            boardDetailStream = null;
            updateBoardDetailSend();
        }
        // The stored copy replaces the streamed one, and picks up the next
        // round when a reply queued another.
        setTimeout(() => { if (boardDetailShowing(task.id)) { boardDetailTask = null; refreshBoardDetail(task.id); } }, 400);
    };
    const connect = () => {
        es = new EventSource(`/stream?request_id=${encodeURIComponent(requestId)}&after_seq=${lastSeq}`);
        es.onmessage = (e) => {
            let item;
            try { item = JSON.parse(e.data); } catch (_) { return; }
            const seq = Number(item.seq || 0);
            if (seq && seq <= lastSeq) return;
            if (seq) lastSeq = seq;
            retries = 0;
            view.handle(item);
            if (item.type === 'stream_end' || item.type === 'resync_required' || item.type === 'error') finish();
        };
        es.onerror = () => {
            es.close();
            if (stopped) return;
            retries += 1;
            if (retries > 5) { finish(); return; }
            setTimeout(() => { if (!stopped) connect(); }, 1000 * retries);
        };
    };
    connect();
    return live;
}

function boardStreamView(task, resumeEl) {
    const chat = boardDetailEl('chat');
    let botEl = null;
    let stepsEl = null;
    let contentEl = null;
    let mediaEl = null;
    let text = '';
    let thinkEl = null;
    let thinkText = '';
    let thinkStart = 0;
    let renderRaf = null;
    const tools = new Map();

    const ensure = () => {
        if (botEl) return;
        chat.querySelectorAll('.td-notice, .td-pending').forEach(el => el.remove());
        const roundNo = boardDetailRounds > 1 ? boardDetailRounds : 0;
        adopt(boardAgentItem({ content: '' }, new Date(), null, task, roundNo, ''));
        chat.appendChild(botEl);
    };
    const adopt = (el) => {
        botEl = el;
        const box = el.querySelector('.msg-content');
        contentEl = box.querySelector('.answer-content');
        mediaEl = box.querySelector('.media-content');
        stepsEl = box.querySelector('.agent-steps');
        if (!stepsEl) {
            stepsEl = document.createElement('div');
            stepsEl.className = 'agent-steps';
            box.insertBefore(stepsEl, contentEl);
        }
        box.querySelectorAll('.agent-status-step, .td-typing').forEach(s => s.remove());
        contentEl.classList.add('sse-streaming');
        // Watching it work is the point while it runs.
        el.classList.add('show-trace');
        el.querySelectorAll('.copy-msg-btn').forEach(btn => { btn.style.display = 'none'; });
    };
    if (resumeEl) adopt(resumeEl);

    const flush = () => {
        if (renderRaf === null) return;
        cancelAnimationFrame(renderRaf);
        renderRaf = null;
        contentEl.innerHTML = renderMarkdown(text);
    };
    const closeThinking = () => {
        if (!thinkEl) return;
        finalizeThinking(thinkEl, thinkStart, thinkText);
        thinkEl = null;
        thinkText = '';
    };
    const settleTools = () => {
        tools.forEach(el => {
            el.classList.remove('tool-streaming');
            const icon = el.querySelector('.tool-icon');
            if (icon && icon.classList.contains('fa-spin')) icon.className = 'fas fa-minus text-slate-400 flex-shrink-0 tool-icon';
        });
        tools.clear();
    };

    const handlers = {
        reasoning(item) {
            ensure();
            thinkText += item.content || '';
            if (!thinkEl) {
                thinkStart = Date.now();
                thinkEl = document.createElement('div');
                thinkEl.className = 'agent-step agent-thinking-step';
                thinkEl.innerHTML = `
                    <div class="thinking-header" onclick="this.parentElement.classList.toggle('expanded')">
                        <i class="fas fa-lightbulb text-amber-400 flex-shrink-0"></i>
                        <span class="thinking-summary">${t('thinking_in_progress')}</span>
                        <i class="fas fa-chevron-right thinking-chevron"></i>
                    </div>
                    <div class="thinking-full"><pre class="thinking-stream-pre"></pre></div>`;
                stepsEl.appendChild(thinkEl);
            }
            const pre = thinkEl.querySelector('.thinking-stream-pre');
            if (pre.textContent.length < REASONING_RENDER_CAP) pre.textContent = thinkText.slice(0, REASONING_RENDER_CAP);
        },
        delta(item) {
            ensure();
            closeThinking();
            text += item.content || '';
            if (renderRaf !== null) return;
            renderRaf = requestAnimationFrame(() => {
                renderRaf = null;
                const stick = boardDetailNearBottom();
                contentEl.innerHTML = renderMarkdown(text);
                if (stick) scrollBoardDetailToEnd(true);
            });
        },
        message_end(item) {
            if (!item.has_tool_calls || !text.trim()) return;
            ensure();
            const frozen = document.createElement('div');
            frozen.className = 'agent-step agent-content-step';
            frozen.innerHTML = `<div class="agent-content-body">${renderMarkdown(text.trim())}</div>`;
            stepsEl.appendChild(frozen);
            text = '';
            contentEl.innerHTML = '';
        },
        tool_start(item) {
            ensure();
            closeThinking();
            text = '';
            contentEl.innerHTML = '';
            const el = document.createElement('div');
            el.className = 'agent-step agent-tool-step tool-streaming';
            el.innerHTML = `
                <div class="tool-header" onclick="this.parentElement.classList.toggle('expanded')">
                    <i class="fas fa-cog fa-spin text-primary-400 flex-shrink-0 tool-icon"></i>
                    <span class="tool-name">${escapeHtml(item.tool || '')}</span>
                    <span class="tool-substep-count"></span>
                    <i class="fas fa-chevron-right tool-chevron"></i>
                </div>
                <div class="tool-detail">
                    <div class="tool-detail-section">
                        <div class="tool-detail-label">Input</div>
                        <pre class="tool-detail-content">${formatToolArgs(item.arguments || {})}</pre>
                    </div>
                    <div class="tool-detail-section tool-substeps-section hidden">
                        <div class="tool-detail-label">Steps</div>
                        <div class="tool-substeps"></div>
                    </div>
                    <div class="tool-detail-section tool-output-section">
                        <div class="tool-detail-label tool-output-label">Output</div>
                        <pre class="tool-detail-content tool-live-output"></pre>
                        <div class="tool-display-output"></div>
                    </div>
                </div>`;
            stepsEl.appendChild(el);
            tools.set(item.tool_call_id, el);
            syncBoardTrace(botEl);
        },
        tool_progress(item) {
            const el = tools.get(item.tool_call_id);
            if (!el) return;
            el.classList.add('expanded');
            el.querySelector('.tool-live-output').textContent = String(item.content || '');
        },
        tool_end(item) {
            const el = tools.get(item.tool_call_id);
            if (!el) return;
            const isError = item.status !== 'success';
            el.querySelector('.tool-icon').className = isError
                ? 'fas fa-times text-red-400 flex-shrink-0 tool-icon'
                : 'fas fa-check text-primary-400 flex-shrink-0 tool-icon';
            if (item.execution_time !== undefined) {
                el.querySelector('.tool-name').insertAdjacentHTML('beforeend', ` <span class="tool-time">${item.execution_time}s</span>`);
            }
            const label = el.querySelector('.tool-output-label');
            const out = el.querySelector('.tool-live-output');
            const display = el.querySelector('.tool-display-output');
            label.textContent = isError ? 'Error' : 'Output';
            if (item.display) {
                display.innerHTML = renderMarkdown(String(item.display));
                display.classList.add('has-content');
                out.textContent = '';
            } else {
                out.textContent = item.result ? String(item.result) : '';
                out.classList.toggle('tool-error-text', isError);
            }
            el.classList.remove('tool-streaming');
            el.classList.toggle('expanded', !!item.display);
            if (!item.result && !item.display) {
                const section = el.querySelector('.tool-output-section');
                if (section) section.remove();
            }
            if (isError) el.classList.add('tool-failed');
            if (item.tool === 'request_approval') {
                setTimeout(() => { if (boardDetailShowing(task.id)) refreshBoardDetail(task.id); }, 300);
            }
            tools.delete(item.tool_call_id);
        },
        subagent_step(item) {
            renderSubagentStep(tools.get(item.card_id), item);
        },
        image(item) {
            ensure();
            const img = document.createElement('img');
            img.onerror = () => _onImageLoadError(img);
            img.src = item.content;
            img.alt = item.file_name || 'image';
            img.className = 'bd-stream-image';
            img.onclick = () => _openImageLightbox(img.src);
            mediaEl.appendChild(img);
        },
        file(item) {
            ensure();
            if (item.abs_path && typeof appendArtifactCard === 'function') {
                const name = item.file_name || item.abs_path.split(/[\\/]/).pop();
                const kind = item.kind || wsKindOf(name);
                appendArtifactCard(mediaEl, Object.assign({}, item, {
                    file_name: name, kind: kind, rel_path: item.rel_path || name, raw_url: item.content,
                    previewable: item.previewable != null ? item.previewable : WS_PREVIEWABLE.has(kind),
                }));
                return;
            }
            const link = document.createElement('a');
            link.href = item.content;
            link.target = '_blank';
            link.className = 'file-attachment';
            link.innerHTML = `<i class="fas fa-file-download"></i> ${escapeHtml(item.file_name || item.content.split('/').pop())}`;
            mediaEl.appendChild(link);
        },
        artifact(item) {
            ensure();
            if (typeof appendArtifactCard === 'function') appendArtifactCard(mediaEl, item);
        },
        cancelled() {
            ensure();
            closeThinking();
            if (!stepsEl.querySelector('.agent-status-step')) stepsEl.insertAdjacentHTML('beforeend', replyStatusHtml('cancelled'));
        },
        done(item) {
            settleTools();
            closeThinking();
            const finalText = item.content || text;
            if (!botEl && !finalText) return;
            ensure();
            contentEl.classList.remove('sse-streaming');
            if (finalText) contentEl.innerHTML = renderMarkdown(finalText);
            contentEl.dataset.rawMd = finalText || '';
            const copy = botEl.querySelector('.copy-msg-btn');
            if (copy && finalText) copy.style.display = '';
            applyHighlighting(botEl);
        },
    };

    return {
        handle(item) {
            const stick = boardDetailNearBottom();
            if (item.type !== 'delta') flush();
            const handler = handlers[item.type];
            if (handler) handler(item);
            if (botEl && item.type !== 'delta') syncBoardTrace(botEl);
            if (stick) scrollBoardDetailToEnd(true);
        },
        settle() {
            flush();
            settleTools();
            closeThinking();
            if (contentEl) contentEl.classList.remove('sse-streaming');
        },
    };
}

// ---- Header, brief and properties -------------------------------------------------------

function renderBoardDetailHead(task) {
    const meta = BOARD_STATUS_META[task.status] || BOARD_STATUS_META.queued;
    setBoardDetailIcon(meta);
    boardDetailEl('title').textContent = task.title || `#${task.id}`;
    const sub = [
        `<span class="bd-status is-${task.status}">${escapeHtml(boardStatusText(task))}</span>`,
        `<span class="td-sub-id">#${task.id}</span>`,
        `<span>${escapeHtml(t('task_updated').replace('{t}', boardRelTime(task.updated_at)))}</span>`,
    ];
    boardDetailEl('sub').innerHTML = sub.join('<span class="sep">·</span>');
    const active = ['queued', 'running', 'waiting', 'stopping'].includes(task.status);
    boardDetailEl('actions').classList.toggle('hidden', task.can_manage === false);
    boardDetailEl('cancel').classList.toggle('hidden', !active || task.status === 'stopping');
    boardDetailEl('retry').classList.toggle('hidden', active);
}

// What was asked, as the body under the title (an issue's description),
// apart from the activity below it. A long brief is folded to a screenful.
const BOARD_DESC_FOLD_PX = 320;

function boardDescOrigin(task) {
    if (task.source === 'chat') {
        const agent = boardTaskAgent(task);
        return t('task_desc_from_chat').replace('{agent}', agent ? (agent.name || agent.id) : 'Agent');
    }
    if (task.source === 'task' && task.parent_id) {
        return t('task_desc_from_task').replace('{id}', String(task.parent_id));
    }
    return t(task.source === 'schedule' ? 'task_desc_from_schedule' : 'task_desc_from_manual');
}

// A related task (the one this was split from, or one split from this) as a
// link to its page, with where it stands.
function boardTaskRef(ref) {
    return `<a href="#" class="bd-task-ref" data-task-id="${ref.id}"><span class="bd-task-ref-title">#${ref.id} ${escapeHtml(ref.title || '')}</span><span class="bd-status is-${ref.status}">${escapeHtml(boardStatusText(ref))}</span></a>`;
}

function renderBoardDetailPost(task) {
    const post = boardDetailEl('post');
    let foot = '';
    if (task.status === 'done' && task.result) {
        foot = `<button type="button" class="td-desc-jump is-done" data-jump="result"><i class="fas fa-circle-check"></i><span>${escapeHtml(t('task_done_jump'))}</span><i class="fas fa-arrow-down"></i></button>`;
    } else if (task.status === 'waiting' && !boardTaskStopped(task)) {
        foot = `<button type="button" class="td-desc-jump is-wait" data-jump="pending"><i class="fas fa-hand"></i><span>${escapeHtml(t(task.can_approve === false ? 'task_wait_other' : 'task_wait_jump'))}</span><i class="fas fa-arrow-down"></i></button>`;
    }
    const key = `${task.id}:${task.prompt || ''}:${foot}`;
    if (post.dataset.key === key) return;
    post.dataset.key = key;
    const meta = [boardDescOrigin(task), new Date(task.created_at * 1000).toLocaleString()];
    post.innerHTML = `
        <section class="td-desc">
            <div class="td-desc-head">
                <span class="td-desc-title">${escapeHtml(t('task_desc_title'))}</span>
                <span class="td-desc-meta">${meta.map(escapeHtml).join(' · ')}</span>
            </div>
            <div class="td-desc-body msg-content">${renderMarkdown(task.prompt || '')}</div>
            <button type="button" class="td-desc-more hidden"><span>${escapeHtml(t('task_desc_more'))}</span><i class="fas fa-chevron-down"></i></button>
            ${foot ? `<div class="td-desc-foot">${foot}</div>` : ''}
        </section>
        <div class="td-section-title">${escapeHtml(t('task_activity'))}</div>`;
    applyHighlighting(post);
    const body = post.querySelector('.td-desc-body');
    const more = post.querySelector('.td-desc-more');
    // A phone has less room above the replies, so it folds earlier.
    if (body.scrollHeight > (TASK_PHONE.matches ? 80 : BOARD_DESC_FOLD_PX) + 80) {
        body.classList.add('is-folded');
        more.classList.remove('hidden');
        more.addEventListener('click', () => {
            const folded = body.classList.toggle('is-folded');
            more.querySelector('span').textContent = t(folded ? 'task_desc_more' : 'task_desc_less');
            more.classList.toggle('is-open', !folded);
        });
    }
    const jump = post.querySelector('[data-jump]');
    if (jump) jump.addEventListener('click', () => {
        const target = jump.dataset.jump === 'result'
            ? document.getElementById('td-result')
            : boardDetailEl('chat').querySelector('.approval-block[data-pending="1"]');
        if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
}

function boardSideFacts(rows) {
    return `<div class="bd-facts">${rows.map(([label, value]) =>
        `<div class="bd-fact"><div class="bd-meta-label">${escapeHtml(label)}</div><div class="bd-meta-value">${value}</div></div>`).join('')}</div>`;
}

function renderBoardDetailSide(task) {
    const rows = [
        [t('record_detail_agent'), boardOwner(task.agent_id)],
        ...(task.model ? [[t('board_field_model'), escapeHtml(task.model)]] : []),
        [t('board_meta_source'), boardSourceChip(task)],
        ...(task.creator && task.creator.name ? [[t('board_meta_creator'), escapeHtml(task.creator.name)]] : []),
        [t('board_meta_created'), escapeHtml(new Date(task.created_at * 1000).toLocaleString())],
    ];
    if (task.started_at) {
        rows.push([t('board_meta_duration'), escapeHtml(boardDuration(task.started_at, ['running', 'stopping'].includes(task.status) ? 0 : (task.finished_at || task.updated_at)))]);
    }
    if (task.run_count > 1) rows.push([t('board_meta_rounds'), String(task.run_count)]);
    if (task.parent) rows.push([t('board_meta_parent'), boardTaskRef(task.parent)]);
    if (task.children && task.children.length) {
        rows.push([`${t('board_meta_children')} (${task.children.length})`,
            `<div class="bd-task-refs">${task.children.map(boardTaskRef).join('')}</div>`]);
    }
    const side = boardDetailEl('side');
    // The settings keep their own state (an open picker, a half-typed
    // approval point) across polls, so they are built once per task and
    // only the facts are redrawn.
    if (side.dataset.taskId !== String(task.id)) {
        side.dataset.taskId = String(task.id);
        side.innerHTML = '<div id="bd-side-facts" class="bd-section"></div><div id="bd-side-settings"></div>';
        renderBoardDetailSettings(task);
    }
    const facts = document.getElementById('bd-side-facts');
    facts.innerHTML = boardSideFacts(rows);
    facts.querySelectorAll('.bd-task-ref').forEach(link => link.addEventListener('click', e => {
        e.preventDefault();
        openBoardDetail(Number(link.dataset.taskId), taskPageReturnTab);
    }));
}

// Where the task reports and where it stops to ask, changed in place and
// saved as they change. A scheduled run reports wherever its schedule says.
function renderBoardDetailSettings(task) {
    const box = document.getElementById('bd-side-settings');
    if (!box || task.can_manage === false) return;
    const taskId = task.id;
    const showTarget = task.source !== 'schedule';
    const tip = key => `<span class="cfg-tip" data-tip-float data-tip-wrap data-tooltip="${escapeHtml(t(key))}"><i class="fas fa-circle-question"></i></span>`;
    box.innerHTML = `
        ${showTarget ? `<div class="bd-section">
            <div class="bd-section-head">${escapeHtml(t('board_field_target'))}${tip('board_target_tip')}<span class="bd-saved" id="bd-target-saved"></span><span class="grow"></span>
                <button class="bd-icon-btn" id="bd-target-refresh" title="${escapeHtml(t('board_target_refresh'))}"><i class="fas fa-rotate-right"></i></button>
            </div>
            <div id="bd-target"></div>
        </div>` : ''}
        <div class="bd-section hidden" id="bd-approver-section">
            <div class="bd-section-head">${escapeHtml(t('board_field_approver'))}${tip('board_approver_tip')}<span class="bd-saved" id="bd-approver-saved"></span></div>
            <div class="bd-approver approver-list"></div>
        </div>
        <div class="bd-section">
            <div class="bd-section-head">${escapeHtml(t('board_field_checkpoints'))}${tip('board_checkpoints_tip')}<span class="bd-saved" id="bd-ckpt-saved"></span></div>
            <div id="bd-checkpoints"></div>
        </div>`;
    const save = (changes, savedId) => {
        const flag = document.getElementById(savedId);
        if (flag) flag.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';
        return boardFetchJSON(`/api/tasks/${taskId}/update`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(changes),
        }).then(data => {
            if (boardDetailTask && boardDetailTask.id === taskId) Object.assign(boardDetailTask, data.task);
            if (flag) {
                flag.innerHTML = `<i class="fas fa-check"></i>${escapeHtml(t('board_saved'))}`;
                setTimeout(() => { if (flag.isConnected) flag.innerHTML = ''; }, 1500);
            }
        }).catch(err => {
            if (flag) flag.innerHTML = `<span class="text-red-500">${escapeHtml(err.message || t('board_action_failed'))}</span>`;
        });
    };
    if (showTarget) {
        const picker = mountTargetPicker(document.getElementById('bd-target'), boardTargetKey(task.target) ? task.target : null,
            (target) => save({ target }, 'bd-target-saved'));
        const refresh = document.getElementById('bd-target-refresh');
        refresh.addEventListener('click', () => { if (picker) refreshBoardTargetsButton(refresh, picker.refresh); });
    }
    loadBoardTargets().then(cache => {
        const section = document.getElementById('bd-approver-section');
        if (!section || !cache.people.length) return;
        section.classList.remove('hidden');
        mountApproverPicker(section.querySelector('.bd-approver'), task.named_approvers,
            (approvers) => save({ approvers }, 'bd-approver-saved'), task.can_change_approvers === false);
    }).catch(() => {});
    mountCheckpointEditor(document.getElementById('bd-checkpoints'),
        task.checkpoints || [],
        (value) => save(value, 'bd-ckpt-saved'));
}

// ---- Composer: what a message does depends on where the run is -------------------

function boardComposerMode(task) {
    if (task.status === 'running') return { hint: 'board_reply_hint_running', placeholder: 'board_reply_ph_running' };
    if (task.status === 'queued') return { hint: 'board_reply_hint_queued', placeholder: 'board_reply_ph_more' };
    if (task.status === 'stopping') return { hint: 'board_reply_hint_stopping', placeholder: 'board_reply_ph_finished' };
    if (boardTaskStopped(task)) return { hint: 'board_reply_hint_stopped', placeholder: 'board_reply_ph_finished' };
    if (task.status === 'waiting') return { hint: 'board_reply_hint_waiting', placeholder: 'board_reply_ph_more' };
    return { hint: '', placeholder: 'board_reply_ph_finished' };
}

function renderBoardDetailComposer(task) {
    const mode = boardComposerMode(task);
    boardDetailEl('composer').classList.toggle('hidden', task.can_manage === false);
    boardDetailEl('hint').textContent = mode.hint ? t(mode.hint) : '';
    boardDetailEl('input').placeholder = t(mode.placeholder);
    updateBoardDetailSend();
}

// While a reply streams in, an empty composer offers Stop, as the chat does:
// it ends this reply, not the task, which takes follow-ups as before. Typing
// turns it back into Send, which steers the round.
function boardDetailCanStop() {
    return !!boardDetailStream && !!boardDetailTask && !boardDetailEl('input').value.trim();
}

function updateBoardDetailSend() {
    const input = boardDetailEl('input');
    const send = boardDetailEl('send');
    const stop = boardDetailCanStop();
    send.classList.toggle('send-btn-cancel', stop);
    send.innerHTML = `<i class="fas ${stop ? 'fa-stop' : 'fa-paper-plane'} text-sm"></i>`;
    send.title = stop ? t('tip_cancel') : '';
    const uploading = boardDetailFiles.some(f => f._uploading);
    const empty = !input.value.trim() && !boardDetailFiles.length;
    send.disabled = !stop && (boardDetailSending || uploading || !boardDetailTask || boardDetailTask.status === 'stopping' || empty);
}

function renderBoardDetailFiles() {
    const box = boardDetailEl('files');
    box.classList.toggle('hidden', !boardDetailFiles.length);
    box.innerHTML = boardFileChipsHtml(boardDetailFiles);
    updateBoardDetailSend();
}

function boardFileChipsHtml(files) {
    return files.map((f, idx) => {
        const name = escapeHtml(f.file_name);
        const remove = `<button class="att-remove" data-idx="${idx}"><i class="fas fa-xmark"></i></button>`;
        if (f._uploading) return `<div class="att-chip att-uploading"><i class="fas fa-spinner fa-spin"></i><span class="att-name">${name}</span></div>`;
        if (f.file_type === 'image') return `<div class="att-thumb"><img src="${f.preview_url}" alt="${name}">${remove}</div>`;
        const icon = f.file_type === 'video' ? 'fa-film' : 'fa-file-alt';
        return `<div class="att-chip"><i class="fas ${icon}"></i><span class="att-name">${name}</span>${remove}</div>`;
    }).join('');
}

function uploadBoardDetailFiles(files) {
    const task = boardDetailTask;
    if (!task || !files || !files.length) return;
    for (const file of files) {
        const entry = { file_name: file.name || 'image.png', file_type: 'file', _uploading: true };
        boardDetailFiles.push(entry);
        const form = new FormData();
        form.append('file', file, entry.file_name);
        form.append('session_id', task.session_id);
        fetch('/upload', { method: 'POST', body: form }).then(r => r.json()).then(data => {
            if (!data || data.status !== 'success') throw new Error(data && data.message);
            Object.assign(entry, {
                file_path: data.file_path, file_name: data.file_name, file_type: data.file_type, preview_url: data.preview_url,
            });
            delete entry._uploading;
        }).catch(err => {
            console.warn('[TaskBoard] upload failed:', err);
            boardDetailFiles = boardDetailFiles.filter(f => f !== entry);
            boardDetailEl('hint').textContent = t('board_action_failed');
        }).finally(renderBoardDetailFiles);
    }
    renderBoardDetailFiles();
}

function stopBoardDetailReply() {
    const task = boardDetailTask;
    const live = boardDetailStream;
    if (!task || !live) return;
    const requestId = live.requestId;
    haltBoardDetailStream();
    fetch('/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: requestId, session_id: task.session_id, agent_id: task.agent_id || '', lang: currentLang }),
    }).then(res => res.json()).then(data => {
        // Answered either way; only a count says the run was reached.
        if (!data || data.status !== 'success' || !data.cancelled) throw new Error('not cancelled');
    }).catch(err => {
        console.warn('[TaskBoard] stop failed:', err);
        // Not stopped after all: follow the run again, and say so.
        boardDetailHalted.delete(requestId);
        if (!boardDetailShowing(task.id)) return;
        boardDetailTask = null;
        refreshBoardDetail(task.id).then(() => {
            if (boardDetailShowing(task.id)) boardDetailEl('hint').textContent = t('board_stop_missed');
        });
    });
}

function sendBoardDetailReply() {
    if (boardDetailVoice && boardDetailVoice.deferSend()) return;
    const task = boardDetailTask;
    const input = boardDetailEl('input');
    const message = input.value.trim();
    const files = boardDetailFiles.slice();
    if (!task || (!message && !files.length) || files.some(f => f._uploading) || boardDetailSending) return;
    boardDetailSending = true;
    updateBoardDetailSend();
    // A reply that starts a round shows at once with the Agent's dots under
    // it, as in a chat; the refresh after the send redraws both for real.
    const shown = [];
    if (task.status !== 'running') {
        const chat = boardDetailEl('chat');
        chat.querySelectorAll('.td-pending').forEach(el => el.remove());
        shown.push(chat.appendChild(boardUserItem(message, new Date(), false, files, task.me)), chat.appendChild(boardPendingItem(task)));
        scrollBoardDetailToEnd(true);
    }
    const attachments = files.map(f => ({ file_path: f.file_path, file_name: f.file_name, file_type: f.file_type }));
    boardFetchJSON(`/api/tasks/${task.id}/reply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, attachments }),
    }).then(data => {
        input.value = '';
        input.style.height = '';
        input.style.overflowY = '';
        boardDetailFiles = boardDetailFiles.filter(f => !files.includes(f));
        renderBoardDetailFiles();
        if (data.mode === 'steer') {
            boardDetailEl('chat').querySelectorAll('.td-pending').forEach(el => el.remove());
            // The round may already show this follow-up above the live reply
            // (queued just as the run took it); don't add a second copy below.
            if (files.length || boardLastUserText() !== message) {
                boardDetailEl('chat').appendChild(boardUserItem(message, new Date(), false, files, task.me));
            }
            scrollBoardDetailToEnd(true);
            return;
        }
        boardDetailSentReply = { taskId: task.id, text: boardUserText(message), files, at: new Date() };
        boardDetailTask = null;
        refreshBoardDetail(task.id).then(() => scrollBoardDetailToEnd(true));
        loadTaskBoard();
    }).catch(err => {
        shown.forEach(el => el.remove());
        boardDetailEl('hint').textContent = err.message || t('board_action_failed');
    }).finally(() => {
        boardDetailSending = false;
        updateBoardDetailSend();
    });
}

function autoGrowBoardDetailInput() {
    const input = boardDetailEl('input');
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 200)}px`;
    input.style.overflowY = input.scrollHeight > 200 ? 'auto' : 'hidden';
}

// ---- Wiring ------------------------------------------------------------------------

(function wireTaskDetail() {
    const cancel = boardDetailEl('cancel');
    if (!cancel) return;
    cancel.addEventListener('click', () => boardTaskAction('cancel'));
    boardDetailEl('retry').addEventListener('click', () => boardTaskAction('retry'));
    boardDetailEl('delete').addEventListener('click', () => boardTaskAction('delete'));
    document.getElementById('task-page-back').addEventListener('click', leaveTaskPageToBoard);
    document.getElementById('task-side-toggle').addEventListener('click', toggleTaskSide);
    applyTaskSide();

    document.getElementById('task-file-close').addEventListener('click', closeTaskFilePreview);
    document.getElementById('task-file-external').addEventListener('click', () => {
        const meta = taskFilePreviewMeta;
        if (meta) window.open(meta.preview_url || meta.raw_url, '_blank', 'noopener');
    });
    document.getElementById('task-file-download').addEventListener('click', () => {
        const meta = taskFilePreviewMeta;
        if (meta && meta.raw_url) wsTriggerDownload(meta.raw_url, meta.file_name || meta.name);
    });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && currentView === 'task' && !e.defaultPrevented
            && !document.querySelector('.fixed.inset-0:not(.hidden)')) closeTaskFilePreview();
    });

    const input = boardDetailEl('input');
    let composing = false;
    input.addEventListener('compositionstart', () => { composing = true; });
    input.addEventListener('compositionend', () => { composing = false; });
    input.addEventListener('input', () => { autoGrowBoardDetailInput(); updateBoardDetailSend(); });
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !composing && !e.isComposing) {
            e.preventDefault();
            sendBoardDetailReply();
        }
    });
    boardDetailVoice = createVoiceInput({
        micBtn: boardDetailEl('mic'),
        input,
        key: () => boardDetailComposerTask,
        agentId: () => (boardDetailTask && boardDetailTask.agent_id) || '',
        isComposing: () => composing,
        send: () => sendBoardDetailReply(),
    });
    boardDetailEl('send').addEventListener('click', () => {
        if (boardDetailCanStop()) stopBoardDetailReply();
        else sendBoardDetailReply();
    });
    const fileInput = boardDetailEl('file-input');
    boardDetailEl('attach').addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', () => {
        uploadBoardDetailFiles(Array.from(fileInput.files || []));
        fileInput.value = '';
    });
    input.addEventListener('paste', (e) => {
        const files = Array.from(e.clipboardData?.items || []).filter(i => i.kind === 'file').map(i => i.getAsFile()).filter(Boolean);
        if (!files.length) return;
        e.preventDefault();
        uploadBoardDetailFiles(files);
    });
    boardDetailEl('files').addEventListener('click', (e) => {
        const btn = e.target.closest('.att-remove');
        if (!btn) return;
        boardDetailFiles.splice(Number(btn.dataset.idx), 1);
        renderBoardDetailFiles();
    });

    // The chat's bubble actions are bound to its own message list.
    document.getElementById('view-task').addEventListener('click', (e) => {
        const codeBtn = e.target.closest('.code-copy-btn');
        const msgBtn = e.target.closest('.copy-msg-btn');
        let text = '';
        let btn = null;
        if (codeBtn) {
            const code = codeBtn.closest('.code-block-wrapper');
            text = code && code.querySelector('pre code') ? code.querySelector('pre code').textContent : '';
            btn = codeBtn;
        } else if (msgBtn) {
            const answer = msgBtn.closest('.bot-message-group');
            text = answer && answer.querySelector('.answer-content') ? answer.querySelector('.answer-content').dataset.rawMd : '';
            btn = msgBtn;
        }
        if (!btn || !text) return;
        e.preventDefault();
        copyToClipboard(text).then(() => {
            const icon = btn.querySelector('i');
            if (icon) { icon.className = 'fas fa-check'; setTimeout(() => { icon.className = 'fas fa-copy'; }, 1500); }
        });
    });
})();
