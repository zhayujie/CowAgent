/* Cross-session notifications for scheduled runs.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// ---- Cross-session scheduler notifications -------------------------------
//
// startPolling() above only watches the *currently open* session, so a
// scheduled task firing into any other session (the common case for reminders)
// would never surface. This second loop polls the global runs ledger instead:
// "any scheduled execution since I last checked?" It runs independent of which
// session is active and fires a forced notification (see
// forceScheduledNotification) for web/desktop scheduled deliveries the user
// isn't currently watching. The message body itself is already persisted to the
// session history, so clicking the notification just jumps there and loads it.
let schedulerNotifySince = Math.floor(Date.now() / 1000);  // ignore pre-load history
let schedulerNotifyStarted = false;
// Runs seen still going, by id -> started_at. The poll keeps looking back to
// the oldest of them so it sees them finish (claimScheduledRunNotify dedupes
// what it sees twice). One stuck for hours is let go.
const schedulerPendingRuns = new Map();
const SCHEDULER_PENDING_MAX_AGE = 2 * 3600;
// Finished runs this tab has already marked unread.
const schedulerHandledRuns = new Set();

function startSchedulerNotifyPolling() {
    if (schedulerNotifyStarted) return;  // one loop process-wide
    schedulerNotifyStarted = true;

    function tick() {
        // Explicit empty agent_id=: a scheduled task can belong to ANY Agent, so
        // this must query the whole-team ledger. The global fetch() override
        // (see above) auto-injects the *active* Agent's id into every '/' URL
        // that lacks agent_id=, which would wrongly scope this poll to whatever
        // Agent the user has selected and hide other Agents' runs. Pre-supplying
        // agent_id= (empty -> whole team on the backend) opts out of that.
        let since = schedulerNotifySince;
        const now = Math.floor(Date.now() / 1000);
        for (const [id, started] of schedulerPendingRuns) {
            if (now - started > SCHEDULER_PENDING_MAX_AGE) schedulerPendingRuns.delete(id);
            else since = Math.min(since, started - 1);
        }
        fetch(`/api/scheduler/runs?since=${since}&limit=20&agent_id=`)
            .then(r => r.json())
            .then(data => {
                if (data && data.status === 'success' && Array.isArray(data.runs)) {
                    // Oldest first so notifications arrive in execution order and
                    // schedulerNotifySince advances monotonically.
                    const runs = data.runs.slice().sort(
                        (a, b) => (a.started_at || 0) - (b.started_at || 0)
                    );
                    for (const run of runs) {
                        if (run.started_at && run.started_at > schedulerNotifySince) {
                            schedulerNotifySince = run.started_at;
                        }
                        if (run.status === 'running') {
                            if (run.run_id) schedulerPendingRuns.set(run.run_id, run.started_at || now);
                            continue;
                        }
                        schedulerPendingRuns.delete(run.run_id);
                        maybeNotifyScheduledRun(run);
                    }
                }
            })
            .catch(() => { /* transient; keep polling */ })
            .finally(() => setTimeout(tick, 10000));
    }
    tick();
}

// Kick off the scheduler-notification poll once the whole script has evaluated.
// Calling it from the top-level startup block earlier in the file would read
// this loop's ``let`` state (schedulerNotifyStarted, declared just above) before
// its declaration ran — a temporal-dead-zone crash that also aborted every
// top-level statement after it, cascading into unrelated "before initialization"
// errors (_sessCfg, sessionPanelOpen, ...). Deferring to window load runs it
// after all declarations are initialized.
if (typeof window !== 'undefined') {
    window.addEventListener('load', () => requestAuthGatedStart(startSchedulerNotifyPolling));
}

// Scheduler deliveries stream over a request id shaped ``scheduler_<taskid>_<hex>``
// (see integration._generate_request_id). Used to keep the SSE done handler from
// double-notifying alongside the global runs poller.
function isSchedulerRequest(requestId) {
    return typeof requestId === 'string' && requestId.startsWith('scheduler_');
}

// Scheduled replies a background task pushed into a chat, until matched with
// their bubble on screen. The bubble (chat poll) and the run (runs poll) come
// in either order, so each side tries the match; entries expire after minutes.
const recentTaskRuns = [];
const TASK_RUN_MATCH_MS = 5 * 60 * 1000;

function taskRunKey(text) {
    return String(text || '').replace(/\s+/g, ' ').trim().slice(0, 40);
}

