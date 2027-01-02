/* Recycle bin view: sessions moved aside instead of deleted for good.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Recycle Bin View
// =====================================================================

// The last list rendered. Kept as data so a restore/delete re-render can reuse
// it without a round trip while the request is in flight.
let _recycleItems = [];
let _recycleLoading = false;
// A reload asked for while one is in flight (e.g. a session was moved into the
// bin mid-fetch) must not be dropped — run it as soon as the first returns.
let _recycleReloadPending = false;

// The retention the server last confirmed, so a failed save can put the picker
// back where it was instead of leaving a value that was never stored on screen.
let _recycleSavedMonths = 1;

// The retention options the server offered; filled from the first response.
// 0 (never auto-delete) is always offered, even before the server's list lands.
let _recycleOptions = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 24, 36, 0];

// "1 month" / "2 months" / "1 year" — 12 and 24 and 36 read better as years.
function _recycleRetentionLabel(months) {
    months = parseInt(months, 10);
    if (!months) return t('recycle_retention_never');
    if (months % 12 === 0) return t('recycle_unit_year').replace('{n}', months / 12);
    return t('recycle_unit_month').replace('{n}', months);
}

function _recycleDate(epoch) {
    if (!epoch) return '';
    const d = new Date(epoch * 1000);
    if (isNaN(d.getTime())) return '';
    return d.toLocaleString();
}

// How long until `expires_at`, in whole days (0 = some time today). 0 on
// expires_at means the session never expires automatically.
function _recycleDaysLeft(expiresAt) {
    if (!expiresAt) return null;
    const left = expiresAt * 1000 - Date.now();
    if (left <= 0) return 0;
    return Math.ceil(left / 86400000);
}

function _recycleExpiryText(s) {
    const days = _recycleDaysLeft(s.expires_at);
    if (days === null) return t('recycle_never_expires');
    if (days <= 0) return t('recycle_due_soon');
    if (days === 1) return t('recycle_days_left_one');
    return t('recycle_days_left').replace('{n}', days);
}

function _renderRecycleRetention(months) {
    const sel = document.getElementById('recycle-retention-select');
    if (!sel) return;
    const options = _recycleOptions.slice();
    sel.innerHTML = '';
    options.forEach(m => {
        const opt = document.createElement('option');
        opt.value = String(m);
        opt.textContent = _recycleRetentionLabel(m);
        if (parseInt(m, 10) === parseInt(months, 10)) opt.selected = true;
        sel.appendChild(opt);
    });
    _recycleSavedMonths = parseInt(months, 10);
    // The select is static markup re-filled on every visit, so point its change
    // handler at the save path here — otherwise picking a value changes nothing.
    sel.onchange = () => setRecycleRetention(sel.value);
}

function _recycleItemEl(s) {
    const row = document.createElement('div');
    row.className = 'recycle-item';
    row.dataset.sessionId = s.session_id;
    row.dataset.agentId = s.agent_id || '';
    const title = s.title || t('untitled_session');
    const agentName = (s.agent && s.agent.name) || '';
    const badge = agentName
        ? `<span class="recycle-agent" title="${escapeHtml(agentName)}">${escapeHtml(agentName)}</span>`
        : '';
    const expiresAt = s.expires_at ? escapeHtml(_recycleDate(s.expires_at)) : '';
    row.innerHTML = `
        <div class="recycle-item-main">
            <i class="fas fa-message recycle-item-icon"></i>
            <div class="recycle-item-text">
                <div class="recycle-item-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
                <div class="recycle-item-meta">
                    ${badge}
                    <span>${escapeHtml(t('recycle_moved_at'))}：${escapeHtml(_recycleDate(s.deleted_at))}</span>
                    <span class="recycle-item-expiry">${escapeHtml(_recycleExpiryText(s))}${expiresAt ? ` (${escapeHtml(t('recycle_expires_at'))}：${expiresAt})` : ''}</span>
                </div>
            </div>
        </div>
        <div class="recycle-item-actions">
            <button type="button" class="recycle-restore-btn" title="${escapeHtml(t('recycle_restore'))}">
                <i class="fas fa-rotate-left"></i>
                <span>${escapeHtml(t('recycle_restore'))}</span>
            </button>
            <button type="button" class="recycle-delete-btn" title="${escapeHtml(t('recycle_delete'))}">
                <i class="fas fa-trash-can"></i>
                <span>${escapeHtml(t('recycle_delete'))}</span>
            </button>
        </div>
    `;
    row.querySelector('.recycle-restore-btn').addEventListener('click', () => recycleRestoreSession(s));
    row.querySelector('.recycle-delete-btn').addEventListener('click', () => recycleDeleteSession(s));
    return row;
}

function _renderRecycleList() {
    const container = document.getElementById('recycle-list');
    if (!container) return;
    container.innerHTML = '';
    if (!_recycleItems.length) {
        const empty = document.createElement('div');
        empty.className = 'recycle-empty';
        empty.textContent = t('recycle_list_empty');
        container.appendChild(empty);
        return;
    }
    _recycleItems.forEach(s => container.appendChild(_recycleItemEl(s)));
}

function _recycleLoadDone() {
    _recycleLoading = false;
    if (_recycleReloadPending) {
        _recycleReloadPending = false;
        loadRecycleView();
    }
}

function loadRecycleView() {
    const list = document.getElementById('recycle-list');
    if (!list) return;
    if (_recycleLoading) { _recycleReloadPending = true; return; }
    _recycleLoading = true;
    fetch('/api/recycle')
        .then(r => r.json())
        .then(data => {
            if (data.status !== 'success') {
                _wsToast(data.message || t('recycle_failed'));
                _recycleLoadDone();
                return;
            }
            _recycleItems = data.sessions || [];
            if (Array.isArray(data.retention_options) && data.retention_options.length) {
                _recycleOptions = data.retention_options.slice();
                if (_recycleOptions.indexOf(0) === -1) _recycleOptions.push(0);
            }
            _renderRecycleRetention(data.retention_months === undefined ? 1 : data.retention_months);
            _renderRecycleList();
            _recycleLoadDone();
        })
        .catch(() => {
            _wsToast(t('recycle_failed'));
            _recycleLoadDone();
        });
}

// Push the list back into the sidebar too, when the panel happens to be open —
// a restored session has to reappear there without a page reload.
function _recycleRefreshLists() {
    loadRecycleView();
    if (typeof sessionPanelOpen !== 'undefined' && sessionPanelOpen
            && typeof loadSessionList === 'function') {
        loadSessionList();
    }
}

function setRecycleRetention(value) {
    const months = parseInt(value, 10);
    if (isNaN(months)) return;
    fetch('/api/recycle', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ retention_months: months }),
    })
        .then(r => r.json())
        .then(data => {
            if (data.status !== 'success') {
                _wsToast(data.message || t('recycle_failed'));
                _renderRecycleRetention(_recycleSavedMonths);
                return;
            }
            _wsToast(t('recycle_retention_saved'));
            _renderRecycleRetention(data.retention_months);
        })
        .catch(() => {
            _wsToast(t('recycle_failed'));
            _renderRecycleRetention(_recycleSavedMonths);
        });
}

function recycleRestoreSession(s) {
    fetch('/api/recycle/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: s.session_id, agent_id: s.agent_id || '' }),
    })
        .then(r => r.json())
        .then(data => {
            if (data.status !== 'success') { _wsToast(data.message || t('recycle_failed')); return; }
            _wsToast(t('recycle_restored'));
            _recycleRefreshLists();
        })
        .catch(() => _wsToast(t('recycle_failed')));
}

function recycleDeleteSession(s) {
    showConfirmModal(
        t('recycle_delete_title'),
        t('recycle_delete_confirm'),
        () => {
            fetch('/api/recycle/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ session_id: s.session_id, agent_id: s.agent_id || '' }),
            })
                .then(r => r.json())
                .then(data => {
                    if (data.status !== 'success') { _wsToast(data.message || t('recycle_failed')); return; }
                    _wsToast(t('recycle_deleted'));
                    loadRecycleView();
                })
                .catch(() => _wsToast(t('recycle_failed')));
        }
    );
}

function recycleEmptyBin() {
    if (!_recycleItems.length) return;
    showConfirmModal(
        t('recycle_empty_title'),
        t('recycle_empty_confirm'),
        () => {
            fetch('/api/recycle/empty', { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (data.status !== 'success') { _wsToast(data.message || t('recycle_failed')); return; }
                    _wsToast(t('recycle_emptied'));
                    loadRecycleView();
                })
                .catch(() => _wsToast(t('recycle_failed')));
        }
    );
}
