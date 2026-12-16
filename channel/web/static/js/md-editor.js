/**
 * Fullscreen Markdown editor: source on the left, live preview on the right.
 *
 * Opened from the workspace panel and the artifacts preview. It covers
 * everything but the sidebar, so the document gets the whole width while the
 * navigation stays in reach; leaving through the sidebar goes past the same
 * unsaved-edit guard as the editor's own exit.
 *
 * The host supplies how to read and write the file, so the editor works for a
 * file in the current conversation as well as one another session produced.
 * Saving (the Save button or Ctrl/Cmd+S) stays in the editor, and the agent
 * rewriting the file mid-edit comes back as a conflict to overwrite or keep.
 */

const MDE_MODE_KEY = 'cow_md_editor_mode';
const MDE_MODES = ['edit', 'split', 'preview'];
// Below this width two panes are too narrow to read; split shows the source.
const MDE_SPLIT_MIN_WIDTH = 760;
// The source pane's share of the width in split mode, set by the divider.
const MDE_SPLIT_KEY = 'cow_md_editor_split';
const MDE_SPLIT_RANGE = [0.2, 0.8];

// The open editor, or null. Holds the host's callbacks and the edit state.
let mdeState = null;
let mdeSidebarObserver = null;

function mdEditorIsOpen() {
    return !!mdeState;
}

function mdEditorIsDirty() {
    const ta = _mdeTextarea();
    return !!mdeState && !!ta && ta.value !== mdeState.baseline;
}

/**
 * Open a Markdown file in the editor.
 *
 * @param {object} opts
 * @param {string} opts.name - file name shown in the header.
 * @param {string} [opts.path] - path shown under the name.
 * @param {function(): Promise<object>} opts.read - resolves with the read
 *   API payload: `content`, `mtime`, `editable`, `truncated`, `lossy`.
 * @param {function(string, ?number): Promise<object>} opts.write - saves the
 *   text against an expected mtime and resolves with the raw response, so a
 *   `conflict` code can be put to the user here.
 * @param {function(object): void} [opts.onClose] - called on leaving with
 *   `{saved, size, mtime}`, so the host can redraw what it shows.
 */
async function mdEditorOpen(opts) {
    if (mdeState) return;
    const state = {
        opts: opts,
        baseline: '',
        baseMtime: null,
        saving: false,
        saved: null,
        renderTimer: null,
        scrollIgnore: null,
    };
    mdeState = state;
    const root = _mdeRoot();
    root.innerHTML = _mdeHTML(opts);
    root.classList.remove('hidden');
    _mdeApplyMode(_mdeStoredMode());
    _mdeBindDivider(root.querySelector('.mde-divider'), root.querySelector('.mde-body'));
    _mdeFollowSidebar(true);
    document.addEventListener('keydown', _mdeOnKey, true);

    let data;
    try {
        data = await opts.read();
    } catch (e) {
        _wsToast(`${t('ws_edit_load_failed')}: ${e.message}`);
        _mdeClose();
        return;
    }
    if (mdeState !== state) return;
    if (!data.editable) {
        _wsToast(t(docUneditableReason(data)));
        _mdeClose();
        return;
    }

    const ta = _mdeTextarea();
    ta.value = data.content || '';
    // Read the baseline back out of the text area: it normalizes CRLF to LF,
    // so a CRLF file would otherwise count as modified from the start.
    state.baseline = ta.value;
    state.baseMtime = data.mtime;
    root.querySelector('.mde-body').classList.remove('is-loading');
    _mdeBindPanes(ta, root.querySelector('.mde-preview'));
    _mdeRender();
    ta.setSelectionRange(0, 0);
    if (_mdeEffectiveMode() !== 'preview') ta.focus();
}

/**
 * Gate an action that would leave the editor, such as navigating away.
 *
 * @param {function} next - retried once the user agrees to drop the edits.
 * @returns {boolean} true when the caller may go ahead; the editor is then
 *   already closed. False once the confirmation is on screen.
 */
function mdEditorGuard(next) {
    if (!mdeState) return true;
    if (!mdEditorIsDirty()) {
        _mdeClose();
        return true;
    }
    _mdeConfirmDiscard(() => {
        _mdeClose();
        next();
    });
    return false;
}

/** Leave the editor, asking first when there are unsaved edits. */
function mdEditorExit() {
    if (!mdeState) return;
    if (!mdEditorIsDirty()) {
        _mdeClose();
        return;
    }
    _mdeConfirmDiscard(_mdeClose);
}

/**
 * Write the text back to disk and keep editing.
 *
 * @param {object} [opts]
 * @param {boolean} [opts.force] - save even though the file changed on disk.
 */
