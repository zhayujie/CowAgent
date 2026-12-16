/* CowAgent model service sign-in: pick a site, approve in the browser, and
   the provider key is saved. Shared by the first-run guide on the chat view
   and the vendor dialog on the models page; one sign-in runs at a time.
   Classic script sharing one global scope; see channel/web/README.md. */

const COWAGENT_PROVIDER_ID = 'cowagent';
const COWAGENT_SIGNIN_POLL_MS = 1500;

// { host, opts, site, state, notice, timer, win, opened } for the mounted panel.
let _cs = null;

function _csPost(body) {
    return fetch('/api/models', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    }).then(r => r.json());
}

function _csPresets(meta) {
    return (meta && meta.api_base_presets) || [];
}

// A base set on purpose (configured, or not the default) is kept, as on the desktop app;
// otherwise the China site for Chinese, the global one (listed last) for the rest.
function _csInitialSite(meta) {
    const presets = _csPresets(meta);
    const unset = !meta || (!meta.configured && (!meta.api_base || meta.api_base === meta.api_base_default));
    if (!unset) return meta.api_base;
    return presets.length ? presets[currentLang === 'zh' ? 0 : presets.length - 1].value : '';
}

function _csError(key) {
    const known = {
        cowagent_login_failed: 'setup_signin_failed',
        cowagent_login_network: 'setup_signin_network',
        cowagent_login_unavailable: 'setup_signin_unavailable',
        cowagent_login_rate_limited: 'setup_signin_rate_limited',
        cowagent_login_quota: 'setup_signin_quota',
        models_codex_requires_password: 'setup_signin_requires_password',
    };
    return t(known[key] || 'setup_signin_failed');
}

/**
 * Renders the sign-in into `host`.
 * opts.meta: the cowagent provider entry from /api/models (for the site presets).
 * opts.useForChat: also make it the chat model once signed in.
 * opts.onDone: called after the key is saved.
 */
function mountCowAgentSignIn(host, opts) {
    if (_cs && _cs.host === host) return;
    unmountCowAgentSignIn();
    const cs = { host, opts, site: _csInitialSite(opts.meta), state: { phase: 'idle' }, notice: '', timer: null, win: null, opened: false };
    _cs = cs;
    _csRender();
    // Picks up a sign-in still waiting, e.g. from before a reload.
    _csPost({ action: 'cowagent_login_status' }).then(state => {
        if (_cs !== cs || !state || state.status !== 'success') return;
        if (state.phase === 'starting' || state.phase === 'waiting') {
            cs.opened = true;
            _csOnState(state);
        }
    }).catch(() => {});
}

// Leaving the panel also cancels a sign-in still waiting. With `host`, only that panel is unmounted.
function unmountCowAgentSignIn(host) {
    if (!_cs || (host && _cs.host !== host)) return;
    const busy = _cs.state.phase === 'starting' || _cs.state.phase === 'waiting';
    clearTimeout(_cs.timer);
    _cs = null;
    if (busy) _csPost({ action: 'cowagent_login_cancel' }).catch(() => {});
}

