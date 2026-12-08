/* Chat session and stream state, history loading, attachments.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Chat Module
// =====================================================================
let isPolling = false;
let pollGeneration = 0;   // incremented on each restart to cancel stale poll loops
let loadingContainers = {};
let activeStreams = {};   // request_id -> EventSource
let sessionActiveRequest = {};   // agent_id + session_id -> request_id
const PENDING_VOICE_ATTACH_TTL_MS = 2 * 60 * 1000;
const PENDING_VOICE_ATTACH_MAX = 100;
const pendingVoiceAttachments = new Map(); // session_id:bot_seq -> pending audio

function runtimeSessionKey(sid, agentId = activeAgentId) {
    return `${agentId || defaultAgentId || 'default'}::${sid}`;
}

function isCurrentSessionConversationActive() {
    return !!sessionActiveRequest[runtimeSessionKey(sessionId)];
}

function updateEditButtonsState() {
    const active = isCurrentSessionConversationActive();
    document.querySelectorAll('.edit-msg-btn, .delete-msg-btn').forEach(btn => {
        btn.disabled = active;
        if (btn.classList.contains('edit-msg-btn')) {
            btn.dataset.tooltip = active
                ? t('edit_disabled_reply_active')
                : t('edit_message');
        } else {
            btn.dataset.tooltip = active
                ? t('delete_disabled_reply_active')
                : t('delete_message_title');
        }
    });
}
let streamBuffers = {};   // request_id -> { items: [event...], timestamp } for re-attach replay
const resumedRequests = new Set();  // in-flight replies picked up after a page load, at most once each
let isComposing = false;
let appConfig = { use_agent: false, title: 'CowAgent', subtitle: '', providers: {}, api_bases: {} };

let activeAgentId = localStorage.getItem('cow_active_agent') || '';
const SESSION_ID_KEY = 'cow_session_id';

function activeSessionStorageKey() {
    return activeAgentId && activeAgentId !== defaultAgentId && activeAgentId !== 'default'
        ? `${SESSION_ID_KEY}:${activeAgentId}`
        : SESSION_ID_KEY;
}

// Carry the selected Agent through existing console requests without forcing
// every feature panel to implement its own routing glue.
const _nativeFetch = window.fetch.bind(window);
window.fetch = function(input, init) {
    init = init ? { ...init } : {};
    let url = typeof input === 'string' ? input : input.url;
    if (activeAgentId && typeof url === 'string' && url.startsWith('/')) {
        if (!/[?&]agent_id=/.test(url)) {
        const joiner = url.includes('?') ? '&' : '?';
        url = `${url}${joiner}agent_id=${encodeURIComponent(activeAgentId)}`;
        }
        if (typeof input !== 'string') input = new Request(url, input);
        else input = url;

        // JSON bodies read agent_id from the payload, so inject it there too.
        // Multipart (FormData) uploads must NOT get a body copy: the query
        // string above already carries it, and web.py merges query + body,
        // collapsing the duplicate into a list (agent_id=['x','x']). That list
        // then reaches handlers expecting a plain string and raises
        // "unhashable type: 'list'", silently killing every file upload.
        if (typeof init.body === 'string') {
            const contentType = new Headers(init.headers || {}).get('Content-Type') || '';
            if (contentType.includes('application/json')) {
                try {
                    const body = JSON.parse(init.body);
                    if (body && typeof body === 'object' && !Array.isArray(body) && !body.agent_id) {
                        body.agent_id = activeAgentId;
                        init.body = JSON.stringify(body);
                    }
                } catch (_) {}
            }
        }
    }
    return _nativeFetch(input, init);
};

function generateSessionId() {
    return 'session_' + ([1e7]+-1e3+-4e3+-8e3+-1e11).replace(/[018]/g, c =>
        (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16)
    );
}

// Restore session_id from localStorage so conversation history survives page refresh.
// A new id is only generated when the user explicitly starts a new chat.
function loadOrCreateSessionId() {
    const stored = localStorage.getItem(activeSessionStorageKey());
    if (stored) return stored;
    const fresh = generateSessionId();
    localStorage.setItem(activeSessionStorageKey(), fresh);
    return fresh;
}

let sessionId = loadOrCreateSessionId();

// ---- Conversation history state ----
let historyPage = 0;       // last page fetched (0 = nothing fetched yet)
let historyHasMore = false;
let historyLoading = false;


const chatInput = document.getElementById('chat-input');
const sendBtn = document.getElementById('send-btn');
const steerBtn = document.getElementById('steer-btn');
const messagesDiv = document.getElementById('chat-messages');
const fileInput = document.getElementById('file-input');
const folderInput = document.getElementById('folder-input');
const attachBtn = document.getElementById('attach-btn');
const attachMenu = document.getElementById('attach-menu');
const attachFolderOption = document.getElementById('attach-folder-option');
const supportsDirectoryUpload = !!folderInput && 'webkitdirectory' in folderInput;

if (!supportsDirectoryUpload && attachFolderOption) {
    attachFolderOption.classList.add('hidden');
}

// Composer textarea sizing. The empty box is deliberately tall (a few lines of
// room, like other coding agents) and grows with the text up to a cap, after
// which it scrolls.
const COMPOSER_MIN_H = 52;
const COMPOSER_MAX_H = 220;

function autoResizeComposer() {
    // A hidden composer has no width, so its scrollHeight would be meaningless.
    if (chatInput.clientWidth === 0) return;
    chatInput.style.height = COMPOSER_MIN_H + 'px';
    const scrollH = chatInput.scrollHeight;
    chatInput.style.height = Math.max(COMPOSER_MIN_H, Math.min(scrollH, COMPOSER_MAX_H)) + 'px';
    chatInput.style.overflowY = scrollH > COMPOSER_MAX_H ? 'auto' : 'hidden';
}

/** Shrink the composer back to its resting height after the text is consumed. */
function resetComposerHeight() {
    chatInput.style.height = COMPOSER_MIN_H + 'px';
    chatInput.style.overflowY = 'hidden';
}

