/* Waiting list for messages written while a reply is still running.
   Classic script sharing the global scope; see channel/web/README.md before
   changing the load order. Loads after chat/send.js, whose dispatchMessage()
   it calls and whose startSSE() reports back through onTurnSettled(). */

// A message sent while the conversation is busy is not posted: it waits here,
// per conversation, and goes out as an ordinary turn once the reply before it
// has finished. One at a time, in order.
const MESSAGE_QUEUE_MAX = 5;
// Persisted like the drafts, so a reload or a closed tab loses nothing.
const _QUEUES_KEY = 'cow_message_queues';
// runtimeSessionKey -> { items: [{ id, text, raw, quote, attachments }], paused }
// `text` is what gets sent; `raw` and `quote` are the composer parts it was built from.
const messageQueues = _loadMessageQueues();
// Conversations whose /message POST is in flight and has no stream yet.
const dispatchingKeys = new Set();
let _queueSeq = Object.values(messageQueues)
    .reduce((max, q) => Math.max(max, ...q.items.map(item => item.id)), 0);
// Conversation whose reply was stopped so its first waiting message goes out at once.
let _sendNowKey = null;
const _QUEUE_COLLAPSED_KEY = 'cow_message_queue_collapsed';
let _queueCollapsed = localStorage.getItem(_QUEUE_COLLAPSED_KEY) === '1';

const messageQueueEl = document.getElementById('message-queue');

// Stopping and steering act on the running reply, so they must not wait for it.
// Matches the server's fast paths: exactly "/cancel", or "/steer" plus text.
function _bypassesQueue(text) {
    return /^\/(cancel$|steer(\s|$))/i.test(String(text || '').trim());
}

// Whatever was running before the reload is unknown now, so restored lists
// wait for the user to resume them instead of sending on their own.
function _loadMessageQueues() {
    const queues = {};
    try {
        const stored = JSON.parse(localStorage.getItem(_QUEUES_KEY) || '{}');
        Object.entries(stored && typeof stored === 'object' ? stored : {}).forEach(([key, q]) => {
            const items = (q && Array.isArray(q.items) ? q.items : []).filter(
                item => item && Number.isFinite(item.id) && typeof item.text === 'string'
            ).map(item => ({ ...item, attachments: Array.isArray(item.attachments) ? item.attachments : [] }));
            if (items.length) queues[key] = { items, paused: true };
        });
    } catch (_) {}
    return queues;
}

function _persistMessageQueues() {
    try {
        if (Object.keys(messageQueues).length) {
            localStorage.setItem(_QUEUES_KEY, JSON.stringify(messageQueues));
        } else {
            localStorage.removeItem(_QUEUES_KEY);
        }
    } catch (_) {}
}

function _queueOf(key, create) {
    if (!messageQueues[key] && create) messageQueues[key] = { items: [], paused: false };
    return messageQueues[key] || null;
}

function isConversationBusy(key) {
    return !!sessionActiveRequest[key] || dispatchingKeys.has(key);
}

/** True when the composer's message should wait instead of being posted now. */
function shouldQueueMessage(text) {
    return isConversationBusy(runtimeSessionKey(sessionId)) && !_bypassesQueue(text);
}

/** `parts` ({ raw, quote }) keeps a quoted message editable as it was written. */
function enqueueMessage(text, attachments, parts) {
    const key = runtimeSessionKey(sessionId);
    const queued = _queueOf(key);
    if (queued && queued.items.length >= MESSAGE_QUEUE_MAX) {
        _wsToast(t('queue_full').replace('{count}', MESSAGE_QUEUE_MAX));
        return false;
    }
    const item = { id: ++_queueSeq, text, attachments: attachments || [] };
    if (parts && parts.quote) {
        item.raw = parts.raw || '';
        item.quote = parts.quote;
    }
    _queueOf(key, true).items.push(item);
    _persistMessageQueues();
    renderMessageQueue();
    return true;
}

function removeQueuedMessage(id) {
    const key = runtimeSessionKey(sessionId);
    const queue = _queueOf(key);
    if (!queue) return;
    queue.items = queue.items.filter(item => item.id !== id);
    if (!queue.items.length) delete messageQueues[key];
    _persistMessageQueues();
    renderMessageQueue();
}

