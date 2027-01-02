/* The scripted confirm dialog used across every view.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Custom Confirm Dialog
// =====================================================================
const _CONFIRM_TONES = {
    danger: {
        badge: 'bg-red-50 dark:bg-red-900/20',
        icon: 'fas fa-triangle-exclamation text-red-500',
        ok: 'bg-red-500 hover:bg-red-600',
    },
    primary: {
        badge: 'bg-primary-50 dark:bg-primary-900/20',
        icon: 'fas fa-circle-info text-primary-500',
        ok: 'bg-primary-500 hover:bg-primary-600',
    },
};

function _applyConfirmTone(tone) {
    const style = _CONFIRM_TONES[tone] || _CONFIRM_TONES.danger;
    const all = Object.values(_CONFIRM_TONES);
    const badge = document.getElementById('confirm-dialog-badge');
    const ok = document.getElementById('confirm-dialog-ok');
    all.forEach(s => {
        badge.classList.remove(...s.badge.split(' '));
        ok.classList.remove(...s.ok.split(' '));
    });
    badge.classList.add(...style.badge.split(' '));
    ok.classList.add(...style.ok.split(' '));
    document.getElementById('confirm-dialog-icon').className = style.icon;
}

let _cancelConfirmPreview = null;

function showConfirmDialog({ title, message, okText, cancelText, onConfirm, onCancel: cancelCallback, hideCancel, tone, prepare }) {
    // A newer prompt can replace the shared dialog before the preview settles.
    if (_cancelConfirmPreview) _cancelConfirmPreview();
    const overlay = document.getElementById('confirm-dialog-overlay');
    _applyConfirmTone(tone);
    document.getElementById('confirm-dialog-title').textContent = title || '';
    const body = document.getElementById('confirm-dialog-message');
    body.textContent = message || '';
    document.getElementById('confirm-dialog-ok').textContent = okText || 'OK';
    const cancelBtn = document.getElementById('confirm-dialog-cancel');
    cancelBtn.textContent = cancelText || t('channels_cancel');
    cancelBtn.classList.toggle('hidden', !!hideCancel);

    const pending = prepare ? new AbortController() : null;
    function cleanup() {
        if (pending) {
            _cancelConfirmPreview = null;
            pending.abort();
            okBtn.disabled = false;
        }
        overlay.classList.add('hidden');
        okBtn.removeEventListener('click', onOk);
        cancelBtn.removeEventListener('click', onCancel);
        overlay.removeEventListener('click', onOverlayClick);
    }
    function onOk() {
        if (okBtn.disabled) return;
        cleanup();
        if (onConfirm) onConfirm();
    }
    function onCancel() { cleanup(); if (cancelCallback) cancelCallback(); }
    function onOverlayClick(e) { if (e.target === overlay) onCancel(); }

    const okBtn = document.getElementById('confirm-dialog-ok');
    okBtn.addEventListener('click', onOk);
    cancelBtn.addEventListener('click', onCancel);
    overlay.addEventListener('click', onOverlayClick);
    overlay.classList.remove('hidden');
    // Keep Cancel available while an advisory preview loads. A late response
    // from a closed dialog must never enable the next dialog's button.
    if (pending) {
        _cancelConfirmPreview = onCancel;
        okBtn.disabled = true;
        prepare(body, pending.signal).then(valid => {
            if (pending.signal.aborted) return;
            if (valid === false) return onCancel();
            okBtn.disabled = false;
        });
    }
}