// Line wrapping depends on the width, which changes when side panels open or
// close or the chat view becomes visible again.
(function watchComposerWidth() {
    if (typeof ResizeObserver === 'undefined') return;
    let width = chatInput.clientWidth;
    new ResizeObserver(() => {
        if (chatInput.clientWidth === width) return;
        width = chatInput.clientWidth;
        if (chatInput.value) autoResizeComposer(); else resetComposerHeight();
    }).observe(chatInput);
})();

// ---------------- Mic button: in-page voice input via the configured ASR provider ----------------
(function setupMicButton() {
    const micBtn = document.getElementById('mic-btn');
    if (!micBtn) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia ||
        typeof window.MediaRecorder === 'undefined') {
        micBtn.style.display = 'none';
        return;
    }

    let mediaRecorder = null;
    let stream = null;
    let chunks = [];
    let recording = false;

    // Use the custom CSS tooltip (data-tooltip) instead of the native title:
    // native title has a ~1.5s hover delay and is not i18n-aware.
    const setTip = (text) => {
        micBtn.setAttribute('data-tooltip', text);
        micBtn.removeAttribute('title');
    };

    const setIdle = () => {
        recording = false;
        micBtn.classList.remove('text-red-500', 'animate-pulse');
        micBtn.classList.add('text-slate-400');
        micBtn.querySelector('i').className = 'fas fa-microphone text-sm';
        setTip(t('mic_idle_title'));
    };
    const setRecording = () => {
        recording = true;
        micBtn.classList.remove('text-slate-400');
        micBtn.classList.add('text-red-500', 'animate-pulse');
        micBtn.querySelector('i').className = 'fas fa-stop text-sm';
        setTip(t('mic_recording_title'));
    };
    const setBusy = () => {
        micBtn.classList.remove('text-red-500', 'animate-pulse', 'text-slate-400');
        micBtn.classList.add('text-primary-500');
        micBtn.querySelector('i').className = 'fas fa-spinner fa-spin text-sm';
        setTip(t('mic_busy_title'));
    };

    const pickMimeType = () => {
        const candidates = [
            'audio/webm;codecs=opus',
            'audio/webm',
            'audio/ogg;codecs=opus',
            'audio/mp4',
        ];
        for (const m of candidates) {
            if (window.MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) {
                return m;
            }
        }
        return '';
    };

    const stopStream = () => {
        if (stream) {
            stream.getTracks().forEach(t => t.stop());
            stream = null;
        }
    };

    let _micTipTimer = null;
    const flashError = (msg) => {
        console.warn('[mic]', msg);
        // Pop a small bubble above the mic so the user actually notices it.
        // The mic lives inside a relatively-positioned wrapper around the
        // textarea (see chat.html), so we hang the tip off that wrapper.
        const wrapper = micBtn.parentElement;
        if (!wrapper) return;
        let tip = wrapper.querySelector('.mic-tip');
        if (!tip) {
            tip = document.createElement('div');
            tip.className = 'mic-tip absolute right-1 bottom-full mb-2 px-2 py-1 rounded-md '
                + 'text-xs text-white bg-slate-800/90 dark:bg-slate-700/90 shadow-md '
                + 'pointer-events-none whitespace-nowrap z-10';
            wrapper.appendChild(tip);
        }
        tip.textContent = msg;
        tip.style.opacity = '1';
        if (_micTipTimer) clearTimeout(_micTipTimer);
        _micTipTimer = setTimeout(() => {
            tip.style.opacity = '0';
            tip.style.transition = 'opacity 200ms';
            setTimeout(() => tip.remove(), 250);
        }, 2000);
    };

    const upload = async (blob, ext) => {
        setBusy();
        const fd = new FormData();
        fd.append('file', blob, `recording.${ext}`);
        try {
            const resp = await fetch('/api/voice/asr', { method: 'POST', body: fd });
            const data = await resp.json();
            if (data.status === 'success' && data.text) {
                // Voice-message UX: drop the recording into the conversation
                // as a playable bubble with the caption underneath, then
                // dispatch the recognised text through the regular send path.
                sendVoiceMessage(data.text, data.audio_url);
            } else {
                flashError(data.message || t('mic_error'));
            }
        } catch (e) {
            flashError(t('mic_error') + ': ' + e.message);
        } finally {
            setIdle();
        }
    };

    const start = async () => {
        try {
            stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (e) {
            flashError(t('mic_permission_denied'));
            return;
        }
        chunks = [];
        const mimeType = pickMimeType();
        try {
            mediaRecorder = mimeType
                ? new MediaRecorder(stream, { mimeType })
                : new MediaRecorder(stream);
        } catch (e) {
            stopStream();
            flashError(t('mic_error') + ': ' + e.message);
            return;
        }
        mediaRecorder.ondataavailable = (ev) => {
            if (ev.data && ev.data.size > 0) chunks.push(ev.data);
        };
        mediaRecorder.onstop = () => {
            stopStream();
            const blob = new Blob(chunks, { type: mediaRecorder.mimeType || 'audio/webm' });
            // Map mime -> extension so the server picks the right file suffix.
            const mt = (mediaRecorder.mimeType || 'audio/webm').split(';')[0];
            const extMap = {
                'audio/webm': 'webm', 'audio/ogg': 'ogg',
                'audio/mp4': 'm4a',   'audio/mpeg': 'mp3',
            };
            const ext = extMap[mt] || 'webm';
            // 256 bytes ~ container header only, no actual audio. Anything
            // below that we treat as "tapped by mistake".
            if (blob.size < 256) {
                setIdle();
                flashError(t('mic_too_short'));
                return;
            }
            upload(blob, ext);
        };
        // timeslice=250ms: force the recorder to flush a chunk every 250ms.
        // Without it some browsers wait for stop() before producing any data,
        // which loses the audio on very short taps.
        mediaRecorder.start(250);
        recordStartedAt = Date.now();
        setRecording();
    };

    let recordStartedAt = 0;

    const stopWithMinDuration = () => {
        const elapsed = Date.now() - recordStartedAt;
        const minMs = 350;
        if (elapsed < minMs) {
            // Give the recorder a moment to capture at least one chunk
            // before we tell it to stop.
            setTimeout(() => stop(), minMs - elapsed);
        } else {
            stop();
        }
    };

    const stop = () => {
        if (mediaRecorder && mediaRecorder.state !== 'inactive') {
            mediaRecorder.stop();
        }
    };

    micBtn.addEventListener('click', () => {
        if (recording) {
            stopWithMinDuration();
        } else {
            start();
        }
    });

    setIdle();
})();

