/* Selection-to-quote follow-up for chat messages.
   Split out of console.js. Classic script sharing the global scope; see
   channel/web/README.md before changing the load order. */

const QUOTE_MAX_LENGTH = 2000;
const QUOTE_PREVIEW_MAX_CHARS = 240;

let pendingQuote = '';
let _quotePopoverEl = null;
let _quoteCandidateText = '';

/** Normalize selected text for quoting, collapsing excess blank lines and capping length. */
function normalizeQuotedText(rawText) {
    if (typeof rawText !== 'string') return '';
    const normalized = rawText
        .replace(/\r\n?/g, '\n')
        .replace(/[ \t]+\n/g, '\n')
        .replace(/\n{3,}/g, '\n\n')
        .trim();
    if (!normalized) return '';
    if (normalized.length > QUOTE_MAX_LENGTH) {
        return normalized.slice(0, QUOTE_MAX_LENGTH).trimEnd() + '…';
    }
    return normalized;
}

/** Format a quoted excerpt and optional follow-up question as a Markdown blockquote message. */
function formatQuotedMessage(quoteText, userText) {
    const cleanQuote = normalizeQuotedText(quoteText);
    const cleanUser = typeof userText === 'string' ? userText.trim() : '';
    if (!cleanQuote) return cleanUser;
    const blockquote = cleanQuote
        .split('\n')
        .map(line => (line.trim() ? `> ${line}` : '>'))
        .join('\n');
    return cleanUser ? `${blockquote}\n\n${cleanUser}` : blockquote;
}

/** Return the active pending quote text, or empty string when none is set. */
function getComposerQuote() {
    return pendingQuote;
}

/** Render or hide the composer quote preview bar above the text input. */
function renderQuotePreview() {
    const previewEl = document.getElementById('quote-preview');
    if (!previewEl) return;

    if (!pendingQuote) {
        previewEl.classList.add('hidden');
        previewEl.innerHTML = '';
        if (typeof updateSendBtnState === 'function') updateSendBtnState();
        return;
    }

    const singleLine = pendingQuote.replace(/\s+/g, ' ').trim();
    const display = singleLine.length > QUOTE_PREVIEW_MAX_CHARS
        ? singleLine.slice(0, QUOTE_PREVIEW_MAX_CHARS).trimEnd() + '…'
        : singleLine;
    const clearLabel = typeof t === 'function' ? t('quote_clear') : 'Remove quote';
    const esc = typeof escapeHtml === 'function'
        ? escapeHtml
        : (s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])));

    previewEl.classList.remove('hidden');
    previewEl.innerHTML = `
        <div class="quote-preview-inner">
            <i class="fas fa-quote-left quote-preview-icon" aria-hidden="true"></i>
            <span class="quote-preview-text" title="${esc(pendingQuote)}">${esc(display)}</span>
            <button type="button" class="quote-preview-clear" aria-label="${esc(clearLabel)}" title="${esc(clearLabel)}" onclick="clearComposerQuote()">
                <i class="fas fa-xmark" aria-hidden="true"></i>
            </button>
        </div>
    `;
    if (typeof updateSendBtnState === 'function') updateSendBtnState();
}

/** Set the composer quote preview and focus the chat input for follow-up typing. */
function setComposerQuote(rawText, options) {
    const normalized = normalizeQuotedText(rawText);
    if (!normalized) return false;
    pendingQuote = normalized;
    hideQuotePopover();
    renderQuotePreview();

    const shouldFocus = !options || options.focus !== false;
    if (shouldFocus && typeof chatInput !== 'undefined' && chatInput && typeof chatInput.focus === 'function') {
        chatInput.focus({ preventScroll: true });
    }
    return true;
}

/** Clear the pending quote from the composer bar. */
function clearComposerQuote() {
    if (!pendingQuote) return;
    pendingQuote = '';
    renderQuotePreview();
}

/** Return the closest element node for a Selection anchor/focus node. */
function _selectionNodeToElement(node) {
    if (!node) return null;
    if (node.nodeType === 1) return node;
    return node.parentElement || null;
}

/** Extract valid selected text and bounding rect when the selection stays inside a message bubble. */
function extractMessageSelection(selection, container) {
    if (!selection || selection.isCollapsed || selection.rangeCount === 0 || !container) {
        return null;
    }

    const text = normalizeQuotedText(selection.toString());
    if (!text) return null;

    const range = selection.getRangeAt(0);
    const startEl = _selectionNodeToElement(range.startContainer);
    const endEl = _selectionNodeToElement(range.endContainer);
    if (!startEl || !endEl) return null;

    const startMsg = startEl.closest('.msg-content');
    const endMsg = endEl.closest('.msg-content');
    if (!startMsg || !endMsg) return null;
    if (!container.contains(startMsg) || !container.contains(endMsg)) return null;

    // Ignore selections inside interactive controls or welcome screen.
    if (startEl.closest('#welcome-screen, button, input, textarea, select')
        || endEl.closest('#welcome-screen, button, input, textarea, select')) {
        return null;
    }

    const rect = typeof range.getBoundingClientRect === 'function'
        ? range.getBoundingClientRect()
        : null;
    if (!rect || (rect.width === 0 && rect.height === 0)) return null;

    return { text, rect };
}