async function mdEditorSave(opts) {
    const { force = false } = opts || {};
    const state = mdeState;
    const ta = _mdeTextarea();
    // A second save sent before the first reply carries a stale mtime, which
    // would come back as a conflict against our own write.
    if (!state || !ta || state.saving) return;
    // Writing an untouched file would bump its mtime for nothing.
    if (!force && !mdEditorIsDirty()) {
        _wsToast(t('ws_edit_saved'));
        return;
    }

    const content = ta.value;
    const btn = _mdeRoot().querySelector('.mde-save');
    state.saving = true;
    btn?.classList.add('is-busy');
    try {
        const data = await state.opts.write(content, force ? null : state.baseMtime);
        if (data.code === 'conflict') {
            _mdeConfirm({
                title: t('ws_edit_conflict_title'),
                message: t('ws_edit_conflict_msg'),
                okText: t('ws_edit_overwrite'),
                onConfirm: () => mdEditorSave({ force: true }),
            });
            return;
        }
        if (data.status !== 'success') throw new Error(data.message || 'save failed');
        if (mdeState !== state) return;
        state.baseline = content;
        state.baseMtime = data.mtime;
        state.saved = { size: data.size, mtime: data.mtime };
        _wsToast(t('ws_edit_saved'));
        _mdeSyncTitle();
    } catch (e) {
        _wsToast(`${t('ws_edit_save_failed')}: ${e.message}`);
    } finally {
        state.saving = false;
        btn?.classList.remove('is-busy');
    }
}

function mdEditorSetMode(mode) {
    if (!mdeState || !MDE_MODES.includes(mode)) return;
    try { localStorage.setItem(MDE_MODE_KEY, mode); } catch (_) { /* private mode */ }
    _mdeApplyMode(mode);
    _mdeFlushRender();
    const ta = _mdeTextarea();
    if (ta && _mdeEffectiveMode() !== 'preview') ta.focus();
}

// ---------------------------------------------------------------------
// Internals
// ---------------------------------------------------------------------

function _mdeRoot() {
    let root = document.getElementById('md-editor');
    if (!root) {
        root = document.createElement('div');
        root.id = 'md-editor';
        root.className = 'md-editor hidden';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-modal', 'true');
        document.body.appendChild(root);
    }
    return root;
}

function _mdeTextarea() {
    return document.querySelector('#md-editor .mde-source');
}

function _mdeHTML(opts) {
    const tip = (key) => `data-tip-key="${key}" data-tooltip="${escapeHtml(t(key))}" data-tip-float data-tooltip-pos="bottom"`;
    const mode = (id, icon, key) =>
        `<button type="button" class="mde-mode" data-mode="${id}" onclick="mdEditorSetMode('${id}')">
            <i class="fas ${icon}"></i><span>${escapeHtml(t(key))}</span>
        </button>`;
    return `<div class="mde-head">
        <div class="mde-titles">
            <div class="mde-name"><span class="mde-name-text">${escapeHtml(opts.name || '')}</span><span class="mde-dirty hidden">•</span></div>
            ${opts.path ? `<div class="mde-path" title="${escapeHtml(opts.path)}">${escapeHtml(opts.path)}</div>` : ''}
        </div>
        <div class="mde-modes" role="tablist">
            ${mode('edit', 'fa-pen', 'ws_edit')}
            ${mode('split', 'fa-table-columns', 'md_edit_split')}
            ${mode('preview', 'fa-eye', 'ws_preview')}
        </div>
        <div class="mde-actions">
            <button type="button" class="mde-save" onclick="mdEditorSave()" ${tip('ws_edit_save')}>${escapeHtml(t('save'))}</button>
            <button type="button" class="workspace-icon-btn" onclick="mdEditorExit()" ${tip('ws_edit_cancel')}>
                <i class="fas fa-xmark"></i>
            </button>
        </div>
    </div>
    <div class="mde-body is-loading">
        <textarea class="mde-source" spellcheck="false"></textarea>
        <div class="mde-divider" role="separator" aria-orientation="vertical"></div>
        <div class="mde-preview workspace-preview-content"></div>
        <div class="mde-loading"><i class="fas fa-spinner fa-spin"></i></div>
    </div>`;
}

function _mdeStoredMode() {
    let mode = '';
    try { mode = localStorage.getItem(MDE_MODE_KEY) || ''; } catch (_) { /* private mode */ }
    return MDE_MODES.includes(mode) ? mode : 'split';
}

/** The mode on screen: split falls back to the source alone when too narrow. */
function _mdeEffectiveMode() {
    const root = document.getElementById('md-editor');
    const mode = (root && root.dataset.mode) || 'split';
    if (mode === 'split' && root.classList.contains('is-narrow')) return 'edit';
    return mode;
}