// ---------------- Optimize button: prompt optimization via AI ----------------
(function setupOptimizeButton() {
    const optBtn = document.getElementById('optimize-btn');
    if (!optBtn) return;

    let busy = false;

    // Use the custom CSS tooltip (data-tooltip) instead of the native title:
    // native title has a ~1.5s hover delay and is not i18n-aware.
    const setTip = (text) => {
        optBtn.setAttribute('data-tooltip', text);
        optBtn.removeAttribute('title');
    };

    const setIdle = () => {
        busy = false;
        optBtn.classList.remove('text-primary-500', 'animate-spin');
        optBtn.classList.add('text-slate-400');
        optBtn.querySelector('i').className = 'fas fa-magic text-[13px]';
        setTip(t('optimize_idle_title'));
        optBtn.style.pointerEvents = '';
    };
    const setBusy = () => {
        busy = true;
        optBtn.classList.remove('text-slate-400');
        optBtn.classList.add('text-primary-500');
        optBtn.querySelector('i').className = 'fas fa-spinner fa-spin text-[13px]';
        setTip(t('optimize_busy_title'));
        optBtn.style.pointerEvents = 'none';
    };

    // Shared flashError from mic setup — reuse its style by injecting into the same wrapper
    const flashError = (msg) => {
        console.warn('[optimize]', msg);
        const wrapper = optBtn.parentElement;
        if (!wrapper) return;
        let tip = wrapper.querySelector('.opt-tip');
        if (!tip) {
            tip = document.createElement('div');
            tip.className = 'opt-tip absolute right-9 bottom-full mb-2 px-2 py-1 rounded-md '
                + 'text-xs text-white bg-slate-800/90 dark:bg-slate-700/90 shadow-md '
                + 'pointer-events-none whitespace-nowrap z-10';
            wrapper.appendChild(tip);
        }
        tip.textContent = msg;
        tip.style.opacity = '1';
        tip.style.transition = '';
        clearTimeout(tip._timer);
        tip._timer = setTimeout(() => {
            tip.style.transition = 'opacity 200ms';
            tip.style.opacity = '0';
        }, 2500);
    };

    optBtn.addEventListener('click', async () => {
        if (busy) return;
        const raw = chatInput.value.trim();
        if (!raw) {
            flashError(t('optimize_empty'));
            return;
        }
        setBusy();
        try {
            // Gather optional context: last few message groups visible in the chat.
            // User and bot messages are distinguished by their group class.
            const contextMessages = [];
            const groups = messagesDiv.querySelectorAll('.user-message-group, .bot-message-group');
            const recentGroups = Array.from(groups).slice(-6);
            for (const g of recentGroups) {
                const role = g.classList.contains('user-message-group') ? 'user' : 'assistant';
                // Only read the main message content, not action buttons or timestamps.
                const contentEl = g.querySelector('.msg-content');
                const text = ((contentEl || g).textContent || '').trim().slice(0, 200);
                if (text) {
                    contextMessages.push({ role: role, content: text });
                }
            }

            const resp = await fetch('/api/prompt/optimize', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ input: raw, context_messages: contextMessages }),
            });
            const data = await resp.json();
            if (data.status === 'success' && data.optimized) {
                chatInput.value = data.optimized;
                chatInput.dispatchEvent(new Event('input', { bubbles: true }));
                chatInput.focus();
                // Place cursor at end
                chatInput.setSelectionRange(chatInput.value.length, chatInput.value.length);
            } else {
                flashError(data.message || t('optimize_error'));
            }
        } catch (e) {
            flashError(t('optimize_error') + ': ' + e.message);
        } finally {
            setIdle();
        }
    });

    setIdle();
})();