function rememberTaskRun(run) {
    const key = taskRunKey(run.output_preview);
    if (!run.background_task_id || !run.background_task_exists || !run.session_id || !key) return;
    recentTaskRuns.push({ sid: run.session_id, taskId: run.background_task_id, key, at: Date.now() });
    linkTaskPushBubbles();
}

// Also called once a pushed bubble lands (see startPolling).
function linkTaskPushBubbles() {
    const now = Date.now();
    while (recentTaskRuns.length && now - recentTaskRuns[0].at > TASK_RUN_MATCH_MS) recentTaskRuns.shift();
    if (!recentTaskRuns.length || typeof messagesDiv === 'undefined' || !messagesDiv) return;
    const bubbles = [...messagesDiv.querySelectorAll('.bot-message-group[data-request-id^="task_push_"]')]
        .filter(el => !el.querySelector('.msg-task-link'));
    for (let i = recentTaskRuns.length - 1; i >= 0; i -= 1) {
        const run = recentTaskRuns[i];
        if (run.sid !== sessionId) continue;
        const bubble = bubbles.find(el => {
            const answer = el.querySelector('.answer-content');
            return answer && taskRunKey(answer.dataset.rawMd) === run.key;
        });
        if (!bubble) continue;
        attachMsgTaskLink(bubble, run.taskId);
        bubbles.splice(bubbles.indexOf(bubble), 1);
        recentTaskRuns.splice(i, 1);
    }
}

function maybeNotifyScheduledRun(run) {
    // Only client-delivered tasks: WeChat/Feishu etc. already push into the IM
    // app, so re-notifying in the console would be noise.
    const channel = run.channel_type || '';
    if (channel && channel !== 'web') return;
    const sid = run.session_id;
    if (!sid) {
        maybeNotifyConsoleRun(run);
        return;
    }
    // Skip failed runs — nothing was delivered to the session to jump to.
    if (run.status && run.status !== 'done') return;
    // A finished run keeps coming back in the poll until a newer one starts.
    if (run.run_id) {
        if (schedulerHandledRuns.has(run.run_id)) return;
        schedulerHandledRuns.add(run.run_id);
    }
    rememberTaskRun(run);
    markSessionUnread(sid, run.agent_id || '', run.ended_at);

    // Manual "run now": route the notification back to the tab the user clicked
    // in. Only the originating tab has _manualRunOrigin[task_id] set, so other
    // tabs stay silent (they'd otherwise steal focus to a random tab that also
    // has this session open). If NO tab owns it (e.g. triggered from desktop or
    // a reloaded tab), fall through and let cross-tab dedup pick a single tab.
    if (run.trigger === 'manual' && run.task_id) {
        const anyTabOwns = _someTabOwnsManualRun(run.task_id);
        const iOwn = !!_manualRunOrigin[run.task_id];
        if (anyTabOwns && !iOwn) return;   // another tab owns it
    }

    // Dedupe by run id across ALL open tabs (claimScheduledRunNotify persists to
    // localStorage + broadcasts), so multiple tabs don't each pop the same run.
    if (!claimScheduledRunNotify(run.run_id)) return;
    // Always force a notification, even for the currently-open session and for
    // manual "run now": a scheduled execution should announce itself wherever
    // the user is. The /poll loop deliberately skips notifying for scheduler
    // pushes, so this is the single source (no double-fire).

    const label = t('notify_task_done');
    const snippet = firstLineSnippet(run.output_preview || '');
    const title = run.task_name || sessionTitleOf(sid) || label;
    const body = snippet ? `${label}: ${snippet}` : label;
    forceScheduledNotification(title, body, sid, run.agent_id || '');
}

// A console-only task has no chat to jump to: its result opens on the task
// page when it ran as a background task, else in the run history.
function maybeNotifyConsoleRun(run) {
    if (run.status !== 'done' && run.status !== 'error') return;
    // A failed background task is announced by the task poll (approvals.js).
    if (run.status === 'error' && run.background_task_id) return;
    if (!claimScheduledRunNotify(run.run_id)) return;
    const failed = run.status === 'error';
    const label = t(failed ? 'notify_task_error' : 'notify_task_done');
    const snippet = firstLineSnippet((failed ? run.error : run.output_preview) || '');
    const open = () => {
        if (run.background_task_exists && typeof openBoardDetail === 'function') {
            openBoardDetail(run.background_task_id);
            return;
        }
        navigateTo('tasks', 'records');
        if (typeof showRunDetailModal === 'function') showRunDetailModal(run);
    };
    forceScheduledNotification(run.task_name || label, snippet ? `${label}: ${snippet}` : label,
        null, run.agent_id || '', open);
}