/** A deleted conversation takes its waiting messages with it. */
function dropMessageQueue(sid, agentId) {
    const key = runtimeSessionKey(sid, agentId || activeAgentId);
    if (!messageQueues[key]) return;
    delete messageQueues[key];
    if (_sendNowKey === key) _sendNowKey = null;
    _persistMessageQueues();
    renderMessageQueue();
}

/** Move a waiting message back into the composer so it can be changed. */
function editQueuedMessage(id) {
    const queue = _queueOf(runtimeSessionKey(sessionId));
    const item = queue && queue.items.find(q => q.id === id);
    if (!item) return;
    const composerBusy = chatInput.value.trim() || pendingAttachments.length
        || (typeof getComposerQuote === 'function' && getComposerQuote());
    if (composerBusy) {
        _wsToast(t('queue_edit_busy'));
        return;
    }
    removeQueuedMessage(id);
    if (item.quote && typeof setComposerQuote === 'function') {
        chatInput.value = item.raw || '';
        setComposerQuote(item.quote, { focus: false });
    } else {
        chatInput.value = item.text;
    }
    pendingAttachments = item.attachments.slice();
    renderAttachmentPreview();
    autoResizeComposer();
    saveComposerDraft();
    updateSendBtnState();
    chatInput.focus();
}

function clearMessageQueue() {
    const key = runtimeSessionKey(sessionId);
    delete messageQueues[key];
    if (_sendNowKey === key) _sendNowKey = null;
    _persistMessageQueues();
    renderMessageQueue();
}

function pauseMessageQueue() {
    _pauseQueue(runtimeSessionKey(sessionId));
}

function resumeMessageQueue() {
    const queue = _queueOf(runtimeSessionKey(sessionId));
    if (!queue) return;
    queue.paused = false;
    _persistMessageQueues();
    renderMessageQueue();
    scheduleQueueDrain();
}

/**
 * Send one waiting message without waiting for the reply: it moves to the
 * front and the running reply is stopped, since the backend answers a
 * conversation one turn at a time.
 */
function sendQueuedMessageNow(id) {
    const key = runtimeSessionKey(sessionId);
    const queue = _queueOf(key);
    const idx = queue ? queue.items.findIndex(q => q.id === id) : -1;
    if (idx < 0) return;
    queue.items.unshift(queue.items.splice(idx, 1)[0]);
    queue.paused = false;
    _persistMessageQueues();
    renderMessageQueue();
    if (!isConversationBusy(key)) {
        _drainMessageQueue();
        return;
    }
    _sendNowKey = key;
    requestCancel();
}

function _pauseQueue(key) {
    const queue = _queueOf(key);
    if (!queue || !queue.items.length) return;
    queue.paused = true;
    _persistMessageQueues();
    if (key === runtimeSessionKey(sessionId)) renderMessageQueue();
}

/**
 * A reply of `key` has ended. Only a reply that finished normally, in the
 * conversation on screen, lets the next message go: after a stop or a failure
 * the user decides, and a conversation in the background cannot be written to
 * until it is opened again. A stop asked for by "send now" is the exception.
 */
function onTurnSettled(key, outcome) {
    const sendNow = key === _sendNowKey;
    if (sendNow) _sendNowKey = null;
    const queue = _queueOf(key);
    if (!queue || !queue.items.length) return;
    if ((outcome !== 'done' && !sendNow) || key !== runtimeSessionKey(sessionId)) {
        _pauseQueue(key);
        return;
    }
    scheduleQueueDrain();
}

function onDispatchFailed(key) {
    dispatchingKeys.delete(key);
    _pauseQueue(key);
}

function scheduleQueueDrain() {
    // Deferred so the stream that just ended finishes its own bookkeeping first.
    setTimeout(_drainMessageQueue, 0);
}

function _drainMessageQueue() {
    const key = runtimeSessionKey(sessionId);
    const queue = _queueOf(key);
    if (!queue || queue.paused || !queue.items.length || isConversationBusy(key)) return;
    const next = queue.items.shift();
    if (!queue.items.length) delete messageQueues[key];
    _persistMessageQueues();
    renderMessageQueue();
    dispatchMessage(next.text, next.attachments);
}