// Smart auto-scroll: pause as soon as the user scrolls up, resume only when
// they return near the bottom. We must distinguish a real user gesture from
// the programmatic scroll that scrollChatToBottom() performs on every stream
// tick — otherwise a tiny upward scroll (still within the bottom threshold)
// leaves auto-scroll on and the next tick yanks the view back down, which
// feels like the list "fighting" the user and snapping to the bottom.
let _autoScrollEnabled = true;
const _SCROLL_THRESHOLD = 80; // px from bottom to re-enable auto-scroll
let _programmaticScroll = false;
let _programmaticScrollTop = null;
let _lastScrollTop = 0;
let _userScrollIntent = null;
let _touchScrollStartY = null;
const _HISTORY_PREFETCH_PX = 200;

// Only user gestures trigger it, so the first-load bottom pins and message
// navigator jumps never pull in pages on their own. Wheel and touch also call
// it directly because a first page shorter than the viewport cannot scroll.
function _maybeLoadEarlierHistory() {
    if (!historyHasMore || historyLoading || !historyPage) return;
    if (messagesDiv.scrollTop > _HISTORY_PREFETCH_PX) return;
    if (typeof loadHistory === 'function') loadHistory(historyPage + 1);
}

messagesDiv.addEventListener('wheel', event => {
    if (event.deltaY < 0) {
        _userScrollIntent = 'up';
        _maybeLoadEarlierHistory();
    } else if (event.deltaY > 0) _userScrollIntent = 'down';
}, { passive: true });
messagesDiv.addEventListener('touchstart', event => {
    _touchScrollStartY = event.touches[0]?.clientY ?? null;
}, { passive: true });
messagesDiv.addEventListener('touchmove', event => {
    const currentY = event.touches[0]?.clientY;
    if (_touchScrollStartY === null || currentY === undefined) return;
    const delta = currentY - _touchScrollStartY;
    if (delta > 2) {
        _userScrollIntent = 'up';
        // Pause before the next stream frame can enqueue another bottom snap.
        _autoScrollEnabled = false;
        if (typeof cancelHistoryBottomPins === 'function') cancelHistoryBottomPins();
        if (typeof cancelQueuedChatScroll === 'function') cancelQueuedChatScroll();
        _maybeLoadEarlierHistory();
    } else if (delta < -2) {
        _userScrollIntent = 'down';
    }
}, { passive: true });
const clearTouchScroll = () => { _touchScrollStartY = null; };
messagesDiv.addEventListener('touchend', clearTouchScroll, { passive: true });
messagesDiv.addEventListener('touchcancel', clearTouchScroll, { passive: true });
messagesDiv.addEventListener('keydown', event => {
    if (event.target.closest('input, textarea, select, [contenteditable="true"]')) return;
    if (['ArrowUp', 'PageUp', 'Home'].includes(event.key) || (event.key === ' ' && event.shiftKey)) _userScrollIntent = 'up';
    else if (['ArrowDown', 'PageDown', 'End'].includes(event.key) || (event.key === ' ' && !event.shiftKey)) _userScrollIntent = 'down';
});
messagesDiv.addEventListener('pointerdown', event => {
    const rect = messagesDiv.getBoundingClientRect();
    if (event.target === messagesDiv && event.clientX >= rect.right - 16) _userScrollIntent = 'scrollbar';
}, { passive: true });

