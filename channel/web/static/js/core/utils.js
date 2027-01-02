/* Small shared helpers: escaping, time formatting, scrolling.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Utilities
// =====================================================================
function formatTime(date) {
    const now = new Date();
    const sameDay = date.getFullYear() === now.getFullYear()
        && date.getMonth() === now.getMonth()
        && date.getDate() === now.getDate();
    const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    if (sameDay) return time;
    const m = String(date.getMonth() + 1).padStart(2, '0');
    const d = String(date.getDate()).padStart(2, '0');
    if (date.getFullYear() === now.getFullYear()) return `${m}-${d} ${time}`;
    return `${date.getFullYear()}-${m}-${d} ${time}`;
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.appendChild(document.createTextNode(str));
    // Quotes too: the result is also used inside attribute values.
    return div.innerHTML.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function ChannelsHandler_maskSecret(val) {
    if (!val || val.length <= 8) return val;
    return val.slice(0, 4) + '*'.repeat(val.length - 8) + val.slice(-4);
}

function formatToolArgs(args) {
    if (!args || Object.keys(args).length === 0) return '(none)';
    try {
        return escapeHtml(JSON.stringify(args, null, 2));
    } catch (_) {
        return escapeHtml(String(args));
    }
}

const SUBSTEP_ARGS_CHARS = 90;

/** Tool arguments on one line, for a step in a list of dozens. */
function summarizeToolArgs(args) {
    if (!args || typeof args !== 'object') return '';
    const parts = [];
    for (const [key, value] of Object.entries(args)) {
        const text = typeof value === 'object' ? JSON.stringify(value) : String(value);
        parts.push(`${key}=${text}`);
    }
    const joined = parts.join(', ');
    return joined.length > SUBSTEP_ARGS_CHARS
        ? joined.slice(0, SUBSTEP_ARGS_CHARS) + '…'
        : joined;
}

/**
 * Head the card of a call that handed work to a teammate with who took it.
 *
 * The answer arrives as that teammate's own bubble, so the card folds shut when
 * it finishes rather than repeating it; what it keeps is the task that was
 * handed over, which is recorded nowhere else. The spinner stays until the call
 * actually returns. Silent when the card is gone.
 */
function markHandoffCard(toolEl, item) {
    if (!toolEl) return;
    toolEl.classList.add('agent-handoff-step');
    const nameEl = toolEl.querySelector('.tool-name');
    if (nameEl) {
        const to = item.agent_name || item.agent_id || '';
        nameEl.textContent = t('handoff_to').replace('{name}', to);
    }
}

/**
 * Add or settle one step inside a sub agent's card.
 *
 * Silent when the card is gone: a sub agent cancelled on timeout keeps working
 * until its next checkpoint, and steps that arrive after its card closed
 * describe work nobody is waiting on any more.
 */
function renderSubagentStep(toolEl, item) {
    if (!toolEl || !item.step_id) return;
    const section = toolEl.querySelector('.tool-substeps-section');
    const list = toolEl.querySelector('.tool-substeps');
    if (!section || !list) return;

    let stepEl = list.querySelector(`[data-step-id="${CSS.escape(item.step_id)}"]`);
    if (!stepEl) {
        if (item.phase !== 'start') return;
        stepEl = document.createElement('div');
        stepEl.className = 'tool-substep';
        stepEl.dataset.stepId = item.step_id;
        stepEl.innerHTML = `
            <i class="fas fa-circle-notch fa-spin tool-substep-icon"></i>
            <span class="tool-substep-name">${escapeHtml(item.tool || 'tool')}</span>
            <span class="tool-substep-args">${escapeHtml(summarizeToolArgs(item.arguments))}</span>
            <span class="tool-substep-time"></span>`;
        list.appendChild(stepEl);
        section.classList.remove('hidden');
        // The first step is also the first sign of life from a sub agent that
        // runs for minutes, so it opens the card it belongs to.
        toolEl.classList.add('expanded');
        updateSubstepCount(toolEl, list.children.length);
        return;
    }

    if (item.phase !== 'end') return;
    const isError = item.status && item.status !== 'success';
    const icon = stepEl.querySelector('.tool-substep-icon');
    if (icon) {
        icon.className = isError
            ? 'fas fa-times tool-substep-icon tool-substep-failed'
            : 'fas fa-check tool-substep-icon';
    }
    const timeEl = stepEl.querySelector('.tool-substep-time');
    if (timeEl && item.execution_time) timeEl.textContent = `${item.execution_time}s`;
    if (item.error) {
        // A step that failed says so where it happened; the sub agent's report
        // covers what the successful ones found.
        const argsEl = stepEl.querySelector('.tool-substep-args');
        if (argsEl) {
            argsEl.textContent = String(item.error);
            argsEl.classList.add('tool-substep-failed');
        }
        stepEl.title = String(item.error);
    }
}