/** Lazily create and return the floating quote popover button element. */
function _ensureQuotePopover() {
    if (_quotePopoverEl) return _quotePopoverEl;
    if (typeof document === 'undefined' || !document.body) return null;

    const existing = document.getElementById('quote-selection-popover');
    if (existing) {
        _quotePopoverEl = existing;
        return _quotePopoverEl;
    }

    const btn = document.createElement('button');
    btn.id = 'quote-selection-popover';
    btn.type = 'button';
    btn.className = 'quote-selection-popover hidden';
    const label = typeof t === 'function' ? t('quote_selection') : 'Quote';
    btn.innerHTML = `<i class="fas fa-quote-left" aria-hidden="true"></i><span>${label}</span>`;

    // Prevent mousedown from collapsing the text selection before click fires.
    btn.addEventListener('mousedown', (e) => {
        e.preventDefault();
        e.stopPropagation();
    });
    btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const chosen = _quoteCandidateText;
        if (chosen) {
            setComposerQuote(chosen);
            if (typeof window !== 'undefined' && typeof window.getSelection === 'function') {
                const sel = window.getSelection();
                if (sel && typeof sel.removeAllRanges === 'function') sel.removeAllRanges();
            }
        }
    });

    document.body.appendChild(btn);
    _quotePopoverEl = btn;
    return _quotePopoverEl;
}

/** Hide the floating selection quote button. */
function hideQuotePopover() {
    _quoteCandidateText = '';
    if (_quotePopoverEl) {
        _quotePopoverEl.classList.add('hidden');
    }
}

/** Position and reveal the floating quote button near the selected text rect. */
function showQuotePopover(text, rect) {
    const popover = _ensureQuotePopover();
    if (!popover) return;

    _quoteCandidateText = text;
    const labelEl = popover.querySelector('span');
    if (labelEl && typeof t === 'function') {
        labelEl.textContent = t('quote_selection');
    }
    popover.classList.remove('hidden');

    const vw = typeof window !== 'undefined' ? (window.innerWidth || 1024) : 1024;
    const popW = popover.offsetWidth || 84;
    const popH = popover.offsetHeight || 32;
    const margin = 8;

    let left = rect.left + (rect.width / 2) - (popW / 2);
    left = Math.max(margin, Math.min(left, vw - popW - margin));

    let top = rect.top - popH - margin;
    if (top < margin) {
        top = rect.bottom + margin;
    }

    popover.style.left = `${Math.round(left)}px`;
    popover.style.top = `${Math.round(top)}px`;
}

/** Inspect the current browser selection and toggle the floating quote button accordingly. */
function updateQuoteSelectionPopover() {
    const container = typeof messagesDiv !== 'undefined'
        ? messagesDiv
        : (typeof document !== 'undefined' ? document.getElementById('chat-messages') : null);
    if (!container || typeof window === 'undefined' || typeof window.getSelection !== 'function') {
        hideQuotePopover();
        return;
    }

    const extracted = extractMessageSelection(window.getSelection(), container);
    if (!extracted) {
        hideQuotePopover();
        return;
    }
    showQuotePopover(extracted.text, extracted.rect);
}

/** Wire mouse, keyboard, and scroll listeners for selection-to-quote behavior. */
function _initQuoteSelectionListeners() {
    if (typeof document === 'undefined') return;
    const container = typeof messagesDiv !== 'undefined'
        ? messagesDiv
        : document.getElementById('chat-messages');
    if (!container) return;

    container.addEventListener('mouseup', () => {
        setTimeout(updateQuoteSelectionPopover, 0);
    });
    container.addEventListener('keyup', (e) => {
        if (e.shiftKey || e.key === 'Shift') {
            setTimeout(updateQuoteSelectionPopover, 0);
        }
    });
    container.addEventListener('scroll', hideQuotePopover, { passive: true });

    document.addEventListener('mousedown', (e) => {
        if (_quotePopoverEl && _quotePopoverEl.contains(e.target)) return;
        hideQuotePopover();
    });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') hideQuotePopover();
    });
    if (typeof window !== 'undefined') {
        window.addEventListener('resize', hideQuotePopover, { passive: true });
    }
}

_initQuoteSelectionListeners();