messagesDiv.addEventListener('scroll', () => {
    const scrollTop = messagesDiv.scrollTop;
    const distFromBottom = messagesDiv.scrollHeight - scrollTop - messagesDiv.clientHeight;
    if (_userScrollIntent !== null) {
        const intent = _userScrollIntent === 'scrollbar'
            ? (scrollTop < _lastScrollTop - 1 ? 'up' : scrollTop > _lastScrollTop + 1 ? 'down' : null)
            : _userScrollIntent;
        if (intent === 'up') {
            _autoScrollEnabled = false;
            if (typeof cancelHistoryBottomPins === 'function') cancelHistoryBottomPins();
            _maybeLoadEarlierHistory();
        } else if (intent === 'down' && distFromBottom <= _SCROLL_THRESHOLD) {
            _autoScrollEnabled = true;
        }
        _programmaticScroll = false;
        _programmaticScrollTop = null;
    }
    _userScrollIntent = null;
    _programmaticScroll = false;
    _programmaticScrollTop = null;
    _lastScrollTop = scrollTop;
    _updateScrollToBottomBtn();
});

// Composer resizing changes the viewport, not the user's intent.
// Observe the viewport rather than each message so long conversations stay cheap.
if (typeof ResizeObserver !== 'undefined') {
    let previousWidth = messagesDiv.clientWidth;
    let previousHeight = messagesDiv.clientHeight;
    const chatViewportObserver = new ResizeObserver(() => {
        const width = messagesDiv.clientWidth;
        const height = messagesDiv.clientHeight;
        if (width === previousWidth && height === previousHeight) return;
        previousWidth = width;
        previousHeight = height;
        refreshChatScrollControls();
    });
    chatViewportObserver.observe(messagesDiv);
}

// Intercept internal navigation links in chat messages
messagesDiv.addEventListener('click', (e) => {
    // Code block copy button
    const codeCopyBtn = e.target.closest('.code-copy-btn');
    if (codeCopyBtn) {
        e.preventDefault();
        const wrapper = codeCopyBtn.closest('.code-block-wrapper');
        const codeEl = wrapper && wrapper.querySelector('pre code');
        if (codeEl) {
            const codeText = codeEl.textContent;
            copyToClipboard(codeText).then(() => {
                const icon = codeCopyBtn.querySelector('i');
                if (icon) { icon.className = 'fas fa-check'; setTimeout(() => { icon.className = 'fas fa-copy'; }, 1500); }
            });
        }
        return;
    }

    const copyBtn = e.target.closest('.copy-msg-btn');
    if (copyBtn) {
        e.preventDefault();
        const msgRoot = copyBtn.closest('.flex.gap-3');
        const answerEl = msgRoot && msgRoot.querySelector('.answer-content');
        const rawMd = answerEl && answerEl.dataset.rawMd;
        if (rawMd) {
            copyToClipboard(rawMd).then(() => {
                const icon = copyBtn.querySelector('i');
                if (icon) { icon.className = 'fas fa-check'; setTimeout(() => { icon.className = 'fas fa-copy'; }, 1500); }
            });
        }
        return;
    }

    // Edit user message
    const editBtn = e.target.closest('.edit-msg-btn');
    if (editBtn) {
        e.preventDefault();
        if (isCurrentSessionConversationActive()) return;
        const msgRoot = editBtn.closest('.user-message-group');
        if (msgRoot) editUserMessage(msgRoot);
        return;
    }

    // Regenerate bot response
    const regenerateBtn = e.target.closest('.regenerate-msg-btn');
    if (regenerateBtn) {
        e.preventDefault();
        const botMsgRoot = regenerateBtn.closest('.flex.gap-3');
        if (botMsgRoot) regenerateResponse(botMsgRoot);
        return;
    }

    // Delete message (user bubble only; bot bubbles intentionally lack a
    // delete button — removing only the bot reply would leave an orphan
    // user message that breaks LLM context alternation).
    const deleteBtn = e.target.closest('.delete-msg-btn');
    if (deleteBtn) {
        e.preventDefault();
        if (isCurrentSessionConversationActive()) return;
        const userMsgEl = deleteBtn.closest('.user-message-group');
        if (!userMsgEl) return;

        showConfirmModal(t('delete_message_title'), t('delete_message_confirm'), async () => {
            // Find the next bot reply for this turn (skip non-message nodes).
            let botReplyEl = null;
            let sibling = userMsgEl.nextElementSibling;
            while (sibling) {
                if (sibling.classList && sibling.classList.contains('bot-message-group')) {
                    botReplyEl = sibling;
                    break;
                }
                sibling = sibling.nextElementSibling;
            }
            const userSeq = userMsgEl.dataset.seq;
            if (userSeq && !await deletePersistedMessage(userSeq)) return;

            userMsgEl.remove();
            if (botReplyEl) botReplyEl.remove();
            // Drop the removed question from the navigation rail.
            if (userSeq && typeof refreshTimeline === 'function') refreshTimeline();
        });
        return;
    }

    const a = e.target.closest('a');
    if (!a) return;
    const href = a.getAttribute('href') || '';
    // Links the Agent writes into its answers. /memory/dreams is a real route
    // now, so letting the click through would work too -- it is still handled
    // here so it stays a view switch rather than a page load. navigateTo puts
    // the view and its tab up in one synchronous step, which is what the
    // timeouts these calls used to be wrapped in were waiting for.
    if (href === '/memory/dreams') {
        e.preventDefault();
        navigateTo('memory', 'dreams');
    } else if (href === '/memory/MEMORY.md') {
        // Not a route: which file the viewer holds is deliberately not in the
        // URL, so this opens the file on top of the files tab.
        e.preventDefault();
        navigateTo('memory', 'files');
        openMemoryFile('MEMORY.md', 'memory');
    }
});
const attachmentPreview = document.getElementById('attachment-preview');