function toggleMessageQueue() {
    _queueCollapsed = !_queueCollapsed;
    try { localStorage.setItem(_QUEUE_COLLAPSED_KEY, _queueCollapsed ? '1' : '0'); } catch (_) {}
    renderMessageQueue();
}

function _queuePreview(text) {
    // A quoted excerpt is context; the line the user wrote is what identifies the message.
    const own = text.split('\n').filter(line => !line.startsWith('>')).join(' ');
    return (own.trim() ? own : text).replace(/\s+/g, ' ').trim();
}

function renderMessageQueue() {
    if (!messageQueueEl) return;
    const queue = _queueOf(runtimeSessionKey(sessionId));
    if (!queue || !queue.items.length) {
        messageQueueEl.classList.add('hidden');
        messageQueueEl.innerHTML = '';
        return;
    }
    const title = queue.paused ? t('queue_paused') : t('queue_waiting');
    const rows = queue.items.map((item, idx) => {
        const preview = _queuePreview(item.text);
        const attach = item.attachments.length
            ? `<span class="message-queue-attach"><i class="fas fa-paperclip"></i>${item.attachments.length}</span>`
            : '';
        return `<li class="message-queue-item">
            <span class="message-queue-index">${idx + 1}</span>
            <span class="message-queue-text" title="${escapeHtml(item.text)}">${escapeHtml(preview || t('queue_attach_only'))}</span>
            ${attach}
            <button type="button" class="message-queue-btn" data-tip-float data-tooltip="${escapeHtml(t('queue_send_now'))}"
                    aria-label="${escapeHtml(t('queue_send_now'))}" onclick="sendQueuedMessageNow(${item.id})">
                <i class="fas fa-arrow-turn-down fa-rotate-90"></i>
            </button>
            <button type="button" class="message-queue-btn" data-tip-float data-tooltip="${escapeHtml(t('queue_edit'))}"
                    aria-label="${escapeHtml(t('queue_edit'))}" onclick="editQueuedMessage(${item.id})">
                <i class="fas fa-pen"></i>
            </button>
            <button type="button" class="message-queue-btn" data-tip-float data-tooltip="${escapeHtml(t('queue_remove'))}"
                    aria-label="${escapeHtml(t('queue_remove'))}" onclick="removeQueuedMessage(${item.id})">
                <i class="fas fa-trash-can"></i>
            </button>
        </li>`;
    }).join('');
    const toggleLabel = t(_queueCollapsed ? 'queue_expand' : 'queue_collapse');
    messageQueueEl.classList.remove('hidden');
    messageQueueEl.classList.toggle('is-collapsed', _queueCollapsed);
    messageQueueEl.innerHTML = `
        <div class="message-queue-head">
            <button type="button" class="message-queue-title${queue.paused ? ' is-paused' : ''}"
                    aria-expanded="${!_queueCollapsed}" aria-label="${escapeHtml(toggleLabel)}"
                    title="${escapeHtml(toggleLabel)}" onclick="toggleMessageQueue()">
                <i class="fas fa-chevron-${_queueCollapsed ? 'right' : 'down'} message-queue-chevron"></i>
                <i class="fas ${queue.paused ? 'fa-circle-pause' : 'fa-hourglass-half'}"></i>
                <span class="message-queue-title-text">${escapeHtml(title)}</span>
            </button>
            <span class="message-queue-ops">
                ${queue.paused
                    ? `<button type="button" class="message-queue-op is-primary" onclick="resumeMessageQueue()">${escapeHtml(t('queue_resume'))}</button>`
                    : `<button type="button" class="message-queue-op" onclick="pauseMessageQueue()">${escapeHtml(t('queue_pause'))}</button>`}
                <button type="button" class="message-queue-op" onclick="clearMessageQueue()">${escapeHtml(t('queue_clear'))}</button>
            </span>
        </div>
        ${_queueCollapsed ? '' : `<ol class="message-queue-list">${rows}</ol>`}`;
}

// The list floats over the conversation without moving it; only the scroll
// button steps above it while it shows (inline, cleared when the list hides).
if (messageQueueEl && typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => {
        const height = messageQueueEl.offsetHeight;
        const scrollBtn = document.getElementById('scroll-to-bottom-btn');
        if (scrollBtn) scrollBtn.style.marginBottom = height ? `${height + 8}px` : '';
    }).observe(messageQueueEl);
}