function updateSubstepCount(toolEl, count) {
    const countEl = toolEl.querySelector('.tool-substep-count');
    if (countEl) countEl.textContent = count === 1 ? '1 step' : `${count} steps`;
}

let _scrollRafId = null;

function _applyChatBottomScroll() {
    const target = Math.max(0, messagesDiv.scrollHeight - messagesDiv.clientHeight);
    // A no-op must not leave a flag that swallows the next user gesture.
    if (Math.abs(messagesDiv.scrollTop - target) > 1) {
        _programmaticScroll = true;
        _programmaticScrollTop = target;
        messagesDiv.scrollTop = target;
    }
    _lastScrollTop = messagesDiv.scrollTop;
    _updateScrollToBottomBtn();
}

function cancelQueuedChatScroll() {
    if (_scrollRafId !== null) {
        cancelAnimationFrame(_scrollRafId);
        _scrollRafId = null;
    }
}

function scrollChatToBottom(force) {
    // The welcome screen reads from the top; on a phone it is taller than the view.
    if (window.matchMedia('(max-width: 768px)').matches && document.getElementById('welcome-screen')) return;
    if (force) {
        cancelQueuedChatScroll();
        _autoScrollEnabled = true;
        // A wheel that never moved the list leaves its intent behind; read by
        // this scroll's event, it would turn following off again at once.
        _userScrollIntent = null;
        _applyChatBottomScroll();
        return;
    }

    if (!_autoScrollEnabled || _scrollRafId !== null) {
        _updateScrollToBottomBtn();
        return;
    }
    _scrollRafId = requestAnimationFrame(() => {
        _scrollRafId = null;
        // User intent may change between scheduling and painting this frame.
        if (_autoScrollEnabled) _applyChatBottomScroll();
    });
}

function _updateScrollToBottomBtn() {
    const btn = document.getElementById('scroll-to-bottom-btn');
    if (!btn) return;
    const distFromBottom = messagesDiv.scrollHeight - messagesDiv.scrollTop - messagesDiv.clientHeight;
    btn.classList.toggle('hidden', _autoScrollEnabled || distFromBottom <= _SCROLL_THRESHOLD);
}

function refreshChatScrollControls() {
    _updateScrollToBottomBtn();
    if (!_autoScrollEnabled) return;
    scrollChatToBottom();
}

if (typeof ResizeObserver !== 'undefined') {
    const composer = document.getElementById('chat-composer');
    if (composer) {
        new ResizeObserver(() => {
            const rect = composer.getBoundingClientRect();
            const chatMain = document.getElementById('chat-main');
            if (chatMain) chatMain.style.setProperty('--chat-composer-height', `${Math.ceil(rect.height)}px`);
            refreshChatScrollControls();
        }).observe(composer);
    }
}

function applyHighlighting(container) {
    const root = container || document;
    setTimeout(() => {
        const hljsLib = getHljs();
        root.querySelectorAll('pre code').forEach(block => {
            if (!block.classList.contains('hljs')) {
                hljsLib.highlightElement(block);
            }
        });
        // Add language labels and copy buttons to code blocks
        _addCodeBlockHeaders(root);
        // Add the [Code|Preview] switch to ```mermaid blocks (no download here).
        renderMermaidBlocks(root);
    }, 0);
}