// Pending attachments: [{file_path, file_name, file_type, preview_url}]
// Items with _uploading=true are still in flight.
let pendingAttachments = [];
let uploadingCount = 0;

// Input history (like terminal arrow-key recall)
const inputHistory = [];
let historyIdx = -1;
let historySavedDraft = '';

// While an SSE stream is in flight, the send button stops the reply when the
// composer is empty and queues the message when it has content. Only one
// in-flight request is supported at a time.
let activeRequestId = null;
let sendBtnMode = 'send'; // 'send' | 'cancel'
let cancelRequested = false;

function _composerHasContent() {
    const hasQuote = typeof getComposerQuote === 'function' && !!getComposerQuote();
    return !!(chatInput && chatInput.value.trim()) || hasQuote || pendingAttachments.length > 0;
}

function _setSendBtnIcon(icon) {
    if (sendBtn.dataset.icon === icon) return;
    sendBtn.dataset.icon = icon;
    sendBtn.innerHTML = `<i class="fas ${icon} text-sm"></i>`;
}

function renderRunningSendBtn() {
    if (sendBtnMode !== 'cancel') return;
    const queueing = _composerHasContent();
    sendBtn.classList.toggle('send-btn-cancel', !queueing);
    if (queueing) {
        sendBtn.disabled = uploadingCount > 0;
        _setBtnTooltip(sendBtn, t('queue_add'));
        _setSendBtnIcon('fa-paper-plane');
    } else {
        sendBtn.disabled = cancelRequested;
        _setBtnTooltip(sendBtn, t(cancelRequested ? 'tip_cancelled' : 'tip_cancel'));
        _setSendBtnIcon('fa-stop');
    }
}

function setSendBtnCancelMode(requestId) {
    activeRequestId = requestId;
    sendBtnMode = 'cancel';
    cancelRequested = false;
    updateSteerBtnState();
}

function resetSendBtnSendMode() {
    activeRequestId = null;
    sendBtnMode = 'send';
    cancelRequested = false;
    sendBtn.classList.remove('send-btn-cancel');
    _setBtnTooltip(sendBtn, '');
    _setSendBtnIcon('fa-paper-plane');
    steerBtn.classList.add('hidden');
    steerBtn.classList.remove('flex');
    steerBtn.disabled = true;
    updateSendBtnState();
    // A turn just finished — refresh the mini pie (and the card if it's open)
    // so the context indicator tracks the latest usage in real time.
    if (typeof _ctxRefresh === 'function') { try { _ctxRefresh({}); } catch (_) {} }
}

function updateSteerBtnState() {
    // Show the steer button only while a task is running AND the user has typed
    // something to steer with — a blank composer keeps it hidden so the toolbar
    // stays clean until there's actually guidance to send.
    const running = sendBtnMode === 'cancel' && !!activeRequestId;
    const hasQuote = typeof getComposerQuote === 'function' && !!getComposerQuote();
    const hasText = !!(chatInput && chatInput.value.trim()) || hasQuote;
    const active = running && hasText;
    steerBtn.classList.toggle('hidden', !active);
    steerBtn.classList.toggle('flex', active);
    steerBtn.disabled = !active || uploadingCount > 0;
    renderRunningSendBtn();
}