function _csRender() {
    const cs = _cs;
    if (!cs || !cs.host.isConnected) return;
    const state = cs.state;
    const waiting = state.phase === 'waiting' && state.user_code;
    const busy = state.phase === 'starting' || state.phase === 'waiting';
    const presets = currentLang === 'zh' ? _csPresets(cs.opts.meta) : [];
    // A custom address belongs to neither site, so there is nothing to pick.
    const chips = presets.length > 1 && matchBasePreset(presets, cs.site) ? `
        <div class="mt-3 flex items-center gap-2 text-xs text-slate-400">
            <span>${escapeHtml(t('setup_signin_site'))}</span>
            ${presets.map(p => {
                const on = p.value === cs.site;
                return `<button type="button" data-site="${escapeHtml(p.value)}" ${busy ? 'disabled' : ''}
                        class="px-2 py-0.5 rounded-md border cursor-pointer transition-colors disabled:cursor-default ${on
                            ? 'border-primary-400 text-primary-600 dark:text-primary-400 bg-primary-50 dark:bg-primary-900/20'
                            : 'border-slate-200 dark:border-white/10 text-slate-500 dark:text-slate-400'}">${escapeHtml(localizedLabel(p.label))}</button>`;
            }).join('')}
        </div>` : '';
    cs.host.innerHTML = `
        <p class="text-sm text-slate-500 dark:text-slate-400 leading-relaxed">${escapeHtml(t('setup_signin_desc'))}</p>
        ${chips}
        ${waiting ? `
        <div class="mt-4 rounded-lg bg-slate-50 dark:bg-white/5 p-3">
            <p class="text-xs text-slate-600 dark:text-slate-300"><i class="fas fa-hourglass-half text-primary-500 mr-1.5"></i>${escapeHtml(t('setup_signin_waiting'))}</p>
            <p class="mt-1.5 text-xs text-slate-400">${escapeHtml(t('setup_signin_code'))} <span class="font-mono tracking-wider text-slate-600 dark:text-slate-300">${escapeHtml(state.user_code)}</span></p>
            <div class="mt-2 flex items-center justify-between text-xs">
                <button type="button" data-signin="cancel" class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 cursor-pointer">${escapeHtml(t('setup_signin_cancel'))}</button>
                <button type="button" data-signin="reopen" class="text-primary-600 dark:text-primary-400 hover:underline cursor-pointer">${escapeHtml(t('setup_signin_reopen'))}</button>
            </div>
        </div>` : `
        <button type="button" data-signin="start" ${busy ? 'disabled' : ''}
                class="mt-4 w-full px-4 py-2.5 rounded-lg bg-primary-500 hover:bg-primary-600 text-white text-sm font-medium cursor-pointer transition-colors disabled:opacity-60 inline-flex items-center justify-center gap-2">
            <i class="fas ${busy ? 'fa-spinner fa-spin' : 'fa-arrow-up-right-from-square'} text-xs"></i>${escapeHtml(t('setup_signin_button'))}
        </button>`}
        ${cs.notice ? `<p class="mt-3 text-xs text-red-500">${escapeHtml(cs.notice)}</p>` : ''}`;
    cs.host.querySelectorAll('[data-site]').forEach(chip => {
        chip.addEventListener('click', () => {
            cs.site = chip.dataset.site;
            _csRender();
        });
    });
    cs.host.querySelectorAll('[data-signin]').forEach(btn => {
        btn.addEventListener('click', () => _csAction(cs, btn.dataset.signin));
    });
}

function _csAction(cs, action) {
    if (_cs !== cs) return;
    if (action === 'reopen') {
        if (cs.state.verification_uri_complete) cs.win = window.open(cs.state.verification_uri_complete, '_blank');
        return;
    }
    if (action === 'cancel') {
        clearTimeout(cs.timer);
        cs.timer = null;
        _csPost({ action: 'cowagent_login_cancel' }).then(() => {
            if (_cs !== cs) return;
            cs.state = { phase: 'idle' };
            cs.notice = '';
            _csRender();
        }).catch(() => {});
        return;
    }
    // Opened now, inside the click, so the browser doesn't block it as a popup.
    cs.win = window.open('', '_blank');
    cs.opened = false;
    cs.notice = '';
    cs.state = { phase: 'starting' };
    _csRender();
    _csPost({
        action: 'cowagent_login_start',
        use_for_chat: !!cs.opts.useForChat,
        api_base: cs.site || undefined,
        name: 'CowAgent · Web',
        platform: 'web',
        app_version: (typeof APP_VERSION === 'string' ? APP_VERSION.replace(/^v/, '') : ''),
    }).then(_csOnState, () => _csFailed(cs, 'cowagent_login_network'));
}

function _csFailed(cs, key) {
    if (_cs !== cs) return;
    if (cs.win && !cs.win.closed && !cs.opened) cs.win.close();
    cs.win = null;
    cs.timer = null;
    cs.state = { phase: 'idle' };
    cs.notice = _csError(key);
    _csRender();
}

function _csOnState(state) {
    const cs = _cs;
    if (!cs) return;
    clearTimeout(cs.timer);
    cs.timer = null;
    if (!state || state.status !== 'success') {
        _csFailed(cs, state && state.message_key);
        return;
    }
    if (state.phase === 'starting' || state.phase === 'waiting') {
        if (state.phase === 'waiting' && !cs.opened) {
            cs.opened = true;
            if (cs.win && !cs.win.closed) {
                cs.win.location.href = state.verification_uri_complete;
            } else {
                // No handle on a pre-opened tab (blocked, or a webview); the reopen link covers a blocked popup.
                cs.win = window.open(state.verification_uri_complete, '_blank');
            }
        }
        cs.state = state;
        _csRender();
        cs.timer = setTimeout(() => {
            _csPost({ action: 'cowagent_login_status' }).then(_csOnState, () => _csFailed(cs, 'cowagent_login_network'));
        }, COWAGENT_SIGNIN_POLL_MS);
        return;
    }
    _csPost({ action: 'cowagent_login_status', ack: true }).catch(() => {});
    cs.state = { phase: 'idle' };
    if (state.phase === 'done') {
        const onDone = cs.opts.onDone;
        _cs = null;
        if (onDone) onDone();
        return;
    }
    cs.notice = state.phase === 'denied' ? t('setup_signin_denied')
        : state.phase === 'expired' ? t('setup_signin_expired')
        : state.phase === 'error' ? _csError(state.message_key) : '';
    _csRender();
}