function _mdeApplyMode(mode) {
    _mdeRoot().dataset.mode = mode;
    _mdeSyncModeButtons();
}

function _mdeSyncModeButtons() {
    const shown = _mdeEffectiveMode();
    document.querySelectorAll('#md-editor .mde-mode').forEach(btn => {
        const on = btn.dataset.mode === shown;
        btn.classList.toggle('active', on);
        btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
}

/**
 * Keep the left edge on the sidebar's, which can collapse to a rail; the body
 * is watched too so a window resize re-checks the room for two panes.
 * On small windows the sidebar turns into an off-canvas drawer and the editor
 * takes the full width. The edge comes from the layout box, not the drawer's
 * slide transition, which a resize observer does not see finish.
 */
function _mdeFollowSidebar(on) {
    if (mdeSidebarObserver) {
        mdeSidebarObserver.disconnect();
        mdeSidebarObserver = null;
    }
    if (!on) return;
    const sidebar = document.getElementById('sidebar');
    const place = () => {
        const root = document.getElementById('md-editor');
        if (!root) return;
        const docked = sidebar && getComputedStyle(sidebar).position !== 'fixed';
        const edge = docked ? sidebar.offsetLeft + sidebar.offsetWidth : 0;
        root.style.left = `${Math.max(0, Math.round(edge))}px`;
        const narrow = root.clientWidth < MDE_SPLIT_MIN_WIDTH;
        if (narrow === root.classList.contains('is-narrow')) return;
        root.classList.toggle('is-narrow', narrow);
        _mdeSyncModeButtons();
        // Widening back into split shows a preview that was not kept current.
        _mdeFlushRender();
    };
    place();
    if (typeof ResizeObserver !== 'undefined') {
        mdeSidebarObserver = new ResizeObserver(place);
        if (sidebar) mdeSidebarObserver.observe(sidebar);
        mdeSidebarObserver.observe(document.body);
    }
}

function _mdeBindPanes(ta, preview) {
    ta.addEventListener('input', () => {
        _mdeSyncTitle();
        _mdeScheduleRender();
    });
    ta.addEventListener('keydown', (e) => {
        if (e.key !== 'Tab' || e.isComposing) return;
        // Otherwise Tab leaves the text area, which is never what indenting a
        // list item is meant to do. insertText keeps the edit undoable.
        e.preventDefault();
        if (!document.execCommand('insertText', false, '    ')) {
            const { selectionStart: from, selectionEnd: to } = ta;
            ta.value = `${ta.value.slice(0, from)}    ${ta.value.slice(to)}`;
            ta.selectionStart = ta.selectionEnd = from + 4;
            ta.dispatchEvent(new Event('input'));
        }
    });
    // Each pane follows the other by how far through the document it is.
    ta.addEventListener('scroll', () => _mdeFollowScroll(ta, preview));
    preview.addEventListener('scroll', () => _mdeFollowScroll(preview, ta));
}

function _mdeClampSplit(ratio) {
    const [min, max] = MDE_SPLIT_RANGE;
    return Number.isFinite(ratio) ? Math.min(max, Math.max(min, ratio)) : 0.5;
}

/**
 * Drag the divider to share the width between the panes; double-click puts
 * it back in the middle. Kept as a ratio so a window resize keeps the layout.
 */
function _mdeBindDivider(divider, body) {
    if (!divider || !body) return;
    let ratio = 0.5;
    try { ratio = _mdeClampSplit(parseFloat(localStorage.getItem(MDE_SPLIT_KEY))); } catch (_) { /* private mode */ }
    const apply = () => body.style.setProperty('--mde-split', `${(ratio * 100).toFixed(2)}%`);
    const store = () => {
        try { localStorage.setItem(MDE_SPLIT_KEY, ratio.toFixed(4)); } catch (_) { /* private mode */ }
        // Resizing reflows the source, so the preview lines up with it again.
        const ta = _mdeTextarea();
        const preview = body.querySelector('.mde-preview');
        if (mdeState && ta && preview) _mdeScrollTo(preview, _docScrollRatio(ta));
    };
    apply();

    divider.addEventListener('pointerdown', (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        divider.setPointerCapture(e.pointerId);
        divider.classList.add('dragging');
        body.classList.add('is-resizing');
        // Follow the pointer's travel, so grabbing anywhere on the handle
        // does not make the line jump to the pointer.
        const width = body.clientWidth;
        const startX = e.clientX;
        const startRatio = ratio;
        const onMove = (ev) => {
            ratio = _mdeClampSplit(startRatio + (ev.clientX - startX) / width);
            apply();
        };
        const onUp = () => {
            divider.classList.remove('dragging');
            body.classList.remove('is-resizing');
            divider.removeEventListener('pointermove', onMove);
            divider.removeEventListener('pointerup', onUp);
            divider.removeEventListener('pointercancel', onUp);
            store();
        };
        divider.addEventListener('pointermove', onMove);
        divider.addEventListener('pointerup', onUp);
        divider.addEventListener('pointercancel', onUp);
    });
    divider.addEventListener('dblclick', () => {
        ratio = 0.5;
        apply();
        store();
    });
}

function _mdeFollowScroll(from, to) {
    const state = mdeState;
    if (!state) return;
    if (state.scrollIgnore === from) {
        state.scrollIgnore = null;
        return;
    }
    if (_mdeEffectiveMode() !== 'split') return;
    _mdeScrollTo(to, _docScrollRatio(from));
}

/** Scroll `el` to a ratio without its scroll event echoing back. */
function _mdeScrollTo(el, ratio) {
    const max = el.scrollHeight - el.clientHeight;
    const top = Math.round(ratio * max);
    if (max <= 0 || Math.abs(el.scrollTop - top) < 2) return;
    mdeState.scrollIgnore = el;
    el.scrollTop = top;
}

function _mdeSyncTitle() {
    const dot = document.querySelector('#md-editor .mde-dirty');
    if (dot) dot.classList.toggle('hidden', !mdEditorIsDirty());
}

function _mdeScheduleRender() {
    const state = mdeState;
    if (!state) return;
    clearTimeout(state.renderTimer);
    // Rendering a long document on every keystroke would lag the typing.
    const length = _mdeTextarea()?.value.length || 0;
    state.renderTimer = setTimeout(_mdeRender, Math.min(600, 120 + Math.floor(length / 2000)));
}

function _mdeFlushRender() {
    if (!mdeState) return;
    clearTimeout(mdeState.renderTimer);
    _mdeRender();
}

function _mdeRender() {
    const ta = _mdeTextarea();
    const preview = document.querySelector('#md-editor .mde-preview');
    if (!ta || !preview || _mdeEffectiveMode() === 'edit') return;
    const ratio = _mdeEffectiveMode() === 'split' ? _docScrollRatio(ta) : _docScrollRatio(preview);
    preview.innerHTML = `<div class="ws-pad msg-content">${renderMarkdown(ta.value)}</div>`;
    applyHighlighting(preview);
    _mdeScrollTo(preview, ratio);
}

/**
 * Ask over the editor. The shared dialog leaves focus where it was, so it is
 * moved to Cancel: typing would otherwise edit the text behind the question.
 */
function _mdeConfirm(opts) {
    showConfirmDialog({
        ...opts,
        onCancel: () => {
            if (mdeState && _mdeEffectiveMode() !== 'preview') _mdeTextarea()?.focus();
        },
    });
    document.getElementById('confirm-dialog-cancel')?.focus();
}

function _mdeConfirmDiscard(onConfirm) {
    _mdeConfirm({
        title: t('ws_edit_discard_title'),
        message: t('ws_edit_discard_msg'),
        okText: t('ws_edit_discard_ok'),
        onConfirm: onConfirm,
    });
}

function _mdeConfirmOpen() {
    const overlay = document.getElementById('confirm-dialog-overlay');
    return !!overlay && !overlay.classList.contains('hidden');
}

function _mdeOnKey(e) {
    if (!mdeState) return;
    if (_mdeConfirmOpen()) {
        if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            document.getElementById('confirm-dialog-cancel')?.click();
        }
        return;
    }
    if ((e.ctrlKey || e.metaKey) && (e.key || '').toLowerCase() === 's') {
        e.preventDefault();
        e.stopPropagation();
        mdEditorSave();
    } else if (e.key === 'Escape') {
        // Escape also ends an IME composition; that one is not meant for us.
        if (e.isComposing || e.keyCode === 229) return;
        e.preventDefault();
        e.stopPropagation();
        mdEditorExit();
    } else if (!e.target.closest || !e.target.closest('#md-editor')) {
        // Keys aimed at the page underneath (artifact arrows and the like)
        // would act on views the editor is covering.
        e.stopPropagation();
    }
}

function _mdeClose() {
    const state = mdeState;
    if (!state) return;
    mdeState = null;
    clearTimeout(state.renderTimer);
    document.removeEventListener('keydown', _mdeOnKey, true);
    _mdeFollowSidebar(false);
    const root = _mdeRoot();
    root.classList.add('hidden');
    root.innerHTML = '';
    if (state.opts.onClose) {
        state.opts.onClose({ saved: !!state.saved, ...(state.saved || {}) });
    }
}

// Reloading or closing the tab drops an unsaved edit; the browser's generic
// prompt still beats losing the text in silence.
window.addEventListener('beforeunload', (e) => {
    if (!mdEditorIsDirty()) return;
    e.preventDefault();
    e.returnValue = '';
});