function steerActiveTask() {
    const rawInstruction = chatInput.value.trim();
    const quoteText = typeof getComposerQuote === 'function' ? getComposerQuote() : '';
    const instruction = quoteText && typeof formatQuotedMessage === 'function'
        ? formatQuotedMessage(quoteText, rawInstruction)
        : rawInstruction;
    if (!instruction || sendBtnMode !== 'cancel' || !activeRequestId) return;

    if (rawInstruction) {
        inputHistory.push(rawInstruction);
        historyIdx = -1;
        historySavedDraft = '';
    }
    // A blockquote must start its line, so the steer arrow goes before the follow-up text.
    addUserMessage(quoteText
        ? formatQuotedMessage(quoteText, rawInstruction ? `↪ ${rawInstruction}` : '')
        : `↪ ${instruction}`, new Date());

    chatInput.value = '';
    resetComposerHeight();
    if (typeof clearComposerQuote === 'function') clearComposerQuote();
    saveComposerDraft();
    updateSteerBtnState();

    fetch('/message', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            session_id: sessionId,
            message: instruction,
            steer: true,
            stream: false,
            lang: currentLang,
        }),
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'success' && data.inline_reply) {
            addBotMessage(data.inline_reply, new Date());
        } else {
            addBotMessage(t('error_send'), new Date());
        }
    })
    .catch(err => {
        console.warn('[steer] request failed', err);
        addBotMessage(t('error_send'), new Date());
    })
    .finally(updateSteerBtnState);
}

steerBtn.addEventListener('click', steerActiveTask);

function requestCancel() {
    const reqId = activeRequestId;
    if (!reqId) return;
    fetch('/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: reqId, session_id: sessionId, lang: currentLang }),
    }).catch(err => {
        console.warn('[cancel] request failed', err);
    });
    // Optimistic UI lock so the click visibly registers before the SSE
    // "cancelled" event arrives.
    cancelRequested = true;
    renderRunningSendBtn();
}

// Button click on an empty composer is the only path to Cancel. Pressing Enter
// still calls sendMessage() so users can submit "/cancel" as a regular slash
// command; with content, the click queues it the same way.
sendBtn.addEventListener('click', () => {
    if (sendBtnMode === 'cancel' && !_composerHasContent()) {
        requestCancel();
    } else {
        sendMessage();
    }
});

function updateSendBtnState() {
    if (sendBtnMode === 'cancel') {
        // Self-heal a stuck Cancel button: if there's no live stream backing
        // the current request, the cancel state leaked (e.g. a stream ended
        // without resetting). Recover to Send so the input isn't blocked.
        if (!activeRequestId || !activeStreams[activeRequestId]) {
            resetSendBtnSendMode();
        } else {
            // Don't downgrade a genuinely active Cancel button on input edits.
            updateSteerBtnState();
            return;
        }
    }
    const hasQuote = typeof getComposerQuote === 'function' && !!getComposerQuote();
    sendBtn.disabled = uploadingCount > 0 || (!chatInput.value.trim() && !hasQuote && pendingAttachments.length === 0);
    updateSteerBtnState();
}

function renderAttachmentPreview() {
    if (pendingAttachments.length === 0) {
        attachmentPreview.classList.add('hidden');
        attachmentPreview.innerHTML = '';
        updateSendBtnState();
        return;
    }
    attachmentPreview.classList.remove('hidden');
    attachmentPreview.innerHTML = pendingAttachments.map((att, idx) => {
        if (att._uploading) {
            const suffix = att.file_type === 'directory' && att.file_count
                ? ` (${att.file_count})`
                : '';
            return `<div class="att-chip att-uploading" data-idx="${idx}">
                <i class="fas fa-spinner fa-spin"></i>
                <span class="att-name">${escapeHtml(att.file_name)}${suffix}</span>
            </div>`;
        }
        if (att.file_type === 'image') {
            return `<div class="att-thumb" data-idx="${idx}">
                <img src="${att.preview_url}" alt="${escapeHtml(att.file_name)}">
                <button class="att-remove" onclick="removeAttachment(${idx})"><i class="fas fa-xmark"></i></button>
            </div>`;
        }
        const icon = att.file_type === 'video'
            ? 'fa-film'
            : (att.file_type === 'directory' ? 'fa-folder-tree'
            : (att.is_dir ? 'fa-folder' : 'fa-file-alt'));
        const suffix = att.file_type === 'directory' && att.file_count
            ? ` (${att.file_count})`
            : '';
        return `<div class="att-chip" data-idx="${idx}">
            <i class="fas ${icon}"></i>
            <span class="att-name">${escapeHtml(att.file_name)}${suffix}</span>
            <button class="att-remove" onclick="removeAttachment(${idx})"><i class="fas fa-xmark"></i></button>
        </div>`;
    }).join('');
    updateSendBtnState();
}

function removeAttachment(idx) {
    if (pendingAttachments[idx]?._uploading) return;
    pendingAttachments.splice(idx, 1);
    renderAttachmentPreview();
}

function isAttachMenuVisible() {
    return attachMenu && !attachMenu.classList.contains('hidden');
}

function hideAttachMenu() {
    if (attachMenu) attachMenu.classList.add('hidden');
}

function toggleAttachMenu(event) {
    if (!attachMenu) return;
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }
    attachMenu.classList.toggle('hidden');
}

function triggerFileUpload() {
    hideAttachMenu();
    fileInput?.click();
}

function triggerFolderUpload() {
    if (!supportsDirectoryUpload) return;
    hideAttachMenu();
    folderInput?.click();
}

async function handleFileSelect(files) {
    if (!files || files.length === 0) return;
    const tasks = [];
    for (const file of files) {
        const placeholder = { file_name: file.name, file_type: 'file', _uploading: true };
        const draftKey = runtimeSessionKey(sessionId);
        pendingAttachments.push(placeholder);
        uploadingCount++;
        renderAttachmentPreview();

        tasks.push((async () => {
            const formData = new FormData();
            formData.append('file', file);
            formData.append('session_id', sessionId);
            try {
                const resp = await fetch('/upload', { method: 'POST', body: formData });
                const data = await resp.json();
                if (data.status === 'success') {
                    placeholder.file_path = data.file_path;
                    placeholder.file_name = data.file_name;
                    placeholder.file_type = data.file_type;
                    placeholder.preview_url = data.preview_url;
                    delete placeholder._uploading;
                    fileFinishedUpload(draftKey, placeholder);
                } else {
                    const i = pendingAttachments.indexOf(placeholder);
                    if (i !== -1) pendingAttachments.splice(i, 1);
                }
            } catch (e) {
                console.error('Upload failed:', e);
                const i = pendingAttachments.indexOf(placeholder);
                if (i !== -1) pendingAttachments.splice(i, 1);
            }
            uploadingCount--;
            renderAttachmentPreview();
        })());
    }
    await Promise.all(tasks);
}

function _makeUploadId() {
    return `dir_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
}

function _groupDirectoryFiles(files) {
    const groups = new Map();
    for (const file of Array.from(files || [])) {
        const relPath = file.webkitRelativePath || file.name;
        const parts = relPath.split('/').filter(Boolean);
        const rootName = parts[0] || file.name;
        if (!groups.has(rootName)) groups.set(rootName, []);
        groups.get(rootName).push({ file, relPath });
    }
    return groups;
}

async function handleFolderSelect(files) {
    if (!files || files.length === 0) return;
    const groups = _groupDirectoryFiles(files);
    const groupTasks = [];

    for (const [rootName, entries] of groups.entries()) {
        const placeholder = {
            file_name: rootName,
            file_type: 'directory',
            file_count: entries.length,
            _uploading: true,
        };
        const draftKey = runtimeSessionKey(sessionId);
        pendingAttachments.push(placeholder);
        uploadingCount++;
        renderAttachmentPreview();

        const uploadId = _makeUploadId();
        groupTasks.push((async () => {
            try {
                const formData = new FormData();
                formData.append('session_id', sessionId);
                formData.append('upload_id', uploadId);
                for (const { file, relPath } of entries) {
                    formData.append('files', file);
                    formData.append('relative_paths', relPath);
                }

                const resp = await fetch('/upload', { method: 'POST', body: formData });
                const data = await resp.json();
                if (data.status !== 'success') {
                    throw new Error(data.message || 'Upload failed');
                }
                if (!data.root_path) {
                    throw new Error('Directory root path missing');
                }
                placeholder.file_path = data.root_path;
                placeholder.file_name = data.root_name || rootName;
                delete placeholder._uploading;
                fileFinishedUpload(draftKey, placeholder);
            } catch (e) {
                console.error('Directory upload failed:', e);
                const i = pendingAttachments.indexOf(placeholder);
                if (i !== -1) pendingAttachments.splice(i, 1);
            } finally {
                uploadingCount--;
            }
            renderAttachmentPreview();
        })());
    }

    await Promise.all(groupTasks);
}

fileInput.addEventListener('change', function() {
    handleFileSelect(this.files);
    this.value = '';
});

folderInput.addEventListener('change', function() {
    handleFolderSelect(this.files);
    this.value = '';
});

document.addEventListener('click', (e) => {
    if (!isAttachMenuVisible()) return;
    if (attachMenu.contains(e.target) || attachBtn.contains(e.target)) return;
    hideAttachMenu();
});

